"""Apps de Qlik script y tareas de recarga."""
from __future__ import annotations

import re
from itertools import pairwise

from ... import policy
from ..core import Denied, Failed, _app_id, _read_script
from .base import ToolsBase


def _apariciones(texto: str, literal: str) -> tuple[int, int]:
    """(veces, posicion): 0, 1, o 2 si aparece mas de una vez, sin materializar todas. Los solapados cuentan."""
    i = texto.find(literal)
    if i == -1:
        return 0, -1
    return (2 if texto.find(literal, i + 1) != -1 else 1), i


def _sustituir(texto: str, reemplazos: object) -> str:
    """Sustituye los literales explicitos `{antiguo: nuevo}` de `texto`.

    Cada `antiguo` debe aparecer exactamente una vez: cero es no coincidencia y mas de uno es ambiguo (hay que
    dar un literal mas largo que lo distinga). Los tramos no pueden solaparse. Asi todas las sustituciones se
    aplican sobre el texto original en una sola pasada, y el resultado no depende del orden de las claves.
    """
    if not isinstance(reemplazos, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                   for k, v in reemplazos.items()):
        raise Failed('replacements debe ser un objeto {"texto antiguo": "texto nuevo"} con cadenas')
    tramos: list[tuple[int, int, str, int]] = []
    for n, (antiguo, nuevo) in enumerate(reemplazos.items(), 1):
        if not antiguo:
            raise Failed(f"replacements: la clave #{n} esta vacia")
        veces, ini = _apariciones(texto, antiguo)
        if veces == 0:
            raise Failed(f"replacements: la clave #{n} no coincide en el script")
        if veces == 2:
            raise Failed(f"replacements: la clave #{n} es ambigua, aparece mas de una vez; usa un literal mas largo")
        tramos.append((ini, ini + len(antiguo), nuevo, n))
    tramos.sort()
    for previo, siguiente in pairwise(tramos):
        if siguiente[0] < previo[1]:
            raise Failed(f"replacements: las claves #{previo[3]} y #{siguiente[3]} se solapan; ambiguo")
    partes: list[str] = []
    cursor = 0
    for ini, fin, nuevo, _ in tramos:
        partes += [texto[cursor:ini], nuevo]
        cursor = fin
    partes.append(texto[cursor:])
    return "".join(partes)


_AGREGACIONES = {"sum": "Sum", "count": "Count", "min": "Min", "max": "Max", "avg": "Avg"}
_CONTROL_O_DOLAR = re.compile(r"[\x00-\x1f\x7f$]")
_CORCHETES = re.compile(r"[\[\]]")


def _texto_limpio(valor: object, rol: str) -> str:
    """Nombre o literal sin control, sin `$` y sin espacios en los bordes: Qlik expande `$(...)` dentro del script."""
    if not isinstance(valor, str) or not valor or valor != valor.strip():
        raise Failed(f"{rol}: debe ser texto no vacio y sin espacios en los bordes")
    if _CONTROL_O_DOLAR.search(valor):
        raise Failed(f"{rol}: contiene `$` o caracteres de control; no se genera")
    return valor


def _nombre(valor: object, rol: str) -> str:
    """Nombre de campo o tabla para citar entre corchetes: ademas sin `[` ni `]`, que no tienen escape fiable."""
    nombre = _texto_limpio(valor, rol)
    if _CORCHETES.search(nombre):
        raise Failed(f"{rol} `{nombre}`: contiene `[` o `]`; no se genera")
    return nombre


def _lista_nombres(valores: object, rol: str) -> list[str]:
    if not isinstance(valores, list) or not valores:
        raise Failed(f"{rol}: lista no vacia de nombres")
    return [_nombre(v, rol) for v in valores]


def _agregacion(valor: object) -> str:
    funcion = _AGREGACIONES.get(valor.casefold()) if isinstance(valor, str) else None
    if funcion is None:
        raise Failed(f"aggregation debe ser una de {', '.join(_AGREGACIONES.values())}")
    return funcion


