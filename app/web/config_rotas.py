import logging
import re
import sqlite3
import tempfile
from pathlib import Path
from app.core import atualizacao

from app.core import telegram as tg
from app.core.lembretes import OFFSETS_PERMITIDOS
from app.core import navegador_pastas
from app.core.qr import qr_data_uri
from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import OperationalError

from app.config import BANCO_PADRAO, gravar_caminho
from app.core.busca import apagar_fora_da_busca, resumo_descarte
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
from app.storage.models import Configuracao
from app.web.rotas import UFS, modelos, preparar_interesse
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
    "busca_confirmar": (
        "warning",
        "Há licitações fora da busca atual. Confira a prévia e confirme para apagar.",
    ),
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
    "carga_ocupada": (
        "warning",
        "Há uma carga em andamento; acompanhe a barra.",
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
    busca_definida = config_db.ler(Fabrica, "busca_definida")
    modalidades_selecionadas = [
        str(modalidade) for modalidade in ler_modalidades(Fabrica)
    ]
    if busca_definida != "1" and config_db.ler(Fabrica, "modalidades") is None:
        modalidades_selecionadas = ["6", "8"]
    return {
        "conectado": bool(config_db.ler(Fabrica, "telegram_chat_id")),
        "usuario": usuario,
        "link": link,
        "qr": qr_data_uri(link) if link else None,
        "uf": config_db.ler(Fabrica, "uf", ""),
        "modalidades_selecionadas": modalidades_selecionadas,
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
        "carga_feita": config_db.ler(Fabrica, "carga_feita"),
        "busca_definida": busca_definida,
        "cadastro_v2": config_db.ler(Fabrica, "cadastro_v2", "0"),
    }


modelos.env.globals["config_atual"] = contexto_config
modelos.env.globals["versao"] = VERSION
modelos.env.globals["nova_versao"] = atualizacao.nova_versao
modelos.env.globals["link_atualizacao"] = atualizacao.LINK


def _volta(chave: str, apagadas: int | None = None,
           carregando: bool = False,
           compactacao_falhou: bool = False,
           abrir: str = "config") -> RedirectResponse:
    destino = f"/?abrir={abrir}&m={chave}"
    if apagadas is not None:
        destino += f"&apagadas={apagadas}"
    if carregando:
        destino += "&carregando=1"
    if compactacao_falhou:
        destino += "&compactacao_falhou=1"
    return RedirectResponse(destino, status_code=303)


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
def pastas_criar(request: Request, pai: str = Form(...), nome: str = Form("")):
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


@router.post("/busca/previa")
def previa_busca(
    uf: str = Form(""),
    modalidades: list[str] = Form([]),
    intervalo: str = Form("2"),
):
    try:
        modalidades_novas = ler_modalidades(Fabrica, ",".join(modalidades))
    except ValueError:
        return JSONResponse(
            {"erro": "Selecione ao menos uma modalidade válida."}, status_code=400,
        )
    if (uf and uf not in UFS) or intervalo not in INTERVALOS:
        return JSONResponse(
            {"erro": "Estado ou intervalo inválido."}, status_code=400,
        )
    with Fabrica() as sessao:
        return resumo_descarte(sessao, modalidades_novas, uf or None)


def salvar_busca_servico(
    request: Request,
    background_tasks: BackgroundTasks,
    uf: str,
    modalidades: list[str],
    intervalo: str,
    confirmar_apagar: str = "",
    cadastro: bool = False,
    termo: str = "",
    interesse_uf: str = "",
    valor_minimo: str = "",
    avisar_abertas: str = "",
):
    abrir = "cadastro" if cadastro else "config"
    try:
        modalidades_novas = ler_modalidades(Fabrica, ",".join(modalidades))
    except ValueError:
        return _volta("invalido", abrir=abrir)
    if (uf and uf not in UFS) or intervalo not in INTERVALOS:
        return _volta("invalido", abrir=abrir)
    interesse_novo = None
    if termo.strip() or valor_minimo.strip() or interesse_uf.strip() or avisar_abertas == "on":
        try:
            interesse_novo = preparar_interesse(
                termo, interesse_uf, valor_minimo, avisar_abertas,
            )
        except ValueError:
            return _volta("invalido", abrir=abrir)

    if not TRAVA.acquire(blocking=False):
        return _volta(
            "carga_ocupada"
            if config_db.ler(Fabrica, "carga_status") == "rodando"
            else "ocupado",
            abrir=abrir,
        )
    precisa = False
    removidas = 0
    compactacao_falhou = False
    try:
        with Fabrica() as sessao:
            with sessao.begin():
                item_uf = sessao.get(Configuracao, "uf")
                uf_anterior = item_uf.valor if item_uf and item_uf.valor else ""
                item_modalidades = sessao.get(Configuracao, "modalidades")
                if item_modalidades and item_modalidades.valor:
                    modalidades_anteriores = ler_modalidades(
                        Fabrica, item_modalidades.valor,
                    )
                else:
                    item_legada = sessao.get(Configuracao, "modalidade")
                    modalidades_anteriores = ler_modalidades(
                        Fabrica,
                        item_legada.valor if item_legada and item_legada.valor else "6",
                    )
                item_intervalo = sessao.get(Configuracao, "intervalo_horas")
                intervalo_anterior = item_intervalo.valor if item_intervalo else "2"
                item_busca = sessao.get(Configuracao, "busca_definida")
                busca_existente = bool(item_busca and item_busca.valor == "1")
                sem_mudancas = (
                    busca_existente
                    and uf == uf_anterior
                    and modalidades_novas == modalidades_anteriores
                    and intervalo == intervalo_anterior
                )
                if cadastro and sem_mudancas:
                    if interesse_novo:
                        sessao.add(interesse_novo)
                    precisa = False
                else:
                    resumo = resumo_descarte(
                        sessao, modalidades_novas, uf or None,
                    )
                    if resumo["total_apagar"]:
                        if confirmar_apagar != "1":
                            return _volta("busca_confirmar", abrir=abrir)
                        removidas = apagar_fora_da_busca(
                            sessao, modalidades_novas, uf or None,
                        )

                if cadastro and sem_mudancas:
                    item_flag = sessao.get(Configuracao, "cadastro_v2")
                    if item_flag:
                        item_flag.valor = "1"
                    else:
                        sessao.add(Configuracao(chave="cadastro_v2", valor="1"))
                else:
                    mudou_uf = uf != uf_anterior
                    item_carga_uf = sessao.get(Configuracao, "carga_uf")
                    carga_uf = item_carga_uf.valor if item_carga_uf else None
                    item_carregadas = sessao.get(Configuracao, "carga_modalidades")
                    carregadas_csv = item_carregadas.valor if item_carregadas else None
                    item_feita = sessao.get(Configuracao, "carga_feita")

                    if mudou_uf or carga_uf not in (None, uf_anterior):
                        carregadas = []
                    elif carregadas_csv:
                        carregadas = ler_modalidades(Fabrica, carregadas_csv)
                    elif item_feita and item_feita.valor == "1":
                        item_legada = sessao.get(Configuracao, "modalidade")
                        carregadas = ler_modalidades(
                            Fabrica,
                            item_legada.valor if item_legada and item_legada.valor else "6",
                        )
                    else:
                        carregadas = []

                    carregadas = [
                        modalidade for modalidade in carregadas
                        if modalidade in modalidades_novas
                    ]
                    faltantes = [
                        modalidade for modalidade in modalidades_novas
                        if modalidade not in carregadas
                    ]
                    precisa = (
                        mudou_uf or bool(faltantes)
                        or not (item_feita and item_feita.valor == "1")
                    )
                    valores = {
                        "uf": uf,
                        "modalidade": str(modalidades_novas[0]),
                        "modalidades": ",".join(str(item) for item in modalidades_novas),
                        "carga_modalidades": (
                            ",".join(str(item) for item in carregadas) or None
                        ),
                        "carga_uf": uf or "",
                        "intervalo_horas": intervalo,
                        "busca_definida": "1",
                    }
                    if precisa:
                        valores["carga_feita"] = None
                    if cadastro:
                        valores["cadastro_v2"] = "1"
                    for chave, valor in valores.items():
                        item = sessao.get(Configuracao, chave)
                        if item:
                            item.valor = valor
                        else:
                            sessao.add(Configuracao(chave=chave, valor=valor))
                    if interesse_novo:
                        sessao.add(interesse_novo)

        if removidas:
            try:
                _vacuum(Fabrica)
            except OperationalError:
                log.exception("não foi possível compactar o banco após apagar licitações")
                compactacao_falhou = True
    finally:
        TRAVA.release()

    request.app.state.reagendar()
    if precisa:
        rodar_carga = getattr(request.app.state, "rodar_carga", carregar_base)
        background_tasks.add_task(rodar_carga, Fabrica)

    return _volta(
        "busca_salva", apagadas=removidas, carregando=precisa,
        compactacao_falhou=compactacao_falhou,
    )


@router.post("/busca", include_in_schema=False)
def salvar_busca(
    request: Request,
    background_tasks: BackgroundTasks,
    uf: str = Form(""),
    modalidades: list[str] = Form([]),
    intervalo: str = Form("2"),
    confirmar_apagar: str = Form(""),
):
    return salvar_busca_servico(
        request, background_tasks, uf, modalidades, intervalo, confirmar_apagar,
    )


@router.post("/cadastro", include_in_schema=False)
def salvar_cadastro(
    request: Request,
    background_tasks: BackgroundTasks,
    uf: str = Form(""),
    modalidades: list[str] = Form([]),
    intervalo: str = Form("2"),
    confirmar_apagar: str = Form(""),
    termo: str = Form(""),
    interesse_uf: str = Form(""),
    valor_minimo: str = Form(""),
    avisar_abertas: str = Form(""),
):
    return salvar_busca_servico(
        request, background_tasks, uf, modalidades, intervalo,
        confirmar_apagar, cadastro=True, termo=termo, interesse_uf=interesse_uf,
        valor_minimo=valor_minimo, avisar_abertas=avisar_abertas,
    )


def _vacuum(fabrica) -> None:
    with fabrica() as sessao:
        engine = sessao.get_bind()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conexao:
        conexao.exec_driver_sql("PRAGMA busy_timeout = 30000")
        conexao.exec_driver_sql("VACUUM")
