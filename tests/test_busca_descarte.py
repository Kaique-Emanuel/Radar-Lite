from datetime import datetime, timedelta
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.matcher import avisos_pendentes, licitacoes_do_interesse
from app.seguranca import SegurancaMiddleware
from app.storage.models import (
    Base,
    Configuracao,
    Interesse,
    Licitacao,
    Notificacao,
    Participacao,
)


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    import app.config as config

    monkeypatch.setattr(
        config, "resolver_banco", lambda: (tmp_path / "importacao.db", False),
    )
    from app.web import config_rotas, rotas

    engine = create_engine(
        f"sqlite:///{tmp_path / 'busca.db'}", connect_args={"timeout": 30},
    )
    Base.metadata.create_all(engine)
    sessao_fabrica = sessionmaker(engine)

    class FabricaTeste:
        caminho = tmp_path / "busca.db"
        reserva = False

        def __call__(self):
            return sessao_fabrica()

    fabrica = FabricaTeste()
    monkeypatch.setattr(config_rotas, "Fabrica", fabrica)
    monkeypatch.setattr(rotas, "Fabrica", fabrica)
    cargas = []

    def carregar_base_teste(fabrica_recebida):
        cargas.append((fabrica_recebida, config_rotas.TRAVA.locked()))

    monkeypatch.setattr(config_rotas, "carregar_base", carregar_base_teste)
    monkeypatch.setitem(rotas.modelos.env.globals, "mensagens_participacao", {})
    app = FastAPI()
    app.include_router(config_rotas.router)
    app.include_router(rotas.router)
    app.add_middleware(SegurancaMiddleware)
    app.state.reagendar = lambda: None
    with TestClient(app, base_url="http://localhost") as cliente:
        yield fabrica, cliente, cargas, config_rotas
    engine.dispose()


def _configurar(fabrica, uf="SP", modalidades="8", carregadas="8"):
    dados = {
        "uf": uf,
        "modalidade": modalidades.split(",")[0],
        "modalidades": modalidades,
        "carga_modalidades": carregadas,
        "carga_uf": uf,
        "carga_feita": "1",
        "intervalo_horas": "2",
        "busca_definida": "1",
    }
    with fabrica() as sessao:
        sessao.add_all(Configuracao(chave=chave, valor=valor)
                       for chave, valor in dados.items())
        sessao.commit()


def _preencher_banco(fabrica, com_notificacoes=True):
    agora = datetime.now()
    licitacoes = [
        ("correta", 8, "SP", "Dispensa"),
        ("modalidade-fora", 6, "SP", "Pregão - Eletrônico"),
        ("uf-fora", 8, "RJ", "Dispensa"),
        ("modalidade-e-uf-fora", 6, "RJ", "Pregão - Eletrônico"),
        ("participacao-modalidade", 6, "SP", "Pregão - Eletrônico"),
        ("participacao-uf", 8, "RJ", "Dispensa"),
    ]
    with fabrica() as sessao:
        sessao.add_all(
            Licitacao(
                id=id_licitacao,
                objeto="Compra para teste",
                objeto_norm="compra para teste",
                modalidade_id=modalidade_id,
                modalidade=nome,
                uf=uf,
                encerramento=agora + timedelta(days=1),
                visto_em=agora,
            )
            for id_licitacao, modalidade_id, uf, nome in licitacoes
        )
        interesse = Interesse(
            termo="compra teste",
            termo_norm="compra teste",
            uf=None,
            valor_minimo=None,
            criado_em=agora - timedelta(days=1),
        )
        sessao.add(interesse)
        sessao.flush()
        sessao.add_all([
            Participacao(
                licitacao_id="participacao-modalidade", sessao_em=agora,
            ),
            Participacao(licitacao_id="participacao-uf", sessao_em=agora),
        ])
        if com_notificacoes:
            sessao.add_all(
                Notificacao(licitacao_id=id_licitacao, interesse_id=interesse.id)
                for id_licitacao, *_ in licitacoes
            )
        sessao.commit()


