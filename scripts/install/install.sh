#!/usr/bin/env sh
# Instala o actualiza Qlik MCP (dfemu) en Linux o macOS desde esta carpeta (volver a ejecutarlo actualiza).
#   sh scripts/install/install.sh
# Fuente, en este orden: DFEMU_WHEEL (ruta a un .whl), un .whl junto a este script (con su checksums.txt, que se
# verifica) o, si no hay, el codigo de esta carpeta del proyecto. No descarga nada del proyecto: pip solo baja
# sus dependencias (duckdb).
# Variables: DFEMU_WHEEL, DFEMU_PYTHON (interprete), DFEMU_HOME (carpeta, por omision ~/.dfemu),
#            DFEMU_PIP_ARGS (argumentos extra de pip, p. ej. "--no-index --find-links /ruta/ruedas"),
#            DFEMU_NO_SETUP=1
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${DFEMU_HOME:-$HOME/.dfemu}"
VENV="$ROOT/venv"
BIN="$ROOT/bin"

# Un candidato sirve si es Python 3.11 o superior.
PY=""
if [ -n "${DFEMU_PYTHON:-}" ]; then CANDIDATES="$DFEMU_PYTHON"; else CANDIDATES="python3.13 python3.12 python3.11 python3"; fi
for C in $CANDIDATES; do
  if command -v "$C" >/dev/null 2>&1 && "$C" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >/dev/null 2>&1; then
    PY="$C"; break
  fi
done
[ -n "$PY" ] || { echo "Hace falta Python 3.11 o superior (python3.12 en tu gestor de paquetes, o python.org) y repite." >&2; exit 1; }

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi
}

# Que instalar: un wheel (el indicado o el que acompana al script) o el codigo de la carpeta del proyecto.
WHEEL="${DFEMU_WHEEL:-}"
if [ -z "$WHEEL" ]; then
  for W in "$HERE"/dfemu-*-py3-none-any.whl; do [ -f "$W" ] && { WHEEL="$W"; break; }; done
fi
if [ -n "$WHEEL" ]; then
  [ -f "$WHEEL" ] || { echo "No existe DFEMU_WHEEL: $WHEEL" >&2; exit 1; }
  # Si junto al wheel hay un checksums.txt, no se instala sin que coincida.
  SUMS="$(dirname "$WHEEL")/checksums.txt"
  if [ -f "$SUMS" ]; then
    NAME="$(basename "$WHEEL")"
    EXPECTED="$(awk -v n="$NAME" '$2 == n || $2 == "*" n { print $1; exit }' "$SUMS")"
    [ -n "$EXPECTED" ] || { echo "checksums.txt no lista $NAME" >&2; exit 1; }
    ACTUAL="$(sha256_of "$WHEEL")"
    [ "$ACTUAL" = "$EXPECTED" ] || { echo "El checksum no coincide (esperado $EXPECTED, obtenido $ACTUAL). No se instala." >&2; exit 1; }
  fi
  SOURCE="$WHEEL"
else
  SOURCE="$(cd "$HERE/../.." && pwd)"
  [ -f "$SOURCE/pyproject.toml" ] || { echo "No se encontro un wheel ni el proyecto (pyproject.toml) en $SOURCE." >&2; exit 1; }
fi

mkdir -p "$ROOT" "$BIN"
if [ ! -x "$VENV/bin/python" ]; then
  "$PY" -m venv "$VENV" || { echo "No se pudo crear el entorno en $VENV. En Debian/Ubuntu: instala el paquete python3-venv." >&2; exit 1; }
fi
echo "Instalando desde $SOURCE ..."
# DFEMU_PIP_ARGS se divide por espacios a proposito (no admite rutas con espacios).
# shellcheck disable=SC2086
"$VENV/bin/python" -m pip install --disable-pip-version-check --upgrade ${DFEMU_PIP_ARGS:-} "$SOURCE" || {
  echo "No se pudo instalar. Si un cliente MCP tiene el servidor abierto, cierralo y repite." >&2; exit 1; }

ln -sf "$VENV/bin/dfemu" "$BIN/dfemu"
VERSION="$("$BIN/dfemu" --version)"
printf '%s\n' "${VERSION#dfemu }" > "$ROOT/.dfemu-install"
echo "Instalado: $VERSION"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Anade $BIN al PATH:  export PATH=\"$BIN:\$PATH\"" ;; esac
if [ -n "${DFEMU_NO_SETUP:-}" ]; then
  echo "Se omitio la configuracion automatica de clientes (DFEMU_NO_SETUP esta definido)."
else
  if ! "$BIN/dfemu" mcp setup; then
    echo "dfemu quedo instalado, pero no se pudo configurar un cliente automaticamente." >&2
    echo "Cuando tengas el cliente instalado, ejecuta: dfemu mcp setup --client <claude-code,claude-desktop,vscode,copilot,cursor,gemini,codex>" >&2
  fi
fi
echo "Listo. Reinicia el cliente y pidele: ejecuta dfemu_guide con mode overview."
echo "Para conectar Qlik Cloud: dfemu setup (pide la API key sin mostrarla) y dfemu doctor --online."
