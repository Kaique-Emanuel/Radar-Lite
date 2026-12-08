"""Coleta do PNCP e gravação no banco."""
import logging
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.pncp import (
    PNCPError, PrazoEsgotado, buscar_propostas_abertas, buscar_publicacoes,
)
from app.core.texto import normalizar
from app.storage import config_db
from app.storage.models import Licitacao, Notificacao, Participacao

LOTE = 200                   # registros gravados por vez
JANELA_PROPOSTAS_DIAS = 180  # carga inicial: propostas que encerram até daqui a 180 dias
log = logging.getLogger(__name__)


def _data(valor: str | None) -> datetime | None:
    if not valor:
        return None
    try:
        return datetime.fromisoformat(valor)
    except ValueError:
        return None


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
    por_id = {r["id"]: r for r in registros}  # remove duplicados dentro do lote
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
                  uf: str | None = None) -> int:
    """Grava as contratações com propostas abertas. NÃO gera notificações."""
    data_final = (date.today() + timedelta(days=JANELA_PROPOSTAS_DIAS)).strftime("%Y%m%d")
    novos = 0
    ignoradas = _novas_ignoradas()
    for modalidade in modalidades:
        itens = buscar_propostas_abertas(modalidade, data_final, uf)
        novos += len(_gravar(
            fabrica, itens, ignorar_encerradas=True,
            visto_em=datetime(2000, 1, 1), ignoradas=ignoradas,
        ))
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


def coletar_novas(fabrica: sessionmaker, modalidades: list[int], uf: str | None = None,
                  limite_ate: float | None = None, ao_progresso=None) -> dict:
    """Coleta dias ainda não fechados, avançando apenas após concluir cada dia."""
    hoje = date.today()
    inicio = inicio_da_coleta(config_db.ler(fabrica, "coleta_ate"), hoje)
    novas = 0
    dias_tentados = 0
    completa = True
    ignoradas = _novas_ignoradas()

    for offset in range((hoje - inicio).days + 1):
        dia = inicio + timedelta(days=offset)
        dias_tentados += 1
        try:
            ao_pagina = (
                (lambda pagina, total: ao_progresso(dia, pagina, total))
                if ao_progresso else None
            )
            for modalidade in modalidades:
                itens = buscar_publicacoes(
                    modalidade, dia.strftime("%Y%m%d"), dia.strftime("%Y%m%d"),
                    uf, limite_ate, ao_pagina,
                )
                novas += len(_gravar(
                    fabrica, itens, ignorar_encerradas=True, ignoradas=ignoradas,
                ))
            if dia < hoje:
                config_db.gravar(fabrica, "coleta_ate", dia.isoformat())
        except (PrazoEsgotado, PNCPError) as erro:
            log.warning("coleta interrompida: %s", type(erro).__name__)
            completa = False
            break

    _log_ignoradas("ciclo de coleta", ignoradas)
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