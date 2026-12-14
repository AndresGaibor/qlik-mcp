"""Comandos del CLI: el cableado (argumentos -> funcion -> salida y codigo de retorno).

La logica de cada modulo ya se prueba aparte (tasks, automate, reload, calibrate...). Aqui se
comprueba lo que solo se puede ver desde el punto de entrada: que cada subcomando llame a su
funcion, imprima lo que el usuario necesita y devuelva el codigo que dice `docs/OPERACION.md`.
Todo con dobles: sin tenant, sin red y sin `qlik`.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import automate, calibrate, cli, doctor, mcp, reload, setup, tasks  # noqa: E402
from emulator.bridge import BridgeError, DryRun, SafetyError  # noqa: E402


@pytest.fixture
def puente(monkeypatch):
    """`make_bridge` devuelve un objeto cualquiera: las funciones del modulo estan dobladas."""
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: object())


# ----- task ---------------------------------------------------------------------------------
def codigo(argv):
    """`task` y otros subcomandos salen con `sys.exit(codigo)`: devuelven el codigo, no lo retornan."""
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    return exc.value.code


def test_flow_e_ui_estan_apagados_sin_opt_in(monkeypatch, capsys):
    monkeypatch.delenv("DFEMU_ALLOW_UI", raising=False)
    monkeypatch.delenv("DFEMU_MCP_ALLOW_UI", raising=False)
    assert cli.main(["ui", "state"]) == 2
    assert cli.main(["flow", "show", "emu_demo"]) == 2
    assert "DFEMU_ALLOW_UI=1" in capsys.readouterr().err


def test_flow_types_no_necesita_la_interfaz(monkeypatch):
    monkeypatch.delenv("DFEMU_ALLOW_UI", raising=False)
    monkeypatch.delenv("DFEMU_MCP_ALLOW_UI", raising=False)
    assert cli.main(["flow", "types"]) == 0


@pytest.mark.parametrize("variable", ["DFEMU_ALLOW_UI", "DFEMU_MCP_ALLOW_UI"])
def test_la_variable_de_opt_in_deja_pasar_ui(monkeypatch, variable):
    from emulator import uictl
    monkeypatch.delenv("DFEMU_ALLOW_UI", raising=False)
    monkeypatch.delenv("DFEMU_MCP_ALLOW_UI", raising=False)
    monkeypatch.setenv(variable, "1")
    monkeypatch.setattr(uictl, "main", lambda argv: 0)
    assert cli.main(["ui", "state"]) == 0


def test_task_ls_lista_las_tareas(monkeypatch, puente, capsys):
    monkeypatch.setattr(tasks, "list_tasks", lambda b, app: [{"id": "t1", "enabled": True, "name": "emu_diaria"}])
    assert codigo(["task", "ls", "app1"]) == 0
    assert "t1  habilitada  emu_diaria" in capsys.readouterr().out


def test_task_schedule_y_chain(monkeypatch, puente, capsys):
    monkeypatch.setattr(tasks, "schedule", lambda *a, **k: {"id": "t1", "enabled": False})
    monkeypatch.setattr(tasks, "chain", lambda *a, **k: {"id": "t2"})
    assert codigo(["task", "schedule", "app1", "--name", "emu_diaria", "--recurrence", "RRULE:FREQ=DAILY"]) == 0
    assert "tarea t1 creada (deshabilitada)" in capsys.readouterr().out
    assert codigo(["task", "chain", "app1", "--name", "emu_despues", "--after", "t1"]) == 0
    assert "se ejecuta cuando t1 termina (succeeded)" in capsys.readouterr().out


def test_task_start_runs_enable_disable_y_rm(monkeypatch, puente, capsys):
    monkeypatch.setattr(tasks, "start", lambda b, t: {"message": "lanzada"})
    monkeypatch.setattr(tasks, "runs", lambda b, t: [{"id": "r1", "status": "SUCCEEDED"}])
    llamadas = []
    monkeypatch.setattr(tasks, "set_enabled", lambda b, t, on: llamadas.append((t, on)))
    monkeypatch.setattr(tasks, "delete", lambda b, t: llamadas.append(t))

    assert codigo(["task", "start", "t1"]) == 0
    assert "lanzada" in capsys.readouterr().out
    assert codigo(["task", "runs", "t1"]) == 0
    assert "r1  SUCCEEDED" in capsys.readouterr().out
    assert codigo(["task", "enable", "t1"]) == 0
    assert "tarea habilitada" in capsys.readouterr().out
    assert codigo(["task", "disable", "t1"]) == 0
    assert "tarea deshabilitada" in capsys.readouterr().out
    assert codigo(["task", "rm", "t1"]) == 0
    assert "tarea borrada" in capsys.readouterr().out
    assert llamadas == [("t1", True), ("t1", False), "t1"]


def test_task_en_simulacion_no_falla(monkeypatch, puente, capsys):
    def dry(b, app):
        raise DryRun("POST", "v1/reload-tasks", {})

    monkeypatch.setattr(tasks, "list_tasks", dry)
    assert codigo(["task", "ls", "app1"]) == 0
    assert "[simulación] POST v1/reload-tasks" in capsys.readouterr().out


def test_task_deshabilitada_explica_como_habilitarla(monkeypatch, puente, capsys):
    def falla(b, t):
        raise BridgeError("CHO-012: la tarea no esta habilitada")

    monkeypatch.setattr(tasks, "start", falla)
    assert codigo(["task", "start", "t1"]) == 1
    salida = capsys.readouterr().out
    assert "error: CHO-012" in salida
    assert "task enable TAREA --apply" in salida


# ----- automate ------------------------------------------------------------------------------
def test_automate_recorre_todas_sus_acciones(monkeypatch, puente, capsys, tmp_path):
    monkeypatch.setattr(automate, "ls", lambda b: [{"id": "a1", "name": "emu_una"}])
    monkeypatch.setattr(automate, "show", lambda b, i: {"id": i, "name": "emu_una"})
    monkeypatch.setattr(automate, "new", lambda b, n, w, d: {"id": "a2", "name": n})
    monkeypatch.setattr(automate, "rm", lambda b, i: None)
    monkeypatch.setattr(automate, "enable", lambda b, i: {"name": "emu_una"})
    monkeypatch.setattr(automate, "disable", lambda b, i: {"name": "emu_una"})
    monkeypatch.setattr(automate, "copy", lambda b, i, n: {"id": "a3", "name": n})
    monkeypatch.setattr(automate, "run", lambda b, i: {"id": "r1"})
    monkeypatch.setattr(automate, "runs", lambda b, i: [{"id": "r1", "status": "COMPLETED"}])

    workspace = tmp_path / "workspace.json"
    workspace.write_text('{"blocks": []}', encoding="utf-8")

    assert cli.main(["automate", "ls"]) == 0
    assert "emu_una  a1" in capsys.readouterr().out
    assert cli.main(["automate", "ls", "--json"]) == 0
    assert '"name": "emu_una"' in capsys.readouterr().out
    assert cli.main(["automate", "show", "a1"]) == 0
    assert '"id": "a1"' in capsys.readouterr().out
    assert cli.main(["automate", "new", "emu_nueva", "--workspace", str(workspace)]) == 0
    assert '"name": "emu_nueva"' in capsys.readouterr().out
    assert cli.main(["automate", "rm", "a1"]) == 0
    assert "lista para borrar" in capsys.readouterr().out
    assert cli.main(["automate", "enable", "a1"]) == 0
    assert cli.main(["automate", "disable", "a1"]) == 0
    assert cli.main(["automate", "copy", "a1", "emu_copia"]) == 0
    capsys.readouterr()
    assert cli.main(["automate", "run", "a1"]) == 0
    assert cli.main(["automate", "runs", "a1"]) == 0
    assert "COMPLETED" in capsys.readouterr().out


def test_automate_traduce_los_fallos_de_seguridad(monkeypatch, puente, capsys):
    def falla(b):
        raise SafetyError("solo objetos emu_")

    monkeypatch.setattr(automate, "ls", falla)
    with pytest.raises(SystemExit) as exc:
        cli.main(["automate", "ls"])
    assert exc.value.code == "error: solo objetos emu_"


def test_automate_ls_con_lista_vacia_lo_dice(monkeypatch, puente, capsys):
    monkeypatch.setattr(automate, "ls", lambda b: [])
    assert cli.main(["automate", "ls"]) == 0
    assert "sin automatizaciones" in capsys.readouterr().out


# ----- reload, script, mcp, setup, doctor -----------------------------------------------------
def test_reload_resume_y_avisa_del_fallo(monkeypatch, puente, capsys):
    monkeypatch.setattr(reload, "run", lambda b, app, **k: {"ok": True})
    monkeypatch.setattr(reload, "summary", lambda r: "recarga OK")
    assert cli.main(["reload", "a" * 24]) == 0
    assert "recarga OK" in capsys.readouterr().out

    def falla(b, app, **k):
        raise BridgeError("401")

    monkeypatch.setattr(reload, "run", falla)
    assert cli.main(["reload", "a" * 24]) == 1
    assert "error: 401" in capsys.readouterr().out


def test_reload_con_un_nombre_que_no_es_flujo_ni_id(monkeypatch, puente, capsys):
    class SinFlujos:
        def __init__(self, bridge):
            pass

        def find(self, name):
            raise BridgeError("no existe")

    monkeypatch.setattr(cli.common, "Remote", SinFlujos)
    assert cli.main(["reload", "no-es-un-id"]) == 1
    assert "ni id de app ni flujo" in capsys.readouterr().out


def test_reload_con_un_id_con_forma_de_app_si_va_al_tenant(monkeypatch, puente, capsys):
    """El limite del arreglo: 24 caracteres es un id de app; un nombre con guiones, no."""
    vistos = []
    monkeypatch.setattr(reload, "run", lambda b, app, **k: vistos.append(app) or {"ok": True})
    monkeypatch.setattr(reload, "summary", lambda r: "recarga OK")
    assert cli.main(["reload", "a" * 24]) == 0
    assert vistos == ["a" * 24]


def test_script_get_imprime_el_script(monkeypatch, puente, capsys):
    class PuenteScript:
        def script_get(self, app):
            return "LOAD 1;"

    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: PuenteScript())
    assert cli.main(["script", "get", "a" * 24]) == 0
    assert capsys.readouterr().out == "LOAD 1;"


def test_script_validate_avisa_de_los_errores(monkeypatch, puente, capsys, tmp_path):
    qvs = tmp_path / "sentencia.qvs"
    qvs.write_text("LOAD 1;", encoding="utf-8")

    class PuenteScript:
        def script_validate(self, texto):
            return []

    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: PuenteScript())
    assert cli.main(["script", "validate", str(qvs)]) == 0
    assert "OK: el script valida" in capsys.readouterr().out

    class PuenteConErrores:
        def script_validate(self, texto):
            return ["falta FROM"]

    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: PuenteConErrores())
    with pytest.raises(SystemExit) as exc:
        cli.main(["script", "validate", str(qvs)])
    assert "falta FROM" in str(exc.value.code)


def test_mcp_list_y_markdown_delegan_en_el_servidor(monkeypatch, puente, capsys):
    vistos = []
    monkeypatch.setattr(mcp, "main", lambda argv: vistos.append(argv) or 0)
    assert cli.main(["mcp", "--list"]) == 0
    assert cli.main(["mcp", "--markdown"]) == 0
    assert cli.main(["mcp"]) == 0
    assert vistos == [["--list"], ["--markdown"], []]


def test_setup_traduce_su_error_sin_traza(monkeypatch, capsys):
    def falla(yes, space, base_app):
        raise setup.SetupError("no se pudo descargar la CLI")

    monkeypatch.setattr(setup, "run", falla)
    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "--yes"])
    assert exc.value.code == "error: no se pudo descargar la CLI"


def test_doctor_delega_y_pasa_online(monkeypatch):
    vistos = []
    monkeypatch.setattr(doctor, "run", lambda online=False: vistos.append(online) or 0)
    assert cli.main(["doctor"]) == 0
    assert cli.main(["doctor", "--online"]) == 0
    assert vistos == [False, True]


# ----- calibrate, cleanup, run ----------------------------------------------------------------
def test_calibrate_sale_con_1_si_el_validador_local_no_coincide(monkeypatch, puente):
    monkeypatch.setattr(cli.common, "Remote", lambda bridge: type("R", (), {
        "validity_of": lambda self, g: type("V", (), {"validity": {"status": "VALID"}})()})())
    monkeypatch.setattr(calibrate, "run_battery", lambda d, val: [{"caso": "x", "local": "VALID", "servidor": "REJECTED"}])
    monkeypatch.setattr(calibrate, "disagreements", lambda rows: rows)
    monkeypatch.setattr(calibrate, "format_rows", lambda rows: "tabla")
    with pytest.raises(SystemExit) as exc:
        cli.main(["calibrate", "--base", os.path.join("samples", "fundamentos.dfw")])
    assert exc.value.code == 1


def test_calibrate_en_simulacion_sale_con_0(monkeypatch, puente):
    def dry(d, val):
        raise DryRun("PUT", "v1/dataflows/x", {})

    monkeypatch.setattr(cli.common, "Remote", lambda bridge: object())
    monkeypatch.setattr(calibrate, "run_battery", dry)
    with pytest.raises(SystemExit) as exc:
        cli.main(["calibrate", "--base", os.path.join("samples", "fundamentos.dfw")])
    assert exc.value.code == 0


def test_cleanup_sin_objetos_lo_dice(monkeypatch, capsys):
    class Remoto:
        def __init__(self, bridge):
            pass

        def list_emu(self):
            return [], [], []

    monkeypatch.setattr(cli.common, "Remote", Remoto)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: object())
    assert cli.main(["cleanup"]) == 0
    assert "nada que limpiar" in capsys.readouterr().out


def test_cleanup_simula_y_luego_borra(monkeypatch, capsys):
    borradas: list = []

    class Remoto:
        def __init__(self, bridge):
            pass

        def list_emu(self):
            return ([type("R", (), {"name": "emu_x", "app_id": "a" * 24})()], ["emu_x.csv"],
                    [{"id": "b" * 36, "name": "emu_auto"}])

        def discard(self, app_id):
            borradas.append(app_id)

        def discard_files(self, files):
            borradas.append(tuple(files))

        def discard_automation(self, automation_id):
            borradas.append(automation_id)

    monkeypatch.setattr(cli.common, "Remote", Remoto)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: object())
    assert cli.main(["cleanup"]) == 0
    assert "[simulación] usa --apply para borrar" in capsys.readouterr().out
    assert borradas == []

    assert cli.main(["cleanup", "--apply"]) == 0
    assert "borrados: 1 app(s), 1 archivo(s), 1 automatización(es)" in capsys.readouterr().out
    assert borradas == ["a" * 24, ("emu_x.csv",), "b" * 36]


def test_cleanup_perdona_la_entrada_obsoleta_del_indice(monkeypatch, capsys):
    class Remoto:
        def __init__(self, bridge):
            pass

        def list_emu(self):
            return [type("R", (), {"name": "emu_x", "app_id": "a" * 24})()], [], []

        def discard(self, app_id):
            raise BridgeError("404 Not Found")

        def discard_files(self, files):
            return None

    monkeypatch.setattr(cli.common, "Remote", Remoto)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply=False: object())
    assert cli.main(["cleanup", "--apply"]) == 0
    salida = capsys.readouterr().out
    assert "entrada obsoleta" in salida
    assert "borrados: 0 app(s)" in salida


def test_run_imprime_los_destinos(monkeypatch, puente, capsys):
    from emulator import runner

    monkeypatch.setattr(runner, "run", lambda d, data, out, conns, s3: [
        {"dest": "salida.csv", "rows": 2, "emulated_qvd": False},
        {"dest": "otra.parquet", "rows": 3, "emulated_qvd": True}])
    assert cli.main(["run", os.path.join("samples", "fundamentos.dfw")]) == 0
    salida = capsys.readouterr().out
    assert "salida.csv  (2 filas)" in salida
    assert "otra.parquet  (3 filas)  [qvd emulado como parquet]" in salida


def test_run_traduce_lo_no_soportado(monkeypatch, puente):
    from emulator import runner

    def no_soportado(*a, **k):
        raise runner.Unsupported("processor `pivot` sin datos medidos")

    monkeypatch.setattr(runner, "run", no_soportado)
    with pytest.raises(SystemExit) as exc:
        cli.main(["run", os.path.join("samples", "fundamentos.dfw")])
    assert "no soportado por el emulador" in str(exc.value.code)


def test_pull_sin_destino_pide_argumentos(puente):
    with pytest.raises(SystemExit) as exc:
        cli.main(["pull"])
    assert exc.value.code == 2
