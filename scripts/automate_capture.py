"""Captura de bloques de Qlik Automate para `emulator/automate_blocks.json` (solo lectura).

Recorre las automatizaciones visibles con `automate.ls` y `automate.show`, salta las que dan 403 (no son del
usuario) y guarda el primer bloque de cada clase que necesitan las plantillas (`emulator/automate_templates.py`).
Por bloque conserva la estructura y los ids de producto (inputs, settings, endpoint, snippet, datasourcetype) y
descarta lo que pertenece a un tenant: ids de instancia, posiciones, comentarios y valores (salvo los `select`,
cuyas opciones son conocidas). Antes de escribir, comprueba que no quede ningun texto con host, clave o correo, ni
ningun id de espacio, app o automatizacion del tenant.

Uso: python scripts/automate_capture.py [--salida emulator/automate_blocks.json]
"""

import argparse
import json
import os
import re
import sys
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from emulator import automate, bridge, redact  # noqa: E402
from emulator.bridge import Bridge, BridgeError  # noqa: E402
from emulator.policy import SafetyError  # noqa: E402

CONECTOR = "61a87510-c7a3-11ea-95da-0fb0c241e75c"  # Qlik Cloud Services
SALIDA = os.path.join(ROOT, "emulator", "automate_blocks.json")
PREFIJO_CONECTOR = "qlik cloud services - "

# clave -> (campo, valor). Los bloques propios del editor se reconocen por `type`; los del conector por su nombre.
CLASES: dict[str, tuple[str, str]] = {
    "start": ("type", "StartBlock"),
    "stop": ("type", "StopBlock"),
    "output": ("type", "ShowBlock"),
    "variable": ("type", "VariableBlock"),
    "condition": ("type", "IfElseBlock"),
    "custom_code": ("type", "CustomCodeBlock3"),
    "get_load_script": ("nombre", "get load script"),
    "set_load_script": ("nombre", "set load script"),
    "do_reload": ("nombre", "do reload"),
    "raw_api_request": ("nombre", "raw api request"),
}
OPCIONES_CONECTOR = {"do_reload": "do reload", "raw_api_request": "raw api request"}

# Ids de instancia y de posicion: no son del producto y no sirven en otra automatizacion.
DESCARTAR_BLOQUE = frozenset({"id", "childId", "childTrueId", "childFalseId", "x", "y", "loopBlockId", "comment"})
CLAVES_TENANT = ("id", "spaceId", "ownerId", "appId", "tenantId")
# GUID o id de 24 hex: los dos formatos que usa Qlik para espacios, apps y automatizaciones.
TOKEN = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
                   r"|(?<![0-9a-fA-F])[0-9a-fA-F]{24}(?![0-9a-fA-F])")


def _nombre(bloque: dict) -> str:
    return str(bloque.get("displayName") or bloque.get("name") or "").lower().removeprefix(PREFIJO_CONECTOR)


def _coincide(bloque: dict, campo: str, valor: str) -> bool:
    if campo == "type":
        return bloque.get("type") == valor
    return _nombre(bloque) == valor


def _es_403(err: BridgeError) -> bool:
    return re.search(r"\b403\b|forbidden", f"{err} {err.stderr}", re.IGNORECASE) is not None


def _es_select(item: dict) -> bool:
    tipo = str(item.get("type") or item.get("fieldType") or "").lower()
    return "select" in tipo or "dropdown" in tipo


def _sin_valor(item: Any, claves: tuple[str, ...]) -> Any:
    if not isinstance(item, dict):
        return item
    return {k: v for k, v in item.items() if k not in claves}


def _por_items(valor: Any, transforma: Any) -> Any:
    if isinstance(valor, list):
        return [transforma(i) for i in valor]
    return transforma(valor)


def _bloque_limpio(bloque: dict) -> dict:
    """Estructura del bloque sin ids de instancia, posiciones ni valores (salvo los select)."""
    limpio = {k: json.loads(json.dumps(v)) for k, v in bloque.items() if k not in DESCARTAR_BLOQUE}
    for seccion in ("inputs", "settings"):
        if seccion in limpio:
            limpio[seccion] = _por_items(limpio[seccion], lambda i: i if _es_select(i) else _sin_valor(
                i, ("value", "displayValue")))
    if "operations" in limpio:
        limpio["operations"] = _por_items(limpio["operations"], lambda o: _sin_valor(o, ("value", "displayValue")))
    return limpio


