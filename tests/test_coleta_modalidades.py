import json
import logging
from datetime import date as date_real
from datetime import datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core import coleta, ciclo
from app.core.pncp import PaginaPublicacao, PNCPError, PrazoEsgotado
from app.storage import config_db
from app.storage.models import Base, Licitacao

_SEM_ENCERRAMENTO = object()


def _fabrica(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'coleta.db'}")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(engine)


def _item(id_, publicado, encerramento=_SEM_ENCERRAMENTO):
    return {
        "numeroControlePNCP": id_,
        "objetoCompra": f"Compra de teste {id_}",
        "modalidadeId": 8,
        "modalidadeNome": "Dispensa",
        "dataPublicacaoPncp": publicado,
        "dataEncerramentoProposta": (
            (datetime.now() + timedelta(days=30)).isoformat()
            if encerramento is _SEM_ENCERRAMENTO else encerramento
        ),
    }


class _DataFixa(date_real):
    @classmethod
    def today(cls):
        return cls(2026, 1, 3)


class _LeitorFake:
    def __init__(self, paginas, chamadas, falhas=None):
        self.paginas = paginas
        self.chamadas = chamadas
        self.falhas = falhas or {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def buscar(self, numero):
        self.chamadas.append(numero)
        if numero in self.falhas:
            erro = self.falhas[numero]
            if isinstance(erro, Exception):
                raise erro
            return erro
        total, itens = self.paginas[numero]
        return PaginaPublicacao(numero, total, itens)


def _instalar_data(monkeypatch, fabrica, coleta_ate="2026-01-02"):
    monkeypatch.setattr(coleta, "date", _DataFixa)
    config_db.gravar(fabrica, "coleta_ate", coleta_ate)


def _instalar_leitores(monkeypatch, conjuntos, chamadas=None):
    chamadas = chamadas if chamadas is not None else []
    fila = iter(conjuntos)

    def abrir(*_args):
        paginas, falhas = next(fila)
        return _LeitorFake(paginas, chamadas, falhas)

    monkeypatch.setattr(coleta, "abrir_publicacoes", abrir)
    return chamadas


def _paginas(*grupos):
    total = len(grupos)
    return {
        numero: (total, itens)
        for numero, itens in enumerate(grupos, start=1)
    }


def _ids(fabrica):
    with fabrica() as sessao:
        return set(sessao.scalars(select(Licitacao.id)))


def test_initial_load_visits_each_selected_modality(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    chamadas = []
    def buscar(modalidade, *_args, ao_pagina=None, **_kwargs):
        chamadas.append(modalidade)
        ao_pagina(1, 1, [], 0.1)
        return []

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)
    monkeypatch.setattr(coleta, "_gravar", lambda *_args, **_kwargs: ["novo"])
    try:
        assert coleta.carga_inicial(fabrica, [6, 8], "SP") == 2
        assert chamadas == [6, 8]
    finally:
        engine.dispose()


def test_initial_load_reports_each_completed_page(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    progresso = ciclo.PROGRESSO
    progresso.iniciar("carga")
    progresso.definir_unidades([{
        "id": "carga:8", "etapa": "carga", "modalidade_id": 8,
        "modalidade": "Dispensa", "dia": None,
    }])

    def buscar(_modalidade, *_args, ao_pagina=None, **_kwargs):
        primeiro = _item("um", "2026-01-03T10:00:00")
        segundo = _item("dois", "2026-01-03T11:00:00")
        yield primeiro
        ao_pagina(1, 2, [primeiro], 0.4)
        yield segundo
        ao_pagina(2, 2, [segundo], 0.6)

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)
    try:
        assert coleta.carga_inicial(fabrica, [8], progresso=progresso) == 2
        snapshot = progresso.snapshot()
        assert snapshot["modalidade"] == "Dispensa"
        assert snapshot["total_estimado"] == 2
        assert snapshot["paginas_concluidas"] == 2
        assert snapshot["recebidas"] == 2
        assert snapshot["gravadas"] == 2
        assert snapshot["duracoes_ultimas_paginas"] == [0.4, 0.6]
    finally:
        progresso.limpar()
        engine.dispose()


def test_initial_load_ignores_null_and_past_closing_dates(monkeypatch, tmp_path, caplog):
    engine, fabrica = _fabrica(tmp_path)
    caplog.set_level(logging.INFO, logger="app.core.coleta")
    itens = [
        _item("sem-fim", "2026-01-03T10:00:00", None),
        _item("encerrada", "2026-01-03T11:00:00",
              (datetime.now() - timedelta(days=1)).isoformat()),
        _item("aberta", "2026-01-03T12:00:00"),
    ]

    def buscar(*_, ao_pagina=None, **__):
        def iterar():
            yield from itens
            ao_pagina(1, 1, itens, 0.1)

        return iterar()

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)
    try:
        assert coleta.carga_inicial(fabrica, [8]) == 1
        assert _ids(fabrica) == {"aberta"}
        assert "carga inicial: 2 licitações ignoradas" in caplog.text
        assert "sem data de encerramento: 1; já encerradas: 1" in caplog.text
    finally:
        engine.dispose()


