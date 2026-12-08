"""Coleta do PNCP e gravação no banco."""
import json
import logging
import time
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.pncp import (
    PNCPError, PaginaPublicacao, PrazoEsgotado, abrir_publicacoes,
    buscar_propostas_abertas, buscar_publicacoes,
)
from app.core.progresso import Progresso, nome_modalidade
from app.core.texto import normalizar
from app.storage import config_db
from app.storage.models import Licitacao, Notificacao, Participacao

LOTE = 200                   # registros gravados por vez
JANELA_PROPOSTAS_DIAS = 180  # carga inicial: propostas que encerram até daqui a 180 dias
CARGA_PAUSAS_RETRY = (30, 60, 120, 300)
log = logging.getLogger(__name__)


class _TotalCargaAlterado(Exception):
    """O total de páginas mudou desde o ponto salvo; reinicia esta modalidade."""


def _data(valor: str | None) -> datetime | None:
    if not valor:
        return None
    try:
        instante = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None
    if instante.tzinfo is not None:
        instante = instante.astimezone().replace(tzinfo=None)
    return instante


def dias_desde(ultimo_fim: str | None, hoje: date | None = None, minimo: int = 1,
               maximo: int = 7, padrao: int = 2) -> int:
    """Inclui um dia de margem para publicações atrasadas e limita a janela."""
    hoje = hoje or date.today()
    if not ultimo_fim:
        return padrao
    try:
        fim = datetime.fromisoformat(ultimo_fim)
    except ValueError:
        return padrao
    dias = (hoje - fim.date()).days + 1
    return max(minimo, min(maximo, dias))


def inicio_da_coleta(coleta_ate: str | None, hoje: date) -> date:
    """Retoma no dia seguinte ao último dia fechado, limitado aos últimos sete dias."""
    if not coleta_ate:
        return hoje - timedelta(days=2)
    try:
        fechado = date.fromisoformat(coleta_ate)
    except ValueError:
        return hoje - timedelta(days=2)
    return min(hoje, max(fechado + timedelta(days=1), hoje - timedelta(days=7)))


def converter(item: dict) -> dict:
    """Traduz um registro do PNCP para os campos da nossa tabela."""
    orgao = item.get("orgaoEntidade") or {}
    unidade = item.get("unidadeOrgao") or {}
    objeto = item.get("objetoCompra") or ""
    cnpj, ano, seq = orgao.get("cnpj"), item.get("anoCompra"), item.get("sequencialCompra")
    link = f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}" if cnpj and ano and seq else None
    link_sistema = item.get("linkSistemaOrigem")
    if not isinstance(link_sistema, str) or not link_sistema.startswith(("https://", "http://")):
        link_sistema = None
    return {
        "id": item["numeroControlePNCP"],
        "objeto": objeto,
        "objeto_norm": normalizar(objeto),
        "orgao": orgao.get("razaoSocial"),
        "cnpj": cnpj,
        "uf": unidade.get("ufSigla"),
        "municipio": unidade.get("municipioNome"),
        "modalidade_id": item.get("modalidadeId"),
        "modalidade": item.get("modalidadeNome"),
        "valor_estimado": item.get("valorTotalEstimado"),
        "abertura": _data(item.get("dataAberturaProposta")),
        "encerramento": _data(item.get("dataEncerramentoProposta")),
        "publicado_em": _data(item.get("dataPublicacaoPncp")),
        "atualizado_em": _data(item.get("dataAtualizacaoGlobal")),
        "link": link,
        "link_sistema": link_sistema,
    }


def _salvar_lote(sessao: Session, registros: list[dict],
                 visto_em: datetime | None = None) -> list[str]:
    """Insere os registros novos e atualiza os existentes. Devolve os ids NOVOS."""
    por_id = {r["id"]: r for r in registros}
    existentes = {
        l.id: l for l in sessao.scalars(select(Licitacao).where(Licitacao.id.in_(por_id)))
    }
    novos = []
    for id_, dados in por_id.items():
        atual = existentes.get(id_)
        if atual:
            for campo, valor in dados.items():
                setattr(atual, campo, valor)
        else:
            sessao.add(Licitacao(**dados, visto_em=visto_em) if visto_em is not None
                       else Licitacao(**dados))
            novos.append(id_)
    sessao.commit()
    return novos


