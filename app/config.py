import json
import sys
from pathlib import Path

CONGELADO = getattr(sys, "frozen", False)
RAIZ = Path(sys.executable).parent if CONGELADO else Path(__file__).resolve().parent.parent
RECURSOS = Path(sys._MEIPASS) if CONGELADO else Path(__file__).resolve().parent.parent
CONFIG_JSON = RAIZ / "config.json"
BANCO_PADRAO = RAIZ / "dados" / "radar.db"
PASTA_LOGS = RAIZ / "logs"


def _ler_config() -> dict:
    try:
        dados = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return dados if isinstance(dados, dict) else {}


def resolver_banco() -> tuple[Path, bool]:
    dados = _ler_config()
    db_path = dados.get("db_path")
    if not db_path:
        return BANCO_PADRAO, False
    caminho = Path(db_path)
    if caminho.parent.is_dir():
        return caminho, False
    return BANCO_PADRAO, True


def gravar_caminho(caminho: Path | None) -> None:
    dados = _ler_config()
    if caminho is None:
        dados.pop("db_path", None)
    else:
        dados["db_path"] = str(caminho)
    CONFIG_JSON.write_text(json.dumps(dados, indent=2), encoding="utf-8")


def caminho_banco() -> Path:
    return resolver_banco()[0]