import logging
import shutil
from pathlib import Path

from sqlalchemy import Connection, create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.storage.models import Base

log = logging.getLogger(__name__)


def _adicionar_link_sistema(conexao: Connection) -> None:
    colunas = {
        coluna["name"] for coluna in inspect(conexao).get_columns("licitacoes")
    }
    if "link_sistema" not in colunas:
        conexao.exec_driver_sql(
            "ALTER TABLE licitacoes ADD COLUMN link_sistema VARCHAR",
        )


MIGRACOES = [_adicionar_link_sistema]


def criar_banco(caminho: Path):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    banco_existia = caminho.is_file()
    engine = create_engine(f"sqlite:///{caminho}", connect_args={"timeout": 30})
    with engine.connect() as conexao:
        versao_antiga = conexao.exec_driver_sql("PRAGMA user_version").scalar_one()
    if versao_antiga > len(MIGRACOES):
        engine.dispose()
        raise RuntimeError(f"Versão do banco não suportada: {versao_antiga}")
    if banco_existia and versao_antiga < len(MIGRACOES):
        backup = caminho.with_name(f"{caminho.name}.bak-{versao_antiga}")
        try:
            shutil.copy2(caminho, backup)
        except OSError:
            log.warning("não foi possível criar o backup de migração: %s", backup,
                        exc_info=True)

    Base.metadata.create_all(engine)
    with engine.begin() as conexao:
        for numero, migracao in enumerate(MIGRACOES[versao_antiga:], versao_antiga + 1):
            migracao(conexao)
            conexao.exec_driver_sql(f"PRAGMA user_version = {numero}")
    return engine, sessionmaker(engine)