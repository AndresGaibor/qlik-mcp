"""Infraestructura comun de `Tools`: raiz, fabricas, permisos y busqueda por nombre."""
from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

from ... import policy
from ...jobs import Jobs
from ..core import Denied, Failed, _ID_DE_APP, _root
from ..registry import _schema


class ToolsBase:
    """Infraestructura y acceso al tenant que comparten todos los grupos."""

    MAX_SCRIPT = 40000  # un script mas largo no cabe en el contexto de un asistente

    def __init__(self, root: Path | None = None, remote_factory: Callable[[bool], Any] | None = None,
                 bridge_factory: Callable[[bool], Any] | None = None, env: dict[str, str] | None = None) -> None:
        self.root = Path(root) if root else _root()
        self.env = dict(os.environ if env is None else env)
        self._remote_factory = remote_factory
        self._bridge_factory = bridge_factory
        self.on_progress: Callable[[str], None] | None = None  # el servidor lo conecta a notifications/progress
        self.ask_user: Callable[[str, dict], dict | None] | None = None  # el servidor lo conecta por llamada
        self.state_dir: Path = self.root / ".dfemu-mcp"  # el servidor lo iguala al suyo
        self.jobs: Jobs | None = None  # el servidor lo crea y lo asigna
        self._bridges: dict[bool, object] = {}
        self._remotes: dict[bool, object] = {}

    def fork(self) -> Self:
        """Otra instancia con la misma raiz, fabricas y entorno, sin progreso ni preguntas: para los lotes."""
        hijo = type(self)(self.root, self._remote_factory, self._bridge_factory, self.env)
        hijo.state_dir = self.state_dir
        return hijo

    def _ask(self, message: str, props: dict, required: list[str]) -> dict | None:
        """Pregunta al usuario por elicitacion. Devuelve `content` solo si acepta; nunca pide credenciales."""
        if not callable(self.ask_user):
            return None
        res = self.ask_user(message, _schema(props, required))
        if not res or res.get("action") != "accept":
            return None
        content = res.get("content")
        return content if isinstance(content, dict) else None

    def _progress(self, msg: str) -> None:
        if callable(self.on_progress):
            self.on_progress(str(msg))

    def bridge(self, apply: bool) -> Any:
        apply = apply and self.env.get("DFEMU_MCP_APPLY", "1") != "0"  # simulacro global
        if apply not in self._bridges:
            if self._bridge_factory:
                b = self._bridge_factory(apply)
            else:
                from ... import bridge

                b = bridge.Bridge(apply=apply)
            self._bridges[apply] = b
        return self._bridges[apply]

    def remote(self, apply: bool = False) -> Any:
        if apply not in self._remotes:
            if self._remote_factory:
                r = self._remote_factory(apply)
            else:
                from ...remote import Remote

                r = Remote(self.bridge(apply))
            self._remotes[apply] = r
        return self._remotes[apply]

    def _check_write(self, name: str, space_id: str, what: str) -> None:
        """La lista de permitidos (policy) decide si se puede escribir; un rechazo es `Denied`."""
        try:
            policy.check(name, space_id, what)
        except policy.SafetyError as e:
            raise Denied(str(e)) from e

    def _attrs_de_app(self, app_id: str) -> dict[str, Any]:
        """Atributos de una app por id (`v1/apps/{id}`); el espacio vacío solo sirve para lecturas."""
        attrs: dict[str, Any] = (self.bridge(False).get(f"v1/apps/{app_id}") or {}).get("attributes") or {}
        return attrs

    def _flow(self, name: str) -> Any:
        """El flujo por nombre exacto o por id (24 caracteres o UUID, que es lo que usa el tenant).

        Por id no se busca en el listado: `v1/items` se corta en 100 y el flujo puede no estar.
        La referencia lleva el nombre y el espacio reales (`space_id`), que decide la lista de permitidos.
        """
        if _ID_DE_APP.fullmatch(name or ""):
            return self._app(name)
        try:
            return self.remote(False).find(name)  # por nombre: el listado general se trunca
        except Exception as e:
            raise Failed(str(e)) from e

    def _app(self, ref: str) -> Any:
        """App (de script o Data Flow) por nombre exacto o por id, con su espacio: `name`, `app_id`, `space_id`."""
        if _ID_DE_APP.fullmatch(ref or ""):
            attrs = self._attrs_de_app(ref)
            return SimpleNamespace(name=str(attrs.get("name") or ref), app_id=ref,
                                   space_id=str(attrs.get("spaceId") or ""))
        try:
            return self.remote(False).find_app(ref)
        except Exception as e:
            raise Failed(str(e)) from e

    def _ruta(self, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else self.root / p

    def docs_search(self, query: str, limit: int = 20) -> str:
        """La implementa `ReadTools`; se declara aqui para que `FileTools` pueda llamarla."""
        raise NotImplementedError
