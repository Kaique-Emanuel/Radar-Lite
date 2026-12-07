import logging
import re
import sqlite3
import tempfile
from pathlib import Path

from app.core import telegram as tg
from app.core.lembretes import OFFSETS_PERMITIDOS
from app.core import navegador_pastas
from app.core.qr import qr_data_uri
from fastapi import APIRouter, Form, Query, Request

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import BANCO_PADRAO, gravar_caminho
from app.core.ciclo import TRAVA, carregar_base
from app.core.modalidades import MODALIDADES, ler_modalidades
from app.core.telegram import (
    TelegramError,
    enviar,
    link_pareamento,
    novo_codigo,
    validar_token,
    verificar_pareamento,
)
from app.estado import Fabrica
from app.storage import config_db
from app.web.rotas import UFS, modelos
from app.versao import VERSION

log = logging.getLogger("radar")

router = APIRouter(prefix="/config")

INTERVALOS = {
    "1": "1 hora",
    "2": "2 horas",
    "3": "3 horas",
    "6": "6 horas",
    "12": "12 horas",
}
FORMATO_TOKEN = re.compile(r"\d{8,10}:[A-Za-z0-9_-]{35}")

MENSAGENS: dict[str, tuple[str, str]] = {
    "token_invalido": (
        "danger",
        "Token em formato inválido. Cole o token completo do @BotFather, com o número do começo.",
    ),
    "token_recusado": (
        "danger",
        "O Telegram recusou o token. Confira se copiou inteiro ou gere outro com /revoke.",
    ),
    "sem_rede": ("danger", "Não consegui falar com o Telegram. Verifique a internet."),
    "token_salvo": (
        "success",
        "Token aceito. Abra o link, toque em Iniciar e depois clique em 'Já toquei em Iniciar'.",
    ),
    "nao_pareou": (
        "warning",
        "Ainda não recebi o Iniciar. Abra o link, toque em Iniciar e tente de novo.",
    ),
    "pareado": ("success", "Telegram conectado!"),
    "nao_conectado": ("danger", "O Telegram ainda não está conectado."),
    "teste_ok": ("success", "Mensagem de teste enviada. Confira o Telegram."),
    "teste_falhou": ("danger", "Não consegui enviar a mensagem de teste."),
    "desconectado": ("info", "Telegram desconectado."),
    "busca_salva": ("success", "Configurações salvas."),
    "lembretes_salvos": ("success", "Lembretes salvos."),
    "busca_recarga": (
        "info",
        "Salvo. As licitações da nova busca estão sendo carregadas em segundo plano (alguns minutos).",
    ),
    "invalido": ("danger", "Valor inválido."),
    "ciclo_iniciado": ("info", "Verificação iniciada. Os avisos chegam no Telegram."),
    "pasta_invalida": (
        "danger",
        "Pasta inválida. Informe o caminho de uma pasta existente onde seja possível gravar.",
    ),
    "pasta_falhou": ("danger", "Não consegui copiar os dados para essa pasta."),
    "pasta_salva": ("success", "Dados movidos para a nova pasta."),
    "pasta_existente": ("info", "Já havia um banco nessa pasta; ele foi aberto."),
    "ocupado": (
        "warning",
        "Há uma operação em andamento. Tente de novo em alguns minutos.",
    ),
}
LEMBRETE_OPCOES = {
    0: "Não avisar",
    15: "15 minutos antes",
    30: "30 minutos antes",
    60: "1 hora antes",
    120: "2 horas antes",
    1440: "1 dia antes",
}


def _lembrete_atual(chave: str, padrao: int) -> int:
    try:
        valor = int(config_db.ler(Fabrica, chave, str(padrao)))
    except (TypeError, ValueError):
        return padrao
    return valor if valor in OFFSETS_PERMITIDOS else padrao


