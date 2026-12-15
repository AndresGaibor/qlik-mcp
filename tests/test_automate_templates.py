"""Plantillas de Qlik Automate: encadenado de bloques, huecos, parámetros y guardas (sin tenant)."""
import itertools
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import automate_templates as at  # noqa: E402
from emulator.bridge import SANDBOX_SPACE_ID, Bridge  # noqa: E402
from emulator.policy import SafetyError  # noqa: E402
from fakes import FakeRunner  # noqa: E402

A = "b" * 24
BASE = "workflows/automations"


def _variable(bloques, nombre):
    return next(b for b in bloques if b["type"] == "VariableBlock" and b["name"] == nombre)


def _valor(bloques, nombre):
    return _variable(bloques, nombre)["operations"][0]["value"]


def _bloque(bloques, nombre):
    return next(b for b in bloques if b["name"] == nombre)


def _entrada(bloque, entrada_id):
    return next(i for i in bloque["inputs"] if i["id"] == entrada_id)["value"]


def test_build_workspace_encadena_start_pasos_y_stop():
    ws = at.build_workspace([at.variable("p_x", "1"), at.output("{ $.p_x }")])
    bloques = ws["blocks"]
    assert [b["type"] for b in bloques] == ["StartBlock", "VariableBlock", "ShowBlock", "StopBlock"]
    ids = [b["id"] for b in bloques]
    assert len(set(ids)) == len(ids)
    for anterior, siguiente in itertools.pairwise(bloques):
        assert anterior["childId"] == siguiente["id"]
    assert "childId" not in bloques[-1] or bloques[-1]["childId"] is None


def test_build_workspace_declara_cada_variable_una_vez():
    v = at.variable("p_x", "1")
    ws = at.build_workspace([v, dict(v)])
    assert ws["variables"] == [{"guid": v["variableGuid"], "name": "p_x", "type": "string"}]


def test_script_reload_sustituye_huecos_por_variables():
    steps = at.script_reload({"app": A, "tabla": "emu_t"}, "LOAD * FROM [{{tabla}}];")
    bloques = at.build_workspace(steps)["blocks"]
    assert _valor(bloques, "p_app") == A
    assert _valor(bloques, "p_tabla") == "emu_t"
    assert _valor(bloques, "Script") == "LOAD * FROM [{ $.p_tabla }];"
    carga = _bloque(bloques, "setLoadScript")
    assert _entrada(carga, at.ENTRADA_SET_APP) == "{ $.p_app }"
    assert _entrada(carga, at.ENTRADA_SET_SCRIPT) == "{ $.Script }"


def test_script_reload_rechaza_hueco_sin_valor():
    with pytest.raises(ValueError, match="sin valor en `params`"):
        at.script_reload({"app": A}, "LOAD * FROM [{{tabla}}];")


def test_script_reload_rechaza_sql_inseguro_tras_sustituir_huecos():
    with pytest.raises(SafetyError):
        at.script_reload({"app": A, "destino": "emu_x"},
                         "SQL DROP TABLE default.ventas !EXECUTE_NON_SELECT_QUERY;")
    with pytest.raises(ValueError, match="solo admite"):
        at.script_reload({"app": A, "destino": "ventas; DROP TABLE x"},
                         "LOAD {{destino}};")


def test_do_reload_esperar_deja_el_modo_por_omision():
    bloque = at.do_reload(A, wait=True)
    assert _entrada(bloque, at.ENTRADA_RELOAD_MODO) is None



def test_do_reload_continuar_usa_la_opcion_medida():
    bloque = at.do_reload(A, wait=False)
    assert _entrada(bloque, at.ENTRADA_RELOAD_MODO) == at.MODO_CONTINUAR



def test_raw_api_rechaza_un_metodo_desconocido():
    with pytest.raises(ValueError, match="TRACE"):
        at.raw_api("TRACE", "v1/dataflows/x")


def test_raw_api_get_usa_el_id_medido_y_put_el_nombre():
    assert _entrada(at.raw_api("GET", "v1/x"), at.ENTRADA_RAW_METODO) == at.HTTP_OPCIONES["GET"]
    assert _entrada(at.raw_api("PUT", "v1/x", "{ $.c }"), at.ENTRADA_RAW_METODO) == "PUT"


