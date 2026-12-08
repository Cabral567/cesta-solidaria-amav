# Cesta Solidária — AMAV

MVP de aplicação web *mobile-first* desenvolvido para a **Associação de Moradores e Amigos do Bairro Água Verde (AMAV)** com o objetivo de gerir o estoque de doações, monitorar prazos de validade (FEFO) e controlar a entrega mensal de cestas básicas por CPF, eliminando registros manuais em papel e prevenindo retiradas duplicadas.

## Stack Tecnológica

- **Linguagem:** Python 3.12
- **Framework Web / API:** Flask 3.0
- **ORM / Persistência:** SQLAlchemy 2.0 + Flask-SQLAlchemy
- **Banco de Dados:** SQLite (desenvolvimento/testes) e PostgreSQL 16 (Supabase em produção)
- **Interface:** HTML5 + Bootstrap 5.3 (mobile-first, WCAG 2.1 AA)
- **Testes:** Pytest

## Estrutura do Projeto

```text
cesta-solidaria-amav/
├── app/
│   ├── __init__.py          # Fábrica create_app() e inicialização do SQLAlchemy 2.0
│   ├── models.py            # Operador, Beneficiario, ItemEstoque, Retirada e seed_dados_iniciais()
│   ├── services.py          # Regras de CPF, elegibilidade mensal (AAAA-MM), FEFO e alertas
│   ├── routes.py            # Rotas autenticadas Flask e endpoint JSON /api/resumo
│   └── templates/           # Telas acessíveis WCAG 2.1 AA (base, login, menu, triagem, resultado, doacoes)
├── tests/
│   └── test_cesta_solidaria.py  # Suíte Pytest (duplicidade, validade <= 15 dias e autenticação)
├── .env.example             # Modelo de variáveis de ambiente
├── pytest.ini               # Configuração do Pytest
├── requirements.txt         # Dependências fixadas do projeto
├── run.py                   # Ponto de entrada local com carga inicial automática
└── README.md
```

## Principais Regras de Negócio e Acessibilidade

- **Unicidade por CPF e LGPD:** sanitização e validação de 11 dígitos, bloqueio de CPF duplicado e exibição mascarada em tela (`***.456.789-**`).
- **Bloqueio de Duplicidade Mensal:** restrição na camada de serviço e `UniqueConstraint('beneficiario_id', 'mes_referencia')` impedindo mais de uma retirada no mesmo mês (`AAAA-MM`).
- **Baixa Transacional FEFO:** prioriza automaticamente os lotes não vencidos com menor data de validade (*First Expired, First Out*), com rollback integral em caso de conflito.
- **Alertas de Validade:** destaca automaticamente lotes ativos com vencimento em até **15 dias**.
- **Acessibilidade (WCAG 2.1 AA):** paleta de alto contraste, áreas de toque ≥ 54 px, rótulos persistentes em todos os campos e alertas redundantes (ícone + texto + cor).

## Como Executar Localmente

```bash
# 1. Criar e ativar ambiente virtual Python 3.12
python3.12 -m venv .venv
source .venv/bin/activate

# 2. Instalar dependências
pip install -r requirements.txt

# 3. (Opcional) Configurar variáveis de ambiente
cp .env.example .env

# 4. Iniciar a aplicação (cria tabelas e executa seed inicial)
python run.py
```

Acesse em `http://127.0.0.1:5000`.

### Dados Iniciais (Seed)

- **Voluntária:** Helena Martins (`helena.martins@amav.org.br` / senha padrão `amav2026`, configurável via `.env`)
- **Beneficiária fictícia:** Maria Aparecida Silva (CPF `12345678900`)
- **Estoque inicial:** Leite Integral UHT (vence em 11 dias), Macarrão Espaguete (vence em 14 dias) e Arroz Branco (vence em 90 dias)

## Rotas Principais

| Rota | Métodos | Descrição |
| --- | --- | --- |
| `/login` | `GET`, `POST` | Autenticação de voluntários/operadores |
| `/menu` | `GET` | Painel operacional, resumo mensal e alertas de validade |
| `/triagem` | `GET`, `POST` | Consulta de elegibilidade por CPF e cadastro de beneficiário |
| `/resultado` | `GET` | Veredito de elegibilidade e confirmação de entrega |
| `/retirada` | `POST` | Confirmação transacional FEFO da cesta mensal |
| `/doacoes` | `GET`, `POST` | Registro de entrada de doações e visão do estoque FEFO |
| `/api/resumo` | `GET` | Resumo mensal e alertas de validade em JSON (requer sessão) |

## Testes Automatizados

```bash
pytest -v
```
