"""MCP `dfemu_app_create` con `base`: el script de otra app se copia por API, sin tocar la original.

Las sustituciones literales son explicitas: sin coincidencia, ambiguas o solapadas se rechazan antes de crear nada.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import mcp  # noqa: E402
from emulator.bridge import SANDBOX_SPACE_ID, Bridge  # noqa: E402
from emulator.mcp.core import Failed  # noqa: E402
from emulator.mcp.tools.apps import _sustituir  # noqa: E402
from fakes import FakeRunner  # noqa: E402

BASE, OTRA, NUEVA = "a" * 24, "9" * 24, "e" * 24
SCRIPT = "LOAD id, nombre\nFROM [clientes.csv] (txt);\n"
ERRORES_OK = {"Errors": []}


def app(nombre, app_id):
    return {"resourceType": "app", "resourceSubType": "qvapp", "spaceId": SANDBOX_SPACE_ID,
            "name": nombre, "resourceAttributes": {"id": app_id}}


def routes(script=SCRIPT, apps=None, validacion=ERRORES_OK, carga=""):
    apps = apps if apps is not None else [app("emu_origen", BASE)]
    return {
        ("GET", "v1/items"): {"data": apps},
        ("GET", f"v1/apps/{BASE}"): {"attributes": {"name": "emu_origen", "spaceId": SANDBOX_SPACE_ID}},
        ("GET", f"v1/apps/{BASE}/scripts/current"): {"script": script},
        ("POST", "v1/apps"): {"attributes": {"id": NUEVA, "name": "emu_nueva", "spaceId": SANDBOX_SPACE_ID}},
        ("GET", f"v1/apps/{NUEVA}"): {"attributes": {"name": "emu_nueva", "spaceId": SANDBOX_SPACE_ID}},
        ("POST", "v1/apps/validatescript"): validacion,
        ("DELETE", f"v1/apps/{NUEVA}"): {},
        ("CLI", "app script set"): carga,
    }


def server(tmp_path, tabla):
    r = FakeRunner(tabla)
    tools = mcp.Tools(bridge_factory=lambda apply: Bridge(runner=r, apply=apply))
    return mcp.Server(tools=tools, env={"DFEMU_MCP_STATE_DIR": str(tmp_path)}, state_dir=tmp_path), r


def crear(srv, **args):
    return srv.call("dfemu_app_create", args)


def text(resp):
    return resp["content"][0]["text"]


def creadas(r):
    return [c for c in r.calls if c[0] == "POST" and c[1] == "v1/apps"]


def escrituras_sobre_la_base(r):
    return [c for c in r.calls if c[0] in ("PUT", "PATCH", "DELETE", "POST") and BASE in c[1]]


def script_subido(r):
    return [c for c in r.calls if c[1] == "app script set"][-1][2]


def test_base_por_nombre_copia_y_sustituye_sin_tocar_la_original(tmp_path):
    srv, r = server(tmp_path, routes())
    resp = crear(srv, name="emu_nueva", base="emu_origen", replacements={"clientes.csv": "clientes_test.csv"})
    assert not resp.get("isError"), text(resp)
    assert script_subido(r) == SCRIPT.replace("clientes.csv", "clientes_test.csv")
    assert "copiado de emu_origen" in text(resp)
    assert not escrituras_sobre_la_base(r)


def test_base_por_id_copia_el_script_tal_cual(tmp_path):
    srv, r = server(tmp_path, routes())
    resp = crear(srv, name="emu_nueva", base=BASE)
    assert not resp.get("isError"), text(resp)
    assert script_subido(r) == SCRIPT
    assert not escrituras_sobre_la_base(r)


def test_base_inexistente_no_crea_nada(tmp_path):
    srv, r = server(tmp_path, routes())
    resp = crear(srv, name="emu_nueva", base="no_existe")
    assert resp["isError"] and not creadas(r)


def test_base_con_nombre_repetido_es_ambigua(tmp_path):
    srv, r = server(tmp_path, routes(apps=[app("emu_origen", BASE), app("emu_origen", OTRA)]))
    resp = crear(srv, name="emu_nueva", base="emu_origen")
    assert resp["isError"] and "ambiguo" in text(resp)
    assert not creadas(r)


def test_sustitucion_sin_coincidencia_rechaza_y_no_crea(tmp_path):
    srv, r = server(tmp_path, routes())
    resp = crear(srv, name="emu_nueva", base=BASE, replacements={"no_esta.csv": "x.csv"})
    assert resp["isError"] and "no coincide" in text(resp)
    assert not creadas(r) and not [c for c in r.calls if c[1] == "app script set"]


def test_sustitucion_ambigua_rechaza_y_no_crea(tmp_path):
    doble = "LOAD 1 FROM [clientes.csv];\nLOAD 2 FROM [clientes.csv];\n"
    srv, r = server(tmp_path, routes(script=doble))
    resp = crear(srv, name="emu_nueva", base=BASE, replacements={"clientes.csv": "otro.csv"})
    assert resp["isError"] and "ambigua" in text(resp) and "mas de una vez" in text(resp)
    assert "clientes.csv" not in text(resp)
    assert not creadas(r)


def test_sustituciones_solapadas_rechazan_y_no_crean(tmp_path):
    srv, r = server(tmp_path, routes(script="LOAD a, b FROM [x.csv];\n"))
    resp = crear(srv, name="emu_nueva", base=BASE, replacements={"a, b": "c", "a": "d"})
    assert resp["isError"] and "solapan" in text(resp)
    assert not creadas(r)


def test_base_y_script_a_la_vez_se_rechazan(tmp_path):
    srv, r = server(tmp_path, routes())
    resp = crear(srv, name="emu_nueva", base=BASE, script="LOAD 1;")
    assert resp["isError"] and "una sola fuente" in text(resp)
    assert not creadas(r)


def test_destino_fuera_de_politica_no_crea_nada(tmp_path):
    srv, r = server(tmp_path, routes())
    resp = crear(srv, name="produccion", base=BASE)
    assert resp["isError"] and "emu_" in text(resp)
    assert not creadas(r) and not escrituras_sobre_la_base(r)


def test_script_que_escribe_en_tabla_ajena_no_crea_nada(tmp_path):
    srv, r = server(tmp_path, routes(script="SQL INSERT INTO default.ventas VALUES (1);\n"))
    resp = crear(srv, name="emu_nueva", base=BASE)
    assert resp["isError"] and not creadas(r)


def test_validacion_fallida_no_crea_nada(tmp_path):
    srv, r = server(tmp_path, routes(validacion={"Errors": [{"qErrorString": "sintaxis"}]}))
    resp = crear(srv, name="emu_nueva", base=BASE)
    assert resp["isError"] and "no valida" in text(resp)
    assert not creadas(r)


def test_fallo_al_subir_el_script_descarta_la_app(tmp_path):
    srv, r = server(tmp_path, routes(carga=(1, "", "boom")))
    resp = crear(srv, name="emu_nueva", base=BASE)
    assert resp["isError"]
    assert ("DELETE", f"v1/apps/{NUEVA}") in [(c[0], c[1]) for c in r.calls]


def test_sustituir_aplica_todas_las_claves_sobre_el_original_sin_encadenar():
    assert _sustituir("x y", {"x": "y", "y": "x"}) == "y x"


def test_sustituir_cuenta_solapados_como_ambiguos():
    with pytest.raises(Failed, match="ambigua"):
        _sustituir("aaa", {"aa": "b"})


def test_sustituir_rechaza_un_formato_que_no_es_objeto_de_cadenas():
    with pytest.raises(Failed, match="objeto"):
        _sustituir("x", ["x", "y"])
