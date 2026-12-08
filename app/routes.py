from __future__ import annotations

from functools import wraps
import hmac
import secrets
from typing import Any, Callable
from urllib.parse import urlparse

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app import db
from app.models import Operador
from app.services import (
    BeneficiarioNaoEncontradoError,
    CPFDuplicadoError,
    CPFInvalidoError,
    DuplicidadeMensalError,
    ErroNegocio,
    EstoqueInsuficienteError,
    autenticar_operador,
    cadastrar_beneficiario,
    consultar_elegibilidade,
    listar_alertas_validade,
    listar_estoque_fefo,
    mes_referencia_atual,
    obter_resumo_mensal,
    registrar_doacao,
    registrar_retirada_cesta,
)

bp = Blueprint("main", __name__)


def _destino_seguro(destino: str | None) -> str:
    """Garante redirecionamento apenas para rotas internas da própria aplicação."""
    if not destino:
        return url_for("main.menu")
    analisado = urlparse(destino)
    if analisado.scheme or analisado.netloc or not destino.startswith("/") or destino.startswith("//"):
        return url_for("main.menu")
    return destino


def _espera_json() -> bool:
    return request.path.startswith("/api/") or (
        request.accept_mimetypes.best == "application/json"
        and not request.accept_mimetypes.accept_html
    )


def gerar_csrf_token() -> str:
    """Gera e persiste na sessão um token CSRF aleatório (Synchronizer Token Pattern)."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@bp.before_app_request
def carregar_operador_logado() -> None:
    """Carrega o operador autenticado da sessão em g.operador."""
    operador_id = session.get("operador_id")
    if operador_id is None:
        g.operador = None
        return

    operador = db.session.get(Operador, operador_id)
    if operador is None or not operador.ativo:
        session.clear()
        g.operador = None
        return

    g.operador = operador


@bp.before_app_request
def validar_csrf() -> None:
    """Valida o token CSRF em requisições mutáveis quando CSRF_ENABLED está ativo."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    if not current_app.config.get("CSRF_ENABLED", False):
        return

    token_sessao = session.get("_csrf_token")
    token_enviado = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
    if (
        not token_sessao
        or not token_enviado
        or not hmac.compare_digest(str(token_sessao), str(token_enviado))
    ):
        abort(400, description="Token CSRF ausente ou inválido.")


