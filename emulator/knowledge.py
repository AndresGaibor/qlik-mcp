"""Conocimiento propio del agente: lo que aprende usando el MCP dfemu, en local y promovido a skill.

Dos capas:
- Local: `<state_dir>/knowledge/entries.jsonl` (ignorado por git). Guarda lo tal como lo vio el agente
  (ids, nombres de espacio, mensajes de error); nada de eso sale del equipo sin pasar por `promote`.
- Skill: `.agents/skills/qlik-aprendido/SKILL.md`. `promote` escribe ahí las entradas con
  `redact.publicable` (sin host, sin ids, sin correos). Se commitea solo si el usuario lo pide.

Lo que sale por MCP (`search`, `render_markdown`) va siempre publicable; el id interno `k-...` no cambia.
Una línea rota del JSONL se ignora al leer, para que un fallo a medio escribir no tumbe el servidor; cada
escritura reemplaza el archivo entero de forma atómica.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import jsonio, paths, redact

Entrada = dict[str, Any]
Seccion = tuple[str | None, list[str]]

KINDS = ("error", "receta", "hallazgo", "objeto", "preferencia")
TOPICS = ("dataflow", "script", "automate", "conexiones", "archivos", "ui", "lotes", "general")
SKILL_REL = ".agents/skills/qlik-aprendido/SKILL.md"
SKILL = paths.home() / SKILL_REL
SIN_ENTRADAS = "(sin entradas)"

# Prefijo de herramienta -> tema. El primero que case gana; lo que no case es "general".
_TEMAS = (
    ("dfemu_flow_", "dataflow"),
    ("dfemu_script_", "script"),
    ("dfemu_app_", "script"),
    ("dfemu_automation_", "automate"),
    ("dfemu_task_", "automate"),
    ("dfemu_connection_", "conexiones"),
    ("dfemu_impala_", "conexiones"),
    ("dfemu_file_", "archivos"),
    ("dfemu_ui", "ui"),
    ("dfemu_batch_", "lotes"),
    ("dfemu_impala_", "conexiones"),
    ("dfemu_diagnose", "general"),
)
# Normalización de firmas: UUID y ids de 24 hex pasan a `#` antes que los dígitos sueltos.
_NORMALIZA = (
    (re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
                r"(?![0-9a-fA-F])"), "#"),
    (re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{24}(?![0-9a-fA-F])"), "#"),
    (re.compile(r"[0-9]+"), "#"),
)
# Viñeta de la skill: `- **titulo** (kind, visto N veces[, arregla <firma>]): cuerpo`
_VINETA = re.compile(
    r"^- \*\*(?P<titulo>.+?)\*\* \((?P<kind>[a-z]+), visto (?P<count>[0-9]+) veces"
    r"(?:, arregla (?P<fixes>[0-9a-f]{10}))?\): (?P<cuerpo>.*)$"
)
# Firma de un error (`signature`): diez hex. Un `fixes` que no lo sea no se podría leer de vuelta de la skill.
_FIRMA = re.compile(r"[0-9a-f]{10}")

# Lectura-modificación-escritura del JSONL: los trabajos de un lote llaman a `record_error` desde hilos.
_CERROJO = threading.Lock()


def signature(tool: str, message: str) -> str:
    """Firma estable de un error: la misma causa con otros ids o números da la misma firma."""
    normalizado = message
    for patron, sustituto in _NORMALIZA:
        normalizado = patron.sub(sustituto, normalizado)
    return hashlib.sha1((tool + normalizado).encode("utf-8"), usedforsecurity=False).hexdigest()[:10]


def record_error(state_dir: Path, tool: str, message: str) -> Entrada:
    """Anota un error: si su firma ya está, suma una vez más; si no, crea la entrada."""
    limpio = redact.texto(message)
    sig = signature(tool, limpio)
    primera = limpio.split("\n", 1)[0]
    with _CERROJO:
        entradas = _leer(state_dir)
        for entrada in entradas:
            if entrada["kind"] == "error" and entrada["signature"] == sig:
                entrada["count"] += 1
                entrada["ts"] = _ahora()
                _escribir(state_dir, entradas)
                return entrada
        nueva: Entrada = {
            "id": _nuevo_id(),
            "ts": _ahora(),
            "kind": "error",
            "topic": _tema(tool),
            "title": f"{tool}: {primera[:100]}",
            "body": limpio,
            "tags": [tool],
            "signature": sig,
            "count": 1,
            "fixes": None,
            "promoted": False,
        }
        entradas.append(nueva)
        _escribir(state_dir, entradas)
        return nueva


def add(
    state_dir: Path,
    kind: str,
    topic: str,
    title: str,
    body: str,
    tags: Sequence[object] = (),
    fixes: str | None = None,
) -> Entrada:
    """Guarda una receta, hallazgo, objeto o preferencia. Un título exacto ya guardado se actualiza."""
    titulo, cuerpo = _valida(kind, topic, title, body)
    etiquetas = _etiquetas(tags)
    arreglo = (fixes or "").strip() or None
    if arreglo is not None and not _FIRMA.fullmatch(arreglo):
        raise ValueError("fixes debe ser la firma de 10 caracteres hex que muestra un error (campo firma:)")
    with _CERROJO:
        entradas = _leer(state_dir)
        # Los errores los gestiona `record_error`; un título repetido de una receta sustituye a la receta.
        existente = next((e for e in entradas if e["kind"] != "error" and e["title"] == titulo), None)
        if existente is not None:
            existente.update(kind=kind, topic=topic, body=cuerpo, tags=etiquetas, fixes=arreglo,
                             ts=_ahora(), promoted=False)
            _escribir(state_dir, entradas)
            return existente
        nueva: Entrada = {
            "id": _nuevo_id(),
            "ts": _ahora(),
            "kind": kind,
            "topic": topic,
            "title": titulo,
            "body": cuerpo,
            "tags": etiquetas,
            "signature": None,
            "count": 1,
            "fixes": arreglo,
            "promoted": False,
        }
        entradas.append(nueva)
        _escribir(state_dir, entradas)
        return nueva


def solution(state_dir: Path, firma: str, skill_path: Path = SKILL) -> Entrada | None:
    """La solución de `firma`: la entrada local más reciente que la declara o, si no hay, una viñeta de la skill."""
    locales = [{**e, "origen": "local"} for e in _leer(state_dir) if e["fixes"] == firma]
    if locales:
        return max(locales, key=lambda e: e["ts"])
    return next((e for e in _de_skill(skill_path) if e["fixes"] == firma), None)


def search(
    state_dir: Path,
    query: str = "",
    kind: str | None = None,
    topic: str | None = None,
    limit: int = 10,
    skill_path: Path = SKILL,
) -> list[Entrada]:
    """Entradas locales y viñetas de la skill que contienen todas las palabras de `query`.

    Orden: nº de coincidencias, luego veces vistas, luego fecha. Sin `query` salen las `limit` más recientes.
    Cada resultado lleva `origen` (`local` o `skill`) y va ya publicable.
    """
    palabras = query.lower().split()
    candidatas = [{**e, "origen": "local"} for e in _leer(state_dir) if not e.get("promoted")] + _de_skill(skill_path)
    encontradas: list[tuple[int, Entrada]] = []
    for entrada in candidatas:
        if kind is not None and entrada["kind"] != kind:
            continue
        if topic is not None and entrada["topic"] != topic:
            continue
        hallazgos = _texto_busqueda(entrada).lower()
        cuentas = [hallazgos.count(p) for p in palabras]
        if not all(cuentas):
            continue
        encontradas.append((sum(cuentas), entrada))
    if palabras:
        encontradas.sort(key=lambda par: (par[0], par[1]["count"], par[1]["ts"]), reverse=True)
    else:
        encontradas.sort(key=lambda par: par[1]["ts"], reverse=True)
    return [_publicable(entrada) for _, entrada in encontradas[:limit]]


def promote(state_dir: Path, ids: Sequence[str], skill_path: Path = SKILL) -> str:
    """Escribe las entradas en la skill, publicables, bajo su tema. Un título ya escrito se sustituye."""
    if not ids:
        raise ValueError("indica al menos un id de entrada")
    with _CERROJO:
        entradas = _leer(state_dir)
        por_id = {e["id"]: e for e in entradas}
        desconocidos = [i for i in ids if i not in por_id]
        if desconocidos:
            raise ValueError(f"no existe el id: {', '.join(desconocidos)}")
        if any(por_id[i]["kind"] == "error" for i in ids):
            raise ValueError("un error no se promueve: guarda la solución con dfemu_knowledge_add "
                             "kind=receta fixes=<firma> y promueve esa")
        origen = paths.resource(paths.home(), SKILL_REL) if skill_path == SKILL and not skill_path.exists() \
            else skill_path
        partes = _partir(origen.read_text(encoding="utf-8"))
        titulos: list[str] = []
        for entrada in (por_id[i] for i in ids):
            titulo = " ".join(redact.publicable(entrada["title"]).split())
            cuerpo = " ".join(redact.publicable(entrada["body"]).split())
            arregla = f", arregla {entrada['fixes']}" if entrada["fixes"] else ""
            vineta = f"- **{titulo}** ({entrada['kind']}, visto {entrada['count']} veces{arregla}): {cuerpo}"
            _poner(partes, entrada["topic"], titulo, vineta)
            entrada["promoted"] = True
            titulos.append(titulo)
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        skill_path.write_text(_unir(partes), encoding="utf-8")
        _escribir(state_dir, entradas)
    return (
        f"promovidas {len(titulos)} entradas a {skill_path.parent.name}: {', '.join(titulos)}. "
        "Revisa el diff antes de commitear; push solo si el usuario lo pide."
    )


def render_markdown(state_dir: Path) -> str:
    """Entradas locales agrupadas por tema, la más reciente primero (recurso `dfemu://knowledge/local`)."""
    entradas = _leer(state_dir)
    lineas = ["# Conocimiento local (dfemu)", ""]
    if not entradas:
        lineas += [SIN_ENTRADAS, ""]
    for tema in sorted(TOPICS):
        del_tema = sorted((e for e in entradas if e["topic"] == tema), key=lambda e: e["ts"], reverse=True)
        if not del_tema:
            continue
        lineas.append(f"## {tema}")
        for entrada in del_tema:
            p = _publicable(entrada)
            arregla = f", arregla {entrada['fixes']}" if entrada["fixes"] else ""
            lineas.append(
                f"- [{p['id']}] **{p['title']}** ({p['kind']}, visto {p['count']} veces{arregla}): {p['body']}"
            )
        lineas.append("")
    return "\n".join(lineas)


# --- Almacén -------------------------------------------------------------------------------------


def _archivo(state_dir: Path) -> Path:
    return state_dir / "knowledge" / "entries.jsonl"


def _leer(state_dir: Path) -> list[Entrada]:
    ruta = _archivo(state_dir)
    try:
        lineas = ruta.read_text(encoding="utf-8").split("\n")
    except FileNotFoundError:
        return []
    entradas: list[Entrada] = []
    for linea in lineas:
        if not linea.strip():
            continue
        try:
            entradas.append(jsonio.loads_object(linea, str(ruta)))
        except ValueError:
            continue  # línea rota: se ignora (ver docstring del módulo)
    return entradas


def _escribir(state_dir: Path, entradas: list[Entrada]) -> None:
    ruta = _archivo(state_dir)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entradas), encoding="utf-8")
    os.replace(temporal, ruta)


def _de_skill(ruta: Path) -> list[Entrada]:
    if ruta == SKILL and not ruta.exists():
        ruta = paths.resource(paths.home(), SKILL_REL)
    try:
        lineas = ruta.read_text(encoding="utf-8").split("\n")
    except FileNotFoundError:
        return []
    entradas: list[Entrada] = []
    tema: str | None = None
    for linea in lineas:
        if linea.startswith("## "):
            tema = linea[3:].strip()
            continue
        vineta = _VINETA.match(linea)
        if vineta is None or tema is None:
            continue
        entradas.append({
            "id": None,
            "ts": "",
            "kind": vineta["kind"],
            "topic": tema,
            "title": vineta["titulo"],
            "body": vineta["cuerpo"],
            "tags": [],
            "signature": None,
            "count": int(vineta["count"]),
            "fixes": vineta["fixes"],
            "promoted": True,
            "origen": "skill",
        })
    return entradas


# --- Skill ----------------------------------------------------------------------------------------


def _partir(skill: str) -> list[Seccion]:
    """Trocea la skill en secciones `## tema`; la primera (cabecera None) es el texto previo."""
    partes: list[Seccion] = [(None, [])]
    for linea in skill.split("\n"):
        if linea.startswith("## "):
            partes.append((linea, []))
        else:
            partes[-1][1].append(linea)
    return partes


def _unir(partes: list[Seccion]) -> str:
    lineas: list[str] = []
    for cabecera, cuerpo in partes:
        if cabecera is not None:
            lineas.append(cabecera)
        lineas.extend(cuerpo)
    return "\n".join(lineas)


def _poner(partes: list[Seccion], tema: str, titulo: str, vineta: str) -> None:
    """Quita la viñeta con ese título (en cualquier sección) y la añade al final de su tema."""
    cabecera = f"## {tema}"
    indice = next((i for i, (cab, _) in enumerate(partes) if cab == cabecera), None)
    if indice is None:
        partes.append((cabecera, []))
        indice = len(partes) - 1
    for i, (_, cuerpo) in enumerate(partes):
        cuerpo[:] = [
            linea for linea in cuerpo
            if _titulo_de(linea) != titulo and not (i == indice and linea.strip() == SIN_ENTRADAS)
        ]
    cuerpo_tema = partes[indice][1]
    pos = max((i + 1 for i, linea in enumerate(cuerpo_tema) if linea.strip()), default=0)
    cuerpo_tema.insert(pos, vineta)


def _titulo_de(linea: str) -> str | None:
    vineta = _VINETA.match(linea)
    return vineta["titulo"] if vineta is not None else None


# --- Utilidades -----------------------------------------------------------------------------------


def _valida(kind: str, topic: str, title: str, body: str) -> tuple[str, str]:
    if kind not in KINDS:
        raise ValueError(f"kind desconocido `{kind}`: usa uno de {', '.join(KINDS)}")
    if topic not in TOPICS:
        raise ValueError(f"topic desconocido `{topic}`: usa uno de {', '.join(TOPICS)}")
    titulo = " ".join(title.split())
    cuerpo = body.strip()
    if not titulo:
        raise ValueError("el título no puede estar vacío")
    if not cuerpo:
        raise ValueError("el cuerpo no puede estar vacío")
    return titulo, cuerpo


def _etiquetas(tags: Sequence[object]) -> list[str]:
    if isinstance(tags, str):
        raise ValueError("tags debe ser una lista de textos, no un texto")
    textos = [t.strip() for t in tags if isinstance(t, str)]
    if len(textos) != len(tags):
        raise ValueError("cada etiqueta debe ser un texto")
    return [t for t in textos if t]


def _tema(tool: str) -> str:
    for prefijo, tema in _TEMAS:
        if tool.startswith(prefijo):
            return tema
    return "general"


def _texto_busqueda(entrada: Entrada) -> str:
    return " ".join([entrada["title"], entrada["body"], " ".join(entrada["tags"]), entrada["topic"]])


def _publicable(entrada: Entrada) -> Entrada:
    return {
        **entrada,
        "title": redact.publicable(entrada["title"]),
        "body": redact.publicable(entrada["body"]),
        "tags": [redact.publicable(t) for t in entrada["tags"]],
    }


def _ahora() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _nuevo_id() -> str:
    return f"k-{secrets.token_hex(4)}"
