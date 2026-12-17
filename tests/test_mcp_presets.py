"""Presets de DFEMU_MCP_FILTER, anotaciones por riesgo y la ruta descubrir -> describir -> ejecutar."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from emulator import jobs, mcp  # noqa: E402
from emulator.mcp.registry import ALWAYS, ANNOTATIONS, PRESETS  # noqa: E402


def server(tmp_path, env=None):
    return mcp.Server(tools=mcp.Tools(root=mcp._root()), env={"DFEMU_MCP_STATE_DIR": str(tmp_path)} | (env or {}),
                      state_dir=tmp_path)


def text(resp):
    return resp["content"][0]["text"]


def test_cada_herramienta_lleva_titulo_y_anotaciones_de_su_riesgo(tmp_path):
    for t in server(tmp_path).list_tools():
        assert t["title"]
        assert t["annotations"] == ANNOTATIONS[mcp.REGISTRY[t["name"]][0]]


def test_borrar_se_anuncia_como_destructivo(tmp_path):
    tools = {t["name"]: t for t in server(tmp_path).list_tools()}
    assert tools["dfemu_flow_delete"]["annotations"]["destructiveHint"] is True
    assert tools["dfemu_guide"]["annotations"]["readOnlyHint"] is True


def test_el_preset_agent_reduce_la_lista(tmp_path):
    nombres = {t["name"] for t in server(tmp_path, {"DFEMU_MCP_FILTER": "agent"}).list_tools()}
    assert nombres == PRESETS["agent"]
    assert "dfemu_flow_delete" not in nombres


def test_un_prefijo_suma_lo_siempre_visible(tmp_path):
    nombres = {t["name"] for t in server(tmp_path, {"DFEMU_MCP_FILTER": "dfemu_task_*"}).list_tools()}
    assert nombres == {n for n in mcp.REGISTRY if n.startswith("dfemu_task_")} | set(ALWAYS)


def test_search_encuentra_lo_oculto(tmp_path):
    s = server(tmp_path, {"DFEMU_MCP_FILTER": "agent"})
    assert "dfemu_flow_delete" in text(s.call("dfemu_search", {"query": "borra flujo"}))
    assert "sin herramientas" in text(s.call("dfemu_search", {"query": "zzzz"}))


def test_describe_dice_que_exige_y_como_llamarla(tmp_path):
    out = text(server(tmp_path).call("dfemu_describe", {"name": "dfemu_task_delete"}))
    assert "DFEMU_MCP_ALLOW_DESTRUCTIVE=1" in out and '"confirm": true' in out


def test_execute_aplica_los_permisos_de_la_herramienta_interna(tmp_path):
    s = server(tmp_path)
    borrado = s.call("dfemu_execute", {"name": "dfemu_task_delete", "arguments": {}, "confirm": True})
    assert borrado["isError"] is True and "borrado deshabilitado" in text(borrado)
    recarga = s.call("dfemu_execute", {"name": "dfemu_app_reload", "arguments": {}})
    assert recarga["isError"] is True and "confirm=true" in text(recarga)


def test_execute_devuelve_lo_mismo_que_la_llamada_directa(tmp_path):
    s = server(tmp_path)
    directa = s.call("dfemu_guide", {"mode": "overview"})
    assert s.call("dfemu_execute", {"name": "dfemu_guide", "arguments": {"mode": "overview"}}) == directa


def test_execute_no_se_anida(tmp_path):
    resp = server(tmp_path).call("dfemu_execute", {"name": "dfemu_execute"})
    assert resp["isError"] is True and "no se anida" in text(resp)


def test_un_lote_no_acepta_execute():
    with pytest.raises(ValueError, match="llama a la herramienta directamente"):
        jobs.validate([{"tool": "dfemu_execute", "args": {"name": "dfemu_guide"}}])
