"""Cliente da API de consulta do PNCP (somente leitura)."""
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass

import httpx

from app.core.modalidades import MODALIDADES

BASE_URL = "https://pncp.gov.br/api/consulta/v1"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
TAMANHO_PAGINA = 50   # máximo aceito em contratações
PAUSA = 1.5           # segundos entre páginas (o PNCP limita a frequência)
TENTATIVAS = 5

log = logging.getLogger(__name__)


class PNCPError(Exception):
    """A API não respondeu corretamente após todas as tentativas."""


class PrazoEsgotado(Exception):
    """O prazo máximo para uma página da coleta foi atingido."""


@dataclass(frozen=True)
class PaginaPublicacao:
    numero: int
    total: int
    itens: list[dict]
    duracao_segundos: float = 0


class LeitorPublicacoes:
    """Leitor paginado que mantém pausa e cliente entre requisições."""

    def __init__(self, modalidade: int, data: str, uf: str | None,
                 limite_ate: float | None = None):
        self.modalidade = modalidade
        self.data = data
        self.uf = uf
        self.limite_ate = limite_ate
        self._client: httpx.Client | None = None
        self._pagina_anterior = 0
        self._pausa = PAUSA
        self._houve_429 = False

    def __enter__(self):
        self._client = httpx.Client(headers=HEADERS, timeout=30)
        return self

    def __exit__(self, *_):
        if self._client is not None:
            self._client.close()

    def buscar(self, pagina: int) -> PaginaPublicacao:
        if self._client is None:
            raise RuntimeError("LeitorPublicacoes precisa estar aberto.")
        inicio = time.perf_counter()
        if self._pagina_anterior:
            if self._houve_429:
                self._pausa = min(self._pausa * 1.5, 6.0)
                log.info("API pediu calma; pausa agora %.1fs", self._pausa)
            if (
                self.limite_ate is not None
                and time.monotonic() + self._pausa >= self.limite_ate
            ):
                raise PrazoEsgotado
            time.sleep(self._pausa)
        if self.limite_ate is not None and time.monotonic() >= self.limite_ate:
            raise PrazoEsgotado

        params = {
            "dataInicial": self.data,
            "dataFinal": self.data,
            "codigoModalidadeContratacao": self.modalidade,
            "pagina": pagina,
            "tamanhoPagina": TAMANHO_PAGINA,
        }
        if self.uf:
            params["uf"] = self.uf
        dados, self._houve_429 = _get(
            self._client, "/contratacoes/publicacao", params, self.limite_ate,
        )
        self._pagina_anterior = pagina
        total = int(dados.get("totalPaginas", 0))
        log.info("página %d/%d", pagina, total)
        return PaginaPublicacao(
            pagina, total, dados["data"], time.perf_counter() - inicio,
        )


def abrir_publicacoes(modalidade: int, data: str, uf: str | None = None,
                      limite_ate: float | None = None) -> LeitorPublicacoes:
    """Abre um leitor para páginas de um único dia, modalidade e UF."""
    return LeitorPublicacoes(modalidade, data, uf, limite_ate)


def _espera_429(resposta: httpx.Response, tentativa: int) -> float:
    """Tempo de espera após 'Too Many Requests': usa o Retry-After, se houver."""
    aviso = resposta.headers.get("Retry-After", "")
    if aviso.isdigit():
        return min(float(aviso), 30)
    return min(5 * 2 ** tentativa, 30)


def _get(client: httpx.Client, caminho: str, params: dict,
         limite_ate: float | None = None) -> tuple[dict, bool]:
    houve_429 = False
    for tentativa in range(TENTATIVAS):
        if limite_ate is not None and time.monotonic() >= limite_ate:
            raise PrazoEsgotado
        espera = 2 ** tentativa  # espera padrão: 1s, 2s, 4s...
        try:
            r = client.get(f"{BASE_URL}{caminho}", params=params)
            if r.status_code == 204:  # sem resultados
                return {"data": [], "totalPaginas": 0}, houve_429
            if r.status_code == 200:
                dados = r.json()
                if "data" in dados:
                    return dados, houve_429
            if r.status_code == 429:
                houve_429 = True
                espera = _espera_429(r, tentativa)
            log.warning("tentativa %d/%d: HTTP %s, aguardando %.0fs",
                        tentativa + 1, TENTATIVAS, r.status_code, espera)
        except (httpx.HTTPError, ValueError) as erro:
            log.warning("tentativa %d/%d falhou: %s, aguardando %.0fs",
                        tentativa + 1, TENTATIVAS, type(erro).__name__, espera)
        if tentativa + 1 < TENTATIVAS:
            if limite_ate is not None and time.monotonic() + espera >= limite_ate:
                raise PrazoEsgotado
            time.sleep(espera)
    raise PNCPError(f"Falha ao consultar {caminho} com {params}")


def _paginar(caminho: str, params: dict, limite_ate: float | None = None,
             ao_pagina=None, pagina_inicial: int = 1) -> Iterator[dict]:
    with httpx.Client(headers=HEADERS, timeout=30) as client:
        pagina = max(1, pagina_inicial)
        pausa = PAUSA
        inicio_pagina = time.perf_counter()
        while True:
            if pagina > 1:
                if limite_ate is not None and time.monotonic() + pausa >= limite_ate:
                    raise PrazoEsgotado
                time.sleep(pausa)
            if limite_ate is not None and time.monotonic() >= limite_ate:
                raise PrazoEsgotado
            dados, houve_429 = _get(
                client, caminho,
                {**params, "pagina": pagina, "tamanhoPagina": TAMANHO_PAGINA},
                limite_ate,
            )
            total = dados.get("totalPaginas", 0)
            itens = dados["data"]
            duracao = time.perf_counter() - inicio_pagina
            if caminho == "/contratacoes/proposta":
                modalidade = params.get("codigoModalidadeContratacao")
                log.info(
                    "propostas abertas: modalidade=%s uf=%s página=%d/%d "
                    "tempo=%.1fs",
                    MODALIDADES.get(str(modalidade), str(modalidade)),
                    params.get("uf") or "Todos", pagina, total, duracao,
                )
            else:
                log.info("página %d/%d (%.1fs)", pagina, total, duracao)
            yield from itens
            if ao_pagina:
                ao_pagina(pagina, total, itens, duracao)
            if pagina >= total:
                break
            pagina += 1
            if houve_429:
                pausa = min(pausa * 1.5, 6.0)
                log.info("API pediu calma; pausa agora %.1fs", pausa)
            inicio_pagina = time.perf_counter()


def buscar_propostas_abertas(modalidade: int, data_final: str, uf: str | None = None,
                             limite_ate: float | None = None, ao_pagina=None,
                             pagina_inicial: int = 1):
    """Contratações com recebimento de propostas aberto (datas em AAAAMMDD)."""
    params = {"dataFinal": data_final, "codigoModalidadeContratacao": modalidade}
    if uf:
        params["uf"] = uf
    return _paginar(
        "/contratacoes/proposta", params, limite_ate, ao_pagina, pagina_inicial,
    )


def buscar_publicacoes(modalidade: int, data_inicial: str, data_final: str,
                       uf: str | None = None, limite_ate: float | None = None,
                       ao_pagina=None):
    """Contratações publicadas no período (datas em AAAAMMDD)."""
    params = {"dataInicial": data_inicial, "dataFinal": data_final,
              "codigoModalidadeContratacao": modalidade}
    if uf:
        params["uf"] = uf
    return _paginar("/contratacoes/publicacao", params, limite_ate, ao_pagina)