def _novas_ignoradas() -> dict[str, int]:
    return {"sem_encerramento": 0, "encerradas": 0}


def _log_ignoradas(contexto: str, ignoradas: dict[str, int]) -> None:
    total = sum(ignoradas.values())
    log.info(
        "%s: %d licitações ignoradas (sem data de encerramento: %d; já encerradas: %d)",
        contexto, total, ignoradas["sem_encerramento"], ignoradas["encerradas"],
    )


def _gravar(fabrica: sessionmaker, itens, ignorar_encerradas: bool = False,
            visto_em=None, ignoradas: dict[str, int] | None = None) -> list[str]:
    agora = datetime.now()
    acumulado = ignoradas if ignoradas is not None else _novas_ignoradas()
    novos, lote = [], []
    with fabrica() as sessao:
        for item in itens:
            dados = converter(item)
            if ignorar_encerradas:
                if dados["encerramento"] is None:
                    acumulado["sem_encerramento"] += 1
                    continue
                if dados["encerramento"] < agora:
                    acumulado["encerradas"] += 1
                    continue
            lote.append(dados)
            if len(lote) >= LOTE:
                novos += _salvar_lote(sessao, lote, visto_em=visto_em)
                lote = []
        if lote:
            novos += _salvar_lote(sessao, lote, visto_em=visto_em)
    if ignoradas is None:
        _log_ignoradas("coleta", acumulado)
    return novos


def carga_inicial(fabrica: sessionmaker, modalidades: list[int],
                  uf: str | None = None,
                  progresso: Progresso | None = None) -> int:
    """Grava as contratações com propostas abertas. NÃO gera notificações."""
    data_final = (date.today() + timedelta(days=JANELA_PROPOSTAS_DIAS)).strftime("%Y%m%d")
    novos = 0
    ignoradas = _novas_ignoradas()
    for modalidade in modalidades:
        unidade_id = f"carga:{modalidade}"
        if progresso:
            progresso.ativar(unidade_id)
        ponto = _ler_ponto_carga(fabrica, modalidade, uf)
        pagina_inicial = max(1, ponto["pagina"] - 1) if ponto else 1
        if ponto:
            log.info(
                "retomando carga de propostas abertas: modalidade=%s uf=%s "
                "página=%d/%d",
                nome_modalidade(modalidade) or modalidade, uf or "Todos",
                pagina_inicial, ponto["total"],
            )
        else:
            log.info(
                "carga iniciada: modalidade=%s uf=%s propostas abertas",
                nome_modalidade(modalidade) or modalidade, uf or "Todos",
            )

        retries = 0
        reinicios_total = 0
        while True:
            validou_total = ponto is None
            total_esperado = ponto["total"] if ponto else None

            def ao_pagina(pagina, total, itens_pagina, duracao):
                nonlocal novos, ponto, total_esperado, validou_total
                if not validou_total:
                    validou_total = True
                    if total_esperado is not None and total != total_esperado:
                        raise _TotalCargaAlterado
                elif total_esperado is None:
                    total_esperado = total
                elif total != total_esperado:
                    raise _TotalCargaAlterado
                novos += len(_gravar(
                    fabrica, itens_pagina, ignorar_encerradas=True,
                    visto_em=datetime(2000, 1, 1), ignoradas=ignoradas,
                ))
                pagina_salva = max(
                    pagina,
                    ponto["pagina"]
                    if ponto and ponto["total"] == total else 0,
                )
                ponto = {"pagina": pagina_salva, "total": total}
                _gravar_ponto_carga(fabrica, modalidade, uf, ponto)
                if progresso:
                    progresso.registrar_pagina(
                        unidade_id, pagina, total, len(itens_pagina),
                        _contar_gravaveis(itens_pagina), duracao,
                    )

            try:
                paginas = buscar_propostas_abertas(
                    modalidade, data_final, uf, ao_pagina=ao_pagina,
                    pagina_inicial=pagina_inicial,
                )
                for _ in paginas:
                    pass
                _gravar_ponto_carga(fabrica, modalidade, uf, None)
                break
            except _TotalCargaAlterado:
                reinicios_total += 1
                if reinicios_total > 3:
                    raise PNCPError(
                        "A quantidade de páginas mudou repetidamente durante a carga."
                    )
                log.warning(
                    "total mudou; reiniciando modalidade: modalidade=%s uf=%s",
                    nome_modalidade(modalidade) or modalidade, uf or "Todos",
                )
                _gravar_ponto_carga(fabrica, modalidade, uf, None)
                ponto = None
                pagina_inicial = 1
                retries = 0
            except PNCPError:
                if retries >= len(CARGA_PAUSAS_RETRY):
                    raise
                espera = CARGA_PAUSAS_RETRY[retries]
                retries += 1
                ultimo_ponto = _ler_ponto_carga(fabrica, modalidade, uf)
                log.warning(
                    "falha na carga de propostas abertas: modalidade=%s uf=%s "
                    "retomada_na_pagina=%d total=%d tentativa=%d/%d; "
                    "nova tentativa em %ds",
                    nome_modalidade(modalidade) or modalidade, uf or "Todos",
                    max(1, ultimo_ponto["pagina"]) if ultimo_ponto else 1,
                    ultimo_ponto["total"] if ultimo_ponto else 0,
                    retries, len(CARGA_PAUSAS_RETRY), espera,
                )
                time.sleep(espera)
                ponto = ultimo_ponto
                pagina_inicial = max(1, ponto["pagina"]) if ponto else 1
        log.info(
            "carga concluída para modalidade=%s uf=%s propostas abertas",
            nome_modalidade(modalidade) or modalidade, uf or "Todos",
        )
    _log_ignoradas("carga inicial", ignoradas)
    return novos


