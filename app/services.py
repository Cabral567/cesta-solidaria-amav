from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import db
from app.models import Beneficiario, ItemEstoque, Operador, Retirada


class ErroNegocio(ValueError):
    """Exceção base para violações de regras de negócio do Cesta Solidária."""


class CPFInvalidoError(ErroNegocio):
    """Lançada quando o CPF informado não possui exatamente 11 dígitos válidos."""


class CPFDuplicadoError(ErroNegocio):
    """Lançada ao tentar cadastrar um beneficiário com CPF já existente."""


class BeneficiarioNaoEncontradoError(ErroNegocio):
    """Lançada quando o CPF consultado não corresponde a nenhum beneficiário."""


class DuplicidadeMensalError(ErroNegocio):
    """Lançada ao tentar registrar uma segunda retirada no mesmo mês (AAAA-MM)."""

    def __init__(self, mensagem: str, retirada_existente: Retirada | None = None) -> None:
        super().__init__(mensagem)
        self.retirada_existente = retirada_existente


class EstoqueInsuficienteError(ErroNegocio):
    """Lançada quando não há itens válidos em estoque para compor a cesta."""


@dataclass(slots=True)
class ResultadoElegibilidade:
    """Resultado consolidado da consulta de elegibilidade mensal por CPF."""

    cpf_sanitizado: str
    mes_referencia: str
    encontrado: bool
    elegivel: bool
    motivo: str
    beneficiario: Beneficiario | None = None
    retirada_mes: Retirada | None = None
    itens_disponiveis_fefo: list[ItemEstoque] = field(default_factory=list)


def sanitizar_cpf(cpf: str | None) -> str:
    """Remove pontos, traços e quaisquer caracteres não numéricos do CPF."""
    return re.sub(r"\D", "", cpf or "")


def validar_cpf(cpf: str | None) -> str:
    """Sanitiza e valida se o CPF possui exatamente 11 dígitos numéricos não triviais."""
    digitos = sanitizar_cpf(cpf)
    if len(digitos) != 11:
        raise CPFInvalidoError("CPF inválido: informe exatamente 11 dígitos numéricos.")
    if len(set(digitos)) == 1:
        raise CPFInvalidoError("CPF inválido: sequência repetida não é permitida.")
    return digitos


PADRAO_MES_REFERENCIA = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def mes_referencia_atual(data_referencia: date | None = None) -> str:
    """Retorna o mês de referência no formato AAAA-MM."""
    hoje = data_referencia or date.today()
    return hoje.strftime("%Y-%m")


def validar_mes_referencia(mes_referencia: str) -> str:
    """Valida estritamente o formato AAAA-MM para impedir burlas na unicidade mensal."""
    mes_limpo = (mes_referencia or "").strip()
    if not PADRAO_MES_REFERENCIA.fullmatch(mes_limpo):
        raise ErroNegocio("Mês de referência inválido: utilize o formato AAAA-MM.")
    return mes_limpo


def autenticar_operador(email: str, senha: str) -> Operador | None:
    """Autentica um operador ativo da AMAV por e-mail e senha."""
    email_limpo = (email or "").strip().lower()
    if not email_limpo or not senha:
        return None
    operador = db.session.scalar(
        select(Operador).where(Operador.email == email_limpo, Operador.ativo.is_(True))
    )
    if operador is None or not operador.verificar_senha(senha):
        return None
    return operador


def cadastrar_beneficiario(
    nome: str,
    cpf: str,
    telefone: str | None = None,
    endereco: str | None = None,
    membros_familia: int = 1,
) -> Beneficiario:
    """Cadastra um novo beneficiário garantindo unicidade do CPF sanitizado."""
    nome_limpo = (nome or "").strip()
    if not nome_limpo:
        raise ErroNegocio("Informe o nome completo do beneficiário.")

    cpf_limpo = validar_cpf(cpf)

    if membros_familia < 1:
        raise ErroNegocio("O número de membros da família deve ser no mínimo 1.")

    existente = db.session.scalar(select(Beneficiario).where(Beneficiario.cpf == cpf_limpo))
    if existente is not None:
        raise CPFDuplicadoError(
            f"CPF {existente.cpf_mascarado} já está cadastrado para {existente.nome}."
        )

    beneficiario = Beneficiario(
        nome=nome_limpo,
        cpf=cpf_limpo,
        telefone=(telefone or "").strip() or None,
        endereco=(endereco or "").strip() or None,
        membros_familia=membros_familia,
        ativo=True,
    )
    db.session.add(beneficiario)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise CPFDuplicadoError("Este CPF já está cadastrado na base da AMAV.") from exc

    return beneficiario


