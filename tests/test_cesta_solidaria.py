from __future__ import annotations

from datetime import date, timedelta
import re

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import create_app, db
from app.config import montar_engine_options, normalizar_database_url
from app.models import Beneficiario, ItemEstoque, Retirada, seed_dados_iniciais
from app.services import (
    CPFDuplicadoError,
    CPFInvalidoError,
    DuplicidadeMensalError,
    ErroNegocio,
    cadastrar_beneficiario,
    consultar_elegibilidade,
    listar_alertas_validade,
    mes_referencia_atual,
    obter_resumo_mensal,
    registrar_doacao,
    registrar_retirada_cesta,
    sanitizar_cpf,
    validar_cpf,
    validar_mes_referencia,
)


@pytest.fixture()
def app():
    """Cria uma instância isolada do Flask com banco SQLite em memória e seed inicial."""
    flask_app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SECRET_KEY": "chave-teste-amav",
            "AUTO_CREATE_TABLES": True,
            "AUTO_SEED": False,
        }
    )
    with flask_app.app_context():
        seed_dados_iniciais()
        yield flask_app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    """Cliente HTTP sem autenticação."""
    return app.test_client()


@pytest.fixture()
def auth_client(app):
    """Cliente HTTP autenticado como a voluntária Helena Martins."""
    test_client = app.test_client()
    resposta = test_client.post(
        "/login",
        data={
            "email": "helena.martins@amav.org.br",
            "senha": "amav2026",
        },
        follow_redirects=False,
    )
    assert resposta.status_code == 302
    return test_client


def test_sanitizacao_e_validacao_cpf():
    assert sanitizar_cpf("123.456.789-00") == "12345678900"
    assert validar_cpf("123.456.789-00") == "12345678900"

    for cpf_invalido in ("", "12345", "123.456.789-0", "111.111.111-11", "abcdefghijk"):
        with pytest.raises(CPFInvalidoError):
            validar_cpf(cpf_invalido)


def test_bloqueio_cpf_duplicado(app, auth_client):
    """Garante que o sistema impede o cadastro duplicado de um CPF já existente."""
    with app.app_context():
        maria = db.session.scalar(
            select(Beneficiario).where(Beneficiario.cpf == "12345678900")
        )
        assert maria is not None
        assert maria.cpf_mascarado == "***.456.789-**"

        # Tentativa via camada de serviço (com pontuação e sem pontuação)
        with pytest.raises(CPFDuplicadoError):
            cadastrar_beneficiario(nome="Duplicada Formatada", cpf="123.456.789-00")

        with pytest.raises(CPFDuplicadoError):
            cadastrar_beneficiario(nome="Duplicada Limpa", cpf="12345678900")

        total_antes = db.session.scalar(select(func.count(Beneficiario.id)))

    # Tentativa via rota web autenticada
    resposta = auth_client.post(
        "/beneficiarios/novo",
        data={
            "nome": "Outra Maria",
            "cpf": "123.456.789-00",
            "telefone": "(41) 99999-0000",
            "membros_familia": "3",
        },
    )
    assert resposta.status_code == 409

    with app.app_context():
        total_depois = db.session.scalar(select(func.count(Beneficiario.id)))
        assert total_depois == total_antes


def test_bloqueio_segunda_retirada_mesmo_mes_e_baixa_fefo(app, auth_client):
    """Valida baixa FEFO transacional e bloqueio de segunda retirada no mesmo mês (AAAA-MM)."""
    hoje = date.today()
    mes_vigente = mes_referencia_atual(hoje)

    with app.app_context():
        # Adiciona um lote extra de Leite com vencimento ainda mais próximo (4 dias)
        # para provar que a baixa prioriza o lote mais perto do vencimento (FEFO).
        lote_urgente = registrar_doacao(
            nome="Leite Integral UHT",
            quantidade=5,
            data_validade=hoje + timedelta(days=4),
            categoria="Laticínios",
            unidade="L",
            lote="AMAV-LEITE-URGENTE",
        )
        lote_seed_leite = db.session.scalar(
            select(ItemEstoque).where(ItemEstoque.lote == "AMAV-LEITE-01")
        )
        assert lote_seed_leite is not None
        qtd_seed_leite_inicial = lote_seed_leite.quantidade

        # Consulta inicial: elegível
        elegibilidade = consultar_elegibilidade("123.456.789-00", data_referencia=hoje)
        assert elegibilidade.encontrado is True
        assert elegibilidade.elegivel is True
        assert elegibilidade.mes_referencia == mes_vigente

        # Primeira retirada no mês vigente: permitida
        retirada, itens_baixados = registrar_retirada_cesta(
            cpf="123.456.789-00",
            data_referencia=hoje,
        )
        assert retirada.mes_referencia == mes_vigente
        assert itens_baixados[0]["lote"] == "AMAV-LEITE-URGENTE"
        assert lote_urgente.quantidade == 4
        assert lote_seed_leite.quantidade == qtd_seed_leite_inicial

        # Nova consulta no mesmo mês: inelegível
        pos_retirada = consultar_elegibilidade("12345678900", data_referencia=hoje)
        assert pos_retirada.encontrado is True
        assert pos_retirada.elegivel is False
        assert pos_retirada.retirada_mes is not None

        # Segunda tentativa no mesmo mês via serviço: bloqueada sem alterar estoque
        with pytest.raises(DuplicidadeMensalError):
            registrar_retirada_cesta(cpf="12345678900", data_referencia=hoje)

        assert lote_urgente.quantidade == 4

        # Em um mês futuro diferente, a mesma beneficiária volta a ser elegível
        elegivel_proximo_mes = consultar_elegibilidade(
            "12345678900",
            mes_referencia="2099-01",
            data_referencia=hoje,
        )
        assert elegivel_proximo_mes.elegivel is True

    # Segunda tentativa via rota HTTP: retorna 409 Conflict com alerta redundante
    resposta_bloqueada = auth_client.post(
        "/retirada",
        data={"cpf": "123.456.789-00"},
    )
    assert resposta_bloqueada.status_code == 409
    html = resposta_bloqueada.get_data(as_text=True)
    assert "RETIRADA BLOQUEADA NO MÊS" in html
    assert "***.456.789-**" in html


