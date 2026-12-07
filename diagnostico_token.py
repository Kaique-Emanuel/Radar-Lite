import os
import re

t = os.environ.get("TELEGRAM_TOKEN", "")
print("tamanho:", len(t))
print("formato ok:", bool(re.fullmatch(r"\d{8,10}:[A-Za-z0-9_-]{35}", t)))
print("espaço sobrando:", t != t.strip())