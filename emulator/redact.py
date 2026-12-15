"""Texto que se puede enseñar: sin el host del tenant, sin URLs y sin nada con pinta de clave.

Los errores del tenant viajan al usuario y al asistente: la CLI de Qlik mete el host y la URL en
su `stderr`, y un mensaje de error no es motivo para publicar el tenant ni la credencial. Todo lo
que se imprime o se devuelve por MCP pasa por aquí.

No es un antivirus de secretos: es la regla del repositorio (ni host, ni clave), aplicada en un
solo sitio para que no dependa de que cada módulo se acuerde. Se redacta lo que parece un dominio
de verdad (`.com`, `.cloud`...), no `salida.csv` ni `1.0.0`.
"""
from __future__ import annotations

import re

_URL = re.compile(r"https?://[^\s'\"<>]+")
# Un dominio necesita su extensión: así no se come nombres de archivo ni versiones.
_DOMINIO = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|cloud|app|dev|ai|co|us|eu|es|uk|de)\b",
                      re.IGNORECASE)
_HOST_IP = re.compile(r"(?<![A-Za-z0-9])[\w.-]*\d{1,3}(?:\.\d{1,3}){3}(?![A-Za-z0-9])")
# JWT y cadenas largas con pinta de clave (la API key de Qlik es base64 largo)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]+)*\b")
_LARGO = re.compile(r"\b[A-Za-z0-9_-]{40,}\b")
_CORREO = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Ids de Qlik: 24 hex (ids de flujo y de app) y UUID. Los lookarounds impiden cortarlos dentro de otra cadena hex.
_HEX24 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{24}(?![0-9a-fA-F])")
_UUID = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
                   r"(?![0-9a-fA-F])")


def _limpia(valor: object) -> str:
    limpio = _URL.sub("<tenant>", str(valor))
    limpio = _JWT.sub("<clave>", limpio)
    limpio = _LARGO.sub("<valor>", limpio)
    limpio = _HOST_IP.sub("<host>", limpio)
    return _DOMINIO.sub("<host>", limpio)


def texto(valor: object, limite: int = 400) -> str:
    """El mensaje de un error, listo para enseñar: sin URL, sin host, sin clave, y corto."""
    return _limpia(valor)[:limite]


def publicable(valor: object) -> str:
    """Texto para una skill versionada: lo de `texto` sin recortar, más ids y correos.

    Los correos van antes que los dominios: si no, `ana@x.com` quedaría como `ana@<host>`.
    """
    limpio = _limpia(_CORREO.sub("<correo>", str(valor)))
    return _HEX24.sub("<id>", _UUID.sub("<id>", limpio))