def coleta_incremental(fabrica: sessionmaker, modalidade: int, uf: str | None = None,
                       dias: int = 1) -> list[str]:
    """Busca as publicações recentes e devolve os ids NOVOS ainda em aberto."""
    hoje = date.today()
    inicio = (hoje - timedelta(days=dias)).strftime("%Y%m%d")
    itens = buscar_publicacoes(modalidade, inicio, hoje.strftime("%Y%m%d"), uf)
    ignoradas = _novas_ignoradas()
    novos = _gravar(fabrica, itens, ignorar_encerradas=True, ignoradas=ignoradas)
    _log_ignoradas("coleta incremental", ignoradas)
    return novos


def _uf_chave(uf: str | None) -> str:
    return uf or "TODOS"


def _chave(modalidade: int, uf: str | None, tipo: str) -> str:
    return f"coleta_{tipo}_{modalidade}_{_uf_chave(uf)}"


def _ler_estado(fabrica: sessionmaker, chave: str) -> dict | None:
    valor = config_db.ler(fabrica, chave)
    if not valor:
        return None
    try:
        estado = json.loads(valor)
    except (TypeError, ValueError):
        log.warning("estado de coleta inválido em %s; será reiniciado", chave)
        return None
    return estado if isinstance(estado, dict) else None


def _gravar_estado(fabrica: sessionmaker, chave: str, estado: dict | None) -> None:
    config_db.gravar(fabrica, chave, json.dumps(estado) if estado is not None else None)


def _chave_ponto_carga(modalidade: int, uf: str | None) -> str:
    return f"carga_ponto_{modalidade}_{_uf_chave(uf)}"


def _ler_ponto_carga(
    fabrica: sessionmaker, modalidade: int, uf: str | None,
) -> dict | None:
    chave = _chave_ponto_carga(modalidade, uf)
    valor = config_db.ler(fabrica, chave)
    if not valor:
        return None
    try:
        ponto = json.loads(valor)
        pagina = int(ponto["pagina"])
        total = int(ponto["total"])
    except (TypeError, ValueError, KeyError, json.JSONDecodeError):
        log.warning("ponto de retomada inválido em %s; será reiniciado", chave)
        return None
    if pagina < 1 or total < 0:
        log.warning("ponto de retomada inválido em %s; será reiniciado", chave)
        return None
    return {"pagina": pagina, "total": total}


def _gravar_ponto_carga(
    fabrica: sessionmaker,
    modalidade: int,
    uf: str | None,
    ponto: dict | None,
) -> None:
    _gravar_estado(fabrica, _chave_ponto_carga(modalidade, uf), ponto)


