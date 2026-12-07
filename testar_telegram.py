import logging
import os
import sys

from app.config import caminho_banco
from app.core import telegram as tg
from app.core.matcher import licitacoes_do_interesse
from app.core.texto import normalizar
from app.storage.db import criar_banco
from app.storage.models import Interesse

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # a URL contém o token

token = os.environ.get("TELEGRAM_TOKEN")
if not token:
    sys.exit("Defina TELEGRAM_TOKEN antes de rodar.")

usuario = tg.validar_token(token)
print("Bot válido: @" + usuario)

codigo = tg.novo_codigo()
print("Abra no celular e toque em Iniciar:", tg.link_pareamento(usuario, codigo))
print("Aguardando até 60s...", flush=True)
chat_id = tg.parear(token, codigo)
if chat_id is None:
    sys.exit("Não recebi o /start. Tente de novo.")
print("Pareado!")

_, Fabrica = criar_banco(caminho_banco())
interesse = Interesse(termo="merenda escolar", termo_norm=normalizar("merenda escolar"))
achadas = licitacoes_do_interesse(Fabrica, interesse)
texto = tg.formatar_aviso(achadas[0], interesse) if achadas else "Teste do Radar: tudo certo!"
tg.enviar(token, chat_id, texto)
print("Mensagem enviada.")