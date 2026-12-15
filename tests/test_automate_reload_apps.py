"""automation_create con `reload_apps`: secuencia de recargas creada sin ejecutarla (sin tenant)."""
import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import automate_templates as at  # noqa: E402
from emulator import mcp  # noqa: E402
from emulator.bridge import SANDBOX_SPACE_ID, Bridge  # noqa: E402
from emulator.mcp.core import Denied, Failed  # noqa: E402
from fakes import FakeRunner  # noqa: E402

APP_A = "a" * 24  # emu_uno: se puede recargar
APP_B = "b" * 24  # emu_dos: se puede recargar
APP_NO = "c" * 24  # ventas: fuera de la política de escritura
NUEVA = "e" * 24
BASE = "f" * 24
SCRIPT_OK = "LOAD * FROM [lib://DataFiles/emu_x.csv];\nSTORE [t] INTO [lib://DataFiles/emu_x.qvd] (qvd);"
SCRIPT_STORE_AJENO = "LOAD 1 AS a AUTOGENERATE 1;\nSTORE [t] INTO [lib://DataFiles/ventas.qvd] (qvd);"


class _RemoteNombres:
    """Sustituto de `Remote` con lo que usa la resolución por nombre: `space_id` y `find_app`."""

    def __init__(self, nombres: dict[str, str]) -> None:
        self.nombres = nombres

    def space_id(self, ref: str) -> str:
        return SANDBOX_SPACE_ID

    def find_app(self, name: str) -> SimpleNamespace:
        return SimpleNamespace(name=name, app_id=self.nombres[name], space_id=SANDBOX_SPACE_ID)


def _app(app_id: str, nombre: str, script: str) -> dict:
    return {
        ("GET", f"v1/apps/{app_id}"): {"attributes": {"name": nombre, "spaceId": SANDBOX_SPACE_ID}},
        ("GET", f"v1/apps/{app_id}/scripts/current"): {"script": script},
    }


def _tools(*apps: dict):
    rutas: dict = {("POST", "workflows/automations"): {"id": NUEVA, "name": "emu_nueva"}}
    for app in apps:
        rutas.update(app)
    r = FakeRunner(rutas)
    remoto = _RemoteNombres({"emu_uno": APP_A, "emu_dos": APP_B})
    tools = mcp.Tools(bridge_factory=lambda apply: Bridge(runner=r, apply=apply),
                      remote_factory=lambda apply: remoto)
    return tools, r


def _posts(r):
    return [ruta for metodo, ruta, _ in r.calls if metodo == "POST"]


def _cuerpo(r):
    return next(body for metodo, ruta, body in r.calls if metodo == "POST" and ruta == "workflows/automations")


def _bloques(r):
    return _cuerpo(r)["workspace"]["blocks"]


def test_crea_una_recarga_por_app_en_orden_y_no_ejecuta_nada():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK), _app(APP_B, "emu_dos", SCRIPT_OK))

    texto = tools.automation_create(name="emu_nueva", reload_apps=[APP_A, APP_B])

    assert _posts(r) == ["workflows/automations"]
    bloques = _bloques(r)
    recargas = [b["name"] for b in bloques if b["type"] == "SnippetBlock"]
    assert recargas == ["DoReload_1", "DoReload_2"]
    assert not any(b["name"].startswith("p_") for b in bloques)
    assert "con 2 recargas en orden: emu_uno, emu_dos" in texto


def test_cada_recarga_apunta_a_su_app_y_espera_el_resultado():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK), _app(APP_B, "emu_dos", SCRIPT_OK))

    tools.automation_create(name="emu_nueva", reload_apps=[APP_A, APP_B])

    recargas = [b for b in _bloques(r) if b["type"] == "SnippetBlock"]
    for app, bloque in zip((APP_A, APP_B), recargas, strict=True):
        entradas = {i["id"]: i for i in bloque["inputs"]}
        assert entradas[at.ENTRADA_RELOAD_APP]["value"] == app
        assert entradas[at.ENTRADA_RELOAD_MODO]["value"] is None  # sin modo continuar: se espera la recarga
    condiciones = [b for b in _bloques(r) if b["type"] == "IfElseBlock"]
    assert len(condiciones) == 2
    for condicion in condiciones:
        assert condicion["childTrueId"] and condicion["childFalseId"] is None


def test_los_nombres_de_bloque_son_unicos():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK), _app(APP_B, "emu_dos", SCRIPT_OK))

    tools.automation_create(name="emu_nueva", reload_apps=[APP_A, APP_B])

    nombres = [b["name"] for b in _bloques(r)]
    assert len(set(nombres)) == len(nombres)


def test_resuelve_una_app_por_nombre():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK))

    tools.automation_create(name="emu_nueva", reload_apps=["emu_uno"])

    reload = next(b for b in _bloques(r) if b["type"] == "SnippetBlock")
    assert next(i["value"] for i in reload["inputs"] if i["id"] == at.ENTRADA_RELOAD_APP) == APP_A


@pytest.mark.parametrize("extra", [
    {"workspace": {"blocks": []}},
    {"workspace_file": "no-existe.json"},
    {"base": BASE},
    {"params": {"table": "emu_x"}},
])
def test_reload_apps_es_excluyente_con_las_otras_fuentes(extra):
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK))

    with pytest.raises(Failed, match="no se combina"):
        tools.automation_create(name="emu_nueva", reload_apps=[APP_A], **extra)

    assert _posts(r) == []
    assert not [c for c in r.calls if c[0] == "GET"]


@pytest.mark.parametrize("invalid", [[], "emu_uno", [""], ["   "]])
def test_lista_invalida_falla_sin_crear(invalid):
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK))

    with pytest.raises(Failed, match="debe ser una lista no vacía"):
        tools.automation_create(name="emu_nueva", reload_apps=invalid)

    assert _posts(r) == []


def test_repetir_una_app_por_id_y_por_nombre_falla_sin_crear():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK))

    with pytest.raises(Failed, match="repite apps"):
        tools.automation_create(name="emu_nueva", reload_apps=[APP_A, "emu_uno"])

    assert _posts(r) == []


def test_una_app_fuera_de_la_politica_no_crea_nada_aunque_las_demas_sean_validas():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK), _app(APP_NO, "ventas", SCRIPT_OK))

    with pytest.raises(Denied):
        tools.automation_create(name="emu_nueva", reload_apps=[APP_A, APP_NO])

    assert _posts(r) == []


def test_un_store_a_archivo_ajeno_impide_crear_la_secuencia():
    tools, r = _tools(_app(APP_A, "emu_uno", SCRIPT_OK), _app(APP_B, "emu_dos", SCRIPT_STORE_AJENO))

    with pytest.raises(Denied, match="STORE"):
        tools.automation_create(name="emu_nueva", reload_apps=[APP_A, APP_B])

    assert _posts(r) == []
