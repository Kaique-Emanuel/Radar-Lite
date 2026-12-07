from sqlalchemy import select

from app.config import caminho_banco
from app.storage.db import criar_banco
from app.storage.models import Licitacao

_, Fabrica = criar_banco(caminho_banco())
with Fabrica() as s:
    recentes = s.scalars(
        select(Licitacao).order_by(Licitacao.visto_em.desc()).limit(107)
    ).all()
    futuras = sum(1 for l in recentes if l.abertura and l.abertura > l.visto_em)
    encerradas = sum(1 for l in recentes if l.encerramento and l.encerramento < l.visto_em)
    print("abertura ainda no futuro ao gravar:", futuras)
    print("já encerradas ao gravar:", encerradas)
    for l in recentes[:5]:
        print(l.id, "| pub:", l.publicado_em, "| abre:", l.abertura, "| encerra:", l.encerramento)