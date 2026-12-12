"""Pruebas locales de la previsualización de archivos del MCP."""
from emulator import mcp
from emulator.bridge import Bridge
from fakes import FakeRunner


def test_preview_csv_no_se_copia_sobre_si_mismo(tmp_path):
    ruta = tmp_path / "out" / "downloads" / "ventas.csv"
    ruta.parent.mkdir(parents=True)
    original = "id,total\n1,10\n2,20\n"
    ruta.write_text(original, encoding="utf-8")

    salida = mcp.Tools(root=tmp_path).file_preview("out/downloads/ventas.csv", rows=1, to_csv=True)

    assert "csv completo: out/downloads/ventas.csv" in salida
    assert ruta.read_text(encoding="utf-8") == original


class ReadOnlyBridge:
    def get(self, path, query=None):
        return {"attributes": {"name": "app_personal"}}


def test_lookup_by_id_without_space_is_readable(tmp_path):
    tools = mcp.Tools(root=tmp_path, bridge_factory=lambda _apply: ReadOnlyBridge())
    ref = tools._app("a" * 24)
    assert ref.name == "app_personal" and ref.space_id == ""


def _servidor(tmp_path):
    runner = FakeRunner({})
    tools = mcp.Tools(root=tmp_path, bridge_factory=lambda apply: Bridge(
        runner=runner, apply=apply, audit_path=str(tmp_path / "audit.jsonl")))
    return mcp.Server(tools=tools, env={"DFEMU_MCP_STATE_DIR": str(tmp_path)}, state_dir=tmp_path), runner


def _texto(resp):
    return resp["content"][0]["text"]


def test_file_download_exige_confirm(tmp_path):
    srv, runner = _servidor(tmp_path)
    resp = srv.call("dfemu_file_download", {"file": "ventas.csv"})
    assert resp["isError"] and "confirm=true" in _texto(resp)
    assert runner.calls == []


def test_file_download_pide_exactamente_una_fuente(tmp_path):
    srv, runner = _servidor(tmp_path)
    for args in ({}, {"file": "a.csv", "lib": "lib://E:DataFiles/a.csv"}, {"connection": "C"}):
        resp = srv.call("dfemu_file_download", {**args, "confirm": True})
        assert resp["isError"] and "pasa `file`, `lib` o `connection`+`sql`" in _texto(resp)
    assert runner.calls == []


def test_file_download_rechaza_formato_no_admitido(tmp_path):
    srv, runner = _servidor(tmp_path)
    resp = srv.call("dfemu_file_download", {"lib": "lib://E:DataFiles/a.csv", "format": "xlsx", "confirm": True})
    assert resp["isError"] and "format no admitido" in _texto(resp)
    assert runner.calls == []


def test_file_upload_nombre_sin_prefijo_se_deniega_sin_tocar_el_tenant(tmp_path):
    (tmp_path / "ventas.csv").write_text("a\n1\n", encoding="utf-8")
    srv, runner = _servidor(tmp_path)
    resp = srv.call("dfemu_file_upload", {"path": "ventas.csv"})
    assert resp["isError"]
    assert runner.calls == []
