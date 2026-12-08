import json
import logging
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.config as app_config
from app.core import coleta, ciclo
from app.core.pncp import PNCPError
from app.storage import config_db
from app.storage.models import Base, Configuracao, Licitacao


def _banco(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'carga-retoma.db'}")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(engine)


def _item(id_):
    return {
        "numeroControlePNCP": id_,
        "objetoCompra": f"Compra {id_}",
        "modalidadeId": 6,
        "modalidadeNome": "Pregão - Eletrônico",
        "dataEncerramentoProposta": (datetime.now() + timedelta(days=30)).isoformat(),
    }


class _FalhaNaIteracao:
    def __iter__(self):
        raise PNCPError("falha persistente")


def _instalar_paginas(monkeypatch, paginas_por_pagina, chamadas):
    def buscar(_modalidade, _data_final, _uf, *, ao_pagina, pagina_inicial):
        chamadas.append(pagina_inicial)

        def iterar():
            total = next(iter(paginas_por_pagina.values()))[0]
            for numero in range(pagina_inicial, total + 1):
                total_pagina, itens = paginas_por_pagina[numero]
                yield from itens
                ao_pagina(numero, total_pagina, itens, 0.25)

        return iterar()

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)


def _ponto(fabrica, pagina, total, modalidade=6, uf="SP"):
    config_db.gravar(
        fabrica, coleta._chave_ponto_carga(modalidade, uf),
        json.dumps({"pagina": pagina, "total": total}),
    )


def test_initial_load_resumes_one_page_before_saved_checkpoint(monkeypatch, tmp_path):
    engine, fabrica = _banco(tmp_path)
    _ponto(fabrica, pagina=5, total=7)
    chamadas = []
    _instalar_paginas(
        monkeypatch,
        {numero: (7, [_item(f"page-{numero}")]) for numero in range(1, 8)},
        chamadas,
    )

    try:
        coleta.carga_inicial(fabrica, [6], "SP")
        assert chamadas == [4]
        assert config_db.ler(fabrica, coleta._chave_ponto_carga(6, "SP")) is None
        with fabrica() as sessao:
            assert {"page-4", "page-5", "page-6", "page-7"} <= set(
                sessao.scalars(select(Licitacao.id)),
            )
    finally:
        engine.dispose()


def test_changed_total_restarts_only_that_modality(monkeypatch, tmp_path):
    engine, fabrica = _banco(tmp_path)
    _ponto(fabrica, pagina=5, total=10)
    chamadas = []
    planos = iter([
        {numero: (11, [_item(f"stale-{numero}")]) for numero in range(1, 12)},
        {numero: (2, [_item(f"fresh-{numero}")]) for numero in range(1, 3)},
    ])

    def buscar(_modalidade, _data_final, _uf, *, ao_pagina, pagina_inicial):
        chamadas.append(pagina_inicial)
        paginas = next(planos)

        def iterar():
            total = next(iter(paginas.values()))[0]
            for numero in range(pagina_inicial, total + 1):
                total_pagina, itens = paginas[numero]
                yield from itens
                ao_pagina(numero, total_pagina, itens, 0.1)

        return iterar()

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)
    try:
        coleta.carga_inicial(fabrica, [6], "SP")
        assert chamadas == [4, 1]
        with fabrica() as sessao:
            ids = set(sessao.scalars(select(Licitacao.id)))
        assert not any(id_.startswith("stale-") for id_ in ids)
        assert {"fresh-1", "fresh-2"} <= ids
    finally:
        engine.dispose()


def test_total_change_during_load_restarts_from_first_page(monkeypatch, tmp_path):
    engine, fabrica = _banco(tmp_path)
    chamadas = []
    runs = iter([
        [(2, [_item("old-1")]), (3, [_item("old-2")])],
        [(2, [_item("new-1")]), (2, [_item("new-2")])],
    ])

    def buscar(_modalidade, _data_final, _uf, *, ao_pagina, pagina_inicial):
        chamadas.append(pagina_inicial)
        paginas = next(runs)

        def iterar():
            for numero in range(pagina_inicial, len(paginas) + 1):
                total, itens = paginas[numero - 1]
                yield from itens
                ao_pagina(numero, total, itens, 0.1)

        return iterar()

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)
    try:
        coleta.carga_inicial(fabrica, [6], "SP")
        assert chamadas == [1, 1]
        with fabrica() as sessao:
            ids = set(sessao.scalars(select(Licitacao.id)))
        assert {"old-1", "new-1", "new-2"} <= ids
        assert "old-2" not in ids
    finally:
        engine.dispose()


def test_page_failure_retries_from_last_committed_page_with_growing_waits(
    monkeypatch, tmp_path,
):
    engine, fabrica = _banco(tmp_path)
    chamadas = []
    planos = iter(["falha", "sucesso"])
    pausas = []

    def buscar(_modalidade, _data_final, _uf, *, ao_pagina, pagina_inicial):
        chamadas.append(pagina_inicial)
        plano = next(planos)

        def iterar():
            itens = [_item("page-1")]
            yield from itens
            ao_pagina(1, 2, itens, 0.2)
            if plano == "falha":
                raise PNCPError("timeout na página 2")
            itens = [_item("page-2")]
            yield from itens
            ao_pagina(2, 2, itens, 0.2)

        return iterar()

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", buscar)
    monkeypatch.setattr(coleta.time, "sleep", pausas.append)
    try:
        assert coleta.carga_inicial(fabrica, [6], "SP") == 2
        assert chamadas == [1, 1]
        assert pausas == [30]
        with fabrica() as sessao:
            assert set(sessao.scalars(select(Licitacao.id))) == {"page-1", "page-2"}
    finally:
        engine.dispose()