def test_impala_writer_sustituye_tabla_y_fuente_por_variables():
    steps = at.impala_writer({"app": A, "connection": "Espacio de prueba:Conexion Impala",
                              "mode": "replace", "table": "emu_demo_trx", "source": "lib://Espacio:DataFiles/x.csv"})
    bloques = at.build_workspace(steps)["blocks"]
    assert _valor(bloques, "p_table") == "emu_demo_trx"
    assert _valor(bloques, "p_source") == "lib://Espacio:DataFiles/x.csv"
    script = _valor(bloques, "Script")
    assert "SET vTable = '{ $.p_table }';" in script
    assert "LOAD * FROM [{ $.p_source }]" in script
    assert "DROP TABLE IF EXISTS" in script


def _dataflow_to_impala(**extra):
    params = {"app": A, "dataflow_app": "c" * 24, "connection": "Espacio de prueba:Conexion Impala",
              "table": "emu_demo_trx", "source": "lib://Espacio:DataFiles/x.csv", **extra}
    return at.plantilla("dataflow_to_impala", params)


def test_dataflow_to_impala_recarga_el_flujo_antes_de_escribir_y_deja_el_modo_configurable():
    bloques = at.build_workspace(_dataflow_to_impala(mode="truncate"))["blocks"]
    nombres = [b["name"] for b in bloques]
    assert nombres.index("DoReloadDataflow") < nombres.index("setLoadScript") < nombres.index("DoReload")
    assert _valor(bloques, "p_mode") == "truncate"
    script = _valor(bloques, "Script")
    assert "SET vMode = '{ $.p_mode }';" in script
    assert "SET vTable = '{ $.p_table }';" in script
    assert "CREATE TABLE IF NOT EXISTS" in script and "TRUNCATE TABLE" in script and "DROP TABLE IF EXISTS" in script
    assert _entrada(_bloque(bloques, "DoReloadDataflow"), at.ENTRADA_RELOAD_APP) == "{ $.p_dataflow_app }"


def test_dataflow_to_impala_script_pasa_la_guarda_de_sql():
    from emulator import policy
    from emulator.impala import writer_script
    policy.check_sql(writer_script("S:C", "emu_t", "lib://S:DataFiles/x.csv", mode="truncate", table_var=True, mode_var=True))


def test_dataflow_to_impala_varios_destinos_y_esquemas():
    destinos = json.dumps([{"table": "emu_a", "source": "lib://S:DataFiles/a.csv", "mode": "truncate"},
                           {"table": "emu_b", "source": "lib://S:DataFiles/b.csv", "database": "analitica"}])
    steps = at.plantilla("dataflow_to_impala", {"app": A, "dataflow_app": "c" * 24, "connection": "S:C", "targets": destinos})
    bloques = at.build_workspace(steps)["blocks"]
    assert _valor(bloques, "p_table_1") == "emu_a" and _valor(bloques, "p_table_2") == "emu_b"
    assert _valor(bloques, "p_mode_1") == "truncate" and _valor(bloques, "p_mode_2") == "append"
    assert _valor(bloques, "p_database_1") == "default" and _valor(bloques, "p_database_2") == "analitica"
    script = _valor(bloques, "Script")
    assert script.count("SET vTable = ") == 2 and "SET vDb = '{ $.p_database_2 }';" in script
    assert "[{ $.p_source_1 }]" in script and "[{ $.p_source_2 }]" in script
    assert "`$(vDb)`.`$(vTable)`" in script
    # cada bloque usa tablas internas propias (reutilizar las del anterior rompe la recarga en Qlik)
    assert "[dfemu_1_src]" in script and "[dfemu_2_src]" in script and "[dfemu_src]" not in script


def test_dataflow_to_impala_rechaza_destinos_mal_formados():
    base = {"app": A, "dataflow_app": "c" * 24, "connection": "S:C"}
    for malo in ("no es json", "[]", json.dumps([{"table": "emu_a"}]),
                 json.dumps([{"table": "ventas", "source": "lib://S:DataFiles/a.csv"}])):
        with pytest.raises((ValueError, SafetyError)):
            at.plantilla("dataflow_to_impala", {**base, "targets": malo})
    with pytest.raises(ValueError, match="targets"):
        at.plantilla("dataflow_to_impala", {**base, "targets": json.dumps([{"table": "emu_a", "source": "lib://S:D/a.csv"}]),
                                            "table": "emu_a"})


def test_set_params_valida_modo_esquema_y_tabla_numerados():
    for k, v in (("mode_2", "upsert"), ("database_1", "a;b"), ("table_2", "ventas")):
        with pytest.raises((ValueError, SafetyError)):
            at._valida_valor(k, v)


