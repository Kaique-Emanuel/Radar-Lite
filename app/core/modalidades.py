from sqlalchemy.orm import sessionmaker

from app.storage import config_db

MODALIDADES = {
    "6": "Pregão - Eletrônico",
    "8": "Dispensa",
    "4": "Concorrência - Eletrônica",
    "12": "Credenciamento",
    "9": "Inexigibilidade",
}


def ler_modalidades(fabrica: sessionmaker, valor: str | None = None) -> list[int]:
    """Lê a configuração ou valida uma lista CSV de códigos de modalidade."""
    if valor is None:
        valor = config_db.ler(fabrica, "modalidades")
        modalidade_legada = config_db.ler(fabrica, "modalidade", "6")
        if valor is None:
            valor = modalidade_legada

    codigos = valor.split(",") if valor is not None else []
    codigos = [codigo.strip() for codigo in codigos]
    if (not codigos or any(codigo not in MODALIDADES for codigo in codigos)
            or len(codigos) != len(set(codigos))):
        raise ValueError("Selecione uma ou mais modalidades válidas.")
    return [int(codigo) for codigo in codigos]
