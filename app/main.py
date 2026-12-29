import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import RECURSOS
from app.core.ciclo import TRAVA, carregar_base, executar_ciclo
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
from app.core import atualizacao

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # a URL do Telegram contém o token
log = logging.getLogger("radar")

agendador = BackgroundScheduler()
CARGA_RETRY_MINUTOS = (2, 5, 10, 15)


def rodar_ciclo() -> None:
    if config_db.ler(Fabrica, "busca_definida") != "1":
        log.info("ciclo ignorado: busca ainda não foi configurada")
        return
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


def _agendar_carga(instante: datetime, tentativa: int) -> None:
    config_db.gravar(Fabrica, "carga_tentativa", str(tentativa))
    config_db.gravar(
        Fabrica, "carga_proxima_tentativa", instante.isoformat(),
    )
    agendador.add_job(
        rodar_carga, "date", run_date=instante, id="carga",
        max_instances=1, replace_existing=True,
    )


def rodar_carga(fabrica=Fabrica) -> bool:
    concluida = carregar_base(fabrica)
    if concluida:
        config_db.gravar(fabrica, "carga_tentativa", "0")
        config_db.gravar(fabrica, "carga_proxima_tentativa", None)
        return True

    estado = config_db.ler(fabrica, "carga_status")
    if concluida is None:
        if (
            config_db.ler(fabrica, "busca_definida") == "1"
            and config_db.ler(fabrica, "carga_feita") != "1"
        ):
            try:
                tentativa = max(
                    0,
                    int(config_db.ler(fabrica, "carga_tentativa", "0") or "0"),
                )
            except ValueError:
                log.warning(
                    "contador de tentativas da carga inválido; reiniciando em 0",
                )
                tentativa = 0
            proxima = datetime.now().astimezone() + timedelta(minutes=2)
            log.info("carga adiada por outra operação; nova tentativa em 2 min")
            _agendar_carga(proxima, tentativa)
        return False

    if estado == "erro":
        try:
            tentativa = max(
                1,
                int(config_db.ler(fabrica, "carga_tentativa", "0") or "0") + 1,
            )
        except ValueError:
            log.warning("contador de tentativas da carga inválido; reiniciando em 1")
            tentativa = 1
        espera = CARGA_RETRY_MINUTOS[min(tentativa - 1, len(CARGA_RETRY_MINUTOS) - 1)]
        proxima = datetime.now().astimezone() + timedelta(minutes=espera)
        log.warning(
            "carga inicial falhou; nova tentativa %d agendada para %s",
            tentativa, proxima.isoformat(timespec="minutes"),
        )
        _agendar_carga(proxima, tentativa)
    elif (
        config_db.ler(fabrica, "busca_definida") == "1"
        and config_db.ler(fabrica, "carga_feita") != "1"
    ):
        try:
            tentativa = int(config_db.ler(fabrica, "carga_tentativa", "0") or "0")
        except ValueError:
            tentativa = 0
        tentativa = max(0, tentativa)
        proxima = datetime.now().astimezone() + timedelta(minutes=2)
        log.info("carga adiada por outra operação; será tentada novamente")
        _agendar_carga(proxima, tentativa)
    return False


def tentar_carga() -> bool:
    if TRAVA.locked():
        return False
    config_db.gravar(Fabrica, "carga_tentativa", "0")
    _agendar_carga(datetime.now().astimezone(), 0)
    return True


def agendar() -> None:
    if config_db.ler(Fabrica, "busca_definida") != "1":
        if agendador.get_job("ciclo"):
            agendador.remove_job("ciclo")
        return
    horas = float(config_db.ler(Fabrica, "intervalo_horas", "2"))
    agendador.add_job(rodar_ciclo, "interval", hours=horas, id="ciclo",
                      max_instances=1, coalesce=True, replace_existing=True)


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    config_db.gravar(Fabrica, "ciclo_estado", "ocioso")
    if config_db.ler(Fabrica, "carga_status") == "rodando":
        config_db.gravar(
            Fabrica, "carga_erro", "O Radar foi fechado durante a carga.",
        )
        config_db.gravar(Fabrica, "carga_status", "erro")
    agendar()
    agendador.start()
    agendador.add_job(
        rodar_lembretes, "interval", minutes=1, id="lembretes",
        max_instances=1, coalesce=True, replace_existing=True,
    )
    if (config_db.ler(Fabrica, "busca_definida") == "1"
            and config_db.ler(Fabrica, "carga_feita") != "1"):
        if config_db.ler(Fabrica, "carga_status") == "erro":
            proxima_texto = config_db.ler(Fabrica, "carga_proxima_tentativa")
            try:
                proxima = datetime.fromisoformat(proxima_texto) if proxima_texto else datetime.now()
            except ValueError:
                log.warning("data da próxima carga inválida; tentando agora")
                proxima = datetime.now()
        else:
            proxima = datetime.now()
        agendador.add_job(
            rodar_carga, "date", run_date=proxima, id="carga",
            max_instances=1, replace_existing=True,
        )
    if (config_db.ler(Fabrica, "busca_definida") == "1"
            and config_db.ler(Fabrica, "carga_feita") == "1"):
        ciclo_fim = config_db.ler(Fabrica, "ciclo_fim")
        intervalo = float(config_db.ler(Fabrica, "intervalo_horas", "2"))
        if not ciclo_fim or datetime.fromisoformat(ciclo_fim) < datetime.now() - timedelta(hours=intervalo):
            agendador.add_job(
                rodar_ciclo, "date", run_date=datetime.now() + timedelta(seconds=60),
                id="inicial", max_instances=1, replace_existing=True,
            )
    agendador.add_job(
        atualizacao.verificar, "interval", hours=6, id="atualizacao",
        next_run_time=datetime.now(), replace_existing=True,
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
app.state.rodar_carga = rodar_carga
app.state.tentar_carga = tentar_carga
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