def _formulario(**ajustes):
    dados = {
        "uf": "SP",
        "modalidades": ["8"],
        "intervalo": "2",
    }
    dados.update(ajustes)
    return dados


def _post(cliente, rota, dados):
    return cliente.post(
        rota, data=dados, headers={"Origin": "http://localhost"},
        follow_redirects=False,
    )


def test_preview_is_read_only_and_groups_candidates_and_preservations(ambiente):
    fabrica, cliente, _, _ = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)

    resposta = _post(cliente, "/config/busca/previa", _formulario())

    assert resposta.status_code == 200
    resumo = resposta.json()
    assert resumo["total_candidatas"] == 5
    assert resumo["total_apagar"] == 3
    assert resumo["total_preservadas"] == 2
    por_modalidade = {item["nome"]: item for item in resumo["por_modalidade"]}
    assert por_modalidade["Pregão - Eletrônico"] == {
        "nome": "Pregão - Eletrônico", "apagar": 2, "preservadas": 1,
    }
    assert por_modalidade["Dispensa"] == {
        "nome": "Dispensa", "apagar": 1, "preservadas": 1,
    }
    por_uf = {item["uf"]: item for item in resumo["por_uf"]}
    assert por_uf["SP"]["apagar"] == 1
    assert por_uf["SP"]["preservadas"] == 1
    assert por_uf["RJ"]["apagar"] == 2
    assert por_uf["RJ"]["preservadas"] == 1

    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(Licitacao)) == 6
        assert sessao.get(Configuracao, "modalidades").valor == "8"


def test_save_refuses_without_confirmation_even_for_existing_database_sobra(ambiente):
    fabrica, cliente, _, _ = ambiente
    _configurar(fabrica, modalidades="8", carregadas="8")
    _preencher_banco(fabrica)

    resposta = _post(cliente, "/config/busca", _formulario())

    assert resposta.status_code == 303
    assert "m=busca_confirmar" in resposta.headers["location"]
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(Licitacao)) == 6
        assert sessao.get(Configuracao, "modalidades").valor == "8"
        assert sessao.get(Configuracao, "intervalo_horas").valor == "2"


@pytest.mark.parametrize(
    "ajustes",
    [
        {"modalidades": []},
        {"uf": "XX"},
        {"intervalo": "99"},
    ],
)
def test_invalid_search_values_are_not_saved(ambiente, ajustes):
    fabrica, cliente, _, _ = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)

    resposta = _post(cliente, "/config/busca", _formulario(**ajustes))

    assert resposta.status_code == 303
    assert "m=invalido" in resposta.headers["location"]
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(Licitacao)) == 6
        assert sessao.get(Configuracao, "modalidades").valor == "8"
        assert sessao.get(Configuracao, "uf").valor == "SP"
        assert sessao.get(Configuracao, "intervalo_horas").valor == "2"


def test_confirmed_save_removes_only_unpreserved_candidates_and_notifications(ambiente):
    fabrica, cliente, cargas, _ = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)
    previa = _post(cliente, "/config/busca/previa", _formulario()).json()

    resposta = _post(
        cliente, "/config/busca",
        _formulario(confirmar_apagar="1"),
    )

    assert resposta.status_code == 303
    assert f"apagadas={previa['total_apagar']}" in resposta.headers["location"]
    assert "carregando" not in resposta.headers["location"]
    assert cargas == []
    pagina = cliente.get(resposta.headers["location"])
    assert "Salvo. 3 licitações apagadas." in pagina.text
    assert "As novas estão carregando em segundo plano." not in pagina.text
    with fabrica() as sessao:
        assert set(sessao.scalars(select(Licitacao.id))) == {
            "correta", "participacao-modalidade", "participacao-uf",
        }
        assert set(sessao.scalars(select(Notificacao.licitacao_id))) == {
            "correta", "participacao-modalidade", "participacao-uf",
        }
        assert sessao.get(Interesse, 1) is not None
        assert sessao.get(Configuracao, "modalidades").valor == "8"
        assert sessao.get(Configuracao, "carga_modalidades").valor == "8"


