import sqlite3

from app.storage.db import criar_banco


def test_migrates_existing_schema_and_keeps_versioned_backup(tmp_path):
    caminho = tmp_path / "radar.db"
    with sqlite3.connect(caminho) as banco:
        banco.execute("CREATE TABLE licitacoes (id TEXT PRIMARY KEY)")

    engine, _ = criar_banco(caminho)
    try:
        with engine.connect() as conexao:
            assert conexao.exec_driver_sql("PRAGMA user_version").scalar_one() == 1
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
            assert conexao.exec_driver_sql("PRAGMA user_version").scalar_one() == 1
    finally:
        engine.dispose()


def test_new_database_gets_current_schema_without_backup(tmp_path):
    caminho = tmp_path / "novo.db"

    engine, _ = criar_banco(caminho)
    try:
        with engine.connect() as conexao:
            assert conexao.exec_driver_sql("PRAGMA user_version").scalar_one() == 1
    finally:
        engine.dispose()
    assert not (tmp_path / "novo.db.bak-0").exists()
