from datetime import datetime

from sqlalchemy import func, select

from app.core.matcher import avisos_pendentes, casa
from app.estado import Fabrica
from app.storage import config_db
from app.storage.models import Interesse, Licitacao, Notificacao

print("banco:", Fabrica.caminho)
print("telegram conectado:", bool(config_db.ler(Fabrica, "telegram_chat_id")))
print("busca (uf, modalidade, intervalo em h):", config_db.ler(Fabrica, "uf"),
      config_db.ler(Fabrica, "modalidade"), config_db.ler(Fabrica, "intervalo_horas", "2"))

agora = datetime.now()
pendentes = avisos_pendentes(Fabrica)
with Fabrica() as s:
    print("licitações no banco:", s.scalar(select(func.count()).select_from(Licitacao)))
    print("última gravada pela coleta em:", s.scalar(select(func.max(Licitacao.visto_em))))
    abertas = list(s.scalars(select(Licitacao).where(Licitacao.encerramento > agora)))
    for i in s.scalars(select(Interesse)):
        casam = [l for l in abertas if casa(l, i)]
        novas = [l for l in casam if l.visto_em >= i.criado_em]
        avisadas = s.scalar(select(func.count()).select_from(Notificacao)
                            .where(Notificacao.interesse_id == i.id))
        pend = sum(1 for _, iid in pendentes if iid == i.id)
        print(f"- '{i.termo}' ativo={i.ativo} criado={i.criado_em:%d/%m/%Y %H:%M} | "
              f"abertas que casam={len(casam)} | chegaram depois do interesse={len(novas)} | "
              f"já avisadas={avisadas} | pendentes={pend}")