def _literal(texto: str) -> str:
    """Literal de texto Qlik entre comillas simples; la comilla interior se dobla."""
    return "'" + texto.replace("'", "''") + "'"


class AppTools(ToolsBase):
    """Apps de Qlik script y tareas de recarga."""

    def script_get(self, app: str) -> str:
        ref = self._app(app)
        texto = str(self.bridge(False).script_get(ref.app_id))
        cabecera = f"script de {ref.name} ({len(texto.splitlines())} lineas):\n\n"
        if len(texto) > self.MAX_SCRIPT:
            return (cabecera + texto[:self.MAX_SCRIPT]
                    + f"\n\n[truncado en {self.MAX_SCRIPT} caracteres; el resto esta en el tenant]")
        return cabecera + texto

    def script_set(self, app: str, script: str = "", path: str = "", force: bool = False) -> str:
        ref = self._app(app)
        self._check_write(ref.name, ref.space_id, "la app del script")
        if path:
            text = _read_script(path)
        elif script:
            text = script
        else:
            raise Failed("pasa `script` con el texto o `path` con el archivo .qvs")
        errores = self.bridge(False).script_validate(text)  # escribir sin validar deja la app rota
        if errores and not force:
            detalle = "; ".join(str(e.get("qErrorString") or e) for e in errores)[:300]
            raise Failed(f"{ref.name}: el script no valida ({detalle}); corrigelo o repite con force=true")
        self.bridge(True).script_set(ref.app_id, text)
        aviso = f" ({len(errores)} aviso(s) de validacion, forzado)" if errores else ""
        return f"{ref.name}: script subido ({len(text.splitlines())} lineas){aviso}"

    def script_validate(self, script: str = "", path: str = "") -> str:
        if path:
            text = _read_script(path)
        elif script:
            text = script
        else:
            raise Failed("pasa `script` o `path`")
        errors = self.bridge(False).script_validate(text)
        return "sin errores" if not errors else "\n".join(f"- {e.get('qErrorString') or e}" for e in errors)

    def task_list(self, app: str) -> str:
        from ... import tasks

        ref = self._flow(app)
        rows = tasks.list_tasks(self.bridge(False), ref.app_id)
        if not rows:
            return f"{ref.name}: sin tareas"
        return "\n".join(f"- {t.get('id')} {'habilitada' if t.get('enabled') else 'deshabilitada'} {t.get('name')}"
                         for t in rows)

    def task_schedule(self, app: str, name: str, recurrence: str, timezone: str = "UTC", enabled: bool = False) -> str:
        from ... import tasks

        ref = self._flow(app)
        self._check_write(ref.name, ref.space_id, "la app de la tarea")
        t = tasks.schedule(self.bridge(True), ref.app_id, name, recurrence, timezone, enabled)
        return f"tarea {t.get('id')} creada ({'habilitada' if t.get('enabled') else 'deshabilitada'})"

    def task_start(self, task: str) -> str:
        from ... import tasks

        return str(tasks.start(self.bridge(True), task).get("message") or "tarea arrancada")

    def task_set_enabled(self, task: str, enabled: bool = True) -> str:
        from ... import tasks

        tasks.set_enabled(self.bridge(True), task, enabled)
        return f"tarea {'habilitada' if enabled else 'deshabilitada'}"

    def task_delete(self, task: str) -> str:
        from ... import tasks

        tasks.delete(self.bridge(True), task)
        return "tarea borrada"

    def app_list(self, space: str = "", query: str = "") -> str:
        from ...remote import DATAFLOW_SUBTYPE

        remote = self.remote(False)
        consulta: dict[str, str | int] = {"resourceType": "app"}
        if space:
            consulta["spaceId"] = remote.space_id(space)
        if query:
            consulta["query"] = query
        pol = policy.load()
        lineas = []
        for it in remote.items(consulta):
            tipo = "dataflow" if it.get("resourceSubType") == DATAFLOW_SUBTYPE else "script"
            marca = " [escribible]" if pol.writable(it.get("name"), it.get("spaceId")) else ""
            lineas.append(f"- {it.get('name')} ({_app_id(it)}) {tipo}{marca}")
        return "\n".join(lineas) or "sin apps"

    def app_create(self, name: str, space: str = "", script: str = "", path: str = "", base: str = "",
                   replacements: dict[str, str] | None = None) -> str:
        """Crea una app de script. La fuente es `base` (script de otra app, por id o nombre), `script` o `path`;
        `replacements` sustituye literales explicitos en ese texto. La app base solo se lee."""
        if sum(1 for fuente in (base, script, path) if fuente) > 1:
            raise Failed("pasa una sola fuente del script: `base` (otra app), `script` o `path`")
        remote = self.remote(True)
        sid = remote.space_id(space)
        self._check_write(name, sid, "la app nueva")
        origen = self._app(base) if base else None
        if origen is not None:
            texto = str(self.bridge(False).script_get(origen.app_id))
        elif path:
            texto = self._ruta(path).read_text(encoding="utf-8")
        else:
            texto = script
        if replacements is not None:
            texto = _sustituir(texto, replacements)
        if texto:
            try:
                policy.check_sql(texto)  # la misma guarda que script_set, antes de crear nada
            except policy.SafetyError as e:
                raise Denied(str(e)) from e
            errores = self.bridge(False).script_validate(texto)
            if errores:
                raise Failed("el script no valida: " + "; ".join(str(e) for e in errores))
        app_id = remote.create_app(name, sid)
        try:
            if texto:
                self.bridge(True).script_set(app_id, texto)
        except Exception:
            remote.discard(app_id)
            raise
        de = f", copiado de {origen.name}" if origen is not None else ""
        return f"{name}: {app_id} creada ({len(texto.splitlines())} lineas de script{de})"

    def app_data_model(self, app: str) -> str:
        ref = self._app(app)
        return str(self.bridge(False).cli_read(["app", "tables", "--app", ref.app_id]))[:20000]

    def app_eval(self, app: str, expression: str) -> str:
        ref = self._app(app)
        return str(self.bridge(False).cli_read(["app", "eval", "--app", ref.app_id, expression, "--json"]))

    def script_pivot(self, source: str, dimensions: list[str], field: str, value: str, columns: list[str],
                     aggregation: str = "Sum") -> str:
        """Script Qlik que pivota `value` por `field` en las columnas `columns`, sin nodo Pivot.

        Genera `LOAD dimensiones, Agregacion(If([field] = 'col', [value])) AS [col] ... RESIDENT [source]
        GROUP BY dimensiones;`. Solo produce texto: no lee ni escribe el tenant.
        """
        fuente = _nombre(source, "source")
        dims = _lista_nombres(dimensions, "dimensions")
        campo = _nombre(field, "field")
        medida = _nombre(value, "value")
        cols = _lista_nombres(columns, "columns")
        funcion = _agregacion(aggregation)
        salida = {d.casefold() for d in dims}
        for rol, nombre in (("field", campo), ("value", medida)):
            if nombre.casefold() in salida:
                raise Failed(f"{rol} `{nombre}` no puede ser ademas dimension")
        salida.update(c.casefold() for c in cols)
        if len(salida) != len(dims) + len(cols):
            raise Failed("nombre de salida repetido (se compara sin distinguir mayúsculas)")
        lineas = [f"    [{d}]" for d in dims]
        lineas += [f"    {funcion}(If([{campo}] = {_literal(c)}, [{medida}])) AS [{c}]" for c in cols]
        agrupa = ", ".join(f"[{d}]" for d in dims)
        return "LOAD\n" + ",\n".join(lineas) + f"\nRESIDENT [{fuente}]\nGROUP BY {agrupa};\n"
