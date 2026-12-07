from datetime import datetime

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Licitacao(Base):
    __tablename__ = "licitacoes"

    id: Mapped[str] = mapped_column(primary_key=True)  # numeroControlePNCP
    objeto: Mapped[str]
    objeto_norm: Mapped[str]  # versão normalizada, usada no match
    orgao: Mapped[str | None]
    cnpj: Mapped[str | None]
    uf: Mapped[str | None] = mapped_column(index=True)
    municipio: Mapped[str | None]
    modalidade_id: Mapped[int | None]
    modalidade: Mapped[str | None]
    valor_estimado: Mapped[float | None]
    abertura: Mapped[datetime | None]
    encerramento: Mapped[datetime | None] = mapped_column(index=True)
    publicado_em: Mapped[datetime | None]
    atualizado_em: Mapped[datetime | None]
    link: Mapped[str | None]
    link_sistema: Mapped[str | None]
    visto_em: Mapped[datetime] = mapped_column(default=datetime.now)


class Interesse(Base):
    __tablename__ = "interesses"

    id: Mapped[int] = mapped_column(primary_key=True)
    termo: Mapped[str]
    termo_norm: Mapped[str]
    uf: Mapped[str | None]
    valor_minimo: Mapped[float | None]
    ativo: Mapped[bool] = mapped_column(default=True)
    criado_em: Mapped[datetime] = mapped_column(default=datetime.now)


class Notificacao(Base):
    """Registra o que já foi avisado, para nunca repetir um alerta."""

    __tablename__ = "notificacoes"
    __table_args__ = (UniqueConstraint("licitacao_id", "interesse_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    licitacao_id: Mapped[str] = mapped_column(ForeignKey("licitacoes.id"))
    interesse_id: Mapped[int] = mapped_column(ForeignKey("interesses.id"))
    enviada_em: Mapped[datetime] = mapped_column(default=datetime.now)


class Participacao(Base):
    __tablename__ = "participacoes"

    id: Mapped[int] = mapped_column(primary_key=True)
    licitacao_id: Mapped[str] = mapped_column(
        ForeignKey("licitacoes.id"), unique=True, index=True,
    )
    sessao_em: Mapped[datetime]
    enviados: Mapped[str] = mapped_column(default="")
    criado_em: Mapped[datetime] = mapped_column(default=datetime.now)


class Configuracao(Base):
    """Pares chave/valor editáveis pela interface (token do Telegram, UF, modalidade...)."""

    __tablename__ = "configuracoes"

    chave: Mapped[str] = mapped_column(primary_key=True)
    valor: Mapped[str | None]