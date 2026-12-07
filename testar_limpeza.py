import logging

from sqlalchemy import func, select

from app.config import caminho_banco
from app.core.coleta import coleta_incremental, limpar_encerradas
from app.storage.db import criar_banco
from app.storage.models import Licitacao

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

_, Fabrica = criar_banco(caminho_banco())

print("removidas:", limpar_encerradas(Fabrica), flush=True)
with Fabrica() as s:
    print("total no banco:", s.scalar(select(func.count()).select_from(Licitacao)), flush=True)

novos = coleta_incremental(Fabrica, 6, "SP", dias=1)
print("incremental, novos em aberto:", len(novos), flush=True)