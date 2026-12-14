"""`dfemu pull`: descarga flujos del tenant a un `.pull.json`."""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from .. import dfw
from ..bridge import BridgeError, SANDBOX_SPACE_ID, SafetyError
from ..remote import BASE_APP_ID
from . import common
from .common import _sanitize


def _write_pull(data: dict, out: str) -> str:
    os.makedirs(out, exist_ok=True)
    base = _sanitize(data["dataflow"].get("name") or "") or _sanitize(data["appId"])
    text = json.dumps(data, ensure_ascii=False, indent=2)
    path = os.path.join(out, base + ".pull.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if f.read() != text:  # no sobrescribir un flujo distinto con el mismo nombre
                path = os.path.join(out, f"{base}_{data['appId'][:8]}.pull.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def _validate_remote(files: list[str], apply: bool, base_app: str | None = None) -> int:
    remote = common.Remote(common.make_bridge(apply))
    bad = 0
    for pat in files:
        for f in sorted(glob.glob(pat)):
            res = remote.validity_of(dfw.load(f)["dataflow"]["graph"], base_app or BASE_APP_ID)
            status = res.validity["status"]
            print(f"{f}: {status}")
            for m in res.validity.get("nodesConstraintViolations") or []:
                print(f"   - {m['code']}: {m['title']}")
            if status == "REJECTED":
                print(f"   - {res.validity['label']}")
            bad += status in ("INVALID", "REJECTED")
    return bad


def _pull(a: argparse.Namespace) -> int:
    remote = common.Remote(common.make_bridge(False))  # pull es solo lectura
    try:
        if a.app_id:
            apps = [a.app_id]
        else:
            apps = [r.app_id for r in remote.list_dataflows(None if a.all_spaces else SANDBOX_SPACE_ID)]
    except (BridgeError, SafetyError) as e:
        sys.exit(f"error: {e}")
    failed = 0
    for app in apps:
        try:
            print(_write_pull(remote.pull(app), a.out))
        except (BridgeError, SafetyError) as e:
            failed += 1
            print(f"error en {app}: {e}", file=sys.stderr)
    if failed:
        sys.exit(1)
    return 0
