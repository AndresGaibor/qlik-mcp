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
    assert "SET vFile = '{ $.p_source }';" in script
    assert "DROP TABLE IF EXISTS" in script


def _dataflow_to_impala(**extra):
    params = {"app": A, "dataflow": "emu_ventas", "connection": "Espacio de prueba:Conexion Impala",
              "summary": "lib://Espacio:DataFiles/emu_ventas_a_impala_resumen.csv", **extra}
    return at.plantilla("dataflow_to_impala", params)


def test_dataflow_to_impala_busca_el_flujo_lee_sus_archivos_y_escribe_con_modo_configurable():
    bloques = at.build_workspace(_dataflow_to_impala())["blocks"]
    nombres = [b["name"] for b in bloques]
    orden = ["buscarDataflow", "GetLoadScript", "Archivos", "DoReloadDataflow", "setLoadScript", "DoReload"]
    assert [nombres.index(n) for n in orden] == sorted(nombres.index(n) for n in orden)
    assert _valor(bloques, "p_mode") == "replace" and _valor(bloques, "p_database") == "default"
    script = _valor(bloques, "Script")
    assert "SET vFiles = '{ $.Archivos }';" in script and "SET vMode = '{ $.p_mode }';" in script
    assert "SET vTables = '{ $.p_tables }';" in script and "SET vDataflow = '{ $.p_dataflow }';" in script
    assert _entrada(_bloque(bloques, "DoReloadDataflow"), at.ENTRADA_RELOAD_APP) == "{ $.DataflowApp }"
    assert _entrada(_bloque(bloques, "buscarDataflow"), at.ENTRADA_RAW_QUERY)[2] == {
        "key": "name", "value": "{ $.p_dataflow }"}


def test_dataflow_to_impala_las_ramas_no_avisan_con_un_mensaje():
    ws = at.build_workspace(_dataflow_to_impala())
    bloques = ws["blocks"]
    cond = _bloque(bloques, "si_dataflow")
    aviso = next(b for b in bloques if b["id"] == cond["childFalseId"])
    assert aviso["name"] == "aviso_si_dataflow" and aviso["childId"] is None
    assert "{ $.p_dataflow }" in aviso["inputs"][0]["value"]


def test_dataflow_to_impala_script_pasa_la_guarda_de_sql():
    from emulator import policy
    from emulator.impala import pipeline_writer_script
    policy.check_sql(pipeline_writer_script("S:C", "lib://S:DataFiles/x.csv", "lib://S:DataFiles/emu_r.csv"))


def test_valida_valor_de_dataflow_tablas_y_resumen():
    with pytest.raises(SafetyError):
        at._valida_valor("dataflow", "ventas")
    with pytest.raises(ValueError):
        at._valida_valor("dataflow", "emu_a'b")
    with pytest.raises(SafetyError):
        at._valida_valor("tables", "x=ventas")
    with pytest.raises(ValueError):
        at._valida_valor("summary", "lib://S:DataFiles/r.csv")
    assert at._valida_valor("tables", "a=emu_x|b=emu_y") == "a=emu_x|b=emu_y"


def test_set_params_valida_modo_y_base():
    for k, v in (("mode", "upsert"), ("database", "a;b")):
        with pytest.raises((ValueError, SafetyError)):
            at._valida_valor(k, v)


def test_dataflow_to_impala_rechaza_modo_flujo_y_parametros_viejos():
    with pytest.raises(ValueError, match="modo no válido"):
        _dataflow_to_impala(mode="upsert")
    with pytest.raises(SafetyError):
        _dataflow_to_impala(dataflow="ventas")
    with pytest.raises(ValueError, match="parámetros admitidos"):
        _dataflow_to_impala(table="emu_x")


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
