from datetime import datetime, timedelta

from fastapi import APIRouter, Form
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app.core.lembretes import OFFSETS_PERMITIDOS
from app.estado import Fabrica
from app.storage import config_db
from app.storage.models import Licitacao, Participacao
from app.web.rotas import modelos

router = APIRouter(prefix="/participacoes")

MENSAGENS = {
    "pregao_salvo": ("success", "Pregão salvo."),
    "pregao_editado": ("success", "Data da sessão atualizada."),
    "pregao_removido": ("info", "Pregão removido."),
    "data_invalida": ("danger", "Data da sessão inválida."),
    "nao_encontrado": ("danger", "Pregão não encontrado."),
}
modelos.env.globals["mensagens_participacao"] = MENSAGENS


def _volta(chave: str) -> RedirectResponse:
    return RedirectResponse(f"/?abrir=pregoes&m={chave}", status_code=303)


def _data_valida(valor: str) -> datetime | None:
    try:
        sessao_em = datetime.fromisoformat(valor)
    except (TypeError, ValueError):
        return None
    if sessao_em.tzinfo is not None:
        sessao_em = sessao_em.astimezone().replace(tzinfo=None)
    agora = datetime.now()
    if sessao_em < agora - timedelta(days=1) or sessao_em > agora + timedelta(days=400):
        return None
    return sessao_em


@router.post("")
def salvar_participacao(licitacao_id: str = Form(...), sessao_em: str = Form(...)):
    data_sessao = _data_valida(sessao_em)
    if data_sessao is None:
        return _volta("data_invalida")

    with Fabrica() as sessao:
        if not sessao.get(Licitacao, licitacao_id):
            return _volta("nao_encontrado")
        participacao = sessao.scalar(
            select(Participacao).where(Participacao.licitacao_id == licitacao_id)
        )
        if participacao:
            if participacao.sessao_em != data_sessao:
                participacao.sessao_em = data_sessao
                participacao.enviados = ""
        else:
            sessao.add(Participacao(
                licitacao_id=licitacao_id,
                sessao_em=data_sessao,
            ))
        sessao.commit()
    return _volta("pregao_salvo")


@router.post("/{participacao_id}/editar")
def editar_participacao(participacao_id: int, sessao_em: str = Form(...)):
    data_sessao = _data_valida(sessao_em)
    if data_sessao is None:
        return _volta("data_invalida")
    with Fabrica() as sessao:
        participacao = sessao.get(Participacao, participacao_id)
        if not participacao:
            return _volta("nao_encontrado")
        if participacao.sessao_em != data_sessao:
            participacao.sessao_em = data_sessao
            participacao.enviados = ""
        sessao.commit()
    return _volta("pregao_editado")


@router.post("/{participacao_id}/remover")
def remover_participacao(participacao_id: int):
    with Fabrica() as sessao:
        participacao = sessao.get(Participacao, participacao_id)
        if not participacao:
            return _volta("nao_encontrado")
        sessao.delete(participacao)
        sessao.commit()
    return _volta("pregao_removido")


@router.post("/config")
def salvar_config_lembretes(lembrete_1: str = Form(...), lembrete_2: str = Form(...)):
    permitidos = {str(offset) for offset in OFFSETS_PERMITIDOS}
    if lembrete_1 not in permitidos or lembrete_2 not in permitidos:
        return RedirectResponse("/?abrir=config&m=invalido", status_code=303)
    config_db.gravar(Fabrica, "lembrete_1_min", lembrete_1)
    config_db.gravar(Fabrica, "lembrete_2_min", lembrete_2)
    return RedirectResponse("/?abrir=config&m=lembretes_salvos", status_code=303)