def test_dataflow_to_impala_rechaza_modo_y_tabla_invalidos():
    with pytest.raises(ValueError, match="modo no válido"):
        _dataflow_to_impala(mode="upsert")
    with pytest.raises(SafetyError):
        _dataflow_to_impala(table="ventas")


def test_dataflow_retarget_reescribe_el_script_de_la_app_y_recarga():
    bloques = at.plantilla("dataflow_retarget", {"app": A, "from_file": "emu_out", "file": "emu_nuevo"})
    nombres = [b["name"] for b in bloques]
    assert nombres.index("GetLoadScript") < nombres.index("Script") < nombres.index("DoReload")
    formula = _valor(bloques, "Script")
    assert "regexreplace" in formula and "{ $.GetLoadScript.qScript }" in formula
    assert "{ $.p_from_file }" in formula and "{ $.p_file }" in formula
    assert _valor(bloques, "p_file") == "emu_nuevo"


@pytest.mark.parametrize("params", [{"app": A, "from_file": "emu_a", "file": "otro_b"},
                                    {"app": A, "from_file": "ventas", "file": "emu_b"},
                                    {"app": A, "from_file": "emu_a", "file": "emu_b'; x"}])
def test_dataflow_retarget_rechaza_archivos_fuera_del_prefijo(params):
    with pytest.raises(SafetyError):
        at.plantilla("dataflow_retarget", params)


def test_dataflow_retarget_exige_sus_tres_parametros():
    with pytest.raises(ValueError, match="from_file"):
        at.plantilla("dataflow_retarget", {"app": A, "file": "emu_b"})


def test_plantilla_desconocida_falla():
    with pytest.raises(ValueError, match="plantilla desconocida"):
        at.plantilla("otra", {"app": A})


def _rutas(ws):
    return {
        ("GET", f"{BASE}/{A}"): {"id": A, "name": "emu_demo", "spaceId": SANDBOX_SPACE_ID, "workspace": ws},
        ("PUT", f"{BASE}/{A}"): {"id": A, "name": "emu_demo"},
    }


def test_set_params_cambia_solo_la_variable_pedida():
    ws = at.build_workspace(at.script_reload({"app": A, "table": "emu_uno"}, "LOAD {{table}};"))
    runner = FakeRunner(_rutas(ws))
    b = Bridge(runner=runner, apply=True)
    at.set_params(b, A, {"table": "emu_dos"})
    put = next(body for metodo, ruta, body in runner.calls if metodo == "PUT")
    bloques = put["workspace"]["blocks"]
    assert _valor(bloques, "p_table") == "emu_dos"
    assert _valor(bloques, "p_app") == A


def test_set_params_rechaza_clave_desconocida_sin_escribir():
    ws = at.build_workspace(at.script_reload({"app": A, "table": "emu_uno"}, "LOAD {{table}};"))
    runner = FakeRunner(_rutas(ws))
    with pytest.raises(ValueError, match="parámetros desconocidos: nope"):
        at.set_params(Bridge(runner=runner, apply=True), A, {"nope": "x"})
    assert not [c for c in runner.calls if c[0] == "PUT"]


def test_set_params_rechaza_tabla_sin_prefijo_sin_escribir():
    ws = at.build_workspace(at.script_reload({"app": A, "table": "emu_uno"}, "LOAD {{table}};"))
    runner = FakeRunner(_rutas(ws))
    with pytest.raises(SafetyError):
        at.set_params(Bridge(runner=runner, apply=True), A, {"table": "ventas"})
    assert not [c for c in runner.calls if c[0] == "PUT"]


def test_set_params_no_inyecta_sql_en_script():
    ws = at.build_workspace(at.script_reload({"app": A, "destino": "emu_a"},
                                              "SQL DROP TABLE default.{{destino}};"))
    with pytest.raises(SafetyError):
        at.aplica_params(ws, {"destino": "ventas"})
    actualizado = at.aplica_params(ws, {"destino": "emu_b"})
    assert _valor(actualizado["blocks"], "Script").endswith("{ $.p_destino };")


def test_el_espacio_de_trabajo_no_lleva_datos_del_tenant():
    ws = at.build_workspace(at.script_reload({"app": A, "table": "emu_uno"}, "LOAD {{table}};"))
    assert "qlikcloud" not in json.dumps(ws)