def test_saved_search_shows_only_saved_for_zero_deletions(ambiente):
    fabrica, cliente, _, _ = ambiente
    _configurar(fabrica)

    resposta = _post(cliente, "/config/busca", _formulario())

    assert resposta.status_code == 303
    assert "apagadas=0" in resposta.headers["location"]
    pagina = cliente.get(resposta.headers["location"])
    assert "Salvo." in pagina.text
    assert "0 licitações apagadas" not in pagina.text


def test_saved_search_message_uses_singular_for_one_deletion(ambiente):
    _, cliente, _, _ = ambiente

    pagina = cliente.get("/?apagadas=1")

    assert "Salvo. 1 licitação apagada." in pagina.text
    assert "1 licitações apagadas" not in pagina.text


def test_saved_search_message_formats_thousands(ambiente):
    _, cliente, _, _ = ambiente

    pagina = cliente.get("/?apagadas=2593")

    assert "Salvo. 2.593 licitações apagadas." in pagina.text


def test_setup_saves_search_interest_and_registration_flag(ambiente):
    fabrica, cliente, cargas, _ = ambiente

    resposta = _post(
        cliente,
        "/config/cadastro",
        {
            "uf": "SP",
            "modalidades": ["6", "8"],
            "intervalo": "3",
            "termo": "merenda escolar",
            "interesse_uf": "SP",
            "valor_minimo": "50.000,00",
            "avisar_abertas": "on",
        },
    )

    assert resposta.status_code == 303
    with fabrica() as sessao:
        assert sessao.get(Configuracao, "cadastro_v2").valor == "1"
        assert sessao.get(Configuracao, "busca_definida").valor == "1"
        assert sessao.get(Configuracao, "modalidades").valor == "6,8"
        interesse = sessao.scalar(select(Interesse))
        assert interesse.termo == "merenda escolar"
        assert interesse.uf == "SP"
        assert interesse.valor_minimo == 50000
        assert interesse.criado_em.year == 1999
    assert len(cargas) == 1


def test_new_install_opens_setup_with_recommended_modalities(ambiente):
    _, cliente, _, _ = ambiente

    pagina = cliente.get("/")

    assert 'data-cadastro-auto="1"' in pagina.text
    assert 'id="modal-cadastro"' in pagina.text
    assert 'data-cadastro-bloqueado="1"' in pagina.text
    assert "Configurar depois" in pagina.text
    assert "Sem uma busca definida" in pagina.text
    assert re.search(r'value="6"\s+checked', pagina.text)
    assert re.search(r'value="8"\s+checked', pagina.text)


def test_legacy_setup_is_prefilled_and_repeats_until_completed(ambiente):
    fabrica, cliente, _, _ = ambiente
    _configurar(fabrica, uf="SP", modalidades="8", carregadas="8")
    with fabrica() as sessao:
        sessao.add(Configuracao(chave="cadastro_v2", valor="0"))
        sessao.commit()

    pagina = cliente.get("/")

    assert 'data-cadastro-auto="1"' in pagina.text
    assert "A configuração inicial ganhou novas opções." in pagina.text
    assert '<option value="SP" selected>SP</option>' in pagina.text
    assert '<option value="2" selected>2 horas</option>' in pagina.text
    assert re.search(r'value="8"\s+checked', pagina.text)
    assert not re.search(r'value="6"\s+checked', pagina.text)

    with fabrica() as sessao:
        sessao.get(Configuracao, "cadastro_v2").valor = "1"
        sessao.commit()
    concluida = cliente.get("/")
    assert 'data-cadastro-auto="0"' in concluida.text


def test_settings_form_warns_when_state_is_all(ambiente):
    fabrica, cliente, _, _ = ambiente
    _configurar(fabrica, uf="", modalidades="8", carregadas="8")

    pagina = cliente.get("/")

    formulario_config = pagina.text.split('action="/config/busca"', 1)[1].split("</form>", 1)[0]
    aviso = formulario_config.split("data-aviso-demora", 1)[1].split(">", 1)[0]
    assert "hidden" not in aviso


