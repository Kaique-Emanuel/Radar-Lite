from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.storage.models import Base


def criar_banco(caminho: Path):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{caminho}", connect_args={"timeout": 30})
    Base.metadata.create_all(engine)
    inspetor = inspect(engine)
    if ("licitacoes" in inspetor.get_table_names()
            and "link_sistema" not in {
                coluna["name"] for coluna in inspetor.get_columns("licitacoes")
            }):
        with engine.begin() as conexao:
            conexao.exec_driver_sql(
                "ALTER TABLE licitacoes ADD COLUMN link_sistema VARCHAR",
            )
    return engine, sessionmaker(engine)