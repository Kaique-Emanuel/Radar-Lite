from app.config import resolver_banco
from app.storage.db import criar_banco


class _Fabrica:
    """Fábrica de sessões trocável: permite mudar o banco sem reiniciar."""

    def __init__(self, caminho, reserva):
        self.caminho, self.reserva = caminho, reserva
        self._engine, self._fabrica = criar_banco(caminho)

    def __call__(self):
        return self._fabrica()

    def fechar(self):
        self._engine.dispose()

    def trocar(self, caminho):
        engine, fabrica = criar_banco(caminho)
        antigo = self._engine
        self.caminho, self.reserva = caminho, False
        self._engine, self._fabrica = engine, fabrica
        antigo.dispose()


Fabrica = _Fabrica(*resolver_banco())
