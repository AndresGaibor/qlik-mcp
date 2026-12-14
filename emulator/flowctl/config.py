"""Constantes de `dfemu flow`: sesion, backups y catalogo de processors."""
from __future__ import annotations

import json
import os
import re
from ..bridge import ROOT

SESSION = os.environ.get("DFEMU_BROWSER_SESSION", "chrome")


BACKUPS = os.path.join(ROOT, "out", "backups")


MAX_STALE_PUTS = 6  # igual que Remote.push_graph: un PUT mas por cada nivel de calculate-fields encadenado


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


APP_ID = re.compile(r"[A-Za-z0-9]{24}")  # id de app del tenant (el dataflow va aparte)

# Catalogo de los 24 procesadores de la paleta: tipo -> {palette, label, in, out, cfg inicial}
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "processors.json"), encoding="utf-8") as _f:
    PROCESSORS = json.load(_f)