def _ler_cursor(fabrica: sessionmaker, modalidade: int, uf: str | None,
                dia: date) -> datetime | None:
    chave_cursor = _chave(modalidade, uf, "cursor")
    chave_dia = _chave(modalidade, uf, "cursor_dia")
    if config_db.ler(fabrica, chave_dia) != dia.isoformat():
        config_db.gravar(fabrica, chave_cursor, None)
        config_db.gravar(fabrica, chave_dia, dia.isoformat())
        return None
    return _data(config_db.ler(fabrica, chave_cursor))


def _atualizar_cursor(fabrica: sessionmaker, modalidade: int, uf: str | None,
                      dia: date, itens: list[dict]) -> None:
    """Avança o cursor com qualquer publicação recebida, mesmo descartada no banco."""
    chave_cursor = _chave(modalidade, uf, "cursor")
    atual = _ler_cursor(fabrica, modalidade, uf, dia)
    publicacoes = [
        instante for item in itens
        if (instante := _data(item.get("dataPublicacaoPncp"))) is not None
    ]
    if publicacoes:
        maximo = max(publicacoes)
        if atual is None or maximo > atual:
            config_db.gravar(fabrica, chave_cursor, maximo.isoformat())


def _datas_pagina(pagina: PaginaPublicacao) -> list[datetime] | None:
    valores = [_data(item.get("dataPublicacaoPncp")) for item in pagina.itens]
    return None if any(valor is None for valor in valores) else valores


def _pagina_crescente(pagina: PaginaPublicacao) -> bool:
    datas = _datas_pagina(pagina)
    return datas is not None and all(a <= b for a, b in zip(datas, datas[1:]))


def _resumo_contadores() -> dict[str, int]:
    return {"paginas": 0, "itens": 0, "gravados": 0, "ignorados": 0, "novas": 0}


def _receber_pagina(
    pagina: PaginaPublicacao,
    dia: date,
    modalidade: int,
    uf: str | None,
    fabrica: sessionmaker,
    contadores: dict[str, int],
    ao_progresso,
    atualizar_cursor: bool,
    unidade_id: str | None = None,
    progresso: Progresso | None = None,
) -> None:
    contadores["paginas"] += 1
    contadores["itens"] += len(pagina.itens)
    if atualizar_cursor:
        _atualizar_cursor(fabrica, modalidade, uf, dia, pagina.itens)
    if progresso and unidade_id:
        progresso.descobrir_total(unidade_id, pagina.total, pagina.numero)
    if ao_progresso:
        ao_progresso(dia, pagina.numero, pagina.total)


def _contar_gravaveis(itens: list[dict]) -> int:
    agora = datetime.now()
    ids = {
        item.get("numeroControlePNCP")
        for item in itens
        if (
            (fim := _data(item.get("dataEncerramentoProposta"))) is not None
            and fim >= agora
        )
    }
    return len(ids)


def _processar_pagina(
    fabrica: sessionmaker,
    pagina: PaginaPublicacao,
    contadores: dict[str, int],
    ignoradas: dict[str, int],
    visto_em: datetime | None = None,
    progresso: Progresso | None = None,
    unidade_id: str | None = None,
) -> int:
    antes = sum(ignoradas.values())
    gravadas = _contar_gravaveis(pagina.itens)
    contadores["gravados"] += gravadas
    novos = _gravar(
        fabrica, pagina.itens, ignorar_encerradas=True,
        visto_em=visto_em, ignoradas=ignoradas,
    )
    contadores["ignorados"] += sum(ignoradas.values()) - antes
    contadores["novas"] += len(novos)
    if progresso and unidade_id:
        progresso.registrar_pagina(
            unidade_id, pagina.numero, pagina.total, len(pagina.itens),
            gravadas, pagina.duracao_segundos,
        )
    return len(novos)


def _unidade_coleta(dia: date, modalidade: int) -> str:
    return f"coleta:{dia.isoformat()}:{modalidade}"


def _registrar_resumo(modalidade: int, uf: str | None, dia: date, modo: str,
                      contadores: dict[str, int]) -> None:
    log.info(
        "coleta PNCP: modalidade=%s uf=%s dia=%s modo=%s páginas=%d "
        "itens=%d gravados=%d ignorados=%d",
        modalidade, uf or "Todos", dia.isoformat(), modo,
        contadores["paginas"], contadores["itens"],
        contadores["gravados"], contadores["ignorados"],
    )


