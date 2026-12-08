import time

import pytest

from app.core import pncp


class _ClientFake:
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
