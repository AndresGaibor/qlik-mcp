"""Política de escritura: qué espacios y nombres puede tocar dfemu en el tenant.

Por omisión solo el espacio de pruebas (`DFEMU_SPACE_ID`) y los objetos `emu_`. El usuario amplía la
lista en `dfemu.local.json` (ignorado por git) con `write_spaces` (ids de espacio) y `write_prefixes`
(prefijos de nombre). El archivo se lee en cada llamada: un cambio vale sin reiniciar el servidor MCP.
Un archivo que falta o está roto da solo los valores por omisión.

Este módulo no importa `bridge` (que lo importa a él): `SafetyError` vive aquí y `bridge` lo reexporta.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import jsonio

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT_DIR, "dfemu.local.json")
DEFAULT_PREFIX = "emu_"
_SIN_ESPACIO = "000000000000000000000000"
# Caracteres que Qlik interpreta dentro de una ruta lib:// (variables, corchetes, separadores). Un prefijo con
# ellos podría expandirse al ejecutar o salir de la carpeta: se ignora.
_PROHIBIDOS = frozenset("$[]/\\")

_ID_ESPACIO = re.compile(r"[0-9a-fA-F]{24}")
# Cadenas, identificadores entre comillas y comentarios: lo que Qlik no ejecuta como código. Un `//` dentro de
# `[lib://…]` no es un comentario.
_CODIGO = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|\[[^\]]*\]|//[^\n]*|/\*.*?\*/", re.S)
_TOKEN_SQL = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|\[[^\]]*\]|(?i:\bSQL\b)|;")
_ESCRITURA = re.compile(
    r"(?i)\b(?:INSERT\s+(?:INTO|OVERWRITE)(?:\s+TABLE)?|CREATE\s+(?:EXTERNAL\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?"
    r"|CREATE\s+(?:DATABASE|SCHEMA|VIEW)|DROP\s+(?:DATABASE|SCHEMA|VIEW)|DROP\s+TABLE(?:\s+IF\s+EXISTS)?"
    r"|TRUNCATE(?:\s+TABLE)?|ALTER\s+TABLE|UPSERT\s+INTO|DELETE\s+FROM|UPDATE|COMPUTE\s+(?:INCREMENTAL\s+)?STATS"
    r"|INVALIDATE\s+METADATA|REFRESH|LOAD\s+DATA)\s+(?P<tabla>(?:`[^`]*`|\"[^\"]*\"|\[[^\]]*\]|\$\([^)]*\)|[^\s(;])+)")
_PARTE = re.compile(r"`[^`]*`|\"[^\"]*\"|\[[^\]]*\]|\$\([^)]*\)|[^.]+")
_VTABLE = re.compile(r"\$\(vTable\)", re.IGNORECASE)
_MARCA_VTABLE = re.compile(r"(?m)^\s*//\s*dfemu:guard-table vTable\s*$")
_GUARDA_VTABLE = re.compile(r"(?i)\bIF\s+Left\s*\(\s*'\$\(vTable\)'\s*,\s*(\d+)\s*\)\s*<>\s*'([^']*)'\s+THEN\b")
_ASIGNA_VTABLE = re.compile(r"(?i)\b(?:SET|LET)\s+vTable\b[^;]*;")
_ASIGNA_LITERAL = re.compile(r"(?i)(?:SET|LET)\s+vTable\s*=\s*'([^'$]*)'\s*;")
_ASIGNA_PREFIJADA = re.compile(r"(?i)LET\s+vTable\s*=\s*'([^'$]*)'\s*&[^;$]*;")
_SIN_GUARDA = ("tabla por variable sin la guarda de dfemu: hacen falta el marcador `// dfemu:guard-table vTable`, "
               "`IF Left('$(vTable)', N) <> 'prefijo' THEN` y `SET vTable = 'prefijo…';`")


class SafetyError(Exception):
    """Operación fuera de la política de escritura o no permitida por el Bridge."""


@dataclass(frozen=True)
class Policy:
    spaces: frozenset[str]
    prefixes: tuple[str, ...]

    def writable(self, name: object, space_id: object) -> bool:
        """`True` si el objeto tiene nombre de texto con un prefijo permitido y está en un espacio permitido."""
        return (isinstance(name, str) and isinstance(space_id, str)
                and name.startswith(self.prefixes) and space_id in self.spaces)

    def describe(self) -> str:
        return f"espacios: {len(self.spaces)} (sandbox incluido); prefijos: {', '.join(self.prefixes)}"


def _textos(datos: jsonio.Objeto, clave: str, avisos: list[str]) -> list[str]:
    """Entradas de texto de una lista del JSON; lo vacío, lo que no es texto o lo peligroso se ignora y se avisa."""
    valor = datos.get(clave, [])
    if not isinstance(valor, list):
        avisos.append(f"{clave} no es una lista: se ignora")
        return []
    limpias: list[str] = []
    for item in valor:
        texto = item.strip() if isinstance(item, str) else ""
        if not texto or _PROHIBIDOS.intersection(texto):
            avisos.append(f"{clave}: entrada vacía o no válida ignorada")
            continue
        limpias.append(texto)
    return limpias


def _leer(config: str) -> tuple[Policy, list[str]]:
    """La política y los avisos de las entradas ignoradas (sin mostrar sus valores)."""
    try:
        datos = jsonio.read_object(config)
    except (OSError, ValueError):
        datos = {}
    avisos: list[str] = []
    espacios = {os.environ.get("DFEMU_SPACE_ID", _SIN_ESPACIO)}
    for entrada in _textos(datos, "write_spaces", avisos):
        if _ID_ESPACIO.fullmatch(entrada):
            espacios.add(entrada)
        else:
            avisos.append("write_spaces: entrada que no es un id de espacio (24 hex) ignorada")
    prefijos = (DEFAULT_PREFIX, *_textos(datos, "write_prefixes", avisos))
    return Policy(frozenset(espacios), prefijos), avisos


def load(config: str | None = None) -> Policy:
    """La política vigente; `config` por omisión es `CONFIG` (se resuelve en cada llamada)."""
    return _leer(CONFIG if config is None else config)[0]


def avisos(config: str | None = None) -> list[str]:
    """Entradas de `dfemu.local.json` que se ignoran (vacías, no textuales o con caracteres de Qlik)."""
    return _leer(CONFIG if config is None else config)[1]


def check(name: str, space_id: str, what: str = "el objeto") -> None:
    pol = load()
    if not pol.writable(name, space_id):
        raise SafetyError(f"{what} `{name}` no es escribible: el nombre debe empezar por "
                          f"{', '.join(pol.prefixes)} y estar en un espacio de write_spaces (dfemu.local.json)")

def _sin_comentarios(script: str) -> str:
    return _CODIGO.sub(lambda m: " " if m.group(0).startswith(("//", "/*")) else m.group(0), script)


def _cuerpos_sql(codigo: str) -> list[str]:
    """Texto de cada sentencia `SQL …;` (sin el `;`), con sus cadenas intactas."""
    cuerpos: list[str] = []
    inicio = -1
    for m in _TOKEN_SQL.finditer(codigo):
        if inicio < 0:
            if m.group(0).upper() == "SQL":
                inicio = m.end()
        elif m.group(0) == ";":
            cuerpos.append(codigo[inicio:m.start()])
            inicio = -1
    if inicio >= 0:  # sin `;` final: Qlik cierra la sentencia al terminar el script
        cuerpos.append(codigo[inicio:])
    return cuerpos


def _tabla_escrita(bruto: str) -> str:
    """Último tramo del nombre (`db.tabla`, con o sin comillas), sin las comillas."""
    partes = _PARTE.findall(bruto)
    ultima = partes[-1] if partes else ""
    if len(ultima) >= 2 and ultima[0] + ultima[-1] in ("``", '""', "[]"):
        ultima = ultima[1:-1]
    if not ultima:
        raise SafetyError("no se identifica la tabla de una sentencia SQL de escritura")
    return ultima


def _guardia_vtable(script: str, codigo: str, pol: Policy) -> None:
    """Una tabla por variable solo es segura con el marcador, una guarda de prefijo y asignaciones literales."""
    guarda = any(g.group(2) in pol.prefixes and int(g.group(1)) == len(g.group(2))
                 for g in _GUARDA_VTABLE.finditer(codigo))
    if not _MARCA_VTABLE.search(script) or not guarda:
        raise SafetyError(_SIN_GUARDA)
    asignaciones = _ASIGNA_VTABLE.findall(codigo)
    if not asignaciones:
        raise SafetyError(_SIN_GUARDA)
    for asignacion in asignaciones:
        literal = _ASIGNA_LITERAL.fullmatch(asignacion) or _ASIGNA_PREFIJADA.fullmatch(asignacion)
        if literal is None or not literal.group(1).startswith(pol.prefixes):
            raise SafetyError("vTable solo puede asignarse con un literal, o con '<prefijo>' & expresión sin `$`, "
                              "que lleve un prefijo permitido")
    resto = _VTABLE.sub("", _ASIGNA_VTABLE.sub("", _GUARDA_VTABLE.sub("", codigo)))
    if re.search(r"(?i)\bvTable\b", resto):
        raise SafetyError("vTable se usa de una forma que dfemu no puede comprobar")


def check_sql(script: str) -> None:
    """Lanza `SafetyError` si una sentencia `SQL` del script escribe en una tabla que la política no permite.

    Solo se examina el texto de las sentencias `SQL` (los comentarios no cuentan). Una tabla literal debe llevar
    un prefijo permitido; una tabla `$(vTable)` solo con la guarda de `_guardia_vtable`. Otra variable como tabla
    se rechaza: dfemu no puede saber a qué tabla apunta.
    """
    codigo = _sin_comentarios(script)
    brutos = [m.group("tabla") for cuerpo in _cuerpos_sql(codigo) for m in _ESCRITURA.finditer(cuerpo)]
    if not brutos:
        return
    pol = load()
    usa_variable = False
    for tabla in (_tabla_escrita(b) for b in brutos):
        if "$" in tabla:
            if not _VTABLE.fullmatch(tabla):
                raise SafetyError(f"la tabla `{tabla}` se toma de una variable que dfemu no puede comprobar")
            usa_variable = True
        elif not tabla.startswith(pol.prefixes):
            raise SafetyError(f"el script escribe en la tabla `{tabla}`, que no lleva un prefijo permitido "
                              f"({', '.join(pol.prefixes)})")
    if usa_variable:
        _guardia_vtable(script, codigo, pol)
