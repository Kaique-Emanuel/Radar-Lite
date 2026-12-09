import ctypes
import errno
import logging
import os
import string
from getpass import getuser
from pathlib import Path

log = logging.getLogger(__name__)


def atalhos() -> list[dict]:
    itens = []

    try:
        pessoal = Path.home()
        itens.append({"nome": "Pasta pessoal", "caminho": str(pessoal), "icone": "📁"})
    except Exception:
        pass

    try:
        home = Path.home()
        for nome in ("Desktop", "Área de Trabalho", "Escritorio",
                     "OneDrive/Desktop", "OneDrive/Área de Trabalho"):
            try:
                pasta = home / nome
                if pasta.is_dir():
                    itens.append({"nome": "Área de Trabalho", "caminho": str(pasta), "icone": "🖥"})
                    break
            except Exception:
                continue
    except Exception:
        pass

    try:
        home = Path.home()
        for nomes, titulo, icone in (
            (("Documents", "Documentos"), "Documentos", "📁"),
            (("Downloads",), "Downloads", "📁"),
        ):
            for nome in nomes:
                try:
                    pasta = home / nome
                    if pasta.is_dir():
                        itens.append({"nome": titulo, "caminho": str(pasta), "icone": icone})
                        break
                except Exception:
                    continue
    except Exception:
        pass

    if os.name == "nt":
        for letra in string.ascii_uppercase:
            try:
                caminho = f"{letra}:\\"
                if not os.path.exists(caminho):
                    continue
                tipo = ctypes.windll.kernel32.GetDriveTypeW(caminho)
                if tipo == 2:
                    nome, icone = f"Pendrive ({letra}:)", "💾"
                elif tipo == 3:
                    nome, icone = f"Disco local ({letra}:)", "🗄"
                else:
                    nome, icone = f"Unidade ({letra}:)", "💾"
                itens.append({"nome": nome, "caminho": caminho, "icone": icone})
            except Exception:
                continue
    else:
        try:
            home_user = getuser()
        except Exception:
            home_user = ""
        bases = (Path("/media") / home_user, Path("/run/media") / home_user,
                 Path("/mnt"), Path("/Volumes"))
        for base in bases:
            try:
                for pasta in base.iterdir():
                    try:
                        if pasta.is_dir():
                            itens.append({
                                "nome": f"Pendrive/Disco: {pasta.name}",
                                "caminho": str(pasta),
                                "icone": "💾",
                            })
                    except Exception:
                        continue
            except Exception:
                continue

    return itens


def listar(caminho: str) -> dict:
    pasta = Path(caminho).expanduser()
    if not pasta.is_absolute():
        raise ValueError("Pasta inválida.")
    try:
        if not pasta.is_dir():
            raise ValueError("Pasta inválida.")
        pasta = pasta.resolve()
        subpastas = []
        for entrada in pasta.iterdir():
            if entrada.name.startswith("."):
                continue
            try:
                if entrada.is_dir():
                    subpastas.append(entrada.name)
            except OSError:
                continue
        subpastas.sort(key=str.casefold)
        subpastas = subpastas[:500]
        pai = str(pasta.parent) if pasta.parent != pasta else None
        return {
            "caminho": str(pasta),
            "pai": pai,
            "pastas": subpastas,
            "gravavel": os.access(pasta, os.W_OK),
        }
    except PermissionError:
        raise ValueError("Sem permissão para abrir esta pasta.") from None


def criar_pasta(pai: str, nome: str) -> str:
    nome = nome.strip()
    if (
        not nome
        or len(nome) > 80
        or nome in {".", ".."}
        or any(caractere in nome for caractere in '/\\:*?"<>|')
    ):
        raise ValueError("Nome inválido.")

    destino = Path(pai).expanduser() / nome
    try:
        destino.mkdir(exist_ok=False)
    except FileExistsError:
        raise ValueError("Já existe uma pasta com esse nome.") from None
    except PermissionError as erro:
        log.exception("sem permissão para criar pasta %s", destino)
        raise ValueError("Sem permissão para criar pasta aqui.") from erro
    except OSError as erro:
        log.exception("falha ao criar pasta %s", destino)
        detalhe = erro.strerror or errno.errorcode.get(erro.errno, "erro desconhecido")
        raise ValueError(f"Não consegui criar a pasta: {detalhe}") from erro
    return str(destino)
