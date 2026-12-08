from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from app import db


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc)


class Operador(db.Model):
    """Voluntário ou coordenador autenticado da AMAV."""

    __tablename__ = "operadores"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(150), unique=True, nullable=False, index=True)
    senha_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_agora_utc, nullable=False
    )

    retiradas: Mapped[list[Retirada]] = relationship(back_populates="operador")

    def definir_senha(self, senha_plana: str) -> None:
        """Gera e armazena o hash seguro da senha utilizando Werkzeug."""
        if not senha_plana or len(senha_plana) < 4:
            raise ValueError("A senha deve conter pelo menos 4 caracteres.")
        self.senha_hash = generate_password_hash(senha_plana)

    def verificar_senha(self, senha_plana: str) -> bool:
        """Valida uma senha em texto plano contra o hash armazenado."""
        return check_password_hash(self.senha_hash, senha_plana)

    def __repr__(self) -> str:
        return f"<Operador id={self.id} email={self.email!r}>"


class Beneficiario(db.Model):
    """Família ou titular beneficiário atendido pela AMAV, identificado por CPF único."""

    __tablename__ = "beneficiarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(150), nullable=False)
    cpf: Mapped[str] = mapped_column(String(11), unique=True, nullable=False, index=True)
    telefone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    endereco: Mapped[str | None] = mapped_column(String(255), nullable=True)
    membros_familia: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_agora_utc, nullable=False
    )

    retiradas: Mapped[list[Retirada]] = relationship(
        back_populates="beneficiario",
        cascade="all, delete-orphan",
        order_by="desc(Retirada.data_retirada)",
    )

    @property
    def cpf_mascarado(self) -> str:
        """Retorna o CPF mascarado para exibição segura em tela (ex.: ***.456.789-**)."""
        digitos = "".join(ch for ch in (self.cpf or "") if ch.isdigit())
        if len(digitos) != 11:
            return "***.***.***-**"
        return f"***.{digitos[3:6]}.{digitos[6:9]}-**"

    def __repr__(self) -> str:
        return f"<Beneficiario id={self.id} nome={self.nome!r} cpf={self.cpf_mascarado!r}>"


class ItemEstoque(db.Model):
    """Lote de alimento ou item de doação controlado por data de validade (FEFO)."""

    __tablename__ = "itens_estoque"
    __table_args__ = (
        CheckConstraint("quantidade >= 0", name="ck_itens_estoque_quantidade_nao_negativa"),
        Index("ix_itens_estoque_qtd_validade", "quantidade", "data_validade"),
    )

    DIAS_ALERTA_VALIDADE: int = 15

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    categoria: Mapped[str] = mapped_column(String(60), default="Alimento", nullable=False)
    lote: Mapped[str | None] = mapped_column(String(60), nullable=True)
    quantidade: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unidade: Mapped[str] = mapped_column(String(20), default="un", nullable=False)
    data_validade: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_agora_utc, nullable=False
    )
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_agora_utc, onupdate=_agora_utc, nullable=False
    )

    def dias_restantes(self, data_referencia: date | None = None) -> int:
        """Retorna a quantidade de dias até o vencimento em relação à data informada."""
        hoje = data_referencia or date.today()
        return (self.data_validade - hoje).days

    @property
    def dias_para_vencer(self) -> int:
        """Dias restantes até o vencimento a partir da data atual."""
        return self.dias_restantes()

    @property
    def esta_vencido(self) -> bool:
        """Indica se o lote já ultrapassou a data de validade."""
        return self.dias_para_vencer < 0

    @property
    def em_alerta_validade(self) -> bool:
        """Indica se há saldo em estoque com validade menor ou igual a 15 dias."""
        return self.quantidade > 0 and self.dias_para_vencer <= self.DIAS_ALERTA_VALIDADE

    @property
    def status_validade(self) -> str:
        """Classificação legível da validade do lote: esgotado, vencido, alerta ou ok."""
        if self.quantidade <= 0:
            return "esgotado"
        if self.esta_vencido:
            return "vencido"
        if self.dias_para_vencer <= self.DIAS_ALERTA_VALIDADE:
            return "alerta"
        return "ok"

    def __repr__(self) -> str:
        return (
            f"<ItemEstoque id={self.id} nome={self.nome!r} "
            f"qtd={self.quantidade} validade={self.data_validade.isoformat()}>"
        )


