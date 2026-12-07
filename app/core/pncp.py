"""Cliente da API de consulta do PNCP (somente leitura)."""
import logging
import time
from collections.abc import Iterator

import httpx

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


def _espera_429(resposta: httpx.Response, tentativa: int) -> float:
    """Tempo de espera após 'Too Many Requests': usa o Retry-After, se houver."""
    aviso = resposta.headers.get("Retry-After", "")
    if aviso.isdigit():
        return min(float(aviso), 30)
    return min(5 * 2 ** tentativa, 30)


def _get(client: httpx.Client, caminho: str, params: dict) -> tuple[dict, bool]:
    houve_429 = False
    for tentativa in range(TENTATIVAS):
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
            time.sleep(espera)
    raise PNCPError(f"Falha ao consultar {caminho} com {params}")


def _paginar(caminho: str, params: dict, limite_ate: float | None = None,
             ao_pagina=None) -> Iterator[dict]:
    with httpx.Client(headers=HEADERS, timeout=30) as client:
        pagina = 1
        pausa = PAUSA
        while True:
            if limite_ate is not None and time.monotonic() >= limite_ate:
                raise PrazoEsgotado
            dados, houve_429 = _get(
                client, caminho,
                {**params, "pagina": pagina, "tamanhoPagina": TAMANHO_PAGINA},
            )
            total = dados.get("totalPaginas", 0)
            log.info("página %d/%d", pagina, total)
            if ao_pagina:
                ao_pagina(pagina, total)
            yield from dados["data"]
            if pagina >= total:
                break
            pagina += 1
            if houve_429:
                pausa = min(pausa * 1.5, 6.0)
                log.info("API pediu calma; pausa agora %.1fs", pausa)
            time.sleep(pausa)


def buscar_propostas_abertas(modalidade: int, data_final: str, uf: str | None = None,
                             limite_ate: float | None = None, ao_pagina=None):
    """Contratações com recebimento de propostas aberto (datas em AAAAMMDD)."""
    params = {"dataFinal": data_final, "codigoModalidadeContratacao": modalidade}
    if uf:
        params["uf"] = uf
    return _paginar("/contratacoes/proposta", params, limite_ate, ao_pagina)


def buscar_publicacoes(modalidade: int, data_inicial: str, data_final: str,
                       uf: str | None = None, limite_ate: float | None = None,
                       ao_pagina=None):
    """Contratações publicadas no período (datas em AAAAMMDD)."""
    params = {"dataInicial": data_inicial, "dataFinal": data_final,
              "codigoModalidadeContratacao": modalidade}
    if uf:
        params["uf"] = uf
    return _paginar("/contratacoes/publicacao", params, limite_ate, ao_pagina)