def test_legacy_setup_without_changes_only_sets_flag(ambiente):
    fabrica, cliente, cargas, _ = ambiente
    _configurar(fabrica, modalidades="6,8", carregadas="6,8")
    _preencher_banco(fabrica)
    with fabrica() as sessao:
        sessao.add(Configuracao(chave="cadastro_v2", valor="0"))
        sessao.commit()

    resposta = _post(
        cliente,
        "/config/cadastro",
        {
            "uf": "SP",
            "modalidades": ["6", "8"],
            "intervalo": "2",
        },
    )

    assert resposta.status_code == 303
    assert cargas == []
    with fabrica() as sessao:
        assert sessao.get(Configuracao, "cadastro_v2").valor == "1"
        assert sessao.scalar(select(func.count()).select_from(Licitacao)) == 6
        assert sessao.get(Configuracao, "carga_feita").valor == "1"


@pytest.mark.parametrize(
    "ajustes",
    [
        {"modalidades": []},
        {"uf": "XX"},
        {"intervalo": "99"},
        {"termo": "x"},
        {"termo": "termo válido", "valor_minimo": "abc"},
    ],
)
def test_setup_rejects_invalid_values_without_saving(ambiente, ajustes):
    fabrica, cliente, cargas, _ = ambiente
    dados = {
        "uf": "SP",
        "modalidades": ["8"],
        "intervalo": "2",
        "termo": "",
        "valor_minimo": "",
    }
    dados.update(ajustes)

    resposta = _post(cliente, "/config/cadastro", dados)

    assert resposta.status_code == 303
    assert "m=invalido" in resposta.headers["location"]
    assert cargas == []
    with fabrica() as sessao:
        assert sessao.get(Configuracao, "busca_definida") is None
        assert sessao.get(Configuracao, "cadastro_v2") is None
        assert sessao.scalar(select(func.count()).select_from(Interesse)) == 0


def test_settings_and_setup_share_the_same_save_service(ambiente, monkeypatch):
    fabrica, cliente, _, config_rotas = ambiente
    servico_original = config_rotas.salvar_busca_servico
    chamadas = []

    def observar(*args, **kwargs):
        chamadas.append(kwargs.get("cadastro", False))
        return servico_original(*args, **kwargs)

    monkeypatch.setattr(config_rotas, "salvar_busca_servico", observar)
    busca = _post(cliente, "/config/busca", _formulario())
    cadastro = _post(
        cliente,
        "/config/cadastro",
        {"uf": "SP", "modalidades": ["8"], "intervalo": "2"},
    )

    assert busca.status_code == 303
    assert cadastro.status_code == 303
    assert chamadas == [False, True]
    with fabrica() as sessao:
        assert sessao.get(Configuracao, "cadastro_v2").valor == "1"


def test_cycles_are_not_scheduled_or_run_before_search_setup(ambiente, monkeypatch):
    from app import main

    agendamentos = []
    scheduler = type(
        "SchedulerFake",
        (),
        {
            "get_job": lambda _self, _job_id: None,
            "add_job": lambda _self, *args, **kwargs: agendamentos.append(args),
        },
    )()
    executados = []
    monkeypatch.setattr(main, "agendador", scheduler)
    monkeypatch.setattr(
        main.config_db, "ler",
        lambda _fabrica, chave, padrao=None: None,
    )
    monkeypatch.setattr(main, "executar_ciclo", lambda _fabrica: executados.append(True))

    main.agendar()
    main.rodar_ciclo()

    assert agendamentos == []
    assert executados == []


def test_adding_modality_schedules_load_after_releasing_lock(ambiente):
    fabrica, cliente, cargas, _ = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)

    resposta = _post(
        cliente, "/config/busca",
        _formulario(modalidades=["8", "6"], confirmar_apagar="1"),
    )

    assert resposta.status_code == 303
    assert "carregando=1" in resposta.headers["location"]
    assert len(cargas) == 1
    assert cargas[0] == (fabrica, False)
    with fabrica() as sessao:
        assert sessao.get(Configuracao, "modalidades").valor == "8,6"
        assert sessao.get(Configuracao, "carga_modalidades").valor == "8"


