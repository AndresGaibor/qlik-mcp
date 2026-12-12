"""Captura de bloques de Automate (scripts/automate_capture.py) con fixtures, y el JSON publicado."""
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import automate_capture as cap  # noqa: E402
from emulator.bridge import SANDBOX_SPACE_ID, Bridge, BridgeError  # noqa: E402
from emulator.policy import SafetyError  # noqa: E402
from fakes import FakeRunner  # noqa: E402

A = "b" * 24  # automatizacion del tenant (la del usuario)
B = "c" * 24  # automatizacion ajena: da 403
BASE = "workflows/automations"
CONECTOR_PATH = f"workflows/automation-connectors/{cap.CONECTOR}"
DO_RELOAD_SNIPPET = "b5dbb7a0-e715-11ea-b2bf-43bb35adee19"  # id de producto: se conserva


def _workspace(valor_select: str = "Start reload and continue") -> dict:
    return {
        "blocks": [
            {"id": "X1", "type": "StartBlock", "x": 0, "y": 0, "childId": "X2",
             "inputs": [{"name": "mode", "type": "select", "value": "manual"}], "settings": []},
            {"id": "X2", "type": "VariableBlock", "x": 0, "y": 120, "childId": "X3", "comment": "de un cliente",
             "operations": [{"name": "set", "value": A}]},
            {"id": "X3", "type": "CustomBlock", "displayName": "Qlik Cloud Services - Do Reload",
             "snippet_guid": DO_RELOAD_SNIPPET,
             "inputs": [{"name": "app_id", "type": "text", "value": A},
                        {"name": "run_mode", "type": "select", "value": valor_select}]},
        ],
        "variables": [{"guid": "g", "name": "p_app", "type": "string", "value": "zzz"}],
    }


def _rutas(valor_select: str = "Start reload and continue", respuesta_b=(1, "", "HTTP-403 Forbidden")) -> dict:
    return {
        ("GET", BASE): [{"id": A, "name": "emu_x", "spaceId": SANDBOX_SPACE_ID},
                        {"id": B, "name": "ajena", "spaceId": "d" * 24}],
        ("GET", f"{BASE}/{A}"): {"id": A, "spaceId": SANDBOX_SPACE_ID, "workspace": _workspace(valor_select)},
        ("GET", f"{BASE}/{B}"): respuesta_b,
        ("GET", CONECTOR_PATH): {
            "blocks": [{"name": "raw API request", "id": "72d48530-bbb0-11f0-875a-b322bf237aeb",
                        "inputs": [{"name": "HTTP_method", "id": "h", "options": ["GET", "PUT"]}]}],
            "snippets": [{"name": "Do reload", "id": DO_RELOAD_SNIPPET,
                          "inputs": [{"name": "run_mode", "id": "r", "options": []}]}],
        },
    }


def test_captura_conserva_la_estructura_y_descarta_lo_del_tenant():
    salida = cap.capturar(Bridge(runner=FakeRunner(_rutas())))

    assert salida["captura"] == {"automatizaciones": 2, "omitidas_403": 1}
    assert "stop" in salida["faltan"]
    do = salida["bloques"]["do_reload"]
    assert "id" not in do and "x" not in do  # ids de instancia y posicion fuera
    assert do["snippet_guid"] == DO_RELOAD_SNIPPET  # id de producto dentro
    inputs = {i["name"]: i for i in do["inputs"]}
    assert "value" not in inputs["app_id"]  # valor libre del tenant fuera
    assert inputs["run_mode"]["value"] == "Start reload and continue"  # select: opcion conocida
    variable = salida["bloques"]["variable"]
    assert "comment" not in variable and variable["operations"] == [{"name": "set"}]
    assert salida["variables_forma"] == {"guid": "str", "name": "str", "type": "str", "value": "str"}
    assert salida["opciones"]["raw_api_request"]["HTTP_method"]["options"] == ["GET", "PUT"]


def test_un_select_con_un_id_del_tenant_no_se_publica():
    with pytest.raises(SafetyError):
        cap.capturar(Bridge(runner=FakeRunner(_rutas(valor_select=A))))


def test_solo_se_salta_el_403():
    with pytest.raises(BridgeError):
        cap.capturar(Bridge(runner=FakeRunner(_rutas(respuesta_b=(1, "", "HTTP-404 not found")))))


def test_el_json_publicado_tiene_los_bloques_sin_datos_del_tenant():
    with open(os.path.join(ROOT, "emulator", "automate_blocks.json"), encoding="utf-8") as f:
        datos = json.load(f)
    texto = json.dumps(datos, ensure_ascii=False)

    assert datos["version"] == 1
    assert set(cap.CLASES) <= set(datos["bloques"]) | set(datos["faltan"])
    assert not any(clave in cap.DESCARTAR_BLOQUE for bloque in datos["bloques"].values() for clave in bloque)
    assert not re.search(r"qlikcloud|https?://|@|\b\d{1,3}(?:\.\d{1,3}){3}\b", texto, re.IGNORECASE)
    assert not re.search(r"(?<![0-9a-fA-F])[0-9a-fA-F]{24}(?![0-9a-fA-F])", texto)
