from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

HOSTS_PERMITIDOS = {"localhost", "127.0.0.1"}
# Ao liberar o acesso pelo celular, este conjunto precisará aceitar o IP da máquina, via configuração.


class SegurancaMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        host = request.headers.get("host", "")
        if host.rsplit(":", 1)[0] not in HOSTS_PERMITIDOS:
            return PlainTextResponse("Host não permitido", status_code=400)

        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origem = request.headers.get("origin")
            if origem is None:
                origem = request.headers.get("referer")
            if (
                origem is None
                or origem == "null"
                or urlsplit(origem).netloc != host
            ):
                return PlainTextResponse("Requisição recusada", status_code=403)

        resposta = await call_next(request)
        resposta.headers["X-Frame-Options"] = "DENY"
        resposta.headers["X-Content-Type-Options"] = "nosniff"
        resposta.headers["Referrer-Policy"] = "same-origin"
        return resposta
