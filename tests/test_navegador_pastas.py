import errno
import logging

import pytest

from app.core import navegador_pastas


@pytest.mark.parametrize("nome", ["", "   "])
def test_create_folder_rejects_empty_name(tmp_path, nome):
    with pytest.raises(ValueError, match="Nome inválido"):
        navegador_pastas.criar_pasta(str(tmp_path), nome)


@pytest.mark.parametrize("nome", [".", "..", "pasta/invalida", "pasta\\invalida"])
def test_create_folder_rejects_invalid_name(tmp_path, nome):
    with pytest.raises(ValueError, match="Nome inválido"):
        navegador_pastas.criar_pasta(str(tmp_path), nome)


def test_create_folder_reports_existing_directory(tmp_path):
    (tmp_path / "existente").mkdir()

    with pytest.raises(ValueError, match="Já existe uma pasta com esse nome"):
        navegador_pastas.criar_pasta(str(tmp_path), "existente")


def test_create_folder_reports_and_logs_permission_error(
    tmp_path, monkeypatch, caplog,
):
    caminho = tmp_path / "sem-permissao"

    def negar_permissao(*_args, **_kwargs):
        raise PermissionError(errno.EACCES, "Permission denied", str(caminho))

    monkeypatch.setattr(type(caminho), "mkdir", negar_permissao)
    caplog.set_level(logging.ERROR, logger="app.core.navegador_pastas")

    with pytest.raises(ValueError, match="Sem permissão para criar pasta aqui"):
        navegador_pastas.criar_pasta(str(tmp_path), caminho.name)

    assert "PermissionError" in caplog.text
    assert str(caminho) in caplog.text


def test_create_folder_includes_readable_os_error_and_logs(
    tmp_path, monkeypatch, caplog,
):
    caminho = tmp_path / "falha"

    def falhar(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device", str(caminho))

    monkeypatch.setattr(type(caminho), "mkdir", falhar)
    caplog.set_level(logging.ERROR, logger="app.core.navegador_pastas")

    with pytest.raises(ValueError, match="Não consegui criar a pasta: No space left on device"):
        navegador_pastas.criar_pasta(str(tmp_path), caminho.name)

    assert "OSError" in caplog.text
    assert str(caminho) in caplog.text