def registrar_doacao(
    nome: str,
    quantidade: int,
    data_validade: date | str,
    categoria: str = "Alimento",
    unidade: str = "un",
    lote: str | None = None,
) -> ItemEstoque:
    """Registra entrada de lote de doação no estoque com validação de quantidade e data."""
    nome_limpo = (nome or "").strip()
    if not nome_limpo:
        raise ErroNegocio("Informe o nome do alimento ou item doado.")

    try:
        qtd_int = int(quantidade)
    except (TypeError, ValueError) as exc:
        raise ErroNegocio("A quantidade deve ser um número inteiro positivo.") from exc

    if qtd_int <= 0:
        raise ErroNegocio("A quantidade da doação deve ser maior que zero.")

    if isinstance(data_validade, str):
        try:
            validade_date = date.fromisoformat(data_validade.strip())
        except ValueError as exc:
            raise ErroNegocio("Data de validade inválida. Use o formato AAAA-MM-DD.") from exc
    elif isinstance(data_validade, date):
        validade_date = data_validade
    else:
        raise ErroNegocio("Data de validade obrigatória.")

    categoria_limpa = (categoria or "Alimento").strip() or "Alimento"
    unidade_limpa = (unidade or "un").strip() or "un"
    lote_limpo = (lote or "").strip() or None

    item: ItemEstoque | None = None
    if lote_limpo is not None:
        item = db.session.scalar(
            select(ItemEstoque).where(
                ItemEstoque.nome == nome_limpo,
                ItemEstoque.lote == lote_limpo,
                ItemEstoque.data_validade == validade_date,
            )
        )

    if item is not None:
        item.quantidade += qtd_int
    else:
        item = ItemEstoque(
            nome=nome_limpo,
            categoria=categoria_limpa,
            lote=lote_limpo,
            quantidade=qtd_int,
            unidade=unidade_limpa,
            data_validade=validade_date,
        )
        db.session.add(item)

    db.session.commit()
    return item


def listar_estoque_fefo(
    incluir_esgotados: bool = False,
    apenas_nao_vencidos: bool = False,
    data_referencia: date | None = None,
) -> list[ItemEstoque]:
    """Lista lotes de estoque ordenados por validade mais próxima primeiro (FEFO)."""
    stmt = select(ItemEstoque)
    if not incluir_esgotados:
        stmt = stmt.where(ItemEstoque.quantidade > 0)
    if apenas_nao_vencidos:
        hoje = data_referencia or date.today()
        stmt = stmt.where(ItemEstoque.data_validade >= hoje)
    stmt = stmt.order_by(ItemEstoque.data_validade.asc(), ItemEstoque.id.asc())
    return list(db.session.scalars(stmt).all())


def listar_alertas_validade(
    dias_limite: int = ItemEstoque.DIAS_ALERTA_VALIDADE,
    data_referencia: date | None = None,
) -> list[ItemEstoque]:
    """Retorna lotes com saldo positivo cuja validade é menor ou igual ao limite (padrão 15 dias)."""
    hoje = data_referencia or date.today()
    data_corte = hoje + timedelta(days=dias_limite)
    stmt = (
        select(ItemEstoque)
        .where(
            ItemEstoque.quantidade > 0,
            ItemEstoque.data_validade <= data_corte,
        )
        .order_by(ItemEstoque.data_validade.asc(), ItemEstoque.id.asc())
    )
    return list(db.session.scalars(stmt).all())


