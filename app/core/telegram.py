"""Envio de avisos pelo Telegram (Bot API) e pareamento por código."""
import html
import secrets
import time

import httpx

from app.storage.models import Interesse, Licitacao

API = "https://api.telegram.org"


class TelegramError(Exception):
    pass


def _chamar(token: str, metodo: str, dados: dict | None = None) -> dict | list:
    try:
        r = httpx.post(f"{API}/bot{token}/{metodo}", json=dados or {}, timeout=30)
        corpo = r.json()
    except (httpx.HTTPError, ValueError) as erro:
        # "from None": o traceback não carrega a URL, que contém o token
        raise TelegramError(f"falha de rede ({type(erro).__name__})") from None
    if not corpo.get("ok"):
        raise TelegramError(corpo.get("description", f"HTTP {r.status_code}"))
    return corpo["result"]


def validar_token(token: str) -> str:
    """Confirma que o token funciona e devolve o @usuário do bot."""
    return _chamar(token, "getMe")["username"]


def enviar(token: str, chat_id: int, texto: str) -> None:
    _chamar(token, "sendMessage", {
        "chat_id": chat_id, "text": texto,
        "parse_mode": "HTML", "disable_web_page_preview": True,
    })


def novo_codigo() -> str:
    return secrets.token_urlsafe(6)


def link_pareamento(usuario: str, codigo: str) -> str:
    return f"https://t.me/{usuario}?start={codigo}"


def parear(token: str, codigo: str, espera: int = 60) -> int | None:
    """Espera o /start com o código e devolve o chat_id de quem o enviou."""
    limite = time.time() + espera
    offset = None
    while time.time() < limite:
        dados = {"timeout": 10}
        if offset:
            dados["offset"] = offset
        for u in _chamar(token, "getUpdates", dados):
            offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if (msg.get("text") or "").strip() == f"/start {codigo}":
                _chamar(token, "getUpdates", {"offset": offset, "timeout": 0})  # confirma
                return msg["chat"]["id"]
    return None


def formatar_aviso(l: Licitacao, i: Interesse) -> str:
    esc = html.escape  # o objeto traz &, < e > soltos, que quebrariam o HTML do Telegram
    objeto = l.objeto if len(l.objeto) <= 250 else l.objeto[:247] + "..."
    linhas = [
        f"🔔 <b>Novo: {esc(i.termo)}</b>", "",
        esc(objeto), "",
        f"🏛 {esc(l.orgao or '-')} ({esc(l.municipio or '-')}/{esc(l.uf or '-')})",
    ]
    if l.valor_estimado is not None:
        valor = f"{l.valor_estimado:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        linhas.append(f"💰 R$ {valor}")
    if l.encerramento:
        linhas.append(f"⏰ Propostas até {l.encerramento:%d/%m/%Y %H:%M}")
    if l.link:
        linhas.append(f'🔗 <a href="{esc(l.link)}">Abrir no PNCP</a>')
    return "\n".join(linhas)


def verificar_pareamento(token: str, codigo: str) -> int | None:
    """Verifica sem espera se o código foi enviado e devolve o chat_id."""
    for update in _chamar(token, "getUpdates", {"timeout": 0}):
        msg = update.get("message") or {}
        if (msg.get("text") or "").strip() == f"/start {codigo}":
            _chamar(token, "getUpdates", {
                "offset": update["update_id"] + 1, "timeout": 0,
            })
            return msg["chat"]["id"]
    return None