def test_current_day_incremental_stops_at_old_cursor_and_saves_new_pages(
    monkeypatch, tmp_path,
):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    dia = "2026-01-03T"
    primeira = _paginas(
        [_item("a", dia + "08:00:00"), _item("b", dia + "09:00:00")],
        [_item("c", dia + "10:00:00"), _item("d", dia + "11:00:00")],
        [_item("e", dia + "12:00:00"), _item("f", dia + "13:00:00")],
    )
    segunda = _paginas(
        primeira[1][1],
        primeira[2][1],
        primeira[3][1],
        [_item("g", dia + "14:00:00")],
    )
    chamadas = _instalar_leitores(monkeypatch, [
        (primeira, {}), (segunda, {}),
    ])
    try:
        assert coleta.coletar_novas(fabrica, [8])["novas"] == 6
        chamadas.clear()
        assert coleta.coletar_novas(fabrica, [8])["novas"] == 1
        assert chamadas == [1, 4, 3]
        assert _ids(fabrica) == set("abcdefg")
    finally:
        engine.dispose()


def test_equal_timestamp_boundary_processes_overlapping_page(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    dia = "2026-01-03T"
    primeira = _paginas(
        [_item("a", dia + "08:00:00")],
        [_item("b", dia + "12:00:00")],
        [_item("c", dia + "12:00:00")],
    )
    com_empate = _paginas(
        primeira[1][1], primeira[2][1],
        [_item("c", dia + "12:00:00"), _item("novo", dia + "12:00:00")],
    )
    chamadas = _instalar_leitores(monkeypatch, [
        (primeira, {}), (com_empate, {}),
    ])
    try:
        coleta.coletar_novas(fabrica, [8])
        chamadas.clear()
        resultado = coleta.coletar_novas(fabrica, [8])
        assert resultado["novas"] == 1
        assert chamadas == [1, 3]
        assert "novo" in _ids(fabrica)
    finally:
        engine.dispose()


def test_cursor_advances_from_discarded_items(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    descartado = _item("sem-prazo", "2026-01-03T23:59:00", None)
    _instalar_leitores(monkeypatch, [(_paginas([descartado]), {})])
    try:
        resultado = coleta.coletar_novas(fabrica, [8])
        assert resultado["novas"] == 0
        assert _ids(fabrica) == set()
        assert config_db.ler(fabrica, "coleta_cursor_8_TODOS") == "2026-01-03T23:59:00"
        assert config_db.ler(fabrica, "coleta_cursor_dia_8_TODOS") == "2026-01-03"
    finally:
        engine.dispose()


def test_current_day_checkpoint_survives_timeout_during_preflight(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    config_db.gravar(fabrica, "coleta_cursor_dia_8_TODOS", "2026-01-03")
    config_db.gravar(fabrica, "coleta_cursor_8_TODOS", "2026-01-03T11:00:00")
    inicio = "2026-01-03T"
    baseline = _paginas(
        [_item("a", inicio + "08:00:00")],
        [_item("b", inicio + "10:00:00")],
        [_item("c", inicio + "12:00:00")],
    )
    incremental = _paginas(
        baseline[1][1],
        [_item("b", inicio + "10:00:00"), _item("d", inicio + "11:00:00")],
        [_item("e", inicio + "12:00:00"), _item("novo", inicio + "13:00:00")],
    )
    chamadas = _instalar_leitores(monkeypatch, [
        (baseline, {3: PrazoEsgotado()}),
        (incremental, {}),
    ])
    try:
        primeira = coleta.coletar_novas(fabrica, [8])
        estado = json.loads(config_db.ler(fabrica, "coleta_incremental_8_TODOS"))
        assert primeira["completa"] is False
        assert estado["proxima"] == 3
        assert estado["fronteira"] == "2026-01-03T11:00:00"
        chamadas.clear()
        segunda = coleta.coletar_novas(fabrica, [8])
        assert segunda["completa"] is True
        assert "novo" in _ids(fabrica)
        assert chamadas == [1, 3, 2]
    finally:
        engine.dispose()


def test_bad_order_falls_back_to_full_scan(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    inicio = "2026-01-03T"
    baseline = _paginas(
        [_item("a", inicio + "08:00:00")],
        [_item("b", inicio + "09:00:00")],
        [_item("c", inicio + "10:00:00")],
    )
    fora_de_ordem = _paginas(
        [_item("d", inicio + "08:00:00"), _item("e", inicio + "07:00:00")],
        [_item("f", inicio + "09:00:00")],
        [_item("g", inicio + "10:00:00")],
    )
    chamadas = _instalar_leitores(monkeypatch, [
        (baseline, {}), (fora_de_ordem, {}),
    ])
    try:
        coleta.coletar_novas(fabrica, [8])
        chamadas.clear()
        resultado = coleta.coletar_novas(fabrica, [8])
        assert resultado["completa"] is True
        assert set("defg").issubset(_ids(fabrica))
        assert chamadas == [1, 3, 2, 3]
    finally:
        engine.dispose()


def test_cursor_ahead_of_received_pages_falls_back_to_full_scan(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    config_db.gravar(fabrica, "coleta_cursor_dia_8_TODOS", "2026-01-03")
    config_db.gravar(fabrica, "coleta_cursor_8_TODOS", "2026-01-03T23:59:00")
    paginas = _paginas(
        [_item("antiga", "2026-01-03T08:00:00")],
        [_item("recente", "2026-01-03T09:00:00")],
    )
    chamadas = _instalar_leitores(monkeypatch, [(paginas, {})])
    try:
        resultado = coleta.coletar_novas(fabrica, [8])
        assert resultado["completa"] is True
        assert _ids(fabrica) == {"antiga", "recente"}
        assert chamadas == [1, 2, 2]
    finally:
        engine.dispose()


def test_added_pages_during_sweep_restart_complete_scan(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    _instalar_data(monkeypatch, fabrica)
    inicio = "2026-01-03T"
    baseline = _paginas(
        [_item("a", inicio + "08:00:00")],
        [_item("b", inicio + "09:00:00")],
    )
    chamadas = []
    respostas = iter([
        (2, [_item("a", inicio + "08:00:00")]),
        (3, [_item("b", inicio + "09:00:00")]),
        (3, [_item("a", inicio + "08:00:00")]),
        (3, [_item("b", inicio + "09:00:00")]),
        (3, [_item("novo", inicio + "10:00:00")]),
    ])

    class LeitorDinamico(_LeitorFake):
        def buscar(self, numero):
            chamadas.append(numero)
            total, itens = next(respostas)
            return PaginaPublicacao(numero, total, itens)

    readers = iter([
        _LeitorFake(baseline, []),
        LeitorDinamico({}, chamadas),
    ])
    monkeypatch.setattr(coleta, "abrir_publicacoes", lambda *_: next(readers))
    try:
        coleta.coletar_novas(fabrica, [8])
        chamadas.clear()
        resultado = coleta.coletar_novas(fabrica, [8])
        assert resultado["completa"] is True
        assert "novo" in _ids(fabrica)
        assert chamadas == [1, 2, 1, 2, 3]
    finally:
        engine.dispose()


def test_historical_day_resumes_from_last_completed_page(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    monkeypatch.setattr(coleta, "date", _DataFixa)
    config_db.gravar(fabrica, "coleta_ate", "2026-01-01")
    calls = []
    historical = _paginas(
        [_item("antiga-1", "2026-01-02T10:00:00")],
        [_item("antiga-2", "2026-01-02T11:00:00")],
    )
    current = {1: (0, [])}
    primeira_tentativa = [True]

    def abrir(_modalidade, data, *_args):
        if data == "20260102" and primeira_tentativa[0]:
            primeira_tentativa[0] = False
            return _LeitorFake(historical, calls, {2: PNCPError("interrupção")})
        if data == "20260102":
            return _LeitorFake(historical, calls)
        return _LeitorFake(current, calls)

    monkeypatch.setattr(coleta, "abrir_publicacoes", abrir)
    try:
        primeira = coleta.coletar_novas(fabrica, [8])
        estado = json.loads(config_db.ler(fabrica, "coleta_recuperacao_8_TODOS"))
        assert primeira["completa"] is False
        assert estado["pagina"] == 1
        assert config_db.ler(fabrica, "coleta_ate") == "2026-01-01"
        calls.clear()
        segunda = coleta.coletar_novas(fabrica, [8])
        assert segunda["completa"] is True
        assert calls[:2] == [1, 2]
        assert _ids(fabrica) == {"antiga-1", "antiga-2"}
        assert config_db.ler(fabrica, "coleta_ate") == "2026-01-02"
    finally:
        engine.dispose()


def test_base_loads_only_modalities_not_already_recorded(monkeypatch, tmp_path):
    engine, fabrica = _fabrica(tmp_path)
    chamadas = []
    monkeypatch.setattr(
        ciclo, "carga_inicial",
        lambda _f, mods, _uf, **_kwargs: chamadas.append(mods),
    )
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
