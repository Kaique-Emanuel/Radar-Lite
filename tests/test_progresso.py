import threading

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import ciclo
from app.core import progresso as progresso_modulo
from app.core.progresso import (
    PROGRESSO,
    Progresso,
    calcular_eta,
    calcular_percentual,
    formatar_numero_pt_br,
    limite_sem_progresso,
)
from app.storage.models import Base


def test_percentage_is_monotonic_and_marks_unknown_totals_as_estimated():
    percentual = calcular_percentual(4, 4, desconhecido=True)
    assert percentual == 99
    assert calcular_percentual(4, 8, percentual, desconhecido=True) == 99
    assert calcular_percentual(1, 4, percentual) == 99
    assert calcular_percentual(4, 4, finalizado=True) == 100


def test_eta_uses_ceiling_average_and_includes_minimum_for_unknown_units():
    assert calcular_eta([1.0, 1.1, 1.2], paginas_restantes=2) == 3
    assert calcular_eta(
        [1.0, 1.1, 1.2], paginas_restantes=2, unidades_desconhecidas=1,
    ) == 4


def test_eta_waits_for_three_page_samples():
    assert calcular_eta([20, 21], paginas_restantes=5) is None


def test_stall_threshold_uses_recent_latency_with_three_minute_floor():
    assert limite_sem_progresso([]) == 180
    assert limite_sem_progresso([29] * 8) == 180
    assert limite_sem_progresso([40] * 8) == 240


def test_long_operation_with_recent_pages_does_not_report_stall(monkeypatch):
    agora = [100.0]
    monkeypatch.setattr(progresso_modulo.time, "monotonic", lambda: agora[0])
    progresso = Progresso()
    progresso.iniciar("carga")
    progresso.definir_unidades([{
        "id": "carga:6", "etapa": "carga", "modalidade_id": 6,
        "modalidade": "Pregão eletrônico", "dia": None,
    }])

    for pagina in range(1, 1001):
        agora[0] += 29
        progresso.registrar_pagina("carga:6", pagina, 1000, 50, 45, 29)
    agora[0] += 30

    snapshot = progresso.snapshot()
    assert snapshot["segundos_sem_progresso"] == 30
    assert snapshot["limite_sem_progresso_segundos"] == 180
    assert snapshot["paginas_concluidas"] == 1000


def test_stall_timer_restarts_when_cycle_enters_pncp_phase(monkeypatch):
    agora = [100.0]
    monkeypatch.setattr(progresso_modulo.time, "monotonic", lambda: agora[0])
    progresso = Progresso()
    progresso.iniciar("enviando")
    agora[0] += 600

    progresso.mudar_etapa("coletando")

    snapshot = progresso.snapshot()
    assert snapshot["segundos_sem_progresso"] == 0
    assert snapshot["instante_inicio"] is not None


def test_snapshot_tracks_known_totals_and_unknown_remaining_units():
    progresso = Progresso()
    progresso.iniciar("carga")
    progresso.definir_unidades([
        {
            "id": "carga:8", "etapa": "carga", "modalidade_id": 8,
            "modalidade": "Dispensa", "dia": None,
        },
        {
            "id": "carga:6", "etapa": "carga", "modalidade_id": 6,
            "modalidade": "Pregão eletrônico", "dia": None,
        },
    ])
    progresso.ativar("carga:8")
    progresso.registrar_pagina("carga:8", 1, 4, 50, 37, 20)
    snapshot = progresso.snapshot()

    assert snapshot["modalidade"] == "Dispensa"
    assert snapshot["pagina"] == 1
    assert snapshot["total_fase"] == 4
    assert snapshot["paginas_concluidas"] == 1
    assert snapshot["total_estimado"] == 4
    assert snapshot["estimado"] is True
    assert snapshot["recebidas"] == 50
    assert snapshot["gravadas"] == 37
    assert snapshot["percentual"] == 25


def test_snapshot_is_safe_while_another_thread_records_pages():
    progresso = Progresso()
    progresso.iniciar("coletando")
    progresso.definir_unidades([
        {
            "id": "ciclo:2026-01-03:8", "etapa": "coletando",
            "modalidade_id": 8, "modalidade": "Dispensa", "dia": "hoje",
        },
    ])
    falhas = []

    def gravar():
        try:
            for pagina in range(1, 201):
                progresso.registrar_pagina(
                    "ciclo:2026-01-03:8", pagina, 200, 50, 40, 0.1,
                )
        except Exception as erro:
            falhas.append(erro)

    escritor = threading.Thread(target=gravar)
    escritor.start()
    while escritor.is_alive():
        snapshot = progresso.snapshot()
        assert 0 <= snapshot["percentual"] <= 99
        assert len(snapshot["duracoes_ultimas_paginas"]) <= 8
    escritor.join()

    assert not falhas
    assert progresso.snapshot()["paginas_concluidas"] == 200


def test_operation_context_clears_progress_after_success_and_error():
    progresso = Progresso()
    with progresso.operacao("carga"):
        assert progresso.snapshot()["etapa"] == "carga"
    assert progresso.snapshot()["etapa"] is None
    assert progresso.snapshot()["instante_inicio"] is None

    with pytest.raises(RuntimeError):
        with progresso.operacao("coletando"):
            raise RuntimeError("erro simulado")
    assert progresso.snapshot()["etapa"] is None
    assert progresso.snapshot()["duracoes_ultimas_paginas"] == []


def test_cycle_wrapper_clears_progress_after_success_and_error(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'progress.db'}")
    Base.metadata.create_all(engine)
    fabrica = sessionmaker(engine)
    monkeypatch.setattr(ciclo, "_ciclo", lambda _fabrica: {"novas": 0})

    try:
        ciclo.executar_ciclo(fabrica)
        assert PROGRESSO.snapshot()["etapa"] is None

        def falhar(_fabrica):
            raise RuntimeError("erro simulado")

        monkeypatch.setattr(ciclo, "_ciclo", falhar)
        with pytest.raises(RuntimeError, match="erro simulado"):
            ciclo.executar_ciclo(fabrica)
        assert PROGRESSO.snapshot()["etapa"] is None
        assert ciclo.TRAVA.locked() is False
    finally:
        engine.dispose()


def test_number_format_uses_pt_br_thousands_separator():
    assert formatar_numero_pt_br(1240) == "1.240"
    assert formatar_numero_pt_br(2_593_001) == "2.593.001"
