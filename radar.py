import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import sys

from app.sistema import caixa, configurar_logs, icone_imagem

PORTA = 8765
URL = f"http://localhost:{PORTA}"
log = logging.getLogger("radar")


def _estado_porta() -> str:
    try:
        conexao = socket.create_connection(("127.0.0.1", PORTA), timeout=1)
    except OSError:
        return "livre"
    conexao.close()
    try:
        with urllib.request.urlopen(URL + "/saude", timeout=2) as resposta:
            dados = json.loads(resposta.read())
        return "radar" if dados.get("ok") is True else "ocupada"
    except (OSError, ValueError, urllib.error.URLError):
        return "ocupada"


def _radar_responde() -> bool:
    try:
        with urllib.request.urlopen(URL + "/saude", timeout=1) as resposta:
            dados = json.loads(resposta.read())
        return dados.get("ok") is True
    except (OSError, ValueError, urllib.error.URLError):
        return False


def main() -> None:
    servidor = None
    thread_servidor = None
    icone = None
    sair = threading.Event()
    fabrica = None
    try:
        configurar_logs()
        import uvicorn

        estado_porta = _estado_porta()
        if estado_porta == "radar":
            if os.getenv("RADAR_SEM_NAVEGADOR") is None:
                webbrowser.open(URL)
            return
        if estado_porta == "ocupada":
            caixa("Radar", "A porta local do Radar já está sendo usada por outro programa.")
            return

        from app.core.ciclo import TRAVA
        from app.estado import Fabrica
        from app.main import app

        fabrica = Fabrica

        def encerrar(forcar: bool = False) -> bool:
            if TRAVA.locked() and not forcar:
                return False
            sair.set()
            if icone is not None:
                icone.stop()
            return True

        app.state.encerrar = encerrar
        servidor = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=PORTA, log_config=None,
        ))
        thread_servidor = threading.Thread(target=servidor.run, daemon=True)
        thread_servidor.start()

        limite = time.monotonic() + 20
        while time.monotonic() < limite and not _radar_responde():
            if not thread_servidor.is_alive():
                raise RuntimeError("servidor não iniciou")
            time.sleep(0.25)
        if not _radar_responde():
            raise TimeoutError("servidor não ficou pronto a tempo")

        if os.getenv("RADAR_SEM_NAVEGADOR") is None:
            webbrowser.open(URL)

        if sys.platform != "linux" and os.getenv("RADAR_SEM_BANDEJA") is None:
            try:
                import pystray
            except Exception:
                pystray = None
            if pystray is not None:
                def abrir_radar(_icone, _item) -> None:
                    webbrowser.open(URL)

                def sair_radar(_icone, _item) -> None:
                    if TRAVA.locked() and not caixa(
                        "Radar",
                        "Há uma verificação em andamento. Sair mesmo assim?",
                        perguntar=True,
                    ):
                        return
                    encerrar(forcar=True)

                icone = pystray.Icon(
                    "radar",
                    icone_imagem(),
                    "Radar de Licitações",
                    menu=pystray.Menu(
                        pystray.MenuItem("Abrir Radar", abrir_radar, default=True),
                        pystray.MenuItem("Sair", sair_radar),
                    ),
                )
                icone.run()
            else:
                sair.wait()
        else:
            sair.wait()
    except KeyboardInterrupt:
        sair.set()
    except Exception:
        log.exception("falha fatal ao iniciar o Radar")
        caixa("Radar", "Não foi possível iniciar. Veja a pasta logs.")
    finally:
        if servidor is not None:
            servidor.should_exit = True
        if thread_servidor is not None:
            thread_servidor.join(timeout=15)
        if fabrica is not None:
            fabrica.fechar()
        log.info("Radar encerrado")


if __name__ == "__main__":
    main()