def _coletar_dia_fechado(
    fabrica: sessionmaker,
    modalidade: int,
    uf: str | None,
    dia: date,
    limite_ate: float | None,
    ao_progresso=None,
    progresso: Progresso | None = None,
) -> int:
    """Reconcilia integralmente um dia encerrado, retomando após a última página."""
    chave = _chave(modalidade, uf, "recuperacao")
    estado = _ler_estado(fabrica, chave) or {}
    if estado.get("dia") == dia.isoformat() and estado.get("feito"):
        return 0
    modo = "recuperação" if estado.get("dia") == dia.isoformat() else "completa"
    contadores = _resumo_contadores()
    ignoradas = _novas_ignoradas()
    unidade_id = _unidade_coleta(dia, modalidade)
    if progresso:
        progresso.ativar(unidade_id)
    try:
        with abrir_publicacoes(modalidade, dia.strftime("%Y%m%d"), uf, limite_ate) as leitor:
            primeira = leitor.buscar(1)
            _receber_pagina(
                primeira, dia, modalidade, uf, fabrica, contadores,
                ao_progresso, atualizar_cursor=False,
                unidade_id=unidade_id, progresso=progresso,
            )
            total = primeira.total
            mesma_varredura = (
                estado.get("dia") == dia.isoformat()
                and estado.get("total") == total
            )
            ultima = int(estado.get("pagina", 0)) if mesma_varredura else 0
            proxima = ultima + 1
            cache = {1: primeira}
            reinicios = 0

            if total == 0:
                _gravar_estado(fabrica, chave, {
                    "dia": dia.isoformat(), "pagina": 0, "total": 0, "feito": True,
                })
                return 0

            while proxima <= total:
                pagina = cache.pop(proxima, None) or leitor.buscar(proxima)
                if proxima != 1:
                    _receber_pagina(
                        pagina, dia, modalidade, uf, fabrica, contadores,
                        ao_progresso, atualizar_cursor=False,
                        unidade_id=unidade_id, progresso=progresso,
                    )
                if pagina.total != total:
                    reinicios += 1
                    if reinicios > 3:
                        raise PNCPError(
                            "A quantidade de páginas mudou repetidamente durante a recuperação."
                        )
                    log.info(
                        "total de páginas mudou; reiniciando recuperação: "
                        "modalidade=%s uf=%s dia=%s",
                        modalidade, uf or "Todos", dia.isoformat(),
                    )
                    total = pagina.total
                    proxima = 1
                    ultima = 0
                    cache = {}
                    _gravar_estado(fabrica, chave, {
                        "dia": dia.isoformat(), "pagina": 0,
                        "total": total, "feito": False,
                    })
                    continue

                _processar_pagina(
                    fabrica, pagina, contadores, ignoradas,
                    visto_em=None,
                    progresso=progresso, unidade_id=unidade_id,
                )
                ultima = proxima
                _gravar_estado(fabrica, chave, {
                    "dia": dia.isoformat(), "pagina": ultima,
                    "total": total, "feito": False,
                })
                proxima += 1

            _gravar_estado(fabrica, chave, {
                "dia": dia.isoformat(), "pagina": total,
                "total": total, "feito": True,
            })
    finally:
        _registrar_resumo(modalidade, uf, dia, modo, contadores)
    return contadores["novas"]


