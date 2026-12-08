from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from flask import Flask, Response
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase

from app.config import carregar_configuracao, montar_engine_options


class Base(DeclarativeBase):
    """Base declarativa SQLAlchemy 2.0 para os modelos da AMAV."""


db = SQLAlchemy(model_class=Base)


def _aplicar_cabecalhos_seguranca(response: Response) -> Response:
    """Aplica cabeçalhos HTTP defensivos contra clickjacking, MIME sniffing e cache indevido."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Fábrica de aplicação Flask para o MVP Cesta Solidária – AMAV."""
    load_dotenv()

    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    app.config.from_mapping(carregar_configuracao(app.instance_path))

    if test_config is not None:
        app.config.update(test_config)
        if "SQLALCHEMY_DATABASE_URI" in test_config and "SQLALCHEMY_ENGINE_OPTIONS" not in test_config:
            app.config["SQLALCHEMY_ENGINE_OPTIONS"] = montar_engine_options(
                test_config["SQLALCHEMY_DATABASE_URI"]
            )

    app.config.setdefault("CSRF_ENABLED", not app.testing)

    db.init_app(app)
    app.after_request(_aplicar_cabecalhos_seguranca)

    from app.routes import bp as main_bp

    app.register_blueprint(main_bp)

    with app.app_context():
        from app import models  # noqa: F401

        if app.config.get("AUTO_CREATE_TABLES", True):
            db.create_all()

        if app.config.get("AUTO_SEED", False):
            models.seed_dados_iniciais()

    return app
