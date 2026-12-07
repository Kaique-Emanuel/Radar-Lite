from fastapi import APIRouter, Form, HTTPException, Request

router = APIRouter(prefix="/sistema")


@router.post("/encerrar")
def encerrar_programa(request: Request, forcar: str = Form("")):
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403)
    encerrar = getattr(request.app.state, "encerrar", None)
    if encerrar is None:
        return {"ok": False, "motivo": "indisponivel"}
    if not encerrar(forcar=bool(forcar)):
        return {"ok": False, "motivo": "ocupado"}
    return {"ok": True}
