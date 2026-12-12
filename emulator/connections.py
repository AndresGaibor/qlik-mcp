"""Conexiones del tenant: solo lectura y guía para crearlas, nunca crearlas desde dfemu.

`bridge.py` rechaza `v1/data-connections` y `v1/data-credentials` en cualquier escritura: las
conexiones y sus credenciales las crea el usuario en la interfaz. Aquí se resumen las que
devuelve el tenant, sin los campos que llevan secretos, y se calcula la referencia con la que una
app las nombra.

Forma de referencia: las conexiones de archivos (DataFiles) tienen la forma medida en el tenant
(`lib://<Espacio>:DataFiles/`). Las demás se escriben como `LIB CONNECT TO '<ref>';`, forma sin
medir: la guía lo dice y pide confirmarla antes de usarla.
"""
from __future__ import annotations

from typing import Final

from .jsonio import Objeto

# Los únicos campos de una conexión que salen de aquí. Los demás (qConnectStatement,
# qConnectionSecret, connectionProperties, qri, qCredentialsID, qUsername...) pueden llevar
# credenciales o datos de la cuenta: no se copian, ni siquiera a un resumen.
SAFE_FIELDS: Final[tuple[str, ...]] = ("id", "qName", "qType", "datasourceID", "space", "privileges")


def es_archivos(conn: Objeto) -> bool:
    """Conexión de archivos (DataFiles): `datasourceID` empieza por `File_` o `qType` lo nombra."""
    origen = str(conn.get("datasourceID") or "")
    tipo = str(conn.get("qType") or "")
    return origen.lower().startswith("file_") or "datafiles" in tipo.lower()


def reference(conn: Objeto, space_name: str) -> str:
    """Forma de referencia con la que una app usa la conexión.

    Con `space` en la conexión, el nombre lleva el espacio delante: `Espacio:DataFiles`.
    """
    nombre = str(conn.get("qName") or "")
    ref = f"{space_name}:{nombre}" if conn.get("space") else nombre
    if es_archivos(conn):
        return f"lib://{ref}/"
    return "LIB CONNECT TO '" + ref.replace("'", "''") + "';"


def summarize(conn: Objeto, space_names: dict[str, str]) -> Objeto:
    """Resumen seguro: solo `SAFE_FIELDS`, más `space_name` y `reference`.

    Si el id del espacio no está en `space_names` (el espacio no es visible), se usa el id como
    nombre: la referencia sale mal, pero no se inventa un nombre.
    """
    resumen: Objeto = {campo: conn[campo] for campo in SAFE_FIELDS if campo in conn}
    espacio = str(conn.get("space") or "")
    nombre_espacio = space_names.get(espacio, espacio) if espacio else ""
    resumen["space_name"] = nombre_espacio
    resumen["reference"] = reference(conn, nombre_espacio)
    return resumen


def _es_archivos_nombre(connector: str) -> bool:
    return "datafiles" in connector.lower()


def guide(connector: str, space_name: str, purpose: str, suggested_name: str, doc_hits: list[str]) -> str:
    """Pasos en español para que el usuario cree la conexión; nunca pide ni recibe credenciales."""
    pasos = [
        "1. Qlik Cloud → Crear → Conexión de datos.",
        f"2. Espacio: {space_name}.",
        f"3. Tipo: {connector}.",
        f"4. Nombre sugerido: {suggested_name}.",
        "5. Las credenciales las escribes tú en la interfaz; no las pegues en el chat.",
        "6. Pulsa «Probar conexión» y luego «Crear».",
        "7. Avísame cuando esté creada; la compruebo con dfemu_connection_list.",
        f"Para: {purpose}.",
    ]
    if not _es_archivos_nombre(connector):
        pasos.append(
            "Forma de referencia sin medir para este tipo de conexión: confírmala con una lectura antes de "
            "usarla y regístrala con dfemu_knowledge_add."
        )
    if doc_hits:
        pasos.append("Documentación local:")
        pasos.extend(f"- {ruta}" for ruta in doc_hits)
    return "\n".join(pasos)