def consultar_elegibilidade(
    cpf: str,
    mes_referencia: str | None = None,
    data_referencia: date | None = None,
) -> ResultadoElegibilidade:
    """Verifica se o CPF está cadastrado e apto a retirar cesta no mês vigente (AAAA-MM)."""
    cpf_limpo = validar_cpf(cpf)
    hoje = data_referencia or date.today()
    mes = validar_mes_referencia(mes_referencia) if mes_referencia is not None else mes_referencia_atual(hoje)

    beneficiario = db.session.scalar(select(Beneficiario).where(Beneficiario.cpf == cpf_limpo))
    if beneficiario is None:
        return ResultadoElegibilidade(
            cpf_sanitizado=cpf_limpo,
            mes_referencia=mes,
            encontrado=False,
            elegivel=False,
            motivo="CPF não cadastrado na base de beneficiários da AMAV.",
        )

    if not beneficiario.ativo:
        return ResultadoElegibilidade(
            cpf_sanitizado=cpf_limpo,
            mes_referencia=mes,
            encontrado=True,
            elegivel=False,
            beneficiario=beneficiario,
            motivo="Cadastro do beneficiário encontra-se inativo.",
        )

    retirada_mes = db.session.scalar(
        select(Retirada).where(
            Retirada.beneficiario_id == beneficiario.id,
            Retirada.mes_referencia == mes,
        )
    )
    if retirada_mes is not None:
        return ResultadoElegibilidade(
            cpf_sanitizado=cpf_limpo,
            mes_referencia=mes,
            encontrado=True,
            elegivel=False,
            beneficiario=beneficiario,
            retirada_mes=retirada_mes,
            motivo=f"Retirada bloqueada: já existe entrega registrada para {mes}.",
        )

    itens_fefo = listar_estoque_fefo(
        incluir_esgotados=False,
        apenas_nao_vencidos=True,
        data_referencia=hoje,
    )
    return ResultadoElegibilidade(
        cpf_sanitizado=cpf_limpo,
        mes_referencia=mes,
        encontrado=True,
        elegivel=True,
        beneficiario=beneficiario,
        itens_disponiveis_fefo=itens_fefo,
        motivo="Beneficiário apto para retirada de cesta básica no mês vigente.",
    )


