"""`dfemu mcp setup` / `dfemu mcp remove`: da de alta (o de baja) el servidor en los clientes MCP.

Solo toca la entrada `dfemu` de cada cliente y deja el resto como estaba. Un archivo JSON con comentarios
(JSONC) no se edita: se avisa y se deja intacto. La primera vez que se escribe un archivo que ya existia se
guarda `<archivo>.bak-dfemu`. No importa `server`: es configuracion, no protocolo.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..console import utf8_stdout

SERVER_NAME = "dfemu"
CLIENT_IDS = ("claude-code", "claude-desktop", "vscode", "copilot", "cursor", "gemini", "codex")
BEGIN = "# >>> dfemu (gestionado por `dfemu mcp setup`) >>>"
END = "# <<< dfemu <<<"
BACKUP_SUFFIX = ".bak-dfemu"

Status = Literal["applied", "dry-run", "skipped", "error"]
MARCAS: dict[str, str] = {"applied": "✓", "dry-run": "·", "skipped": "-", "error": "✖"}


@dataclass(frozen=True)
class Launcher:
    command: str
    args: tuple[str, ...]
    env: dict[str, str]


@dataclass(frozen=True)
class Dirs:
    home: Path
    app_data: Path | None
    copilot_home: Path | None
    platform: str


@dataclass(frozen=True)
class JsonTarget:
    path: Path
    root_key: str
    extra: dict[str, object]


@dataclass(frozen=True)
class TomlTarget:
    path: Path


@dataclass(frozen=True)
class ClaudeCode:
    pass


Target = JsonTarget | TomlTarget | ClaudeCode


@dataclass(frozen=True)
class Outcome:
    client: str
    status: Status
    detail: str


@dataclass(frozen=True)
class SetupDeps:
    dirs: Dirs
    which: Callable[[str], str | None]
    run: Callable[[list[str]], tuple[bool, str]]


def launcher_for(python: str, filtro: str, read_only: bool, env: Mapping[str, str]) -> Launcher:
    """Como lanza un cliente el servidor: el Python que corre esto (el venv de `~/.dfemu` o el del repo)."""
    entorno = {"DFEMU_MCP_FILTER": filtro}
    if read_only:
        entorno["DFEMU_MCP_ALLOW_WRITE"] = "0"
        entorno["DFEMU_MCP_ALLOW_EXECUTE"] = "0"
    if env.get("DFEMU_HOME"):
        entorno["DFEMU_HOME"] = env["DFEMU_HOME"]
    return Launcher(python.replace("\\", "/"), ("-m", "emulator", "mcp"), entorno)


def target_for(client: str, dirs: Dirs) -> Target:
    """Donde guarda cada cliente su configuracion de usuario."""
    if dirs.platform == "win32":
        soporte = dirs.app_data or dirs.home / "AppData" / "Roaming"
    elif dirs.platform == "darwin":
        soporte = dirs.home / "Library" / "Application Support"
    else:
        soporte = dirs.home / ".config"
    if client == "claude-code":
        return ClaudeCode()
    if client == "claude-desktop":
        return JsonTarget(soporte / "Claude" / "claude_desktop_config.json", "mcpServers", {})
    if client == "vscode":
        return JsonTarget(soporte / "Code" / "User" / "mcp.json", "servers", {"type": "stdio"})
    if client == "copilot":
        return JsonTarget((dirs.copilot_home or dirs.home / ".copilot") / "mcp-config.json", "mcpServers",
                          {"type": "local", "tools": ["*"]})
    if client == "cursor":
        return JsonTarget(dirs.home / ".cursor" / "mcp.json", "mcpServers", {})
    if client == "gemini":
        return JsonTarget(dirs.home / ".gemini" / "settings.json", "mcpServers", {})
    if client == "codex":
        return TomlTarget(dirs.home / ".codex" / "config.toml")
    raise ValueError(f"cliente desconocido: {client}")


def is_installed(client: str, dirs: Dirs, which: Callable[[str], str | None]) -> bool:
    """Un cliente cuenta como instalado si existe la carpeta donde guarda su configuracion."""
    destino = target_for(client, dirs)
    if isinstance(destino, ClaudeCode):
        return which("claude") is not None
    return destino.path.parent.exists()


def apply_json(text: str | None, root_key: str, entry: dict[str, object] | None) -> str:
    """El JSON con la entrada `dfemu` puesta (o quitada si `entry` es None); el resto queda igual."""
    doc: dict[str, object] = {}
    if text is not None and text.strip():
        try:
            leido = json.loads(text)
        except ValueError as e:
            raise ValueError("el archivo existe pero no es JSON válido (¿tiene comentarios?); "
                             "no se modifica") from e
        if not isinstance(leido, dict):
            raise ValueError("el archivo existe pero no es JSON válido (¿tiene comentarios?); no se modifica")
        doc = leido
    previos = doc.get(root_key)
    servidores: dict[str, object] = dict(previos) if isinstance(previos, dict) else {}
    if entry is None:
        servidores.pop(SERVER_NAME, None)
    else:
        servidores[SERVER_NAME] = entry
    doc[root_key] = servidores
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def apply_toml(text: str | None, launcher: Launcher | None) -> str:
    """El config.toml con el bloque delimitado de dfemu reemplazado (idempotente) o quitado."""
    actual = text or ""
    ini, fin = actual.find(BEGIN), actual.find(END)
    if 0 <= ini < fin:
        sin = actual[:ini] + actual[fin + len(END):]
        while "\n\n\n" in sin:
            sin = sin.replace("\n\n\n", "\n\n")
    else:
        sin = actual
    if any(linea.strip() == f"[mcp_servers.{SERVER_NAME}]" for linea in sin.splitlines()):
        raise ValueError(f"ya hay una entrada [mcp_servers.{SERVER_NAME}] escrita a mano; bórrala o edítala")
    base = sin.strip()
    if launcher is None:
        return f"{base}\n" if base else ""
    entorno = "\n".join(f"{k} = {json.dumps(v)}" for k, v in launcher.env.items())
    bloque = "\n".join([
        BEGIN, f"[mcp_servers.{SERVER_NAME}]", f"command = {json.dumps(launcher.command)}",
        f"args = [{', '.join(json.dumps(a) for a in launcher.args)}]", "",
        f"[mcp_servers.{SERVER_NAME}.env]", entorno, END])
    return (f"{base}\n\n" if base else "") + bloque + "\n"


def _claude_code(launcher: Launcher | None, deps: SetupDeps, dry_run: bool) -> Outcome:
    claude = deps.which("claude")
    if claude is None:
        return Outcome("claude-code", "skipped", "no se encontró el comando `claude`")
    if dry_run:
        accion = "add" if launcher else "remove"
        return Outcome("claude-code", "dry-run", f"claude mcp {accion} {SERVER_NAME} --scope user")
    quitado, _ = deps.run([claude, "mcp", "remove", SERVER_NAME, "--scope", "user"])  # add falla si ya existe
    if launcher is None:
        return Outcome("claude-code", "applied" if quitado else "skipped",
                       "quitado" if quitado else "no estaba registrado")
    entorno = [x for k, v in launcher.env.items() for x in ("-e", f"{k}={v}")]
    ok, salida = deps.run([claude, "mcp", "add", SERVER_NAME, "--scope", "user", *entorno, "--",
                           launcher.command, *launcher.args])
    return Outcome("claude-code", "applied" if ok else "error", "registrado (scope user)" if ok else salida.strip())


def configure_client(client: str, launcher: Launcher | None, deps: SetupDeps, dry_run: bool) -> Outcome:
    """Pone (con `launcher`) o quita (None) la entrada de dfemu en un cliente."""
    destino = target_for(client, deps.dirs)
    if isinstance(destino, ClaudeCode):
        return _claude_code(launcher, deps, dry_run)
    try:
        existia = destino.path.is_file()
        antes = destino.path.read_text(encoding="utf-8") if existia else None
        clave = BEGIN if isinstance(destino, TomlTarget) else f'"{SERVER_NAME}"'
        gestionado = antes is not None and clave in antes
        if launcher is None and not gestionado:  # quitar no reescribe un archivo que no lleva dfemu
            return Outcome(client, "skipped", "no estaba configurado" if existia else "no hay configuración")
        if isinstance(destino, TomlTarget):
            nuevo = apply_toml(antes, launcher)
        else:
            entrada = ({**destino.extra, "command": launcher.command, "args": list(launcher.args),
                        "env": dict(launcher.env)} if launcher else None)
            nuevo = apply_json(antes, destino.root_key, entrada)
        if dry_run:
            return Outcome(client, "dry-run", str(destino.path))
        destino.path.parent.mkdir(parents=True, exist_ok=True)
        copia = destino.path.with_name(destino.path.name + BACKUP_SUFFIX)
        # La copia guarda lo del usuario: un archivo que ya lleva la entrada de dfemu es obra de un `setup` anterior.
        if existia and not gestionado and not copia.exists():
            shutil.copyfile(destino.path, copia)
        destino.path.write_text(nuevo, encoding="utf-8")
        return Outcome(client, "applied", str(destino.path))
    except (OSError, ValueError) as e:
        return Outcome(client, "error", str(e))


def _ejecutar(cmd: list[str]) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError as e:
        return False, str(e)
    return p.returncode == 0, p.stdout + p.stderr


def _dirs() -> Dirs:
    app_data, copilot = os.environ.get("APPDATA"), os.environ.get("COPILOT_HOME")
    return Dirs(Path.home(), Path(app_data) if app_data else None, Path(copilot) if copilot else None,
                sys.platform)


def run(remove: bool, client: str | None, filtro: str, read_only: bool, dry_run: bool,
        deps: SetupDeps | None = None, python: str | None = None) -> int:
    """Cuerpo de `dfemu mcp setup|remove`. Devuelve el codigo de salida."""
    utf8_stdout()
    deps = deps or SetupDeps(_dirs(), shutil.which, _ejecutar)
    if client:
        elegidos = [c.strip() for c in client.split(",") if c.strip()]
        for c in elegidos:
            if c not in CLIENT_IDS:
                print(f"Cliente desconocido: {c}. Válidos: {', '.join(CLIENT_IDS)}", file=sys.stderr)
                return 2
    else:
        elegidos = [c for c in CLIENT_IDS if is_installed(c, deps.dirs, deps.which)]
        if not elegidos:
            print(f"No se detectó ningún cliente MCP. Indica uno con --client ({', '.join(CLIENT_IDS)})")
            return 1
    launcher = launcher_for(python or sys.executable, filtro, read_only, os.environ)
    if not remove:
        print(f"Servidor: {launcher.command} {' '.join(launcher.args)}")
    resultados = [configure_client(c, None if remove else launcher, deps, dry_run) for c in elegidos]
    for r in resultados:
        print(f"{MARCAS[r.status]} {r.client}: {r.detail}")
    if dry_run:
        print("Simulación: no se escribió nada.")
    elif not remove and any(r.status == "applied" for r in resultados):
        print("Reinicia el cliente para que cargue el servidor.")
    return 1 if any(r.status == "error" for r in resultados) else 0