def _varrer_dia_atual_completo(
    fabrica: sessionmaker,
    leitor,
    primeira: PaginaPublicacao,
    modalidade: int,
    uf: str | None,
    dia: date,
    total: int,
    contadores: dict[str, int],
    ignoradas: dict[str, int],
    ao_progresso,
    limite_ate: float | None,
    progresso: Progresso | None,
    unidade_id: str,
    iniciar_pagina: int = 1,
) -> None:
    """Fallback seguro para uma varredura completa do dia atual."""
    chave = _chave(modalidade, uf, "incremental")
    _gravar_estado(fabrica, chave, {
        "dia": dia.isoformat(), "modo": "completa",
        "proxima": iniciar_pagina, "total": total, "fronteira": None,
    })
    pagina_numero = 1 if iniciar_pagina <= 1 else iniciar_pagina
    pagina_cache = {1: primeira} if primeira.total == total else {}
    if pagina_numero > 1:
        _processar_pagina(
            fabrica, primeira, contadores, ignoradas,
            progresso=progresso, unidade_id=unidade_id,
        )
    reinicios = 0
    while pagina_numero <= total:
        if limite_ate is not None and time.monotonic() >= limite_ate:
            raise PrazoEsgotado
        em_cache = pagina_numero in pagina_cache
        pagina = pagina_cache.pop(pagina_numero, None) or leitor.buscar(pagina_numero)
        if not em_cache:
            _receber_pagina(
                pagina, dia, modalidade, uf, fabrica, contadores,
                ao_progresso, atualizar_cursor=True,
                unidade_id=unidade_id, progresso=progresso,
            )
        if pagina.total != total:
            reinicios += 1
            if reinicios > 3:
                raise PNCPError("A quantidade de páginas do PNCP mudou repetidamente.")
            total = pagina.total
            pagina_numero = 1
            pagina_cache = {}
            _gravar_estado(fabrica, chave, {
                "dia": dia.isoformat(), "modo": "completa",
                "proxima": 1, "total": total, "fronteira": None,
            })
            continue
        _processar_pagina(
            fabrica, pagina, contadores, ignoradas,
            progresso=progresso, unidade_id=unidade_id,
        )
        pagina_numero += 1
        _gravar_estado(fabrica, chave, {
            "dia": dia.isoformat(), "modo": "completa",
            "proxima": pagina_numero, "total": total, "fronteira": None,
        })
    _gravar_estado(fabrica, chave, None)


