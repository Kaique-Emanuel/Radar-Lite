import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import RECURSOS
from app.core.ciclo import carregar_base, executar_ciclo
from app.core.lembretes import enviar_lembretes
from app.estado import Fabrica
from app.seguranca import SegurancaMiddleware
from app.storage import config_db
from app.versao import VERSION
from app.web.config_rotas import router as config_router
from app.web.ciclo_rotas import router as ciclo_router
from app.web.participacoes_rotas import router as participacoes_router
from app.web.sistema_rotas import router as sistema_router
from app.web.rotas import router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # a URL do Telegram contém o token
log = logging.getLogger("radar")

agendador = BackgroundScheduler()


def rodar_ciclo() -> None:
    try:
        log.info("ciclo concluído: %s", executar_ciclo(Fabrica))
    except Exception:
        # Um erro num ciclo não pode derrubar o agendador: a próxima rodada tenta de novo.
        log.exception("ciclo falhou")


def rodar_lembretes() -> None:
    try:
        enviar_lembretes(Fabrica)
    except Exception:
        log.exception("execução de lembretes falhou")


def agendar() -> None:
    horas = float(config_db.ler(Fabrica, "intervalo_horas", "2"))
    agendador.add_job(rodar_ciclo, "interval", hours=horas, id="ciclo",
                      max_instances=1, coalesce=True, replace_existing=True)


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    config_db.gravar(Fabrica, "ciclo_estado", "ocioso")
    if config_db.ler(Fabrica, "carga_status") == "rodando":
        config_db.gravar(Fabrica, "carga_status", "erro")
    agendar()
    agendador.start()
    agendador.add_job(
        rodar_lembretes, "interval", minutes=1, id="lembretes",
        max_instances=1, coalesce=True, replace_existing=True,
    )
    if (config_db.ler(Fabrica, "busca_definida") == "1"
            and config_db.ler(Fabrica, "carga_feita") != "1"):
        agendador.add_job(carregar_base, args=[Fabrica], id="carga",
                          max_instances=1, replace_existing=True)
    if (config_db.ler(Fabrica, "busca_definida") == "1"
            and config_db.ler(Fabrica, "carga_feita") == "1"):
        ciclo_fim = config_db.ler(Fabrica, "ciclo_fim")
        intervalo = float(config_db.ler(Fabrica, "intervalo_horas", "2"))
        if not ciclo_fim or datetime.fromisoformat(ciclo_fim) < datetime.now() - timedelta(hours=intervalo):
            agendador.add_job(
                rodar_ciclo, "date", run_date=datetime.now() + timedelta(seconds=60),
                id="inicial", max_instances=1, replace_existing=True,
            )
    yield
    agendador.shutdown(wait=False)


app = FastAPI(title="Radar de Licitações", lifespan=ciclo_de_vida)
app.mount("/static", StaticFiles(directory=RECURSOS / "app" / "web" / "static"), name="static")
app.add_middleware(SegurancaMiddleware)
app.include_router(router)
app.include_router(config_router)
app.include_router(ciclo_router)
app.include_router(participacoes_router)
app.include_router(sistema_router)
app.state.reagendar = agendar
app.state.proxima_execucao = lambda: (
    j.next_run_time.isoformat()
    if (j := agendador.get_job("ciclo")) and j.next_run_time
    else None
)


def _rodar_agora() -> None:
    agendador.add_job(rodar_ciclo, id="manual", max_instances=1, replace_existing=True)


app.state.rodar_agora = _rodar_agora


@app.get("/saude")
def saude():
    job = agendador.get_job("ciclo")
    return {
        "ok": True,
        "versao": VERSION,
        "proxima_execucao": str(job.next_run_time) if job else None,
    }


@app.post("/executar-agora")
def executar_agora():
    agendador.add_job(rodar_ciclo, id="manual", max_instances=1, replace_existing=True)
    return {"iniciado": True}