def contexto_config() -> dict:
    usuario = config_db.ler(Fabrica, "telegram_usuario")
    codigo = config_db.ler(Fabrica, "telegram_codigo")
    link = tg.link_pareamento(usuario, codigo) if usuario and codigo else None
    return {
        "conectado": bool(config_db.ler(Fabrica, "telegram_chat_id")),
        "usuario": usuario,
        "link": link,
        "qr": qr_data_uri(link) if link else None,
        "uf": config_db.ler(Fabrica, "uf", ""),
        "modalidades_selecionadas": [
            str(modalidade) for modalidade in ler_modalidades(Fabrica)
        ],
        "modalidade": config_db.ler(Fabrica, "modalidade", "6"),
        "intervalo": config_db.ler(Fabrica, "intervalo_horas", "2"),
        "lembrete_1": _lembrete_atual("lembrete_1_min", 1440),
        "lembrete_2": _lembrete_atual("lembrete_2_min", 30),
        "lembrete_opcoes": LEMBRETE_OPCOES,
        "ufs": UFS,
        "modalidades": MODALIDADES,
        "intervalos": INTERVALOS,
        "mensagens": MENSAGENS,
        "pasta": str(Fabrica.caminho.parent),
        "reserva": Fabrica.reserva,
        "padrao": Fabrica.caminho == BANCO_PADRAO,
        "carga_status": config_db.ler(Fabrica, "carga_status"),
        "busca_definida": config_db.ler(Fabrica, "busca_definida"),
    }


modelos.env.globals["config_atual"] = contexto_config
modelos.env.globals["versao"] = VERSION


def _volta(chave: str) -> RedirectResponse:
    return RedirectResponse(f"/?abrir=config&m={chave}", status_code=303)


def _so_local(request: Request) -> None:
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403)


@router.get("/pastas/atalhos")
def pastas_atalhos(request: Request):
    _so_local(request)
    return {"atalhos": navegador_pastas.atalhos()}


@router.get("/pastas/listar")
def pastas_listar(request: Request, caminho: str):
    _so_local(request)
    try:
        return navegador_pastas.listar(caminho)
    except ValueError as erro:
        return JSONResponse({"erro": str(erro)}, status_code=400)


@router.post("/pastas/criar")
def pastas_criar(request: Request, pai: str = Form(...), nome: str = Form(...)):
    _so_local(request)
    try:
        return {"caminho": navegador_pastas.criar_pasta(pai, nome)}
    except ValueError as erro:
        return JSONResponse({"erro": str(erro)}, status_code=400)


@router.post("/telegram")
def configurar_telegram(token: str = Form(...)):
    token = token.strip()
    if not FORMATO_TOKEN.fullmatch(token):
        return _volta("token_invalido")
    try:
        usuario = validar_token(token)
    except TelegramError as erro:
        return _volta("sem_rede" if str(erro).startswith("falha de rede") else "token_recusado")

    config_db.gravar(Fabrica, "telegram_token", token)
    config_db.gravar(Fabrica, "telegram_usuario", usuario)
    config_db.gravar(Fabrica, "telegram_codigo", novo_codigo())
    config_db.gravar(Fabrica, "telegram_chat_id", None)
    return _volta("token_salvo")


@router.post("/telegram/verificar")
def verificar_telegram():
    token = config_db.ler(Fabrica, "telegram_token")
    codigo = config_db.ler(Fabrica, "telegram_codigo")
    if not token or not codigo:
        return _volta("nao_conectado")
    try:
        chat_id = verificar_pareamento(token, codigo)
    except TelegramError:
        return _volta("sem_rede")
    if chat_id is None:
        return _volta("nao_pareou")
    config_db.gravar(Fabrica, "telegram_chat_id", str(chat_id))
    config_db.gravar(Fabrica, "telegram_codigo", None)
    return _volta("pareado")


@router.post("/telegram/testar")
def testar_telegram():
    token = config_db.ler(Fabrica, "telegram_token")
    chat_id = config_db.ler(Fabrica, "telegram_chat_id")
    if not token or not chat_id:
        return _volta("nao_conectado")
    try:
        enviar(token, int(chat_id), "✅ Teste do Radar: o Telegram está conectado.")
    except TelegramError:
        return _volta("teste_falhou")
    return _volta("teste_ok")


@router.post("/telegram/desconectar")
def desconectar_telegram():
    for chave in ("telegram_token", "telegram_usuario", "telegram_codigo", "telegram_chat_id"):
        config_db.gravar(Fabrica, chave, None)
    return _volta("desconectado")


