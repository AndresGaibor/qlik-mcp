# Contribuir

Antes de tocar nada, `CLAUDE.md` (reglas del repo, incluidas las de seguridad) y
`docs/banco-de-pruebas/01-hallazgos-api-qlik.md` (lo ya medido contra el tenant). No se repiten
pruebas que ya están medidas: se leen y se reutilizan.

## Preparar el entorno

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e .[dev]                             # deja el comando `dfemu` y el utillaje
python -m pytest -q                               # 782 pruebas, 1 omitida, sin tenant ni red
dfemu doctor                                     # dice que falta en tu maquina, sin imprimir secretos
```

## La puerta de calidad (es la misma que corre el CI)

```bash
python scripts/quality.py          # ruff check . + mypy + la suite
python scripts/quality.py --fast   # solo ruff y mypy (segundos)
python scripts/bundle_assets.py   # copia skills y docs servidos por el MCP al paquete (--check en CI vía tests)
python scripts/test_coverage.py    # corre la suite y republica la cifra del README
python scripts/test_coverage.py --check --min 90   # lo que exige el CI: piso de 90 %
```

- **`ruff`** busca defectos, no estilo: `except` ciego, `subprocess` sin `check`, archivo sin
  cerrar, nombres que pisan funciones del módulo. Una regla nueva se añade solo si hay código que
  la cumple; si algo no se puede cumplir, se justifica con `# noqa: <regla> - motivo`.
- **`mypy`** va en estrictez gradual, y todo `emulator/*` tiene que estar anotado
  (`disallow_untyped_defs` en `[[tool.mypy.overrides]]`). `warn_return_any` está activo: una
  función que promete `str` no puede devolver `Any`. `scripts/` va a su ritmo.
- **Las pruebas no tocan el tenant ni la red.** Lo que habla con Qlik Cloud se prueba con
  `tests/fakes.py` (`FakeRunner` con rutas) o con dobles por parámetro; las que necesitan el
  tenant de verdad llevan el marcador `tenant` y solo corren con `DFEMU_TENANT=1`.

Si quieres que el commit no llegue con defectos:

```bash
pip install pre-commit && pre-commit install
```

## Reglas de seguridad (repositorio público)

- Se escribe **solo** en objetos `emu_*` del espacio de pruebas, y solo con `--apply`.
- **Nunca** se imprime la API key ni el host del tenant; `dfemu doctor` filtra ambos.
- Antes de un `push`: buscar claves, host e ids en lo que va a salir. El `push` solo se hace
  cuando el usuario lo pide.

## Añadir un caso de soporte

1. La prueba primero, con el `.dfw` o el script mínimo que reproduce el caso.
2. Si es comportamiento de Qlik, **medirlo en el tenant** y anotarlo en el apartado que toca del
   banco de pruebas (con fecha). Lo deducido no entra.
3. `emulator/processors.json` guarda tipo, puertos y configuración inicial de cada processor:
   si el caso añade una variante, se actualiza ahí y `tests/test_processors_vs_qlik.py` lo vigila.

## Subir de versión

`emulator/_version.py` (única fuente) + la sección en `CHANGELOG.md`. Después
`python scripts/quality.py`, etiqueta `vX.Y.Z` y el flujo `release.yml` construye, prueba y
publica (notas sacadas del CHANGELOG). Detalle en `docs/OPERACION.md`, apartado 7.
