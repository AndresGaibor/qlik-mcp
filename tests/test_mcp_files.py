"""Pruebas locales de la previsualización de archivos del MCP."""
from emulator import mcp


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