def _mover_para(destino: Path, padrao: bool) -> str:
    if not TRAVA.acquire(blocking=False):
        return "ocupado"
    try:
        if destino.resolve() == Fabrica.caminho.resolve():
            return "pasta_salva"

        existente = destino.exists()
        if not existente:
            try:
                origem = sqlite3.connect(Fabrica.caminho)
                try:
                    novo = sqlite3.connect(destino)
                    try:
                        origem.backup(novo)
                    finally:
                        novo.close()
                finally:
                    origem.close()
            except (OSError, sqlite3.Error):
                try:
                    destino.unlink(missing_ok=True)
                except OSError:
                    log.exception("não foi possível remover banco parcial")
                return "pasta_falhou"

        gravar_caminho(None if padrao else destino)
        antigo = Fabrica.caminho
        Fabrica.trocar(destino)
        if not existente and antigo.resolve() != destino.resolve():
            for caminho_antigo in (
                antigo,
                *(antigo.with_name(antigo.name + sufixo) for sufixo in ("-journal", "-wal", "-shm")),
            ):
                try:
                    caminho_antigo.unlink(missing_ok=True)
                except OSError as erro:
                    log.warning("não foi possível remover o banco antigo %s: %s", caminho_antigo, erro)
        return "pasta_existente" if existente else "pasta_salva"
    finally:
        TRAVA.release()


@router.post("/pasta")
def configurar_pasta(pasta: str = Form(...)):
    caminho = Path(pasta.strip()).expanduser()
    if not caminho.is_absolute() or not caminho.is_dir():
        return _volta("pasta_invalida")
    try:
        with tempfile.NamedTemporaryFile(dir=caminho):
            pass
    except OSError:
        return _volta("pasta_invalida")
    return _volta(_mover_para(caminho / "radar.db", False))


@router.post("/pasta/padrao")
def pasta_padrao():
    return _volta(_mover_para(BANCO_PADRAO, True))


@router.post("/busca")
def salvar_busca(
    request: Request,
    background_tasks: BackgroundTasks,
    uf: str = Form(""),
    modalidades: list[str] = Form([]),
    intervalo: str = Form("2"),
):
    try:
        modalidades_novas = ler_modalidades(Fabrica, ",".join(modalidades))
    except ValueError:
        return _volta("invalido")
    if (uf and uf not in UFS) or intervalo not in INTERVALOS:
        return _volta("invalido")

    uf_anterior = config_db.ler(Fabrica, "uf", "")
    mudou_uf = uf != uf_anterior
    carregadas_csv = config_db.ler(Fabrica, "carga_modalidades")
    carga_uf = config_db.ler(Fabrica, "carga_uf")
    if carga_uf not in (None, uf_anterior):
        carregadas = []
    elif carregadas_csv:
        carregadas = ler_modalidades(Fabrica, carregadas_csv)
    elif config_db.ler(Fabrica, "carga_feita") == "1":
        carregadas = ler_modalidades(
            Fabrica, config_db.ler(Fabrica, "modalidade", "6"),
        )
    else:
        carregadas = []
    if mudou_uf:
        carregadas = []
    modalidades_novas_csv = ",".join(str(modalidade) for modalidade in modalidades_novas)
    modalidade_compat = str(modalidades_novas[0])
    faltantes = [modalidade for modalidade in modalidades_novas
                 if modalidade not in carregadas]

    config_db.gravar(Fabrica, "uf", uf)
    config_db.gravar(Fabrica, "modalidade", modalidade_compat)
    config_db.gravar(Fabrica, "modalidades", modalidades_novas_csv)
    config_db.gravar(
        Fabrica, "carga_modalidades",
        ",".join(str(modalidade) for modalidade in carregadas) or None,
    )
    config_db.gravar(Fabrica, "carga_uf", uf or "")
    config_db.gravar(Fabrica, "intervalo_horas", intervalo)
    config_db.gravar(Fabrica, "busca_definida", "1")
    request.app.state.reagendar()

    precisa = mudou_uf or bool(faltantes) or config_db.ler(Fabrica, "carga_feita") != "1"
    if precisa:
        config_db.gravar(Fabrica, "carga_feita", None)
        background_tasks.add_task(carregar_base, Fabrica)
        return _volta("busca_recarga")
    return _volta("busca_salva")
