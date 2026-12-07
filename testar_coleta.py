import logging
import time

from sqlalchemy import func, select

from app.config import caminho_banco
from app.core.coleta import carga_inicial, coleta_incremental
from app.storage.db import criar_banco
from app.storage.models import Licitacao

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
_, Fabrica = criar_banco(caminho_banco())

print("Iniciando carga inicial (SP, pregão eletrônico)...", flush=True)
t = time.time()
print("carga inicial gravou:", carga_inicial(Fabrica, [6], "SP"), f"({time.time() - t:.0f}s)", flush=True)

with Fabrica() as s:
    print("total no banco:", s.scalar(select(func.count()).select_from(Licitacao)), flush=True)

novos = coleta_incremental(Fabrica, 6, "SP", dias=2)
print("incremental, novos:", len(novos), flush=True)