def test_page_checkpoint_is_written_after_page_commit(monkeypatch, tmp_path):
    engine, fabrica = _banco(tmp_path)
    chamadas = []
    _instalar_paginas(
        monkeypatch, {1: (1, [_item("persisted")])}, chamadas,
    )
    original = coleta._gravar_ponto_carga
    checkpoints_observados = []

    def conferir_commit(fabrica_recebida, modalidade, uf, ponto):
        if ponto:
            with fabrica() as sessao:
                assert sessao.get(Licitacao, "persisted") is not None
            checkpoints_observados.append(ponto.copy())
        original(fabrica_recebida, modalidade, uf, ponto)

    monkeypatch.setattr(coleta, "_gravar_ponto_carga", conferir_commit)
    try:
        coleta.carga_inicial(fabrica, [6], "SP")
        assert checkpoints_observados == [{"pagina": 1, "total": 1}]
    finally:
        engine.dispose()


def test_exhausted_page_retries_use_all_backoff_intervals(monkeypatch, tmp_path):
    engine, fabrica = _banco(tmp_path)
    pausas = []
    chamadas = []

    def falhar(*_args, pagina_inicial, **_kwargs):
        chamadas.append(pagina_inicial)
        return _FalhaNaIteracao()

    monkeypatch.setattr(coleta, "buscar_propostas_abertas", falhar)
    monkeypatch.setattr(coleta.time, "sleep", pausas.append)
    try:
        with pytest.raises(PNCPError, match="falha persistente"):
            coleta.carga_inicial(fabrica, [6], "SP")
        assert pausas == [30, 60, 120, 300]
        assert chamadas == [1, 1, 1, 1, 1]
    finally:
        engine.dispose()


def test_load_failure_sets_error_and_releases_lock(monkeypatch, tmp_path, caplog):
    engine, fabrica = _banco(tmp_path)
    with fabrica() as sessao:
        sessao.add_all([
            Configuracao(chave="modalidades", valor="6"),
            Configuracao(chave="uf", valor="SP"),
        ])
        sessao.commit()
    monkeypatch.setattr(
        ciclo, "carga_inicial",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PNCPError("PNCP offline")),
    )
    caplog.set_level(logging.ERROR)

    try:
        assert ciclo.carregar_base(fabrica) is False
        assert config_db.ler(fabrica, "carga_status") == "erro"
        assert config_db.ler(fabrica, "carga_erro") == "PNCPError: PNCP offline"
        assert not ciclo.TRAVA.locked()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("tentativa_anterior", "espera_minutos"),
    [(0, 2), (1, 5), (2, 10), (3, 15), (9, 15)],
)
def test_automatic_load_retry_schedules_capped_backoff(
    monkeypatch, tmp_path, tentativa_anterior, espera_minutos,
):
    monkeypatch.setattr(
        app_config, "resolver_banco",
        lambda: (tmp_path / "main-bootstrap.db", False),
    )
    from app import main

    engine, fabrica = _banco(tmp_path)
    with fabrica() as sessao:
        sessao.add_all([
            Configuracao(chave="carga_status", valor="erro"),
            Configuracao(chave="carga_tentativa", valor=str(tentativa_anterior)),
        ])
        sessao.commit()
    agendamentos = []
    monkeypatch.setattr(main, "Fabrica", fabrica)
    monkeypatch.setattr(main, "carregar_base", lambda _fabrica: False)
    monkeypatch.setattr(main.agendador, "add_job", lambda *args, **kwargs: agendamentos.append((args, kwargs)))

    try:
        assert main.rodar_carga(fabrica) is False
        assert len(agendamentos) == 1
        args, kwargs = agendamentos[0]
        instante = kwargs["run_date"]
        assert args[1] == "date"
        assert kwargs["id"] == "carga"
        assert round((instante - datetime.now().astimezone()).total_seconds() / 60) == espera_minutos
        assert config_db.ler(fabrica, "carga_tentativa") == str(tentativa_anterior + 1)
    finally:
        engine.dispose()


def test_busy_load_is_retried_without_counting_as_failure(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(
        app_config, "resolver_banco",
        lambda: (tmp_path / "main-busy-bootstrap.db", False),
    )
    from app import main

    engine, fabrica = _banco(tmp_path)
    with fabrica() as sessao:
        sessao.add_all([
            Configuracao(chave="busca_definida", valor="1"),
            Configuracao(chave="carga_feita", valor=""),
            Configuracao(chave="carga_status", valor="erro"),
            Configuracao(chave="carga_tentativa", valor="2"),
        ])
        sessao.commit()
    agendamentos = []
    monkeypatch.setattr(main, "Fabrica", fabrica)
    monkeypatch.setattr(main, "carregar_base", lambda _fabrica: None)
    monkeypatch.setattr(
        main.agendador, "add_job",
        lambda *args, **kwargs: agendamentos.append((args, kwargs)),
    )

    try:
        assert main.rodar_carga(fabrica) is False
        assert len(agendamentos) == 1
        assert round(
            (agendamentos[0][1]["run_date"] - datetime.now().astimezone())
            .total_seconds() / 60
        ) == 2
        assert config_db.ler(fabrica, "carga_tentativa") == "2"
    finally:
        engine.dispose()