class Retirada(db.Model):
    """Registro mensal de entrega de cesta básica, com unicidade por beneficiário e mês."""

    __tablename__ = "retiradas"
    __table_args__ = (
        UniqueConstraint(
            "beneficiario_id",
            "mes_referencia",
            name="uq_retiradas_beneficiario_mes",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    beneficiario_id: Mapped[int] = mapped_column(
        ForeignKey("beneficiarios.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    operador_id: Mapped[int | None] = mapped_column(
        ForeignKey("operadores.id", ondelete="SET NULL"),
        nullable=True,
    )
    mes_referencia: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    data_retirada: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_agora_utc, nullable=False
    )
    itens_resumo: Mapped[str | None] = mapped_column(Text, nullable=True)
    observacao: Mapped[str | None] = mapped_column(String(255), nullable=True)

    beneficiario: Mapped[Beneficiario] = relationship(back_populates="retiradas")
    operador: Mapped[Operador | None] = relationship(back_populates="retiradas")

    def __repr__(self) -> str:
        return (
            f"<Retirada id={self.id} beneficiario_id={self.beneficiario_id} "
            f"mes={self.mes_referencia!r}>"
        )


def seed_dados_iniciais(data_referencia: date | None = None) -> dict[str, Any]:
    """Popula a base com os dados iniciais do MVP da AMAV de forma idempotente."""
    hoje = data_referencia or date.today()
    email_operador = os.getenv("AMAV_OPERADOR_EMAIL", "helena.martins@amav.org.br").strip().lower()
    senha_operador = os.getenv("AMAV_OPERADOR_SENHA", "amav2026")

    operador = db.session.scalar(select(Operador).where(Operador.email == email_operador))
    if operador is None:
        operador = Operador(nome="Helena Martins", email=email_operador, ativo=True)
        operador.definir_senha(senha_operador)
        db.session.add(operador)

    beneficiario = db.session.scalar(
        select(Beneficiario).where(Beneficiario.cpf == "12345678900")
    )
    if beneficiario is None:
        beneficiario = Beneficiario(
            nome="Maria Aparecida Silva",
            cpf="12345678900",
            telefone="(41) 99876-5432",
            endereco="Rua Água Verde, 410 - Água Verde, Curitiba/PR",
            membros_familia=4,
            ativo=True,
        )
        db.session.add(beneficiario)

    lotes_iniciais = [
        {
            "nome": "Leite Integral UHT",
            "categoria": "Laticínios",
            "lote": "AMAV-LEITE-01",
            "quantidade": 24,
            "unidade": "L",
            "data_validade": hoje + timedelta(days=11),
        },
        {
            "nome": "Macarrão Espaguete",
            "categoria": "Massas",
            "lote": "AMAV-MAC-01",
            "quantidade": 18,
            "unidade": "pct",
            "data_validade": hoje + timedelta(days=14),
        },
        {
            "nome": "Arroz Branco",
            "categoria": "Grãos",
            "lote": "AMAV-ARROZ-01",
            "quantidade": 30,
            "unidade": "pct",
            "data_validade": hoje + timedelta(days=90),
        },
    ]

    itens_criados: list[ItemEstoque] = []
    for dados_lote in lotes_iniciais:
        existente = db.session.scalar(
            select(ItemEstoque).where(
                ItemEstoque.nome == dados_lote["nome"],
                ItemEstoque.lote == dados_lote["lote"],
            )
        )
        if existente is None:
            existente = ItemEstoque(**dados_lote)
            db.session.add(existente)
        itens_criados.append(existente)

    db.session.commit()

    return {
        "operador": operador,
        "beneficiario": beneficiario,
        "itens_estoque": itens_criados,
    }
