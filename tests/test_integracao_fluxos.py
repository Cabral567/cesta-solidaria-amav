from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import create_app, db
from app.models import Beneficiario, ItemEstoque, Operador, Retirada, seed_dados_iniciais
from app.services import (
    BeneficiarioNaoEncontradoError,
    ErroNegocio,
    EstoqueInsuficienteError,
    cadastrar_beneficiario,
    consultar_elegibilidade,
    registrar_doacao,
    registrar_retirada_cesta,
)


@pytest.fixture()
def app():
    flask_app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SECRET_KEY": "chave-integracao-amav",
            "AUTO_CREATE_TABLES": True,
            "AUTO_SEED": True,
        }
    )
    with flask_app.app_context():
        yield flask_app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def auth_client(app):
    client = app.test_client()
    resp = client.post(
        "/login",
        data={"email": "helena.martins@amav.org.br", "senha": "amav2026"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    return client


def test_fluxo_integracao_triagem_cadastro_e_retirada_completa(app, auth_client):
    """Testa ponta a ponta: consulta CPF não cadastrado -> cadastro -> triagem -> entrega FEFO."""
    # GET /triagem e /resultado sem CPF
    assert auth_client.get("/triagem").status_code == 200
    resp_res_vazio = auth_client.get("/resultado", follow_redirects=False)
    assert resp_res_vazio.status_code == 302

    # POST /triagem com CPF inválido retorna 400 com alerta redundante
    resp_invalido = auth_client.post("/triagem", data={"cpf": "123"})
    assert resp_invalido.status_code == 400
    assert "CPF inválido" in resp_invalido.get_data(as_text=True)

    # POST /triagem com CPF válido não cadastrado -> tela de cadastro rápido
    resp_nao_cadastrado = auth_client.post("/triagem", data={"cpf": "987.654.321-00"})
    assert resp_nao_cadastrado.status_code == 200
    assert "CPF NÃO CADASTRADO" in resp_nao_cadastrado.get_data(as_text=True)

    # Cadastro inválido (nome vazio) retorna 400
    resp_cad_err = auth_client.post(
        "/beneficiarios/novo",
        data={"nome": "", "cpf": "98765432100", "membros_familia": "abc"},
    )
    assert resp_cad_err.status_code == 400

    # Cadastro válido de novo beneficiário -> libera elegibilidade imediatamente
    resp_cad_ok = auth_client.post(
        "/beneficiarios/novo",
        data={
            "nome": "João Carlos Pereira",
            "cpf": "987.654.321-00",
            "telefone": "(41) 99123-4567",
            "endereco": "Rua Bento Viana, 120",
            "membros_familia": "5",
        },
    )
    assert resp_cad_ok.status_code == 200
    html_cad = resp_cad_ok.get_data(as_text=True)
    assert "APTO PARA RETIRADA" in html_cad
    assert "***.654.321-**" in html_cad

    # GET /resultado?cpf=... consulta diretamente e trata CPF inválido
    resp_res_ok = auth_client.get("/resultado?cpf=98765432100")
    assert resp_res_ok.status_code == 200
    assert "João Carlos Pereira" in resp_res_ok.get_data(as_text=True)

    resp_res_err = auth_client.get("/resultado?cpf=000", follow_redirects=False)
    assert resp_res_err.status_code == 302

    # POST /retirada confirma entrega transacional FEFO
    resp_entrega = auth_client.post(
        "/retirada",
        data={"cpf": "98765432100", "observacao": "Retirada presencial"},
    )
    assert resp_entrega.status_code == 200
    html_entrega = resp_entrega.get_data(as_text=True)
    assert "ENTREGA CONFIRMADA" in html_entrega
    assert "Leite Integral UHT" in html_entrega

    # GET / redireciona usuário autenticado para /menu
    resp_raiz = auth_client.get("/", follow_redirects=False)
    assert resp_raiz.status_code == 302
    assert "/menu" in resp_raiz.headers["Location"]

    # GET /login já autenticado redireciona para /menu
    resp_login_redir = auth_client.get("/login", follow_redirects=False)
    assert resp_login_redir.status_code == 302
    assert "/menu" in resp_login_redir.headers["Location"]


def test_fluxo_integracao_doacoes_e_estoque_fefo(app, auth_client):
    """Testa listagem, cadastro válido, soma em lote existente e validação de erros em /doacoes."""
    hoje = date.today()
    validade_iso = (hoje + timedelta(days=12)).isoformat()

    resp_get = auth_client.get("/doacoes")
    assert resp_get.status_code == 200
    assert "Leite Integral UHT" in resp_get.get_data(as_text=True)

    # Entrada inválida (quantidade 0) -> 400
    resp_err = auth_client.post(
        "/doacoes",
        data={
            "nome": "Feijão Preto",
            "categoria": "Grãos",
            "quantidade": "0",
            "unidade": "pct",
            "data_validade": validade_iso,
        },
    )
    assert resp_err.status_code == 400
    assert "ERRO NO CADASTRO DA DOAÇÃO" in resp_err.get_data(as_text=True)

    # Entrada válida -> redireciona e exibe no estoque
    resp_ok = auth_client.post(
        "/doacoes",
        data={
            "nome": "Feijão Preto",
            "categoria": "Grãos",
            "lote": "AMAV-FEIJ-01",
            "quantidade": "15",
            "unidade": "pct",
            "data_validade": validade_iso,
        },
        follow_redirects=True,
    )
    assert resp_ok.status_code == 200
    assert "Feijão Preto" in resp_ok.get_data(as_text=True)

    # Nova entrada no mesmo (nome, lote, validade) soma o saldo do lote existente
    with app.app_context():
        lote_atualizado = registrar_doacao(
            nome="Feijão Preto",
            quantidade=5,
            data_validade=validade_iso,
            lote="AMAV-FEIJ-01",
        )
        assert lote_atualizado.quantidade == 20


def test_fluxo_estoque_insuficiente_e_regras_modelos_servicos(app, auth_client):
    """Valida comportamentos de borda em modelos, serviços e retirada sem estoque válido."""
    hoje = date.today()

    with app.app_context():
        # Validações de modelo
        op = db.session.scalar(select(Operador))
        assert op is not None and "Operador" in repr(op)
        with pytest.raises(ValueError):
            op.definir_senha("123")

        ben = db.session.scalar(select(Beneficiario))
        assert ben is not None and "Beneficiario" in repr(ben)
        ben_curto = Beneficiario(nome="Teste", cpf="123")
        assert ben_curto.cpf_mascarado == "***.***.***-**"

        # Validações de status_validade nos lotes
        for item in db.session.scalars(select(ItemEstoque)).all():
            assert "ItemEstoque" in repr(item)
            assert item.status_validade in {"ok", "alerta", "vencido", "esgotado"}

        # Validações de erro em cadastrar_beneficiario e registrar_doacao
        with pytest.raises(ErroNegocio):
            cadastrar_beneficiario(nome="   ", cpf="22233344455")
        with pytest.raises(ErroNegocio):
            cadastrar_beneficiario(nome="Sem Familia", cpf="22233344455", membros_familia=0)
        with pytest.raises(ErroNegocio):
            registrar_doacao(nome="", quantidade=5, data_validade=hoje)
        with pytest.raises(ErroNegocio):
            registrar_doacao(nome="Sal", quantidade="abc", data_validade=hoje)  # type: ignore[arg-type]
        with pytest.raises(ErroNegocio):
            registrar_doacao(nome="Sal", quantidade=5, data_validade="data-invalida")
        with pytest.raises(ErroNegocio):
            registrar_doacao(nome="Sal", quantidade=5, data_validade=None)  # type: ignore[arg-type]
        with pytest.raises(ErroNegocio):
            registrar_retirada_cesta(cpf="12345678900", itens_por_cesta=0)
        with pytest.raises(BeneficiarioNaoEncontradoError):
            registrar_retirada_cesta(cpf="55566677788")

        # Beneficiário inativo bloqueado
        ben.ativo = False
        db.session.commit()
        eleg_inativo = consultar_elegibilidade("12345678900")
        assert eleg_inativo.encontrado is True and eleg_inativo.elegivel is False
        with pytest.raises(ErroNegocio):
            registrar_retirada_cesta(cpf="12345678900")
        ben.ativo = True

        # Zera estoque válido para testar EstoqueInsuficienteError na rota e serviço
        for item in db.session.scalars(select(ItemEstoque)).all():
            item.quantidade = 0
        db.session.commit()

        assert item.status_validade == "esgotado"
        with pytest.raises(EstoqueInsuficienteError):
            registrar_retirada_cesta(cpf="12345678900")

    # Rota /retirada com estoque zerado retorna 400 com alerta claro
    resp_sem_estoque = auth_client.post("/retirada", data={"cpf": "12345678900"})
    assert resp_sem_estoque.status_code == 400
    assert "OPERAÇÃO BLOQUEADA" in resp_sem_estoque.get_data(as_text=True)

    # Rota /retirada com CPF inexistente redireciona para /triagem
    resp_inexistente = auth_client.post(
        "/retirada",
        data={"cpf": "55566677788"},
        follow_redirects=False,
    )
    assert resp_inexistente.status_code == 302
    assert "/triagem" in resp_inexistente.headers["Location"]
