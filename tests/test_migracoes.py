import sqlite3
from datetime import datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.coleta import limpar_encerradas
from app.storage.db import criar_banco
from app.storage.models import Configuracao, Interesse, Licitacao, Notificacao, Participacao


def test_migrates_existing_schema_and_keeps_versioned_backup(tmp_path):
    caminho = tmp_path / "radar.db"
    with sqlite3.connect(caminho) as banco:
        banco.execute(
            "CREATE TABLE licitacoes "
            "(id TEXT PRIMARY KEY, encerramento DATETIME)",
        )

    engine, _ = criar_banco(caminho)
    try:
        with engine.connect() as conexao:
            assert conexao.exec_driver_sql("PRAGMA user_version").scalar_one() == 2
            colunas = {
                linha["name"] for linha in conexao.exec_driver_sql(
                    "PRAGMA table_info(licitacoes)",
                ).mappings()
            }
        assert "link_sistema" in colunas
    finally:
        engine.dispose()

    backup = tmp_path / "radar.db.bak-0"
    with sqlite3.connect(backup) as banco:
        assert banco.execute("PRAGMA user_version").fetchone()[0] == 0
        colunas_backup = {linha[1] for linha in banco.execute("PRAGMA table_info(licitacoes)")}
    assert "link_sistema" not in colunas_backup

    engine, _ = criar_banco(caminho)
    try:
        with engine.connect() as conexao:
            assert conexao.exec_driver_sql("PRAGMA user_version").scalar_one() == 2
    finally:
        engine.dispose()


def test_new_database_gets_current_schema_without_backup(tmp_path):
    caminho = tmp_path / "novo.db"

    engine, _ = criar_banco(caminho)
    try:
        with engine.connect() as conexao:
            assert conexao.exec_driver_sql("PRAGMA user_version").scalar_one() == 2
    finally:
        engine.dispose()
    assert not (tmp_path / "novo.db.bak-0").exists()


def _licitacao(id_):
    return Licitacao(
        id=id_,
        objeto="Compra para teste",
        objeto_norm="compra para teste",
        modalidade_id=8,
        modalidade="Dispensa",
        encerramento=None,
        visto_em=datetime.now(),
    )


def test_one_time_null_cleanup_backs_up_and_preserves_associations(tmp_path):
    caminho = tmp_path / "radar.db"
    engine = create_engine(f"sqlite:///{caminho}")
    from app.storage.models import Base

    Base.metadata.create_all(engine)
    fabrica = sessionmaker(engine)
    with fabrica() as sessao:
        sessao.add_all([
            _licitacao("orfa"),
            _licitacao("notificada"),
            _licitacao("participando"),
            Interesse(
                termo="compra", termo_norm="compra", uf=None, valor_minimo=None,
            ),
        ])
        sessao.flush()
        interesse = sessao.scalar(select(Interesse))
        sessao.add_all([
            Notificacao(licitacao_id="notificada", interesse_id=interesse.id),
            Participacao(
                licitacao_id="participando",
                sessao_em=datetime.now(),
            ),
        ])
        sessao.commit()
    with engine.begin() as conexao:
        conexao.exec_driver_sql("PRAGMA user_version = 1")
    engine.dispose()

    engine, fabrica = criar_banco(caminho)
    try:
        with fabrica() as sessao:
            ids = set(sessao.scalars(select(Licitacao.id)))
            flag = sessao.get(Configuracao, "limpeza_encerramento_nulo_v1")
            assert ids == {"notificada", "participando"}
            assert flag is not None and flag.valor == "1"
        with sqlite3.connect(tmp_path / "radar.db.bak-1") as backup:
            assert backup.execute(
                "SELECT COUNT(*) FROM licitacoes WHERE encerramento IS NULL",
            ).fetchone()[0] == 3

        with fabrica() as sessao:
            sessao.add(_licitacao("posterior-a-migracao"))
            sessao.commit()
        engine.dispose()

        engine, fabrica = criar_banco(caminho)
        with fabrica() as sessao:
            assert sessao.get(Licitacao, "posterior-a-migracao") is not None
        assert limpar_encerradas(fabrica) == 0
        with fabrica() as sessao:
            assert sessao.get(Licitacao, "posterior-a-migracao") is not None
    finally:
        engine.dispose()
