"""Um ciclo completo: coletar, limpar, casar interesses e avisar no Telegram."""
import json
import logging
import threading
import time
from datetime import datetime

from sqlalchemy.orm import sessionmaker

from app.core.coleta import carga_inicial, coletar_novas, limpar_encerradas
from app.core.matcher import avisos_pendentes, marcar_notificada
from app.core.modalidades import MODALIDADES, ler_modalidades
from app.core.progresso import PROGRESSO
from app.core.telegram import TelegramError, enviar, formatar_aviso
from app.storage import config_db
from app.storage.models import Interesse, Licitacao

log = logging.getLogger(__name__)
PAUSA_ENVIO = 1.1  # o Telegram recomenda no máximo ~1 mensagem por segundo por conversa
LIMITE_AVISOS = 15
PRAZO_COLETA = 480
TRAVA = threading.Lock()


def _enviar(fabrica: sessionmaker, token: str | None, chat_id: str | None,
            limite: int) -> tuple[int, bool, int]:
    pend = avisos_pendentes(fabrica)
    if not token or not chat_id:
        if pend:
            log.warning("%d avisos pendentes, mas o Telegram não está configurado", len(pend))
        return 0, False, len(pend)

    enviados = 0
    falhou = False
    for lic_id, int_id in pend[:limite]:
        with fabrica() as sessao:
            texto = formatar_aviso(sessao.get(Licitacao, lic_id), sessao.get(Interesse, int_id))
        try:
            enviar(token, int(chat_id), texto)
        except TelegramError:
            log.warning("envio falhou; os avisos serão tentados na próxima rodada")
            falhou = True
            break
        marcar_notificada(fabrica, lic_id, int_id)
        enviados += 1
        time.sleep(PAUSA_ENVIO)

    return enviados, falhou, len(pend) - enviados


def _ciclo(fabrica: sessionmaker) -> dict:
    modalidades = ler_modalidades(fabrica)
    uf = config_db.ler(fabrica, "uf") or None
    token = config_db.ler(fabrica, "telegram_token")
    chat_id = config_db.ler(fabrica, "telegram_chat_id")

    PROGRESSO.mudar_etapa("enviando")
    enviados, falha_telegram, restantes = _enviar(
        fabrica, token, chat_id, LIMITE_AVISOS,
    )

    PROGRESSO.mudar_etapa("coletando")
    coleta = coletar_novas(
        fabrica, modalidades, uf, limite_ate=time.monotonic() + PRAZO_COLETA,
        progresso=PROGRESSO,
    )
    removidas = limpar_encerradas(fabrica)
    cota = LIMITE_AVISOS - enviados
    if cota and not falha_telegram:
        PROGRESSO.mudar_etapa("enviando")
        novos_enviados, nova_falha, restantes = _enviar(
            fabrica, token, chat_id, cota,
        )
        enviados += novos_enviados
        falha_telegram = falha_telegram or nova_falha

    restantes = len(avisos_pendentes(fabrica))
    return {
        "novas": coleta["novas"],
        "removidas": removidas,
        "enviados": enviados,
        "restantes": restantes,
        "falha_telegram": falha_telegram,
        "coleta_completa": coleta["completa"],
    }


def executar_ciclo(fabrica: sessionmaker) -> dict:
    if not TRAVA.acquire(blocking=False):
        log.info("outra operação em andamento; ciclo adiado")
        return {"adiado": True}
    PROGRESSO.iniciar("enviando")
    try:
        config_db.gravar(fabrica, "ciclo_estado", "rodando")
        config_db.gravar(fabrica, "ciclo_inicio", datetime.now().isoformat())
        config_db.gravar(fabrica, "ciclo_erro", None)
        try:
            resumo = _ciclo(fabrica)
            config_db.gravar(fabrica, "ciclo_fim", datetime.now().isoformat())
            config_db.gravar(fabrica, "ciclo_resumo", json.dumps(resumo))
            return resumo
        except Exception as erro:
            config_db.gravar(fabrica, "ciclo_erro", type(erro).__name__)
            log.exception("ciclo falhou")
            raise
    finally:
        try:
            PROGRESSO.limpar()
            config_db.gravar(fabrica, "ciclo_estado", "ocioso")
        finally:
            TRAVA.release()


def carregar_base(fabrica: sessionmaker) -> bool | None:
    if not TRAVA.acquire(blocking=False):
        log.info("carga inicial adiada: outra operação está em andamento")
        return None
    PROGRESSO.iniciar("carga")
    try:
        try:
            config_db.gravar(fabrica, "carga_status", "rodando")
            config_db.gravar(fabrica, "carga_erro", None)
            modalidades = ler_modalidades(fabrica)
            modalidades_carregadas = config_db.ler(fabrica, "carga_modalidades")
            uf = config_db.ler(fabrica, "uf")
            uf_carga = config_db.ler(fabrica, "carga_uf")
            mesma_uf = uf_carga is None or uf_carga == (uf or "")
            if not mesma_uf:
                carregadas = []
            elif modalidades_carregadas:
                carregadas = ler_modalidades(fabrica, modalidades_carregadas)
            elif config_db.ler(fabrica, "carga_feita") == "1":
                carregadas = ler_modalidades(
                    fabrica, config_db.ler(fabrica, "modalidade", "6"),
                )
            else:
                carregadas = []
            faltantes = [modalidade for modalidade in modalidades
                         if modalidade not in carregadas]
            PROGRESSO.definir_unidades([
                {
                    "id": f"carga:{modalidade}",
                    "etapa": "carga",
                    "modalidade_id": modalidade,
                    "modalidade": (
                        MODALIDADES.get(str(modalidade), str(modalidade))
                    ),
                    "dia": None,
                }
                for modalidade in faltantes
            ])
            for modalidade in faltantes:
                carga_inicial(
                    fabrica, [modalidade], uf or None, progresso=PROGRESSO,
                )
                carregadas.append(modalidade)
                config_db.gravar(
                    fabrica, "carga_modalidades",
                    ",".join(str(item) for item in carregadas),
                )
                config_db.gravar(fabrica, "carga_uf", uf or "")
            config_db.gravar(
                fabrica, "carga_modalidades",
                ",".join(str(modalidade) for modalidade in carregadas),
            )
            config_db.gravar(fabrica, "carga_uf", uf or "")
            config_db.gravar(fabrica, "carga_feita", "1")
            config_db.gravar(fabrica, "carga_status", "ok")
            config_db.gravar(fabrica, "carga_erro", None)
            return True
        except Exception as erro:
            causa = f"{type(erro).__name__}: {erro}"[:240]
            config_db.gravar(fabrica, "carga_erro", causa)
            config_db.gravar(fabrica, "carga_status", "erro")
            log.exception("carga inicial de licitações falhou: %s", causa)
            return False
    finally:
        try:
            PROGRESSO.limpar()
        finally:
            TRAVA.release()