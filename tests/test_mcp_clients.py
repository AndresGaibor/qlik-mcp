"""`dfemu mcp setup|remove`: la entrada `dfemu` se pone y se quita sin tocar el resto del archivo del cliente."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from emulator.mcp import clients  # noqa: E402
from emulator.mcp.clients import Dirs, Launcher, SetupDeps  # noqa: E402

LANZADOR = Launcher("C:/py/python.exe", ("-m", "emulator", "mcp"), {"DFEMU_MCP_FILTER": "agent"})


def deps(tmp_path, which=None, run=None):
    dirs = Dirs(tmp_path, tmp_path / "AppData" / "Roaming", None, "win32")
    return SetupDeps(dirs, which or (lambda _c: None), run or (lambda _cmd: (True, "")))


def entrada(**extra):
    return {**extra, "command": "x", "args": [], "env": {}}


# ----- JSON -----
def test_apply_json_conserva_los_otros_servidores_y_no_duplica():
    previo = json.dumps({"mcpServers": {"other": {"command": "o"}, "dfemu": {"command": "viejo"}}, "k": 1})
    nuevo = json.loads(clients.apply_json(previo, "mcpServers", entrada()))
    assert nuevo["mcpServers"]["other"] == {"command": "o"}
    assert nuevo["mcpServers"]["dfemu"]["command"] == "x" and nuevo["k"] == 1
    assert list(nuevo["mcpServers"]).count("dfemu") == 1


def test_apply_json_quita_solo_dfemu():
    previo = json.dumps({"mcpServers": {"other": {"command": "o"}, "dfemu": {"command": "d"}}})
    assert json.loads(clients.apply_json(previo, "mcpServers", None)) == {"mcpServers": {"other": {"command": "o"}}}


def test_un_jsonc_no_se_edita():
    with pytest.raises(ValueError, match="no es JSON válido"):
        clients.apply_json("{ // x\n}", "mcpServers", entrada())


# ----- TOML -----
def test_apply_toml_es_idempotente_y_se_puede_quitar():
    una = clients.apply_toml('model = "x"\n', LANZADOR)
    assert clients.apply_toml(una, LANZADOR) == una
    assert una.count("[mcp_servers.dfemu]") == 1 and 'model = "x"' in una
    assert clients.apply_toml(una, None) == 'model = "x"\n'


def test_una_entrada_toml_escrita_a_mano_no_se_pisa():
    with pytest.raises(ValueError, match="escrita a mano"):
        clients.apply_toml('[mcp_servers.dfemu]\ncommand = "a"\n', LANZADOR)


# ----- clientes -----
def test_vscode_escribe_servers_con_type_stdio(tmp_path):
    r = clients.configure_client("vscode", LANZADOR, deps(tmp_path), dry_run=False)
    assert r.status == "applied"
    doc = json.loads((tmp_path / "AppData" / "Roaming" / "Code" / "User" / "mcp.json").read_text(encoding="utf-8"))
    assert doc["servers"]["dfemu"]["type"] == "stdio"
    assert doc["servers"]["dfemu"]["env"]["DFEMU_MCP_FILTER"] == "agent"


def test_copilot_pide_todas_las_herramientas(tmp_path):
    clients.configure_client("copilot", LANZADOR, deps(tmp_path), dry_run=False)
    doc = json.loads((tmp_path / ".copilot" / "mcp-config.json").read_text(encoding="utf-8"))
    assert doc["mcpServers"]["dfemu"]["tools"] == ["*"] and doc["mcpServers"]["dfemu"]["type"] == "local"


def test_la_copia_de_seguridad_solo_se_hace_la_primera_vez(tmp_path):
    ruta = tmp_path / ".cursor" / "mcp.json"
    ruta.parent.mkdir()
    ruta.write_text('{"mcpServers": {"other": {}}}', encoding="utf-8")
    clients.configure_client("cursor", LANZADOR, deps(tmp_path), dry_run=False)
    copia = ruta.with_name("mcp.json.bak-dfemu")
    assert copia.read_text(encoding="utf-8") == '{"mcpServers": {"other": {}}}'
    clients.configure_client("cursor", LANZADOR, deps(tmp_path), dry_run=False)
    assert copia.read_text(encoding="utf-8") == '{"mcpServers": {"other": {}}}'


def test_repetir_setup_no_hace_copia_de_lo_que_escribio_el_propio_setup(tmp_path):
    for _ in range(2):
        clients.configure_client("vscode", LANZADOR, deps(tmp_path), dry_run=False)
        clients.configure_client("codex", LANZADOR, deps(tmp_path), dry_run=False)
    assert not list(tmp_path.rglob("*.bak-dfemu"))


def test_dry_run_no_crea_nada(tmp_path):
    r = clients.configure_client("gemini", LANZADOR, deps(tmp_path), dry_run=True)
    assert r.status == "dry-run" and not (tmp_path / ".gemini").exists()


def test_quitar_no_reescribe_un_archivo_que_no_lleva_dfemu(tmp_path):
    ruta = tmp_path / ".gemini" / "settings.json"
    ruta.parent.mkdir()
    original = '{"mcpServers":{"otro":{"args":["a"]}},   "x":1}'
    ruta.write_text(original, encoding="utf-8")
    toml = tmp_path / ".codex" / "config.toml"
    toml.parent.mkdir()
    toml.write_text('model = "x"\r\n\r\n\r\n[a]\r\nb = 1\r\n', encoding="utf-8", newline="")
    assert clients.configure_client("gemini", None, deps(tmp_path), dry_run=False).status == "skipped"
    assert clients.configure_client("codex", None, deps(tmp_path), dry_run=False).status == "skipped"
    assert ruta.read_text(encoding="utf-8") == original
    assert toml.read_bytes() == b'model = "x"\r\n\r\n\r\n[a]\r\nb = 1\r\n'
    assert not list(tmp_path.rglob("*.bak-dfemu"))


def test_quitar_sin_archivo_no_crea_uno(tmp_path):
    assert clients.configure_client("codex", None, deps(tmp_path), dry_run=False).status == "skipped"
    assert not (tmp_path / ".codex").exists()


def test_claude_code_registra_con_la_forma_documentada(tmp_path):
    llamadas: list[list[str]] = []

    def run(cmd):
        llamadas.append(cmd)
        return True, ""

    r = clients.configure_client("claude-code", LANZADOR, deps(tmp_path, which=lambda _c: "claude", run=run), False)
    assert r.status == "applied"
    assert llamadas[0] == ["claude", "mcp", "remove", "dfemu", "--scope", "user"]
    assert llamadas[1] == ["claude", "mcp", "add", "dfemu", "--scope", "user", "-e", "DFEMU_MCP_FILTER=agent", "--",
                           "C:/py/python.exe", "-m", "emulator", "mcp"]


def test_claude_code_sin_comando_se_salta(tmp_path):
    assert clients.configure_client("claude-code", LANZADOR, deps(tmp_path), False).status == "skipped"


def test_launcher_solo_lectura_y_dfemu_home():
    el = clients.launcher_for("C:\\py\\python.exe", "agent", True, {"DFEMU_HOME": "/h"})
    assert el.command == "C:/py/python.exe"
    assert el.env == {"DFEMU_MCP_FILTER": "agent", "DFEMU_MCP_ALLOW_WRITE": "0", "DFEMU_MCP_ALLOW_EXECUTE": "0",
                      "DFEMU_HOME": "/h"}


def test_run_rechaza_un_cliente_desconocido(tmp_path, capsys):
    assert clients.run(False, "nope", "agent", False, True, deps=deps(tmp_path)) == 2
    assert "Cliente desconocido: nope" in capsys.readouterr().err


def test_run_sin_clientes_detectados_avisa(tmp_path, capsys):
    assert clients.run(False, None, "agent", False, True, deps=deps(tmp_path)) == 1
    assert "No se detectó ningún cliente" in capsys.readouterr().out


def test_run_configura_los_detectados_y_luego_los_quita(tmp_path, capsys):
    (tmp_path / ".cursor").mkdir()
    d = deps(tmp_path)
    assert clients.run(False, None, "agent", True, False, deps=d, python="C:\\py\\python.exe") == 0
    salida = capsys.readouterr().out
    assert "Servidor: C:/py/python.exe -m emulator mcp" in salida and "✓ cursor" in salida
    assert "Reinicia el cliente" in salida
    env = json.loads((tmp_path / ".cursor" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["dfemu"]["env"]
    assert env["DFEMU_MCP_ALLOW_WRITE"] == "0" and env["DFEMU_MCP_ALLOW_EXECUTE"] == "0"
    assert clients.run(True, None, "agent", False, False, deps=d) == 0
    assert "dfemu" not in json.loads((tmp_path / ".cursor" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]


def test_un_error_de_un_cliente_da_codigo_1_y_no_toca_el_archivo(tmp_path, capsys):
    ruta = tmp_path / ".cursor" / "mcp.json"
    ruta.parent.mkdir()
    ruta.write_text("{ // comentario\n}", encoding="utf-8")
    assert clients.run(False, "cursor", "agent", False, False, deps=deps(tmp_path)) == 1
    assert "✖ cursor" in capsys.readouterr().out
    assert ruta.read_text(encoding="utf-8") == "{ // comentario\n}"


def test_quitar_en_simulacro_no_escribe(tmp_path, capsys):
    clients.configure_client("cursor", LANZADOR, deps(tmp_path), dry_run=False)
    antes = (tmp_path / ".cursor" / "mcp.json").read_bytes()
    assert clients.run(True, "cursor", "agent", False, True, deps=deps(tmp_path)) == 0
    assert "Simulación" in capsys.readouterr().out
    assert (tmp_path / ".cursor" / "mcp.json").read_bytes() == antes


def test_ejecutar_devuelve_exito_y_salida_o_el_fallo_de_lanzar():
    assert clients._ejecutar([sys.executable, "-c", "print('hola')"]) == (True, "hola\n")
    ok, _ = clients._ejecutar(["no-existe-este-comando-dfemu"])
    assert ok is False


def test_las_carpetas_salen_del_entorno(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "ad"))
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "cp"))
    d = clients._dirs()
    assert d.app_data == tmp_path / "ad" and d.copilot_home == tmp_path / "cp"
    monkeypatch.delenv("APPDATA")
    monkeypatch.delenv("COPILOT_HOME")
    assert clients._dirs().app_data is None and clients._dirs().copilot_home is None


def test_las_carpetas_de_cada_sistema(tmp_path):
    mac = Dirs(tmp_path, None, None, "darwin")
    assert clients.target_for("claude-desktop", mac).path == (
        tmp_path / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json")
    linux = Dirs(tmp_path, None, None, "linux")
    assert clients.target_for("vscode", linux).path == tmp_path / ".config" / "Code" / "User" / "mcp.json"
    with pytest.raises(ValueError, match="desconocido"):
        clients.target_for("nada", linux)
