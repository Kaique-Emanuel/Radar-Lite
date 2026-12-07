import ctypes
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from app.config import PASTA_LOGS


def caixa(titulo: str, texto: str, perguntar: bool = False) -> bool:
    if sys.platform == "win32":
        if perguntar:
            resposta = ctypes.windll.user32.MessageBoxW(
                None, texto, titulo, 0x24,
            )
            return resposta == 6
        ctypes.windll.user32.MessageBoxW(None, texto, titulo, 0x40)
        return True
    print(f"{titulo}: {texto}")
    return True


def configurar_logs() -> None:
    PASTA_LOGS.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    arquivo_log = (PASTA_LOGS / "radar.log").resolve()
    raiz = logging.getLogger()
    raiz.setLevel(logging.INFO)
    if not any(
        isinstance(handler, RotatingFileHandler)
        and getattr(handler, "baseFilename", None) == str(arquivo_log)
        for handler in raiz.handlers
    ):
        handler = RotatingFileHandler(
            arquivo_log, maxBytes=1_000_000, backupCount=3, encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        raiz.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def icone_imagem():
    from PIL import Image, ImageDraw

    imagem = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    desenho = ImageDraw.Draw(imagem)
    desenho.rounded_rectangle((2, 2, 62, 62), radius=13, fill="#2563eb")
    desenho.line((20, 47, 20, 17, 39, 17, 45, 22, 45, 29, 39, 33, 20, 33),
                 fill="white", width=6, joint="curve")
    desenho.line((34, 33, 46, 47), fill="white", width=6)
    return imagem
