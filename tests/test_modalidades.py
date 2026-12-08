import pytest

from app.core.modalidades import MODALIDADES, ler_modalidades
from app.storage import config_db


def test_exposes_all_five_verified_modalities_in_ui_order():
    assert list(MODALIDADES.items()) == [
        ("6", "Pregão - Eletrônico"),
        ("8", "Dispensa"),
        ("4", "Concorrência - Eletrônica"),
        ("12", "Credenciamento"),
        ("9", "Inexigibilidade"),
    ]


def test_uses_legacy_modality_when_list_is_not_configured(session_factory):
    config_db.gravar(session_factory, "modalidade", "12")

    assert ler_modalidades(session_factory) == [12]


def test_reads_multiple_modalities(session_factory):
    config_db.gravar(session_factory, "modalidades", "6,8,4,12,9")

    assert ler_modalidades(session_factory) == [6, 8, 4, 12, 9]


@pytest.mark.parametrize("valor", ["", "6,", "6,6", "6,99", "abc"])
def test_rejects_empty_unknown_or_repeated_modalities(session_factory, valor):
    with pytest.raises(ValueError):
        ler_modalidades(session_factory, valor)


@pytest.fixture
def session_factory(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.storage.models import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    yield sessionmaker(engine)
    engine.dispose()
