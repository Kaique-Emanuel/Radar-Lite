"""Modelo thread-safe do progresso das operações longas."""
import math
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime

from app.core.modalidades import MODALIDADES

AMOSTRAS_ETA = 3
JANELA_DURACOES = 8
LIMITE_SEM_PROGRESSO_SEGUNDOS = 180


def limite_sem_progresso(duracoes: list[float] | tuple[float, ...]) -> int:
    """Adapta o alerta à latência recente, sem disparar antes de três minutos."""
    validas = [duracao for duracao in duracoes if duracao > 0]
    if not validas:
        return LIMITE_SEM_PROGRESSO_SEGUNDOS
    media = sum(validas) / len(validas)
    return max(LIMITE_SEM_PROGRESSO_SEGUNDOS, math.ceil(6 * media))


def calcular_percentual(
    paginas_concluidas: int,
    total_estimado: int,
    percentual_anterior: float = 0,
    desconhecido: bool = False,
    finalizado: bool = False,
) -> float:
    """Calcula percentual monotônico; totais parciais nunca anunciam 100%."""
    if finalizado:
        return 100.0
    limite = 99.0 if desconhecido else 100.0
    estimado = (
        min(limite, paginas_concluidas / total_estimado * 100)
        if total_estimado > 0 else 0.0
    )
    return max(percentual_anterior, estimado)


def calcular_eta(
    duracoes: list[float] | tuple[float, ...],
    paginas_restantes: int,
    unidades_desconhecidas: int = 0,
) -> int | None:
    """Retorna ETA em segundos após três amostras, arredondado para cima."""
    validas = [duracao for duracao in duracoes if duracao >= 0]
    if len(validas) < AMOSTRAS_ETA:
        return None
    restantes = max(paginas_restantes, 0) + max(unidades_desconhecidas, 0)
    return math.ceil(sum(validas) / len(validas) * restantes)


def formatar_numero_pt_br(valor: int) -> str:
    """Formata inteiros com separador de milhar brasileiro."""
    return f"{valor:,}".replace(",", ".")


class Progresso:
    """Mantém unidades da operação e publica snapshots consistentes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._limpar_sem_lock()

    def _limpar_sem_lock(self) -> None:
        self._etapa = None
        self._inicio = None
        self._unidades: dict[str, dict] = {}
        self._unidade_atual = None
        self._duracoes: deque[float] = deque(maxlen=JANELA_DURACOES)
        self._recebidas = 0
        self._gravadas = 0
        self._percentual = 0.0
        self._ultimo_progresso = None

    def iniciar(self, etapa: str) -> None:
        with self._lock:
            self._limpar_sem_lock()
            self._etapa = etapa
            self._inicio = datetime.now().astimezone().isoformat()
            self._ultimo_progresso = time.monotonic()

    @contextmanager
    def operacao(self, etapa: str):
        self.iniciar(etapa)
        try:
            yield self
        finally:
            self.limpar()

    def limpar(self) -> None:
        with self._lock:
            self._limpar_sem_lock()

    def definir_unidades(self, unidades: list[dict]) -> None:
        with self._lock:
            self._unidades = {
                unidade["id"]: {
                    **unidade,
                    "total": None,
                    "paginas": set(),
                }
                for unidade in unidades
            }

    def mudar_etapa(self, etapa: str) -> None:
        with self._lock:
            self._etapa = etapa
            self._unidade_atual = None
            if etapa in {"carga", "recuperacao", "coletando"}:
                self._ultimo_progresso = time.monotonic()

    def ativar(self, unidade_id: str) -> None:
        with self._lock:
            unidade = self._unidades.get(unidade_id)
            if unidade is None:
                return
            self._unidade_atual = unidade_id
            self._etapa = unidade["etapa"]

    def descobrir_total(
        self, unidade_id: str, total: int, pagina: int | None = None,
    ) -> None:
        with self._lock:
            unidade = self._unidades.get(unidade_id)
            if unidade is None:
                return
            unidade["total"] = max(total, 0)
            if pagina is not None:
                unidade["pagina_atual"] = pagina
                self._unidade_atual = unidade_id
            if self._unidade_atual == unidade_id:
                self._etapa = unidade["etapa"]

    def registrar_pagina(
        self,
        unidade_id: str,
        pagina: int,
        total: int,
        recebidas: int,
        gravadas: int,
        duracao: float,
    ) -> None:
        with self._lock:
            unidade = self._unidades.get(unidade_id)
            if unidade is None:
                return
            unidade["total"] = max(total, 0)
            unidade["pagina_atual"] = pagina
            self._unidade_atual = unidade_id
            self._etapa = unidade["etapa"]
            if total > 0:
                unidade["paginas"].add(pagina)
                self._recebidas += max(recebidas, 0)
                self._gravadas += max(gravadas, 0)
            if duracao > 0:
                self._duracoes.append(duracao)
            self._ultimo_progresso = time.monotonic()
            self._atualizar_percentual_sem_lock()

    def _totais_sem_lock(self) -> tuple[int, int, int]:
        total = sum(
            unidade["total"] for unidade in self._unidades.values()
            if unidade["total"] is not None
        )
        concluidas = sum(
            len(unidade["paginas"]) for unidade in self._unidades.values()
        )
        desconhecidas = sum(
            unidade["total"] is None for unidade in self._unidades.values()
        )
        return concluidas, total, desconhecidas

    def _atualizar_percentual_sem_lock(self) -> None:
        concluidas, total, desconhecidas = self._totais_sem_lock()
        self._percentual = calcular_percentual(
            concluidas, total, self._percentual, bool(desconhecidas),
        )

    def snapshot(self) -> dict:
        with self._lock:
            concluidas, total, desconhecidas = self._totais_sem_lock()
            atual = self._unidades.get(self._unidade_atual)
            restante = max(total - concluidas, 0)
            eta = calcular_eta(
                list(self._duracoes), restante, desconhecidas,
            )
            segundos_sem_progresso = (
                max(0, int(time.monotonic() - self._ultimo_progresso))
                if self._ultimo_progresso is not None else 0
            )
            return {
                "etapa": self._etapa,
                "modalidade_id": atual.get("modalidade_id") if atual else None,
                "modalidade": atual.get("modalidade") if atual else None,
                "dia": atual.get("dia") if atual else None,
                "pagina": atual.get("pagina_atual") if atual else None,
                "total_fase": atual.get("total") if atual else None,
                "paginas_concluidas": concluidas,
                "total_estimado": total,
                "total_desconhecido": desconhecidas > 0,
                "estimado": desconhecidas > 0,
                "recebidas": self._recebidas,
                "gravadas": self._gravadas,
                "instante_inicio": self._inicio,
                "duracoes_ultimas_paginas": list(self._duracoes),
                "segundos_sem_progresso": segundos_sem_progresso,
                "limite_sem_progresso_segundos": limite_sem_progresso(
                    list(self._duracoes),
                ),
                "percentual": self._percentual,
                "eta_segundos": eta,
                "eta_pelo_menos": bool(desconhecidas),
            }


PROGRESSO = Progresso()


def nome_modalidade(codigo: int | str | None) -> str | None:
    if codigo is None:
        return None
    return MODALIDADES.get(str(codigo))
