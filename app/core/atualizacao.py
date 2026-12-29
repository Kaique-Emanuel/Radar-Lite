"""Verifica no GitHub se existe uma versão mais nova do Radar."""
import logging
import sys

import httpx

from app.versao import VERSION

log = logging.getLogger("radar")

REPO = "Kaique-Emanuel/Radar-Lite"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ARQUIVO = "Radar-Windows.zip" if sys.platform == "win32" else "Radar-Linux.tar.gz"
LINK = f"https://github.com/{REPO}/releases/latest/download/{ARQUIVO}"

_nova: str | None = None


def _numeros(versao: str) -> tuple[int, ...]:
    return tuple(int(parte) for parte in versao.removeprefix("v").split("."))


def verificar() -> None:
    global _nova
    try:
        resposta = httpx.get(API, timeout=10)
        resposta.raise_for_status()
        ultima = resposta.json()["tag_name"]
        _nova = ultima.removeprefix("v") if _numeros(ultima) > _numeros(VERSION) else None
    except (httpx.HTTPError, KeyError, ValueError, AttributeError):
        log.info("não foi possível verificar atualizações")


def nova_versao() -> str | None:
    return _nova