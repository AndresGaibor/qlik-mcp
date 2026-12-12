"""Diagnóstico de los errores de Qlik y de dfemu: causa, arreglo y si hace falta preguntar al usuario.

`KNOWN` recoge lo medido contra el tenant (`docs/banco-de-pruebas/01-hallazgos-api-qlik.md`). Un error nuevo
que se resuelve entra aquí con su patrón. El texto de entrada ya viene redactado (`redact.texto`); este módulo
no imprime, no guarda y no importa el servidor MCP.
"""
from __future__ import annotations

import re
from typing import NamedTuple


class Known(NamedTuple):
    patron: re.Pattern[str]
    causa: str
    arreglo: str
    necesita_usuario: bool
    pregunta: str


def _patron(expresion: str) -> re.Pattern[str]:
    return re.compile(expresion, re.IGNORECASE)


KNOWN: tuple[Known, ...] = (
    Known(
        _patron(r"POTENTIAL_STALE_EXPRESSION"),
        "calculate-fields recién creado: el servidor lo marca INVALID hasta que recibe un PUT idéntico "
        "(cada nivel encadenado necesita otro)",
        "repetir el PUT del grafo; Remote.push_graph lo hace con el tope MAX_STALE_PUTS",
        False, "",
    ),
    Known(
        _patron(r"schemaEntityId"),
        "el processor pivot o script necesita la interfaz (schemaEntityId) y la interfaz está desactivada",
        "partir de dfemu_flow_from_script_template (clona un flujo que ya trae el nodo) o activar "
        "DFEMU_MCP_ALLOW_UI=1; ver docs/banco-de-pruebas/07-limitaciones-ui.md",
        False, "",
    ),
    Known(
        _patron(r"RELOADS-010|GENERIC ABORTED"),
        "error transitorio del tenant al recargar",
        "reintentar el paso una vez",
        False, "",
    ),
    Known(
        _patron(r"HTTP-403[^\n]*workflows/automations|workflows/automations[^\n]*HTTP-403"),
        "la automatización no es del usuario: la API solo deja leer las propias",
        "saltar esa automatización; trabajar solo con las que el usuario creó",
        False, "",
    ),
    Known(
        _patron(r"ADF-406"),
        "el data file no admite esa representación: no hay descarga binaria por API",
        "descargar por el motor con dfemu_file_download (lib= o connection+sql)",
        False, "",
    ),
    Known(
        _patron(r"VALUE_MISSING_ON_REQUIRED_FIELD"),
        "falta un campo obligatorio en la configuración del processor",
        "leer parameters.attributePath de la respuesta, rellenar ese campo y repetir",
        False, "",
    ),
    Known(
        _patron(r"SUBFLOW_CREATION_ERROR"),
        "la copia de un subflow falló a medio camino",
        "descartar el clon y clonar de nuevo",
        False, "",
    ),
    Known(
        _patron(r"Expecting a file path of format"),
        "Google Drive exige la ruta {folderId}/{fileName}, no el nombre de la carpeta",
        "usar el id de la carpeta de Drive en la ruta",
        False, "",
    ),
    Known(
        _patron(r"no resolve host"),
        "sin red o con un contexto de la CLI mal configurado",
        "ejecutar dfemu doctor --online",
        False, "",
    ),
    Known(
        _patron(r"invalid run mode"),
        "el bloque Start de la automatización no está en modo Triggered",
        "poner el Start en modo Triggered antes de lanzar el run",
        False, "",
    ),
    Known(
        _patron(r"connection .*not found|Connection not found"),
        "la conexión no existe en el espacio o no está compartida con él",
        "crear o compartir la conexión con el espacio de pruebas (dfemu_connection_request); dfemu no crea conexiones",
        True,
        "falta una conexión: créala o compártela con el espacio de pruebas y dime su nombre exacto",
    ),
    Known(
        _patron(r"Cannot open file"),
        "la ruta lib:// no existe o la conexión no tiene permiso de lectura",
        "comprobar la ruta con dfemu_file_list y que la conexión esté compartida con el espacio",
        False, "",
    ),
    Known(
        _patron(r"Resource not found\. \(Connector error: Not found\)"),
        "ruta de un conector de archivos que no existe; en el SFTP medido la raíz del conector no es la de los "
        "datos y la ruta correcta lleva `//upload/`",
        "usar lib://<Espacio>:SFTP//upload/<archivo>; comprobar la carpeta real con dfemu_file_download o el "
        "servidor, y que el archivo exista",
        False, "",
    ),
    Known(
        _patron(r"v1/dataflows?(-apps)?/[^\n]*(404|Unknown Service)|Unknown Service"),
        "Automate no alcanza los grafos de Data Flows: su Raw API no ve v1/dataflows ni v1/dataflow-apps",
        "para cambiar el archivo de salida usa la plantilla dataflow_retarget (reescribe el script de la app del flujo); para nodos usa dfemu_flow_set_node y la plantilla dataflow_reload",
        False, "",
    ),
    Known(
        _patron(r"ODBC|Impala.*(error|failed)"),
        "la sentencia de Impala falla en el driver ODBC",
        "comprobar allowNonSelectQueries en la conexión y la sentencia en /queries del laboratorio",
        False, "",
    ),
)

_CODIGO = re.compile(r"[A-Z][A-Z0-9_]+-\d+|[A-Z]{3,}(?:_[A-Z]+)+")


def diagnose(texto: str) -> list[Known]:
    """Los patrones de `KNOWN` que aparecen en `texto`, en el orden de `KNOWN`."""
    return [conocido for conocido in KNOWN if conocido.patron.search(texto)]


def codigos(texto: str) -> list[str]:
    """Códigos de error del texto (`RELOADS-010`, `HTTP-403`, `POTENTIAL_STALE_EXPRESSION`), sin repetir."""
    return list(dict.fromkeys(_CODIGO.findall(texto)))
