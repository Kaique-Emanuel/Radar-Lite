import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.ciclo import TRAVA
from app.core.progresso import PROGRESSO
from app.estado import Fabrica
from app.storage import config_db

router = APIRouter(prefix="/ciclo")


def _tentativa_carga() -> int:
    try:
        return int(config_db.ler(Fabrica, "carga_tentativa", "0") or "0")
    except ValueError:
        return 0


@router.get("/status")
def status_ciclo(request: Request):
    resumo_texto = config_db.ler(Fabrica, "ciclo_resumo")
    try:
        resumo = json.loads(resumo_texto) if resumo_texto else None
    except (TypeError, json.JSONDecodeError):
        resumo = None

    estado = "rodando" if TRAVA.locked() else "ocioso"
    return {
        "estado": estado,
        "inicio": config_db.ler(Fabrica, "ciclo_inicio"),
        "fim": config_db.ler(Fabrica, "ciclo_fim"),
        "resumo": resumo,
        "erro": config_db.ler(Fabrica, "ciclo_erro"),
        "proxima": request.app.state.proxima_execucao(),
        "carga": config_db.ler(Fabrica, "carga_status"),
        "carga_tentativa": _tentativa_carga(),
        "carga_proxima_tentativa": config_db.ler(Fabrica, "carga_proxima_tentativa"),
        "busca_definida": config_db.ler(Fabrica, "busca_definida") == "1",
        "carga_pendente": (
            config_db.ler(Fabrica, "busca_definida") == "1"
            and config_db.ler(Fabrica, "carga_feita") != "1"
        ),
        "progresso": PROGRESSO.snapshot(),
    }


@router.post("/executar")
def executar_ciclo(request: Request):
    if TRAVA.locked():
        return {"iniciado": False, "motivo": "ja_rodando"}
    request.app.state.rodar_agora()
    return {"iniciado": True}


@router.post("/carga/tentar")
def tentar_carga(request: Request):
    if config_db.ler(Fabrica, "busca_definida") != "1":
        return JSONResponse(
            {"iniciado": False, "erro": "Configure a busca antes de carregar."},
            status_code=409,
        )
    if TRAVA.locked():
        return JSONResponse(
            {"iniciado": False, "erro": "Há uma operação em andamento."},
            status_code=409,
        )
    tentar = getattr(request.app.state, "tentar_carga", None)
    if tentar is None:
        return JSONResponse(
            {"iniciado": False, "erro": "A nova tentativa não está disponível."},
            status_code=503,
        )
    if not tentar():
        return JSONResponse(
            {"iniciado": False, "erro": "Há uma operação em andamento."},
            status_code=409,
        )
    return {"iniciado": True}
