import json

from fastapi import APIRouter, Request

from app.core.ciclo import TRAVA
from app.core.progresso import PROGRESSO
from app.estado import Fabrica
from app.storage import config_db

router = APIRouter(prefix="/ciclo")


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
