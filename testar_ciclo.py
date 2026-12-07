import logging
import os
import sys
from datetime import datetime, timedelta

from sqlalchemy import select

from app.config import caminho_banco
from app.core import telegram as tg
from app.core.ciclo import executar_ciclo
from app.core.texto import normalizar
from app.storage import config_db
from app.storage.db import criar_banco
from app.storage.models import Interesse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # a URL do Telegram contém o token

_, Fabrica = criar_banco(caminho_banco())

# Token vem do ambiente só na primeira vez; depois fica nas configurações do banco.
token = os.environ.get("TELEGRAM_TOKEN", "").strip() or config_db.ler(Fabrica, "telegram_token")
if not token:
    sys.exit("Defina TELEGRAM_TOKEN na primeira execução.")
config_db.gravar(Fabrica, "telegram_token", token)
config_db.gravar(Fabrica, "uf", "SP")
config_db.gravar(Fabrica, "modalidade", "6")

if not config_db.ler(Fabrica, "telegram_chat_id"):
    usuario = tg.validar_token(token)
    codigo = tg.novo_codigo()
    print("Abra no celular e toque em Iniciar:", tg.link_pareamento(usuario, codigo))
    print("Aguardando até 60s...", flush=True)
    chat_id = tg.parear(token, codigo)
    if chat_id is None:
        sys.exit("Não recebi o /start.")
    config_db.gravar(Fabrica, "telegram_chat_id", str(chat_id))

with Fabrica() as s:
    if not s.scalar(select(Interesse).where(Interesse.termo_norm == "escavadeira")):
        s.add(Interesse(termo="escavadeira", termo_norm=normalizar("escavadeira"),
                        criado_em=datetime.now() - timedelta(days=1)))
        s.commit()

print(executar_ciclo(Fabrica))