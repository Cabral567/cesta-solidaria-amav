from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

from dotenv import load_dotenv
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base declarativa SQLAlchemy 2.0 para os modelos da AMAV."""


db = SQLAlchemy(model_class=Base)


def _normalizar_database_url(url: str | None, instance_path: str) -> str:
    """Normaliza DATABASE_URL (compatível com PostgreSQL/Supabase e SQLite local)."""
    if not url:
        return f"sqlite:///{os.path.join(instance_path, 'cesta_solidaria.db')}"
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////") and url != "sqlite:///:memory:":
        caminho_relativo = url.removeprefix("sqlite:///")
        if not os.path.isabs(caminho_relativo):
            raiz_projeto = os.path.dirname(instance_path)
            caminho_abs = os.path.abspath(os.path.join(raiz_projeto, caminho_relativo))
            os.makedirs(os.path.dirname(caminho_abs), exist_ok=True)
            return f"sqlite:///{caminho_abs}"
    return url


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Fábrica de aplicação Flask para o MVP Cesta Solidária – AMAV."""
    load_dotenv()

    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    database_uri = _normalizar_database_url(
        os.getenv("DATABASE_URL"),
        app.instance_path,
    )

    app.config.from_mapping(
        SECRET_KEY=os.getenv("SECRET_KEY", "dev-amav-cesta-solidaria-chave-local"),
        SQLALCHEMY_DATABASE_URI=database_uri,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        AUTO_CREATE_TABLES=True,
        AUTO_SEED=False,
    )

    if test_config is not None:
        app.config.update(test_config)

    db.init_app(app)

    from app.routes import bp as main_bp

    app.register_blueprint(main_bp)

    with app.app_context():
        from app import models  # noqa: F401

        if app.config.get("AUTO_CREATE_TABLES", True):
            db.create_all()

        if app.config.get("AUTO_SEED", False):
            models.seed_dados_iniciais()

    return app
