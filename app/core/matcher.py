"""Cruza interesses cadastrados com as licitações do banco."""
import re
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import sessionmaker

from app.core.modalidades import ler_modalidades
from app.storage import config_db
from app.storage.models import Interesse, Licitacao, Notificacao


def _padroes(termo_norm: str) -> list[re.Pattern]:
    # Palavra inteira, aceitando plural: "escolar" casa com "escolares", "escavadeira" com "escavadeiras".
    return [re.compile(rf"\b{re.escape(p)}(?:e?s)?\b") for p in termo_norm.split()]


def casa(licitacao: Licitacao, interesse: Interesse) -> bool:
    """Todas as palavras do termo precisam aparecer no objeto, em qualquer ordem."""
    if interesse.uf and licitacao.uf != interesse.uf:
        return False
    valor = licitacao.valor_estimado
    if interesse.valor_minimo is not None and valor is not None and valor < interesse.valor_minimo:
        return False
    return all(p.search(licitacao.objeto_norm) for p in _padroes(interesse.termo_norm))


def licitacoes_do_interesse(fabrica: sessionmaker, interesse: Interesse) -> list[Licitacao]:
    """Licitações ainda abertas que casam com o interesse (para a tela de oportunidades)."""
    modalidades = ler_modalidades(fabrica)
    uf = config_db.ler(fabrica, "uf") or None
    with fabrica() as sessao:
        consulta = select(Licitacao).where(
            Licitacao.modalidade_id.in_(modalidades),
            or_(Licitacao.encerramento.is_(None), Licitacao.encerramento > datetime.now())
        )
        if uf:
            consulta = consulta.where(Licitacao.uf == uf)
        consulta = consulta.order_by(Licitacao.encerramento)
        return [l for l in sessao.scalars(consulta) if casa(l, interesse)]


def avisos_pendentes(fabrica: sessionmaker) -> list[tuple[str, int]]:
    """Pares (licitacao_id, interesse_id) ainda não avisados.

    Só considera licitações vistas depois da criação do interesse (evita enxurrada
    ao cadastrar um interesse novo) e ainda abertas. Falhas de envio são retomadas
    na rodada seguinte, porque o par continua sem registro em 'notificacoes'.
    """
    modalidades = ler_modalidades(fabrica)
    uf = config_db.ler(fabrica, "uf") or None
    with fabrica() as sessao:
        interesses = list(sessao.scalars(select(Interesse).where(Interesse.ativo.is_(True))))
        ja_avisados = set(sessao.execute(select(Notificacao.licitacao_id, Notificacao.interesse_id)))
        pendentes = []
        for i in interesses:
            consulta = select(Licitacao).where(
                Licitacao.visto_em >= i.criado_em,
                Licitacao.modalidade_id.in_(modalidades),
                or_(Licitacao.encerramento.is_(None), Licitacao.encerramento > datetime.now()),
            )
            if uf:
                consulta = consulta.where(Licitacao.uf == uf)
            for l in sessao.scalars(consulta):
                if (l.id, i.id) not in ja_avisados and casa(l, i):
                    pendentes.append((l.encerramento or datetime.max, l.id, i.id))
        pendentes.sort()
        return [(licitacao_id, interesse_id) for _, licitacao_id, interesse_id in pendentes]


def marcar_notificada(fabrica: sessionmaker, licitacao_id: str, interesse_id: int) -> None:
    """Registra que o aviso foi enviado, para nunca repetir."""
    with fabrica() as sessao:
        existe = sessao.scalar(select(Notificacao).where(
            Notificacao.licitacao_id == licitacao_id,
            Notificacao.interesse_id == interesse_id))
        if not existe:
            sessao.add(Notificacao(licitacao_id=licitacao_id, interesse_id=interesse_id))
            sessao.commit()