def test_unique_constraint_retirada_banco(app):
    """Confirma que a restrição UniqueConstraint('beneficiario_id', 'mes_referencia') atua no banco."""
    with app.app_context():
        maria = db.session.scalar(
            select(Beneficiario).where(Beneficiario.cpf == "12345678900")
        )
        assert maria is not None

        db.session.add(Retirada(beneficiario_id=maria.id, mes_referencia="2026-12"))
        db.session.commit()

        db.session.add(Retirada(beneficiario_id=maria.id, mes_referencia="2026-12"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_identificacao_alertas_validade_ate_15_dias(app, auth_client):
    """Valida identificação exata de lotes com validade <= 15 dias e exclusão de lotes > 15 dias."""
    hoje = date.today()

    with app.app_context():
        # Seed inicial: Leite (11d) e Macarrão (14d) em alerta; Arroz (90d) fora de alerta
        alertas_seed = listar_alertas_validade(data_referencia=hoje)
        nomes_seed = [item.nome for item in alertas_seed]
        assert nomes_seed == ["Leite Integral UHT", "Macarrão Espaguete"]
        assert "Arroz Branco" not in nomes_seed

        # Testa limites exatos: 15 dias (entra), 16 dias (não entra), vencido (entra) e zerado (não entra)
        lote_15 = registrar_doacao(
            nome="Óleo de Soja",
            quantidade=10,
            data_validade=hoje + timedelta(days=15),
            lote="AMAV-LIM-15",
        )
        lote_16 = registrar_doacao(
            nome="Açúcar Cristal",
            quantidade=10,
            data_validade=hoje + timedelta(days=16),
            lote="AMAV-LIM-16",
        )
        lote_vencido = registrar_doacao(
            nome="Biscoito Cream Cracker",
            quantidade=2,
            data_validade=hoje - timedelta(days=1),
            lote="AMAV-VENC-01",
        )
        lote_esgotado = ItemEstoque(
            nome="Farinha de Trigo",
            quantidade=0,
            data_validade=hoje + timedelta(days=5),
            lote="AMAV-ZERO-01",
        )
        db.session.add(lote_esgotado)
        db.session.commit()

        assert lote_15.em_alerta_validade is True
        assert lote_16.em_alerta_validade is False
        assert lote_vencido.esta_vencido is True
        assert lote_vencido.em_alerta_validade is True
        assert lote_esgotado.em_alerta_validade is False

        alertas = listar_alertas_validade(data_referencia=hoje)
        lotes_alertados = [item.lote for item in alertas]
        assert lotes_alertados == [
            "AMAV-VENC-01",
            "AMAV-LEITE-01",
            "AMAV-MAC-01",
            "AMAV-LIM-15",
        ]

        resumo = obter_resumo_mensal(data_referencia=hoje)
        assert resumo["total_alertas_validade"] == 4

    resposta_menu = auth_client.get("/menu")
    assert resposta_menu.status_code == 200
    html_menu = resposta_menu.get_data(as_text=True)
    assert "Leite Integral UHT" in html_menu
    assert "Macarrão Espaguete" in html_menu
    assert "PRIORIDADE DE SAÍDA (FEFO)" in html_menu


@pytest.mark.parametrize(
    ("metodo", "rota"),
    [
        ("GET", "/"),
        ("GET", "/menu"),
        ("GET", "/triagem"),
        ("POST", "/triagem"),
        ("GET", "/resultado"),
        ("POST", "/retirada"),
        ("POST", "/beneficiarios/novo"),
        ("GET", "/doacoes"),
        ("POST", "/doacoes"),
    ],
)
def test_bloqueio_rotas_html_sem_autenticacao(client, metodo, rota):
    """Garante redirecionamento para /login em todas as rotas HTML protegidas sem sessão."""
    resposta = client.open(rota, method=metodo)
    assert resposta.status_code == 302
    assert "/login" in resposta.headers["Location"]


def test_bloqueio_api_sem_autenticacao_e_fluxo_login_logout(client):
    """Garante bloqueio 401 na API sem autenticação e liberação somente após login válido."""
    assert client.get("/api/resumo").status_code == 401

    # Credencial inválida deve falhar com 401 e manter acesso bloqueado
    resp_invalida = client.post(
        "/login",
        data={"email": "helena.martins@amav.org.br", "senha": "senha-incorreta"},
    )
    assert resp_invalida.status_code == 401
    assert client.get("/menu").status_code == 302

    # Login válido com Helena Martins libera as rotas protegidas
    resp_valida = client.post(
        "/login",
        data={"email": "helena.martins@amav.org.br", "senha": "amav2026"},
        follow_redirects=True,
    )
    assert resp_valida.status_code == 200
    assert "Helena Martins" in resp_valida.get_data(as_text=True)

    resp_api = client.get("/api/resumo")
    assert resp_api.status_code == 200
    dados_api = resp_api.get_json()
    assert dados_api["total_alertas_validade"] == 2

    # Logout encerra a sessão e volta a bloquear rotas protegidas
    resp_logout = client.post("/logout", follow_redirects=False)
    assert resp_logout.status_code == 302
    assert "/login" in resp_logout.headers["Location"]
    assert client.get("/menu").status_code == 302
    assert client.get("/api/resumo").status_code == 401


def test_validacao_estrita_mes_referencia():
    """Impede meses malformados de burlarem a chave de unicidade mensal AAAA-MM."""
    assert validar_mes_referencia("2026-12") == "2026-12"
    for invalido in ("", "2026-00", "2026-13", "12/2026", "2026-1", "2026-12-01"):
        with pytest.raises(ErroNegocio):
            validar_mes_referencia(invalido)


def test_cabecalhos_http_de_seguranca_e_pool_postgres(client):
    """Confirma cabeçalhos HTTP defensivos e configuração de pool para PostgreSQL/Supabase."""
    resposta = client.get("/login")
    assert resposta.headers["X-Content-Type-Options"] == "nosniff"
    assert resposta.headers["X-Frame-Options"] == "DENY"
    assert resposta.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert resposta.headers["Cache-Control"] == "no-store"

    pg_uri = normalizar_database_url("postgres://user:pass@db.supabase.co:5432/postgres", "/tmp")
    assert pg_uri.startswith("postgresql+psycopg2://")
    opcoes = montar_engine_options(pg_uri)
    assert opcoes["pool_pre_ping"] is True
    assert opcoes["pool_recycle"] == 300


def test_protecao_csrf_em_requisicoes_post():
    """Valida que requisições POST sem token CSRF válido são bloqueadas com 400."""
    app_csrf = create_app(
        {
            "TESTING": True,
            "CSRF_ENABLED": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SECRET_KEY": "chave-csrf-teste",
        }
    )
    with app_csrf.app_context():
        seed_dados_iniciais()

    test_client = app_csrf.test_client()

    # Sem token CSRF -> bloqueado com 400
    resp_sem_token = test_client.post(
        "/login",
        data={"email": "helena.martins@amav.org.br", "senha": "amav2026"},
    )
    assert resp_sem_token.status_code == 400

    # Extrai o token real renderizado no formulário HTML
    pagina_login = test_client.get("/login").get_data(as_text=True)
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', pagina_login)
    assert match is not None
    token_valido = match.group(1)

    # Com token forjado -> bloqueado com 400
    resp_token_invalido = test_client.post(
        "/login",
        data={
            "csrf_token": "token-adulterado",
            "email": "helena.martins@amav.org.br",
            "senha": "amav2026",
        },
    )
    assert resp_token_invalido.status_code == 400

    # Com token válido -> autentica normalmente
    resp_ok = test_client.post(
        "/login",
        data={
            "csrf_token": token_valido,
            "email": "helena.martins@amav.org.br",
            "senha": "amav2026",
        },
        follow_redirects=False,
    )
    assert resp_ok.status_code == 302
    assert "/menu" in resp_ok.headers["Location"]
