# Cesta Solidária — AMAV

MVP de aplicação web *mobile-first* desenvolvido para a **Associação de Moradores e Amigos do Bairro Água Verde (AMAV)** com o objetivo de gerir o stock de doações, monitorizar prazos de validade e controlar a entrega mensal de cestas básicas por CPF, eliminando registos manuais em papel e prevenindo retiradas duplicadas.

## Stack Tecnológica
- **Linguagem:** Python 3.12
- **Framework Web / API:** Flask 3.0
- **ORM / Persistência:** SQLAlchemy 2.0
- **Banco de Dados:** PostgreSQL 16 (Supabase)
- **Interface:** HTML5 + Bootstrap 5.3 (WCAG 2.1 AA)
- **Testes:** Pytest

## Arquitetura e Estrutura Prevista
Arquitetura Monolítica em Camadas (Apresentação, Controladores/Rotas, Serviços e Persistência):

```text
cesta-solidaria-amav/
├── app/
│   ├── controllers/   # Rotas e API REST (Flask)
│   ├── services/      # Regras de negócio (elegibilidade mensal e validade)
│   ├── models/        # Entidades SQLAlchemy (Beneficiarios, Itens_Estoque, Retiradas)
│   └── templates/     # Telas responsivas mobile-first
├── tests/             # Testes automatizados (Pytest)
├── .env.example       # Modelo de variáveis de ambiente
├── requirements.txt   # Dependências do projeto
└── README.md