def _ids_tenant(fila: dict) -> set[str]:
    return {str(fila[k]).lower() for k in CLAVES_TENANT if isinstance(fila.get(k), str)}


def _comprueba(valor: Any, tenant: set[str], ruta: str = "") -> None:
    """Falla si algun texto tiene host, URL, clave, correo o un id del tenant. No imprime el valor."""
    if isinstance(valor, dict):
        for k, v in valor.items():
            _comprueba(v, tenant, f"{ruta}.{k}")
    elif isinstance(valor, list):
        for i, v in enumerate(valor):
            _comprueba(v, tenant, f"{ruta}[{i}]")
    elif isinstance(valor, str):
        if redact.texto(valor, limite=10**9) != valor:
            raise SafetyError(f"{ruta}: texto con host, URL o clave")
        sin_ids = TOKEN.sub("", valor)
        if redact.publicable(sin_ids) != sin_ids:
            raise SafetyError(f"{ruta}: texto con correo o id de Qlik no admitido")
        if any(t.lower() in tenant for t in TOKEN.findall(valor)):
            raise SafetyError(f"{ruta}: id de espacio, app o automatización del tenant")


def _opciones(conector: dict, nombre: str) -> dict:
    """Inputs del bloque o snippet del conector con su id y sus opciones (vacias si no hay lista cerrada)."""
    for bloque in [*(conector.get("blocks") or []), *(conector.get("snippets") or [])]:
        if _nombre(bloque) == nombre:
            return {str(i.get("name")): {"id": i.get("id"), "options": i.get("options") or []}
                    for i in bloque.get("inputs") or []}
    return {}


def capturar(b: Bridge) -> dict:
    """Lee las automatizaciones visibles y devuelve la estructura de `automate_blocks.json` ya comprobada."""
    filas = automate.ls(b)
    tenant = {bridge.SANDBOX_SPACE_ID.lower()}
    encontrados: dict[str, dict] = {}
    variables: dict = {}
    omitidas = 0
    for fila in filas:
        try:
            auto = automate.show(b, str(fila["id"]))
        except BridgeError as err:
            if not _es_403(err):
                raise
            omitidas += 1
            continue
        tenant |= _ids_tenant(fila) | _ids_tenant(auto)
        espacio = auto.get("workspace") or {}
        for bloque in espacio.get("blocks") or []:
            for clave, (campo, valor) in CLASES.items():
                if clave not in encontrados and _coincide(bloque, campo, valor):
                    encontrados[clave] = bloque
        if not variables and espacio.get("variables"):
            variables = espacio["variables"][0]

    conector = b.get(f"workflows/automation-connectors/{CONECTOR}") or {}
    opciones = {clave: _opciones(conector, nombre) for clave, nombre in OPCIONES_CONECTOR.items()}
    salida = {
        "version": 1,
        "conector": CONECTOR,
        "captura": {"automatizaciones": len(filas), "omitidas_403": omitidas},
        "faltan": sorted([*(c for c in CLASES if c not in encontrados),
                          *(f"opciones:{c}" for c, o in opciones.items() if not o)]),
        "bloques": {c: _bloque_limpio(encontrados[c]) for c in sorted(encontrados)},
        "variables_forma": {k: type(v).__name__ for k, v in variables.items()},
        "opciones": opciones,
    }
    _comprueba(salida, tenant)
    return salida


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Captura bloques de Qlik Automate (solo lectura).")
    parser.add_argument("--salida", default=SALIDA)
    args = parser.parse_args(argv)
    try:
        salida = capturar(Bridge(apply=False))
    except (BridgeError, SafetyError) as err:
        print(f"error: {redact.texto(err)}", file=sys.stderr)
        return 1
    with open(args.salida, "w", encoding="utf-8", newline="\n") as f:
        json.dump(salida, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    cap = salida["captura"]
    print(f"bloques: {len(salida['bloques'])}; automatizaciones: {cap['automatizaciones']}; "
          f"omitidas (403): {cap['omitidas_403']}; faltan: {', '.join(salida['faltan']) or 'ninguno'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