def _coletar_dia_atual(
    fabrica: sessionmaker,
    modalidade: int,
    uf: str | None,
    dia: date,
    limite_ate: float | None,
    ao_progresso=None,
    progresso: Progresso | None = None,
) -> int:
    """Varre o dia atual de trás para frente, parando com sobreposição segura."""
    contadores = _resumo_contadores()
    ignoradas = _novas_ignoradas()
    chave = _chave(modalidade, uf, "incremental")
    unidade_id = _unidade_coleta(dia, modalidade)
    if progresso:
        progresso.ativar(unidade_id)
    estado = _ler_estado(fabrica, chave) or {}
    modo_config = config_db.ler(fabrica, "coleta_modo", "incremental")
    modo = "completa"

    def varrer_completo(total: int, iniciar_pagina: int = 1) -> None:
        _varrer_dia_atual_completo(
            fabrica, leitor, primeira, modalidade, uf, dia, total,
            contadores, ignoradas, ao_progresso, limite_ate,
            progresso, unidade_id, iniciar_pagina,
        )

    try:
        with abrir_publicacoes(modalidade, dia.strftime("%Y%m%d"), uf, limite_ate) as leitor:
            cursor_anterior = _ler_cursor(fabrica, modalidade, uf, dia)
            mesmo_dia_estado = estado.get("dia") == dia.isoformat()
            if (
                cursor_anterior is not None
                and modo_config != "completa"
                and not mesmo_dia_estado
            ):
                estado = {
                    "dia": dia.isoformat(),
                    "modo": "incremental",
                    "proxima": 1,
                    "total": None,
                    "fronteira": cursor_anterior.isoformat(),
                    "preflight": True,
                }
                _gravar_estado(fabrica, chave, estado)
            primeira = leitor.buscar(1)
            _receber_pagina(
                primeira, dia, modalidade, uf, fabrica, contadores,
                ao_progresso, atualizar_cursor=True,
                unidade_id=unidade_id, progresso=progresso,
            )
            total = primeira.total
            if total == 0:
                _gravar_estado(fabrica, chave, None)
                return 0

            cursor_atual = cursor_anterior
            mesma_varredura = estado.get("dia") == dia.isoformat()
            total_igual = mesma_varredura and estado.get("total") == total
            total_mudou = (
                mesma_varredura
                and estado.get("total") is not None
                and estado.get("total") != total
            )
            retomando_completa = mesma_varredura and estado.get("modo") == "completa"
            fronteira = (
                _data(estado.get("fronteira"))
                if mesma_varredura and estado.get("fronteira") else cursor_atual
            )
            cache = {1: primeira}

            if modo_config == "completa":
                modo = "completa"
                varrer_completo(total)
                return contadores["novas"]

            if retomando_completa:
                modo = "completa"
                varrer_completo(
                    total,
                    int(estado.get("proxima", 1)) if total_igual else 1,
                )
                return contadores["novas"]

            if total_mudou:
                log.warning(
                    "total de páginas mudou entre ciclos; varredura completa: "
                    "modalidade=%s uf=%s dia=%s",
                    modalidade, uf or "Todos", dia.isoformat(),
                )
                modo = "completa"
                varrer_completo(total)
                return contadores["novas"]

            if cursor_atual is None and not (total_igual and estado.get("modo") == "incremental"):
                modo = "completa"
                varrer_completo(total)
                return contadores["novas"]

            if modo_config != "completa":
                _gravar_estado(fabrica, chave, {
                    "dia": dia.isoformat(), "modo": "incremental",
                    "proxima": int(estado.get("proxima", total))
                    if total_igual else total,
                    "total": total,
                    "fronteira": fronteira.isoformat() if fronteira else None,
                })

            ultima = cache[1]
            if total > 1:
                ultima = leitor.buscar(total)
                _receber_pagina(
                    ultima, dia, modalidade, uf, fabrica, contadores,
                    ao_progresso, atualizar_cursor=True,
                    unidade_id=unidade_id, progresso=progresso,
                )
                cache[total] = ultima
                if ultima.total != total:
                    log.warning(
                        "total de páginas mudou durante a coleta; varredura completa: "
                        "modalidade=%s uf=%s dia=%s de=%d para=%d",
                        modalidade, uf or "Todos", dia.isoformat(), total, ultima.total,
                    )
                    modo = "completa"
                    varrer_completo(ultima.total)
                    return contadores["novas"]

            datas_inicio = _datas_pagina(primeira)
            datas_fim = _datas_pagina(ultima)
            ordem_ok = (
                _pagina_crescente(primeira)
                and _pagina_crescente(ultima)
                and datas_inicio is not None
                and datas_fim is not None
                and (
                    not datas_inicio or not datas_fim
                    or datas_inicio[-1] <= datas_fim[0]
                )
            )
            maximo_extremos = max(
                max(datas_inicio or [], default=datetime.min),
                max(datas_fim or [], default=datetime.min),
            )
            cursor_adiantado = (
                cursor_atual is not None and cursor_atual > maximo_extremos
            )
            if not ordem_ok or cursor_adiantado:
                log.warning(
                    "ordenação PNCP não confiável; varredura completa: "
                    "modalidade=%s uf=%s dia=%s ordem_ok=%s cursor_adiantado=%s",
                    modalidade, uf or "Todos", dia.isoformat(),
                    ordem_ok, cursor_adiantado,
                )
                modo = "completa"
                varrer_completo(total)
                return contadores["novas"]

            modo = "incremental"
            fronteira = _data(estado.get("fronteira")) if total_igual else cursor_atual
            if fronteira is None:
                modo = "completa"
                varrer_completo(total)
                return contadores["novas"]

            proxima = int(estado.get("proxima", total)) if total_igual else total
            pagina_superior = ultima
            if proxima > total:
                proxima = total
            if proxima < total:
                _processar_pagina(
                    fabrica, ultima, contadores, ignoradas,
                    progresso=progresso, unidade_id=unidade_id,
                )
            _gravar_estado(fabrica, chave, {
                "dia": dia.isoformat(), "modo": "incremental",
                "proxima": proxima, "total": total,
                "fronteira": fronteira.isoformat(),
            })

            pagina_numero = proxima
            parou_na_fronteira = False
            while pagina_numero >= 2:
                em_cache = pagina_numero in cache
                pagina = cache.pop(pagina_numero, None) or leitor.buscar(pagina_numero)
                if not em_cache:
                    _receber_pagina(
                        pagina, dia, modalidade, uf, fabrica, contadores,
                        ao_progresso, atualizar_cursor=True,
                        unidade_id=unidade_id, progresso=progresso,
                    )
                if pagina.total != total:
                    log.warning(
                        "total de páginas mudou durante a coleta; varredura completa: "
                        "modalidade=%s uf=%s dia=%s de=%d para=%d",
                        modalidade, uf or "Todos", dia.isoformat(), total, pagina.total,
                    )
                    modo = "completa"
                    varrer_completo(pagina.total)
                    return contadores["novas"]
                datas = _datas_pagina(pagina)
                datas_superiores = _datas_pagina(pagina_superior)
                fronteira_ok = (
                    pagina_numero == total
                    or (
                        datas is not None and datas_superiores is not None
                        and (
                            not datas or not datas_superiores
                            or datas[-1] <= datas_superiores[0]
                        )
                    )
                )
                if not _pagina_crescente(pagina) or not fronteira_ok:
                    log.warning(
                        "ordenação PNCP divergiu; varredura completa: "
                        "modalidade=%s uf=%s dia=%s pagina=%d",
                        modalidade, uf or "Todos", dia.isoformat(), pagina_numero,
                    )
                    modo = "completa"
                    varrer_completo(total)
                    return contadores["novas"]

                _processar_pagina(
                    fabrica, pagina, contadores, ignoradas,
                    progresso=progresso, unidade_id=unidade_id,
                )
                _gravar_estado(fabrica, chave, {
                    "dia": dia.isoformat(), "modo": "incremental",
                    "proxima": pagina_numero - 1, "total": total,
                    "fronteira": fronteira.isoformat(),
                })
                pagina_antiga = min(datas or [], default=None)
                if pagina_antiga is not None and pagina_antiga <= fronteira:
                    parou_na_fronteira = True
                    break
                pagina_superior = pagina
                pagina_numero -= 1

            if not parou_na_fronteira:
                _processar_pagina(
                    fabrica, primeira, contadores, ignoradas,
                    progresso=progresso, unidade_id=unidade_id,
                )
            _gravar_estado(fabrica, chave, None)
    finally:
        _registrar_resumo(modalidade, uf, dia, modo, contadores)
    return contadores["novas"]


