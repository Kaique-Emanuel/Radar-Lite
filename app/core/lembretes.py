"""Lembretes de sessão para pregões marcados pelo usuário."""
import html
import logging
import math
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.core import telegram as tg
from app.storage import config_db
from app.storage.models import Licitacao, Participacao

OFFSETS_PERMITIDOS = [0, 15, 30, 60, 120, 1440]
log = logging.getLogger(__name__)


def offsets_configurados(fabrica: sessionmaker) -> list[int]:
    offsets = []
    for chave, padrao in (("lembrete_1_min", "1440"), ("lembrete_2_min", "30")):
        valor = config_db.ler(fabrica, chave, padrao)
        try:
            offset = int(valor)
        except (TypeError, ValueError):
            continue
        if offset in OFFSETS_PERMITIDOS and offset != 0 and offset not in offsets:
            offsets.append(offset)
    return sorted(offsets, reverse=True)


def lembrete_devido(sessao_em: datetime, agora: datetime, offsets: list[int],
                    enviados: set[int]) -> tuple[int | None, set[int]]:
    if agora >= sessao_em:
        return None, set()
    devidos = {
        offset for offset in offsets
        if agora >= sessao_em - timedelta(minutes=offset) and offset not in enviados
    }
    if not devidos:
        return None, set()
    return min(devidos), devidos


def texto_lembrete(licitacao: Licitacao, sessao_em: datetime, agora: datetime) -> str:
    esc = html.escape
    if sessao_em.date() == agora.date():
        dia = "hoje"
    elif sessao_em.date() == agora.date() + timedelta(days=1):
        dia = "amanhã"
    else:
        dia = f"em {sessao_em:%d/%m}"

    minutos = max(0, math.ceil((sessao_em - agora).total_seconds() / 60))
    if minutos < 60:
        faltam = f"{minutos} minuto{'s' if minutos != 1 else ''}"
    elif minutos < 24 * 60:
        horas = math.ceil(minutos / 60)
        faltam = f"{horas} hora{'s' if horas != 1 else ''}"
    else:
        dias = math.ceil(minutos / (24 * 60))
        faltam = f"{dias} dia{'s' if dias != 1 else ''}"

    objeto = licitacao.objeto
    if len(objeto) > 200:
        objeto = objeto[:197] + "..."
    linhas = [
        f"⏰ <b>Pregão {esc(dia)} às {esc(sessao_em.strftime('%H:%M'))}</b>"
        f" (faltam {esc(faltam)})",
        esc(objeto),
        f"🏛 {esc(licitacao.orgao or '-')}"
        f" ({esc(licitacao.municipio or '-')}/{esc(licitacao.uf or '-')})",
    ]
    for link, texto in (
        (licitacao.link_sistema, "Abrir no sistema da disputa"),
        (licitacao.link, "Abrir no PNCP"),
    ):
        if isinstance(link, str) and link.startswith(("https://", "http://")):
            linhas.append(f'🔗 <a href="{esc(link, quote=True)}">{texto}</a>')
    linhas.append("Confira o horário no sistema onde você disputa.")
    return "\n".join(linhas)


def _ler_enviados(valor: str) -> set[int]:
    enviados = set()
    for item in valor.split(","):
        try:
            enviados.add(int(item))
        except ValueError:
            continue
    return enviados


def enviar_lembretes(fabrica: sessionmaker) -> int:
    try:
        token = config_db.ler(fabrica, "telegram_token")
        chat_id = config_db.ler(fabrica, "telegram_chat_id")
        if not token or not chat_id:
            return 0
        offsets = offsets_configurados(fabrica)
        if not offsets:
            return 0

        agora = datetime.now()
        with fabrica() as sessao:
            ids = list(sessao.scalars(
                select(Participacao.id)
                .where(Participacao.sessao_em > agora)
                .order_by(Participacao.sessao_em)
            ))

        enviados_total = 0
        for participacao_id in ids:
            with fabrica() as sessao:
                participacao = sessao.get(Participacao, participacao_id)
                if not participacao or participacao.sessao_em <= agora:
                    continue
                licitacao = sessao.get(Licitacao, participacao.licitacao_id)
                if not licitacao:
                    continue
                sessao_em = participacao.sessao_em
                marcados = _ler_enviados(participacao.enviados)
                aviso, marcar = lembrete_devido(sessao_em, agora, offsets, marcados)
                if aviso is None:
                    continue
                texto = texto_lembrete(licitacao, sessao_em, agora)

            try:
                tg.enviar(token, int(chat_id), texto)
            except tg.TelegramError as erro:
                log.warning("envio de lembrete falhou: %s", type(erro).__name__)
                continue

            with fabrica() as sessao:
                atual = sessao.get(Participacao, participacao_id)
                if atual and atual.sessao_em == sessao_em:
                    unidos = _ler_enviados(atual.enviados) | marcar
                    atual.enviados = ",".join(
                        str(offset) for offset in sorted(unidos, reverse=True)
                    )
                    sessao.commit()
            enviados_total += 1
        return enviados_total
    except OperationalError as erro:
        log.warning("banco indisponível ao processar lembretes: %s", type(erro).__name__)
        return 0
