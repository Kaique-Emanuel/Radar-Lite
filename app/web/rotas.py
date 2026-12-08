from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, select

from app.core.matcher import licitacoes_do_interesse
from app.core.texto import normalizar
from app.config import RECURSOS
from app.estado import Fabrica
from app.storage.models import Interesse, Licitacao, Notificacao, Participacao

modelos = Jinja2Templates(directory=RECURSOS / "app" / "web" / "templates")
router = APIRouter()

UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
       "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"]


def real(valor: float | None) -> str:
    if valor is None:
        return "-"
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


modelos.env.filters["real"] = real


def _valor(texto: str) -> float | None:
    """Aceita o formato brasileiro: 50000 ou 50.000,00."""
    limpo = texto.strip().replace("R$", "").replace(".", "").replace(",", ".").strip()
    try:
        numero = float(limpo)
    except ValueError:
        return None
    return numero if numero >= 0 else None


def preparar_interesse(
    termo: str,
    uf: str,
    valor_minimo: str,
    avisar_abertas: str,
) -> Interesse:
    termo_limpo = " ".join(termo.split())
    if not 2 <= len(termo_limpo) <= 80:
        raise ValueError("Digite um termo com 2 a 80 caracteres.")
    uf_limpa = uf.strip().upper()
    if uf_limpa and uf_limpa not in UFS:
        raise ValueError("Estado inválido.")
    valor = _valor(valor_minimo) if valor_minimo.strip() else None
    if valor_minimo.strip() and valor is None:
        raise ValueError("Valor mínimo inválido. Use, por exemplo, 50000 ou 50.000,00.")
    interesse = Interesse(
        termo=termo_limpo,
        termo_norm=normalizar(termo_limpo),
        uf=uf_limpa or None,
        valor_minimo=valor,
    )
    if avisar_abertas == "on":
        interesse.criado_em = datetime(1999, 1, 1)
    return interesse


def _volta(erro: str | None = None) -> RedirectResponse:
    """Volta para a página inicial reabrindo o popup de interesses."""
    destino = "/?abrir=interesses"
    if erro:
        destino += f"&erro={quote(erro)}"
    return RedirectResponse(destino, status_code=303)


@router.get("/interesses")
@router.get("/oportunidades")
def endereco_antigo():
    return RedirectResponse("/")


@router.get("/")
def inicio(request: Request, interesse_txt: str | None = Query(None, alias="interesse"),
           abrir: str | None = None, erro: str | None = None,
           apagadas: int | None = Query(None, ge=0),
           carregando: str | None = None,
           compactacao_falhou: str | None = None):
    interesse = int(interesse_txt) if interesse_txt and interesse_txt.isascii() and interesse_txt.isdigit() else None
    with Fabrica() as sessao:
        todos = list(sessao.scalars(select(Interesse).order_by(Interesse.id.desc())))
        pregoes = list(sessao.execute(
            select(Participacao, Licitacao)
            .join(Licitacao, Participacao.licitacao_id == Licitacao.id)
            .order_by(Participacao.sessao_em)
        ))
    ativos = [i for i in todos if i.ativo]
    por_interesse = {i.id: licitacoes_do_interesse(Fabrica, i) for i in ativos}

    itens = [(i, len(por_interesse.get(i.id, []))) for i in todos]
    achadas: dict = {}
    for i in ativos:
        if interesse not in (None, i.id):
            continue
        for lic in por_interesse[i.id]:
            achadas.setdefault(lic.id, (lic, []))[1].append(i.termo)
    lista = sorted(achadas.values(), key=lambda par: par[0].encerramento or datetime.max)

    return modelos.TemplateResponse(request, "inicio.html", {
        "itens": itens, "ativos": ativos, "selecionado": interesse,
        "lista": lista[:200], "total": len(lista),
        "ufs": UFS, "abrir": abrir, "erro": erro,
        "apagadas": apagadas, "carregando": carregando == "1",
        "compactacao_falhou": compactacao_falhou == "1",
        "pregoes": pregoes,
        "participando": {participacao.licitacao_id for participacao, _ in pregoes},
    })


@router.post("/interesses")
def criar_interesse(termo: str = Form(...), uf: str = Form(""), valor_minimo: str = Form(""),
                    avisar_abertas: str = Form("")):
    try:
        interesse = preparar_interesse(termo, uf, valor_minimo, avisar_abertas)
    except ValueError as erro:
        return _volta(str(erro))
    with Fabrica() as sessao:
        sessao.add(interesse)
        sessao.commit()
    return _volta()


@router.post("/interesses/{interesse_id}/alternar")
def alternar_interesse(interesse_id: int):
    with Fabrica() as sessao:
        interesse = sessao.get(Interesse, interesse_id)
        if interesse:
            interesse.ativo = not interesse.ativo
            sessao.commit()
    return _volta()


@router.post("/interesses/{interesse_id}/excluir")
def excluir_interesse(interesse_id: int):
    with Fabrica() as sessao:
        sessao.execute(delete(Notificacao).where(Notificacao.interesse_id == interesse_id))
        sessao.execute(delete(Interesse).where(Interesse.id == interesse_id))
        sessao.commit()
    return _volta()