import sys

from app.config import caminho_banco
from app.core.matcher import licitacoes_do_interesse
from app.core.texto import normalizar
from app.storage.db import criar_banco
from app.storage.models import Interesse

termo = " ".join(sys.argv[1:]) or "merenda escolar"
_, Fabrica = criar_banco(caminho_banco())

interesse = Interesse(termo=termo, termo_norm=normalizar(termo), uf=None, valor_minimo=None)
achadas = licitacoes_do_interesse(Fabrica, interesse)

print(f"'{termo}': {len(achadas)} licitações abertas")
palavras = interesse.termo_norm.split()
for l in achadas[:8]:
    pos = l.objeto_norm.find(palavras[0])
    inicio = max(0, pos - 60)
    print("-", l.orgao, "|", l.municipio)
    print("   ...", l.objeto_norm[inicio:inicio + 200], "...")