import sys

from app.core.telegram import TelegramError, _chamar
from app.estado import Fabrica
from app.storage import config_db

token = config_db.ler(Fabrica, "telegram_token")
codigo = config_db.ler(Fabrica, "telegram_codigo")
usuario = config_db.ler(Fabrica, "telegram_usuario")

print("banco em uso:", Fabrica.caminho)
print("token salvo:", bool(token), "| usuário salvo:", usuario,
      "| tamanho do código salvo:", len(codigo) if codigo else None)
if not token:
    sys.exit("Sem token salvo.")

try:
    print("bot do token: @" + _chamar(token, "getMe")["username"])
    webhook = _chamar(token, "getWebhookInfo")
    print("webhook configurado:", bool(webhook.get("url")))
    updates = _chamar(token, "getUpdates", {"timeout": 0})
except TelegramError as erro:
    sys.exit(f"Erro do Telegram: {erro}")

print("atualizações pendentes:", len(updates))
for u in updates:
    texto = ((u.get("message") or {}).get("text") or "").strip()
    print("-", u["update_id"],
          "| começa com /start:", texto.startswith("/start"),
          "| tamanho:", len(texto),
          "| igual ao código salvo:", bool(codigo) and texto == f"/start {codigo}")