def registrar_retirada_cesta(
    cpf: str,
    operador_id: int | None = None,
    itens_por_cesta: int = 3,
    mes_referencia: str | None = None,
    data_referencia: date | None = None,
    observacao: str | None = None,
) -> tuple[Retirada, list[dict[str, Any]]]:
    """Efetua baixa transacional FEFO e registra a retirada única do mês (AAAA-MM).

    Prioriza os lotes não vencidos com menor data de validade (First Expired, First Out),
    selecionando 1 unidade por tipo de alimento distinto até atingir `itens_por_cesta`.
    Qualquer violação de duplicidade mensal ou erro reverte integralmente a transação.
    """
    if itens_por_cesta < 1:
        raise ErroNegocio("A cesta deve conter pelo menos 1 item.")

    cpf_limpo = validar_cpf(cpf)
    hoje = data_referencia or date.today()
    mes = validar_mes_referencia(mes_referencia) if mes_referencia is not None else mes_referencia_atual(hoje)

    beneficiario = db.session.scalar(select(Beneficiario).where(Beneficiario.cpf == cpf_limpo))
    if beneficiario is None:
        raise BeneficiarioNaoEncontradoError(
            "CPF não encontrado. Cadastre o beneficiário antes de registrar a retirada."
        )

    if not beneficiario.ativo:
        raise ErroNegocio("Beneficiário inativo não pode realizar retirada.")

    retirada_existente = db.session.scalar(
        select(Retirada).where(
            Retirada.beneficiario_id == beneficiario.id,
            Retirada.mes_referencia == mes,
        )
    )
    if retirada_existente is not None:
        raise DuplicidadeMensalError(
            f"Retirada duplicada bloqueada: {beneficiario.nome} já recebeu cesta em {mes}.",
            retirada_existente=retirada_existente,
        )

    lotes_validos = listar_estoque_fefo(
        incluir_esgotados=False,
        apenas_nao_vencidos=True,
        data_referencia=hoje,
    )
    if not lotes_validos:
        raise EstoqueInsuficienteError(
            "Não há itens válidos em estoque para montar a cesta básica."
        )

    selecionados: list[ItemEstoque] = []
    nomes_selecionados: set[str] = set()
    for lote in lotes_validos:
        chave_nome = lote.nome.strip().lower()
        if chave_nome in nomes_selecionados:
            continue
        selecionados.append(lote)
        nomes_selecionados.add(chave_nome)
        if len(selecionados) >= itens_por_cesta:
            break

    if not selecionados:
        raise EstoqueInsuficienteError(
            "Não foi possível selecionar lotes disponíveis para a cesta."
        )

    itens_baixados: list[dict[str, Any]] = []
    partes_resumo: list[str] = []

    try:
        for lote in selecionados:
            lote.quantidade -= 1
            itens_baixados.append(
                {
                    "item_id": lote.id,
                    "nome": lote.nome,
                    "lote": lote.lote,
                    "unidade": lote.unidade,
                    "quantidade_baixada": 1,
                    "saldo_restante": lote.quantidade,
                    "data_validade": lote.data_validade,
                }
            )
            partes_resumo.append(
                f"1 {lote.unidade} {lote.nome} (val. {lote.data_validade.strftime('%d/%m/%Y')})"
            )

        retirada = Retirada(
            beneficiario_id=beneficiario.id,
            operador_id=operador_id,
            mes_referencia=mes,
            itens_resumo="; ".join(partes_resumo),
            observacao=(observacao or "").strip() or None,
        )
        db.session.add(retirada)
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        retirada_conflito = db.session.scalar(
            select(Retirada).where(
                Retirada.beneficiario_id == beneficiario.id,
                Retirada.mes_referencia == mes,
            )
        )
        raise DuplicidadeMensalError(
            f"Retirada duplicada bloqueada pela restrição do banco para {mes}.",
            retirada_existente=retirada_conflito,
        ) from exc
    except Exception:
        db.session.rollback()
        raise

    return retirada, itens_baixados


def obter_resumo_mensal(
    mes_referencia: str | None = None,
    data_referencia: date | None = None,
) -> dict[str, Any]:
    """Consolida indicadores do mês vigente: entregas, beneficiários, estoque e alertas."""
    hoje = data_referencia or date.today()
    mes = validar_mes_referencia(mes_referencia) if mes_referencia is not None else mes_referencia_atual(hoje)

    total_retiradas_mes = (
        db.session.scalar(
            select(func.count(Retirada.id)).where(Retirada.mes_referencia == mes)
        )
        or 0
    )
    total_beneficiarios = (
        db.session.scalar(
            select(func.count(Beneficiario.id)).where(Beneficiario.ativo.is_(True))
        )
        or 0
    )
    total_unidades_estoque = (
        db.session.scalar(
            select(func.coalesce(func.sum(ItemEstoque.quantidade), 0)).where(
                ItemEstoque.quantidade > 0,
                ItemEstoque.data_validade >= hoje,
            )
        )
        or 0
    )
    total_lotes_ativos = (
        db.session.scalar(
            select(func.count(ItemEstoque.id)).where(ItemEstoque.quantidade > 0)
        )
        or 0
    )
    alertas_validade = listar_alertas_validade(data_referencia=hoje)
    ultimas_retiradas = list(
        db.session.scalars(
            select(Retirada)
            .where(Retirada.mes_referencia == mes)
            .order_by(Retirada.data_retirada.desc())
            .limit(10)
        ).all()
    )

    return {
        "mes_referencia": mes,
        "total_retiradas_mes": int(total_retiradas_mes),
        "total_beneficiarios": int(total_beneficiarios),
        "total_unidades_estoque": int(total_unidades_estoque),
        "total_lotes_ativos": int(total_lotes_ativos),
        "total_alertas_validade": len(alertas_validade),
        "alertas_validade": alertas_validade,
        "ultimas_retiradas": ultimas_retiradas,
    }