def coletar_novas(fabrica: sessionmaker, modalidades: list[int], uf: str | None = None,
                  limite_ate: float | None = None, ao_progresso=None,
                  progresso: Progresso | None = None) -> dict:
    """Coleta dias encerrados integralmente e o dia atual com parada incremental."""
    hoje = date.today()
    inicio = inicio_da_coleta(config_db.ler(fabrica, "coleta_ate"), hoje)
    novas = 0
    dias_tentados = 0
    completa = True
    dias = [inicio + timedelta(days=offset) for offset in range((hoje - inicio).days + 1)]
    if progresso:
        progresso.definir_unidades([
            {
                "id": _unidade_coleta(dia, modalidade),
                "etapa": "recuperacao" if dia < hoje else "coletando",
                "modalidade_id": modalidade,
                "modalidade": nome_modalidade(modalidade),
                "dia": dia.strftime("%d/%m") if dia < hoje else "hoje",
            }
            for dia in dias
            for modalidade in modalidades
        ])

    for dia in dias:
        dias_tentados += 1
        for modalidade in modalidades:
            try:
                if dia < hoje:
                    novas += _coletar_dia_fechado(
                        fabrica, modalidade, uf, dia, limite_ate, ao_progresso,
                        progresso,
                    )
                else:
                    novas += _coletar_dia_atual(
                        fabrica, modalidade, uf, dia, limite_ate, ao_progresso,
                        progresso,
                    )
            except (PrazoEsgotado, PNCPError) as erro:
                log.warning(
                    "coleta interrompida: modalidade=%s uf=%s dia=%s erro=%s",
                    modalidade, uf or "Todos", dia.isoformat(), type(erro).__name__,
                )
                completa = False
                break
        if not completa:
            break
        if dia < hoje:
            config_db.gravar(fabrica, "coleta_ate", dia.isoformat())

    return {"novas": novas, "completa": completa, "dias": dias_tentados}


def limpar_encerradas(fabrica: sessionmaker) -> int:
    """Apaga participações antigas e licitações encerradas sem registros associados."""
    with fabrica() as sessao:
        sessao.execute(
            delete(Participacao).where(
                Participacao.sessao_em < datetime.now() - timedelta(days=7),
            )
        )
        ja_notificadas = select(Notificacao.licitacao_id)
        participando = select(Participacao.licitacao_id)
        resultado = sessao.execute(
            delete(Licitacao).where(
                Licitacao.encerramento < datetime.now(),
                Licitacao.id.not_in(ja_notificadas),
                Licitacao.id.not_in(participando),
            )
        )
        sessao.commit()
        return resultado.rowcount
