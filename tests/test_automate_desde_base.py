"""Automatizacion nueva desde el workspace de otra existente, con sus p_ cambiados (sin tenant)."""
import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import automate_templates as at  # noqa: E402
from emulator import mcp  # noqa: E402
from emulator.bridge import SANDBOX_SPACE_ID, Bridge  # noqa: E402
from emulator.mcp.core import Denied, Failed  # noqa: E402
from emulator.policy import SafetyError  # noqa: E402
from fakes import FakeRunner  # noqa: E402

BASE = "f" * 24
NUEVA = "e" * 24
APP = "a" * 24
SECRETO = "SECRETO_DE_PRUEBA"


def _base_ws():
    return at.build_workspace(at.script_reload({"app": APP, "table": "emu_uno"},
                                               f"-- {SECRETO}\nLOAD {{{{table}}}};"))


def _variable(bloques, nombre):
    return next(b for b in bloques if b.get("name") == nombre)


def _tools(ws):
    rutas = {
        ("GET", f"workflows/automations/{BASE}"): {"id": BASE, "name": "emu_origen",
                                                   "spaceId": SANDBOX_SPACE_ID, "workspace": ws},
        ("POST", "workflows/automations"): {"id": NUEVA, "name": "emu_nueva"},
    }
    r = FakeRunner(rutas)
    return mcp.Tools(bridge_factory=lambda apply: Bridge(runner=r, apply=apply)), r


def _posts(r):
    return [body for metodo, _, body in r.calls if metodo == "POST"]


def test_clona_el_workspace_y_cambia_solo_el_p_pedido():
    ws = _base_ws()
    tools, r = _tools(ws)
    texto = tools.automation_create(name="emu_nueva", base=BASE, params={"table": "emu_dos"},
                                    description="copia de prueba")
    (cuerpo,) = _posts(r)
    esperado = copy.deepcopy(ws)
    _variable(esperado["blocks"], "p_table")["operations"][0]["value"] = "emu_dos"
    assert cuerpo["workspace"] == esperado
    assert (cuerpo["name"], cuerpo["spaceId"], cuerpo["description"]) == ("emu_nueva", SANDBOX_SPACE_ID,
                                                                          "copia de prueba")
    assert f"desde {BASE} (parametros: table)" in texto


def test_no_hereda_bloques_de_una_automatizacion_de_produccion():
    tools, runner = _tools(_base_ws())
    runner.routes[("GET", f"workflows/automations/{BASE}")]["name"] = "produccion"
    with pytest.raises(Denied):
        tools.automation_create(name="emu_nueva", base=BASE)
    assert not _posts(runner)


def test_sin_params_copia_el_workspace_tal_cual():
    ws = _base_ws()
    tools, r = _tools(ws)
    tools.automation_create(name="emu_nueva", base=BASE)
    (cuerpo,) = _posts(r)
    assert cuerpo["workspace"] == ws


def test_el_origen_no_se_modifica_ni_se_borra():
    ws = _base_ws()
    antes = json.dumps(ws, sort_keys=True)
    tools, r = _tools(ws)
    tools.automation_create(name="emu_nueva", base=BASE, params={"table": "emu_dos"})
    assert not [c for c in r.calls if c[0] in ("PUT", "PATCH", "DELETE")]
    assert json.dumps(r.routes[("GET", f"workflows/automations/{BASE}")]["workspace"], sort_keys=True) == antes


def test_la_salida_no_expone_el_contenido_del_workspace():
    tools, _ = _tools(_base_ws())
    texto = tools.automation_create(name="emu_nueva", base=BASE, params={"table": "emu_dos"})
    assert SECRETO not in texto
    assert "emu_dos" not in texto


def test_rechaza_un_parametro_que_el_origen_no_tiene_sin_crear():
    tools, r = _tools(_base_ws())
    with pytest.raises(ValueError, match="desconocidos: nope"):
        tools.automation_create(name="emu_nueva", base=BASE, params={"nope": "x"})
    assert not _posts(r)


def test_rechaza_params_que_no_son_un_objeto():
    tools, r = _tools(_base_ws())
    with pytest.raises(ValueError, match="objeto clave-valor"):
        tools.automation_create(name="emu_nueva", base=BASE, params=["table"])
    assert not _posts(r)


def test_valida_el_valor_con_la_misma_guarda_que_set_params():
    tools, r = _tools(_base_ws())
    with pytest.raises(SafetyError):
        tools.automation_create(name="emu_nueva", base=BASE, params={"table": "ventas"})
    assert not _posts(r)


def test_base_y_workspace_son_excluyentes():
    tools, r = _tools(_base_ws())
    with pytest.raises(Failed, match="no ambos"):
        tools.automation_create(name="emu_nueva", base=BASE, workspace={"blocks": []})
    assert not _posts(r)


def test_params_sin_base_falla():
    tools, r = _tools(_base_ws())
    with pytest.raises(Failed, match="necesita `base`"):
        tools.automation_create(name="emu_nueva", params={"table": "emu_dos"})
    assert not _posts(r)


def test_el_nombre_se_comprueba_antes_de_leer_el_origen():
    tools, r = _tools(_base_ws())
    with pytest.raises(Denied):
        tools.automation_create(name="produccion", base=BASE)
    assert not _posts(r)
    assert not [c for c in r.calls if c[0] == "GET" and c[1].endswith(BASE)]