def test_changing_uf_clears_loaded_modalities_before_reload(ambiente):
    fabrica, cliente, cargas, _ = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)

    resposta = _post(
        cliente, "/config/busca",
        _formulario(uf="RJ", confirmar_apagar="1"),
    )

    assert resposta.status_code == 303
    assert "carregando=1" in resposta.headers["location"]
    assert len(cargas) == 1
    assert cargas[0] == (fabrica, False)
    with fabrica() as sessao:
        assert sessao.get(Configuracao, "uf").valor == "RJ"
        assert sessao.get(Configuracao, "carga_uf").valor == "RJ"
        assert sessao.get(Configuracao, "carga_modalidades").valor is None


def test_vacuum_lock_failure_is_logged_and_reported_without_undoing_save(
    ambiente, monkeypatch, caplog,
):
    fabrica, cliente, _, config_rotas = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)

    def falhar_vacuum(_fabrica):
        raise OperationalError("VACUUM", {}, RuntimeError("database is locked"))

    monkeypatch.setattr(config_rotas, "_vacuum", falhar_vacuum)
    resposta = _post(
        cliente, "/config/busca",
        _formulario(confirmar_apagar="1"),
    )

    assert resposta.status_code == 303
    assert "apagadas=3" in resposta.headers["location"]
    assert "compactacao_falhou=1" in resposta.headers["location"]
    pagina = cliente.get(resposta.headers["location"])
    assert "o banco não pôde ser compactado agora" in pagina.text
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(Licitacao)) == 3
    assert "não foi possível compactar o banco" in caplog.text


def test_filter_opportunities_and_pending_alerts_to_current_search(ambiente):
    fabrica, _, _, _ = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica, com_notificacoes=False)
    with fabrica() as sessao:
        interesse = sessao.scalar(select(Interesse))
        ids_interesse = {
            licitacao.id for licitacao in licitacoes_do_interesse(fabrica, interesse)
        }

    assert ids_interesse == {"correta"}
    assert avisos_pendentes(fabrica) == [("correta", 1)]


def test_post_routes_keep_origin_protection_and_lock_behavior(ambiente):
    fabrica, cliente, _, config_rotas = ambiente
    _configurar(fabrica)
    _preencher_banco(fabrica)

    sem_origem = cliente.post(
        "/config/busca/previa", data=_formulario(), follow_redirects=False,
    )
    assert sem_origem.status_code == 403

    config_rotas.TRAVA.acquire()
    try:
        resposta = _post(
            cliente, "/config/busca",
            _formulario(confirmar_apagar="1"),
        )
    finally:
        config_rotas.TRAVA.release()
    assert resposta.status_code == 303
    assert "m=ocupado" in resposta.headers["location"]
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(Licitacao)) == 6


def test_saving_search_during_initial_load_shows_load_specific_message(ambiente):
    fabrica, cliente, _, config_rotas = ambiente
    _configurar(fabrica)
    config_rotas.config_db.gravar(fabrica, "carga_status", "rodando")
    config_rotas.TRAVA.acquire()
    try:
        resposta = _post(
            cliente, "/config/busca",
            _formulario(confirmar_apagar="1"),
        )
    finally:
        config_rotas.TRAVA.release()

    assert resposta.status_code == 303
    assert "m=carga_ocupada" in resposta.headers["location"]
    pagina = cliente.get(resposta.headers["location"])
    assert "Há uma carga em andamento; acompanhe a barra." in pagina.text


def test_apagadas_query_parameter_is_validated_as_nonnegative_integer(ambiente):
    _, cliente, _, _ = ambiente

    assert cliente.get("/?apagadas=1").status_code == 200
    assert cliente.get("/?apagadas=x").status_code == 422
    assert cliente.get("/?apagadas=-1").status_code == 422
