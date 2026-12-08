import logging
from datetime import date as date_real
from datetime import datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core import coleta, ciclo
from app.core.pncp import PNCPError
from app.storage import config_db
from app.storage.models import Base, Licitacao


def _fabrica(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'coleta.db'}")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(engine)


def _item(id_, encerramento):
    return {
        "numeroControlePNCP": id_,
        "objetoCompra": f"Compra de teste {id_}",
        "modalidadeId": 8,
        "modalidadeNome": "Dispensa",
        "dataEncerramentoProposta": encerramento,
    }


def test_initial_load_visits_each_selected_modality(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    chamadas = []
    monkeypatch.setattr(
        coleta, "buscar_propostas_abertas",
        lambda modalidade, *_: chamadas.append(modalidade) or [],
    )
    monkeypatch.setattr(coleta, "_gravar", lambda *_args, **_kwargs: ["novo"])
    try:
        assert coleta.carga_inicial(fabrica, [6, 8], "SP") == 2
        assert chamadas == [6, 8]
    finally:
        engine.dispose()


def test_initial_load_ignores_null_and_past_closing_dates(monkeypatch, tmp_path, caplog):
    engine, fabrica = _fabrica(tmp_path)
    caplog.set_level(logging.INFO, logger="app.core.coleta")
    monkeypatch.setattr(coleta, "buscar_propostas_abertas", lambda *_: [
        _item("sem-fim", None),
        _item("encerrada", (datetime.now() - timedelta(days=1)).isoformat()),
        _item("aberta", (datetime.now() + timedelta(days=1)).isoformat()),
    ])
    try:
        assert coleta.carga_inicial(fabrica, [8]) == 1
        with fabrica() as sessao:
            assert set(sessao.scalars(select(Licitacao.id))) == {"aberta"}
        assert "carga inicial: 2 licitações ignoradas" in caplog.text
        assert "sem data de encerramento: 1; já encerradas: 1" in caplog.text
    finally:
        engine.dispose()


def test_incremental_load_ignores_null_and_past_closing_dates(monkeypatch, tmp_path, caplog):
    engine, fabrica = _fabrica(tmp_path)
    caplog.set_level(logging.INFO, logger="app.core.coleta")

    class DataFixa(date_real):
        @classmethod
        def today(cls):
            return cls(2026, 1, 3)

    monkeypatch.setattr(coleta, "date", DataFixa)
    monkeypatch.setattr(coleta, "buscar_publicacoes", lambda *_args: [
        _item("sem-fim", None),
        _item("encerrada", (datetime.now() - timedelta(days=1)).isoformat()),
        _item("aberta", (datetime.now() + timedelta(days=1)).isoformat()),
    ])
    config_db.gravar(fabrica, "coleta_ate", "2026-01-02")
    try:
        resultado = coleta.coletar_novas(fabrica, [8])
        assert resultado["novas"] == 1
        with fabrica() as sessao:
            assert set(sessao.scalars(select(Licitacao.id))) == {"aberta"}
        assert "ciclo de coleta: 2 licitações ignoradas" in caplog.text
        assert "sem data de encerramento: 1; já encerradas: 1" in caplog.text
    finally:
        engine.dispose()


def test_partial_day_failure_does_not_advance_cursor(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    chamadas = []

    class DataFixa(date_real):
        @classmethod
        def today(cls):
            return cls(2026, 1, 3)

    def buscar(modalidade, data_inicial, *_args):
        chamadas.append((modalidade, data_inicial))
        if modalidade == 8:
            raise PNCPError("falha simulada")
        return []

    monkeypatch.setattr(coleta, "date", DataFixa)
    monkeypatch.setattr(coleta, "buscar_publicacoes", buscar)
    monkeypatch.setattr(coleta, "_gravar", lambda *_args, **_kwargs: [])
    config_db.gravar(fabrica, "coleta_ate", "2026-01-01")
    try:
        resultado = coleta.coletar_novas(fabrica, [6, 8])
        assert resultado["completa"] is False
        assert chamadas == [(6, "20260102"), (8, "20260102")]
        assert config_db.ler(fabrica, "coleta_ate") == "2026-01-01"
    finally:
        engine.dispose()


def test_day_cursor_advances_after_all_modalities_succeed(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    chamadas = []

    class DataFixa(date_real):
        @classmethod
        def today(cls):
            return cls(2026, 1, 3)

    monkeypatch.setattr(coleta, "date", DataFixa)
    monkeypatch.setattr(
        coleta, "buscar_publicacoes",
        lambda modalidade, data_inicial, *_args: chamadas.append(
            (modalidade, data_inicial),
        ) or [],
    )
    monkeypatch.setattr(coleta, "_gravar", lambda *_args, **_kwargs: [])
    config_db.gravar(fabrica, "coleta_ate", "2026-01-01")
    try:
        resultado = coleta.coletar_novas(fabrica, [6, 8])
        assert resultado["completa"] is True
        assert chamadas == [
            (6, "20260102"), (8, "20260102"),
            (6, "20260103"), (8, "20260103"),
        ]
        assert config_db.ler(fabrica, "coleta_ate") == "2026-01-02"
    finally:
        engine.dispose()


def test_base_loads_only_modalities_not_already_recorded(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    chamadas = []
    monkeypatch.setattr(ciclo, "carga_inicial", lambda _f, mods, _uf: chamadas.append(mods))
    config_db.gravar(fabrica, "modalidades", "6,8")
    config_db.gravar(fabrica, "modalidade", "6")
    config_db.gravar(fabrica, "carga_modalidades", "6")
    config_db.gravar(fabrica, "carga_feita", "1")
    try:
        ciclo.carregar_base(fabrica)
        assert chamadas == [[8]]
        assert config_db.ler(fabrica, "carga_modalidades") == "6,8"
        assert config_db.ler(fabrica, "carga_feita") == "1"
    finally:
        engine.dispose()
