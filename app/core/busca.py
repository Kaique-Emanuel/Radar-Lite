"""Cálculo e remoção das licitações fora da busca configurada."""
from collections import defaultdict

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from app.storage.models import Licitacao, Notificacao, Participacao


def _fora_da_busca(modalidades: list[int], uf: str | None):
    condicoes = [
        or_(
            Licitacao.modalidade_id.is_(None),
            Licitacao.modalidade_id.not_in(modalidades),
        ),
    ]
    if uf:
        condicoes.append(
            or_(Licitacao.uf.is_(None), Licitacao.uf != uf),
        )
    return or_(*condicoes)


def _participando():
    return exists(
        select(Participacao.id).where(Participacao.licitacao_id == Licitacao.id),
    )


def resumo_descarte(sessao: Session, modalidades: list[int], uf: str | None) -> dict:
    """Conta candidatas e participações preservadas, agrupadas por modalidade e UF."""
    participando = _participando()
    consulta = (
        select(
            Licitacao.modalidade,
            Licitacao.modalidade_id,
            Licitacao.uf,
            participando.label("preservada"),
            func.count().label("quantidade"),
        )
        .where(_fora_da_busca(modalidades, uf))
        .group_by(
            Licitacao.modalidade,
            Licitacao.modalidade_id,
            Licitacao.uf,
            participando,
        )
    )

    por_modalidade = defaultdict(lambda: {"apagar": 0, "preservadas": 0})
    por_uf = defaultdict(lambda: {"apagar": 0, "preservadas": 0})
    for nome, modalidade_id, uf_licitacao, preservada, quantidade in sessao.execute(consulta):
        nome = nome or (
            f"Modalidade {modalidade_id}" if modalidade_id is not None
            else "Modalidade desconhecida"
        )
        grupo = "preservadas" if preservada else "apagar"
        por_modalidade[nome][grupo] += quantidade
        por_uf[uf_licitacao or "Sem UF"][grupo] += quantidade

    apagar = sum(grupo["apagar"] for grupo in por_modalidade.values())
    preservadas = sum(grupo["preservadas"] for grupo in por_modalidade.values())
    return {
        "total_candidatas": apagar + preservadas,
        "total_apagar": apagar,
        "total_preservadas": preservadas,
        "por_modalidade": [
            {"nome": nome, **contagens}
            for nome, contagens in sorted(por_modalidade.items())
        ],
        "por_uf": [
            {"uf": uf_nome, **contagens}
            for uf_nome, contagens in sorted(por_uf.items())
        ],
    }


def apagar_fora_da_busca(sessao: Session, modalidades: list[int], uf: str | None) -> int:
    """Apaga candidatas não preservadas e suas notificações na transação corrente."""
    condicao = and_(
        _fora_da_busca(modalidades, uf),
        ~_participando(),
    )
    ids = select(Licitacao.id).where(condicao)
    sessao.execute(
        delete(Notificacao).where(Notificacao.licitacao_id.in_(ids)),
    )
    resultado = sessao.execute(delete(Licitacao).where(condicao))
    return resultado.rowcount
