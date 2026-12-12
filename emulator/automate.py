"""Qlik Automate por API: listar, leer, crear, modificar, borrar y ejecutar automatizaciones.

Todo pasa por el `Bridge`, asi que solo toca objetos `emu_*` del espacio de
pruebas y simula salvo que se pase `--apply`. Las rutas son las vigentes
(`api/workflows/automations`); `api/v1/automations` esta deprecada.
"""

from typing import Any

from . import policy
from .bridge import SANDBOX_SPACE_ID, Bridge, valid_id
from .policy import SafetyError

BASE = "workflows/automations"  # la CLI ya antepone /api


def _id(automation_id: str) -> str:
    if not valid_id(automation_id):
        raise SafetyError(f"id de automatización inválido: {automation_id!r}")
    return automation_id


def _rows(resp: dict | list | None) -> list[dict]:
    """La API devuelve la lista pelada; algunos proxies la envuelven en `data`."""
    if isinstance(resp, list):
        return resp
    return (resp or {}).get("data") or []


def ls(bridge: Bridge) -> list[dict]:
    """Automatizaciones visibles para la credencial."""
    return _rows(bridge.get(BASE))


def show(bridge: Bridge, automation_id: str) -> dict:
    """Definición completa (incluye `workspace`, los bloques del editor)."""
    return bridge.get(f"{BASE}/{_id(automation_id)}") or {}


def new(bridge: Bridge, name: str, workspace: dict | None = None, description: str = "",
        space_id: str = SANDBOX_SPACE_ID) -> dict:
    """Crea una automatización; nombre y espacio deben estar en la política de escritura."""
    policy.check(name, space_id, "la automatización")
    body: dict[str, Any] = {"name": name, "spaceId": space_id}
    if workspace is not None:
        body["workspace"] = workspace
    if description:
        body["description"] = description
    return bridge.post(BASE, body) or {}


def set(bridge: Bridge, automation_id: str, **fields: object) -> dict:
    """Actualiza campos de una automatización (por omision: lo que ya tiene)."""
    _id(automation_id)
    body = {"name": fields.pop("name", None) or show(bridge, automation_id).get("name"), **fields}
    return bridge.put(f"{BASE}/{automation_id}", {k: v for k, v in body.items() if v is not None}) or {}


def rm(bridge: Bridge, automation_id: str) -> None:
    bridge.delete(f"{BASE}/{_id(automation_id)}")


def enable(bridge: Bridge, automation_id: str) -> dict:
    return bridge.post(f"{BASE}/{_id(automation_id)}/actions/enable", {}) or {}


def disable(bridge: Bridge, automation_id: str) -> dict:
    return bridge.post(f"{BASE}/{_id(automation_id)}/actions/disable", {}) or {}


def copy(bridge: Bridge, automation_id: str, name: str, space_id: str = SANDBOX_SPACE_ID) -> dict:
    """Duplica una automatización con un nombre nuevo, si la política lo permite."""
    policy.check(name, space_id, "la automatización")
    return bridge.post(f"{BASE}/{_id(automation_id)}/actions/copy",
                       {"name": name, "spaceId": space_id}) or {}


def run(bridge: Bridge, automation_id: str, context: str = "api") -> dict:
    """Lanza una ejecución (escribe: sin `--apply` el Bridge simula).

    `context` es obligatorio y hoy solo admite `"api"` (medido: sin el, el
    servidor responde `The context field is required`).
    """
    return bridge.post(f"{BASE}/{_id(automation_id)}/runs", {"context": context}) or {}


def runs(bridge: Bridge, automation_id: str) -> list[dict]:
    return _rows(bridge.get(f"{BASE}/{_id(automation_id)}/runs"))


def run_get(bridge: Bridge, automation_id: str, run_id: str) -> dict:
    return bridge.get(f"{BASE}/{_id(automation_id)}/runs/{_id(run_id)}") or {}


def stop(bridge: Bridge, automation_id: str, run_id: str) -> dict:
    return bridge.post(f"{BASE}/{_id(automation_id)}/runs/{_id(run_id)}/actions/stop", {}) or {}
