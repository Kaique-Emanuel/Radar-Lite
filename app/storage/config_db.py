from sqlalchemy.orm import sessionmaker

from app.storage.models import Configuracao


def ler(fabrica: sessionmaker, chave: str, padrao: str | None = None) -> str | None:
    with fabrica() as sessao:
        item = sessao.get(Configuracao, chave)
        return item.valor if item and item.valor is not None else padrao


def gravar(fabrica: sessionmaker, chave: str, valor: str | None) -> None:
    with fabrica() as sessao:
        item = sessao.get(Configuracao, chave)
        if item:
            item.valor = valor
        else:
            sessao.add(Configuracao(chave=chave, valor=valor))
        sessao.commit()