@bp.app_context_processor
def injetar_contexto_global() -> dict[str, Any]:
    """Disponibiliza dados comuns da AMAV em todos os templates."""
    return {
        "operador_atual": getattr(g, "operador", None),
        "mes_atual": mes_referencia_atual(),
        "csrf_token": gerar_csrf_token,
    }


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Bloqueia acesso a rotas protegidas quando não há operador autenticado."""

    @wraps(view)
    def wrapped_view(*args: Any, **kwargs: Any) -> Any:
        if getattr(g, "operador", None) is None:
            if _espera_json():
                return jsonify({"erro": "Autenticação obrigatória."}), 401
            flash("Faça login com sua conta da AMAV para acessar o sistema.", "warning")
            return redirect(url_for("main.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped_view


@bp.route("/")
@login_required
def index() -> Response:
    """Redireciona a raiz autenticada para o menu operacional."""
    return redirect(url_for("main.menu"))


@bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    """Tela de autenticação de voluntários e coordenadores da AMAV."""
    if getattr(g, "operador", None) is not None:
        return redirect(url_for("main.menu"))

    erro_login: str | None = None
    email_informado = ""

    if request.method == "POST":
        email_informado = request.form.get("email", "").strip()
        senha = request.form.get("senha", "")
        operador = autenticar_operador(email_informado, senha)

        if operador is not None:
            session.clear()
            session["operador_id"] = operador.id
            session["operador_nome"] = operador.nome
            session.permanent = True
            flash(f"Bem-vinda(o), {operador.nome}. Sessão iniciada com sucesso.", "success")
            destino = _destino_seguro(request.args.get("next") or request.form.get("next"))
            return redirect(destino)

        erro_login = "E-mail ou senha inválidos. Verifique suas credenciais e tente novamente."
        return (
            render_template(
                "login.html",
                erro_login=erro_login,
                email_informado=email_informado,
                next_url=request.args.get("next", ""),
            ),
            401,
        )

    return render_template(
        "login.html",
        erro_login=erro_login,
        email_informado=email_informado,
        next_url=request.args.get("next", ""),
    )


@bp.route("/logout", methods=["POST", "GET"])
def logout() -> Response:
    """Encerra a sessão ativa do operador."""
    session.clear()
    flash("Você saiu do sistema com segurança.", "info")
    return redirect(url_for("main.login"))


@bp.route("/menu")
@login_required
def menu() -> str:
    """Painel inicial mobile-first com ações rápidas, resumo mensal e alertas de validade."""
    resumo = obter_resumo_mensal()
    return render_template("menu.html", resumo=resumo)


@bp.route("/triagem", methods=["GET", "POST"])
@login_required
def triagem() -> Any:
    """Consulta rápida de elegibilidade mensal por CPF."""
    cpf_informado = ""
    erro_cpf: str | None = None

    if request.method == "POST":
        cpf_informado = request.form.get("cpf", "").strip()
        try:
            elegibilidade = consultar_elegibilidade(cpf_informado)
        except CPFInvalidoError as exc:
            erro_cpf = str(exc)
            return (
                render_template(
                    "triagem.html",
                    cpf_informado=cpf_informado,
                    erro_cpf=erro_cpf,
                ),
                400,
            )

        return render_template(
            "resultado.html",
            elegibilidade=elegibilidade,
            retirada_confirmada=None,
            itens_baixados=[],
            erro_operacao=None,
        )

    return render_template(
        "triagem.html",
        cpf_informado=cpf_informado,
        erro_cpf=erro_cpf,
    )


@bp.route("/resultado")
@login_required
def resultado() -> Any:
    """Exibe o resultado de elegibilidade a partir de um CPF consultado via querystring."""
    cpf_param = request.args.get("cpf", "").strip()
    if not cpf_param:
        return redirect(url_for("main.triagem"))

    try:
        elegibilidade = consultar_elegibilidade(cpf_param)
    except CPFInvalidoError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("main.triagem"))

    return render_template(
        "resultado.html",
        elegibilidade=elegibilidade,
        retirada_confirmada=None,
        itens_baixados=[],
        erro_operacao=None,
    )


@bp.route("/beneficiarios/novo", methods=["POST"])
@login_required
def novo_beneficiario() -> Any:
    """Cadastra novo beneficiário garantindo unicidade de CPF e segue para a triagem."""
    nome = request.form.get("nome", "").strip()
    cpf = request.form.get("cpf", "").strip()
    telefone = request.form.get("telefone", "").strip()
    endereco = request.form.get("endereco", "").strip()
    membros_bruto = request.form.get("membros_familia", "1").strip()

    try:
        membros_familia = int(membros_bruto or "1")
    except ValueError:
        membros_familia = 0

    try:
        beneficiario = cadastrar_beneficiario(
            nome=nome,
            cpf=cpf,
            telefone=telefone,
            endereco=endereco,
            membros_familia=membros_familia,
        )
    except CPFDuplicadoError as exc:
        flash(str(exc), "danger")
        return (
            render_template(
                "triagem.html",
                cpf_informado=cpf,
                erro_cpf=str(exc),
                mostrar_cadastro=True,
                form_cadastro={
                    "nome": nome,
                    "cpf": cpf,
                    "telefone": telefone,
                    "endereco": endereco,
                    "membros_familia": membros_bruto or "1",
                },
            ),
            409,
        )
    except ErroNegocio as exc:
        flash(str(exc), "danger")
        return (
            render_template(
                "triagem.html",
                cpf_informado=cpf,
                erro_cpf=str(exc),
                mostrar_cadastro=True,
                form_cadastro={
                    "nome": nome,
                    "cpf": cpf,
                    "telefone": telefone,
                    "endereco": endereco,
                    "membros_familia": membros_bruto or "1",
                },
            ),
            400,
        )

    flash(
        f"Beneficiário {beneficiario.nome} ({beneficiario.cpf_mascarado}) cadastrado com sucesso.",
        "success",
    )
    elegibilidade = consultar_elegibilidade(beneficiario.cpf)
    return render_template(
        "resultado.html",
        elegibilidade=elegibilidade,
        retirada_confirmada=None,
        itens_baixados=[],
        erro_operacao=None,
    )


@bp.route("/retirada", methods=["POST"])
@login_required
def confirmar_retirada() -> Any:
    """Confirma a entrega mensal da cesta com baixa FEFO e proteção contra duplicidade."""
    cpf = request.form.get("cpf", "").strip()
    observacao = request.form.get("observacao", "").strip()

    try:
        retirada, itens_baixados = registrar_retirada_cesta(
            cpf=cpf,
            operador_id=g.operador.id,
            observacao=observacao,
        )
    except DuplicidadeMensalError as exc:
        elegibilidade = consultar_elegibilidade(cpf)
        return (
            render_template(
                "resultado.html",
                elegibilidade=elegibilidade,
                retirada_confirmada=None,
                itens_baixados=[],
                erro_operacao=str(exc),
            ),
            409,
        )
    except EstoqueInsuficienteError as exc:
        elegibilidade = consultar_elegibilidade(cpf)
        return (
            render_template(
                "resultado.html",
                elegibilidade=elegibilidade,
                retirada_confirmada=None,
                itens_baixados=[],
                erro_operacao=str(exc),
            ),
            400,
        )
    except (BeneficiarioNaoEncontradoError, CPFInvalidoError, ErroNegocio) as exc:
        flash(str(exc), "danger")
        return redirect(url_for("main.triagem")), 302

    elegibilidade_atualizada = consultar_elegibilidade(retirada.beneficiario.cpf)
    return render_template(
        "resultado.html",
        elegibilidade=elegibilidade_atualizada,
        retirada_confirmada=retirada,
        itens_baixados=itens_baixados,
        erro_operacao=None,
    )


@bp.route("/doacoes", methods=["GET", "POST"])
@login_required
def doacoes() -> Any:
    """Cadastro de entrada de doações e monitoramento de estoque FEFO com alertas <= 15 dias."""
    form_dados: dict[str, str] = {
        "nome": "",
        "categoria": "Alimento",
        "lote": "",
        "quantidade": "",
        "unidade": "un",
        "data_validade": "",
    }
    erro_doacao: str | None = None

    if request.method == "POST":
        form_dados = {
            "nome": request.form.get("nome", "").strip(),
            "categoria": request.form.get("categoria", "Alimento").strip() or "Alimento",
            "lote": request.form.get("lote", "").strip(),
            "quantidade": request.form.get("quantidade", "").strip(),
            "unidade": request.form.get("unidade", "un").strip() or "un",
            "data_validade": request.form.get("data_validade", "").strip(),
        }

        try:
            item = registrar_doacao(
                nome=form_dados["nome"],
                quantidade=int(form_dados["quantidade"]) if form_dados["quantidade"] else 0,
                data_validade=form_dados["data_validade"],
                categoria=form_dados["categoria"],
                unidade=form_dados["unidade"],
                lote=form_dados["lote"] or None,
            )
        except (ErroNegocio, ValueError) as exc:
            erro_doacao = (
                str(exc)
                if isinstance(exc, ErroNegocio)
                else "Verifique a quantidade e a data de validade informadas."
            )
            itens_estoque = listar_estoque_fefo()
            alertas = listar_alertas_validade()
            return (
                render_template(
                    "doacoes.html",
                    itens_estoque=itens_estoque,
                    alertas=alertas,
                    form_dados=form_dados,
                    erro_doacao=erro_doacao,
                ),
                400,
            )

        flash(
            f"Doação registrada: {item.quantidade} {item.unidade} de {item.nome} "
            f"(validade {item.data_validade.strftime('%d/%m/%Y')}).",
            "success",
        )
        return redirect(url_for("main.doacoes"))

    itens_estoque = listar_estoque_fefo()
    alertas = listar_alertas_validade()
    return render_template(
        "doacoes.html",
        itens_estoque=itens_estoque,
        alertas=alertas,
        form_dados=form_dados,
        erro_doacao=erro_doacao,
    )


@bp.route("/api/resumo")
@login_required
def api_resumo() -> Response:
    """Retorna indicadores mensais e alertas de validade em JSON para integração."""
    resumo = obter_resumo_mensal()
    return jsonify(
        {
            "mes_referencia": resumo["mes_referencia"],
            "total_retiradas_mes": resumo["total_retiradas_mes"],
            "total_beneficiarios": resumo["total_beneficiarios"],
            "total_unidades_estoque": resumo["total_unidades_estoque"],
            "total_lotes_ativos": resumo["total_lotes_ativos"],
            "total_alertas_validade": resumo["total_alertas_validade"],
            "alertas_validade": [
                {
                    "id": item.id,
                    "nome": item.nome,
                    "lote": item.lote,
                    "quantidade": item.quantidade,
                    "unidade": item.unidade,
                    "data_validade": item.data_validade.isoformat(),
                    "dias_para_vencer": item.dias_para_vencer,
                    "status_validade": item.status_validade,
                }
                for item in resumo["alertas_validade"]
            ],
        }
    )
