import unicodedata


def normalizar(texto: str) -> str:
    """Minúsculas, sem acentos e com espaços simplificados."""
    decomposto = unicodedata.normalize("NFD", texto)
    sem_acento = "".join(c for c in decomposto if unicodedata.category(c) != "Mn")
    return " ".join(sem_acento.lower().split())