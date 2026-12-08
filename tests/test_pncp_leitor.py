import time

import pytest

from app.core import pncp


class _ClientFake:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def close(self):
        pass


def test_reader_keeps_pacing_and_increases_pause_after_429(monkeypatch):
    chamadas = []
    pausas = []
    respostas = iter([
        ({"data": [{"id": "1"}], "totalPaginas": 3}, True),
        ({"data": [{"id": "3"}], "totalPaginas": 3}, False),
    ])
    monkeypatch.setattr(pncp.httpx, "Client", lambda **_kwargs: _ClientFake())
    monkeypatch.setattr(
        pncp, "_get",
        lambda *_args: chamadas.append(True) or next(respostas),
    )
    monkeypatch.setattr(pncp.time, "sleep", pausas.append)

    with pncp.abrir_publicacoes(8, "20260103", "SP") as leitor:
        assert leitor.buscar(1).itens == [{"id": "1"}]
        assert leitor.buscar(3).numero == 3

    assert len(chamadas) == 2
    assert pausas == [pncp.PAUSA * 1.5]


def test_reader_does_not_sleep_past_collection_deadline(monkeypatch):
    chamadas = []
    pausas = []
    monkeypatch.setattr(pncp.httpx, "Client", lambda **_kwargs: _ClientFake())
    monkeypatch.setattr(
        pncp, "_get",
        lambda *_args: chamadas.append(True) or (
            {"data": [], "totalPaginas": 2}, False,
        ),
    )
    monkeypatch.setattr(pncp.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(pncp.time, "sleep", pausas.append)

    with pncp.abrir_publicacoes(8, "20260103", None, limite_ate=11.0) as leitor:
        leitor.buscar(1)
        with pytest.raises(pncp.PrazoEsgotado):
            leitor.buscar(2)

    assert len(chamadas) == 1
    assert pausas == []


def test_paginar_starts_from_requested_page_and_logs_proposal_context(
    monkeypatch, caplog,
):
    chamadas = []
    respostas = iter([
        ({"data": [{"id": "5"}], "totalPaginas": 6}, False),
        ({"data": [{"id": "6"}], "totalPaginas": 6}, False),
    ])
    monkeypatch.setattr(pncp.httpx, "Client", lambda **_kwargs: _ClientFake())
    monkeypatch.setattr(
        pncp, "_get",
        lambda _client, _caminho, params, _limite: (
            chamadas.append(params["pagina"]) or next(respostas)
        ),
    )
    monkeypatch.setattr(pncp.time, "sleep", lambda _seconds: None)
    caplog.set_level("INFO", logger="app.core.pncp")
    callback = lambda *_args: None

    itens = list(pncp._paginar(
        "/contratacoes/proposta",
        {"codigoModalidadeContratacao": 6, "uf": "SP"},
        ao_pagina=callback,
        pagina_inicial=5,
    ))

    assert chamadas == [5, 6]
    assert itens == [{"id": "5"}, {"id": "6"}]
    assert "Pregão - Eletrônico" in caplog.text
    assert "uf=SP" in caplog.text
    assert "tempo=" in caplog.text
