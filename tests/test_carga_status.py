import app.config as app_config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.seguranca import SegurancaMiddleware
from app.storage.models import Base, Configuracao


def _app_com_banco(tmp_path, monkeypatch):
    monkeypatch.setattr(
        app_config, "resolver_banco",
        lambda: (tmp_path / "ciclo-status-bootstrap.db", False),
    )
    from app.web import ciclo_rotas

    engine = create_engine(f"sqlite:///{tmp_path / 'carga-status.db'}")
    Base.metadata.create_all(engine)
    sessao_fabrica = sessionmaker(engine)

    class FabricaTeste:
        def __call__(self):
            return sessao_fabrica()

    fabrica = FabricaTeste()
    monkeypatch.setattr(ciclo_rotas, "Fabrica", fabrica)
    app = FastAPI()
    app.include_router(ciclo_rotas.router)
    app.add_middleware(SegurancaMiddleware)
    app.state.proxima_execucao = lambda: None
    app.state.tentar_carga = lambda: True
    return app, fabrica, engine


def test_error_status_keeps_pending_flag_without_exposing_exception(tmp_path, monkeypatch):
    app, fabrica, engine = _app_com_banco(tmp_path, monkeypatch)
    with fabrica() as sessao:
        sessao.add_all([
            Configuracao(chave="busca_definida", valor="1"),
            Configuracao(chave="carga_status", valor="erro"),
            Configuracao(
                chave="carga_erro",
                valor="PNCPError: PNCP indisponível",
            ),
            Configuracao(chave="carga_tentativa", valor="2"),
            Configuracao(
                chave="carga_proxima_tentativa",
                valor="2026-12-08T17:30:00-03:00",
            ),
        ])
        sessao.commit()

    try:
        with TestClient(app, base_url="http://localhost") as cliente:
            resposta = cliente.get("/ciclo/status")

        assert resposta.status_code == 200
        estado = resposta.json()
        assert estado["carga"] == "erro"
        assert estado["carga_pendente"] is True
        assert estado["busca_definida"] is True
        assert "carga_erro" not in estado
        assert "PNCPError" not in resposta.text
        assert estado["carga_tentativa"] == 2
        assert estado["carga_proxima_tentativa"] == "2026-12-08T17:30:00-03:00"
    finally:
        engine.dispose()


def test_manual_load_retry_post_is_origin_protected(tmp_path, monkeypatch):
    app, fabrica, engine = _app_com_banco(tmp_path, monkeypatch)
    with fabrica() as sessao:
        sessao.add(Configuracao(chave="busca_definida", valor="1"))
        sessao.commit()

    try:
        with TestClient(app, base_url="http://localhost") as cliente:
            sem_origem = cliente.post("/ciclo/carga/tentar")
            com_origem = cliente.post(
                "/ciclo/carga/tentar",
                headers={"Origin": "http://localhost"},
            )

        assert sem_origem.status_code == 403
        assert com_origem.status_code == 200
        assert com_origem.json() == {"iniciado": True}
    finally:
        engine.dispose()
