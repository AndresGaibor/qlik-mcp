"""Implementaciones de las herramientas del MCP, agrupadas por area."""
from __future__ import annotations

from .apps import AppTools
from .automations import AutomationTools
from .base import ToolsBase
from .batches import BatchTools
from .files import FileTools
from .flows import FlowTools
from .insights import InsightTools
from .reads import ReadTools
from .ui import UiTools


class Tools(ReadTools, FlowTools, AutomationTools, AppTools, FileTools, InsightTools, BatchTools, UiTools,
            ToolsBase):
    """Implementaciones. `remote_factory` permite inyectar un doble en las pruebas."""
