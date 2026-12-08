from __future__ import annotations

import os
from datetime import timedelta
from typing import Any


def normalizar_database_url(url: str | None, instance_path: str) -> str:
    """Normaliza DATABASE_URL para compatibilidade com PostgreSQL/Supabase e SQLite local."""
    if not url:
        return f"sqlite:///{os.path.join(instance_path, 'cesta_solidaria.db')}"
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if (
        url.startswith("sqlite:///")
        and not url.startswith("sqlite:////")
        and url != "sqlite:///:memory:"
    ):
        caminho_relativo = url.removeprefix("sqlite:///")
        if not os.path.isabs(caminho_relativo):
            raiz_projeto = os.path.dirname(instance_path)
            caminho_abs = os.path.abspath(os.path.join(raiz_projeto, caminho_relativo))
            os.makedirs(os.path.dirname(caminho_abs), exist_ok=True)
            return f"sqlite:///{caminho_abs}"
    return url


def montar_engine_options(database_uri: str) -> dict[str, Any]:
    """Configura opções de pool SQLAlchemy evitando conexões ociosas corrompidas na nuvem."""
    if database_uri.startswith("sqlite:"):
        return {}
    return {
        "pool_pre_ping": True,
        "pool_recycle": 300,
    }


def carregar_configuracao(instance_path: str) -> dict[str, Any]:
    """Centraliza a configuração de execução para a Application Factory do Flask."""
    database_uri = normalizar_database_url(os.getenv("DATABASE_URL"), instance_path)
    return {
        "SECRET_KEY": os.getenv("SECRET_KEY", "dev-amav-cesta-solidaria-chave-local"),
        "SQLALCHEMY_DATABASE_URI": database_uri,
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        "SQLALCHEMY_ENGINE_OPTIONS": montar_engine_options(database_uri),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=8),
        "AUTO_CREATE_TABLES": True,
        "AUTO_SEED": False,
    }
