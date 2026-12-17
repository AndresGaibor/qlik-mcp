#!/usr/bin/env sh
# Instala o actualiza Qlik MCP (dfemu) en Linux o macOS (volver a ejecutarlo actualiza).
#   curl -fsSL https://github.com/AndresGaibor/qlik-mcp/releases/latest/download/install.sh | sh
# Variables: DFEMU_RELEASE_URL (otra fuente), DFEMU_PYTHON (interprete), DFEMU_HOME (carpeta, por omision ~/.dfemu),
#            DFEMU_NO_SETUP=1
set -eu
BASE="${DFEMU_RELEASE_URL:-https://github.com/AndresGaibor/qlik-mcp/releases/latest/download}"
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

TMPDIR_DFEMU="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_DFEMU"' EXIT

# Sin checksum no se instala: el paquete corre con tu API key de Qlik en el contexto de la CLI.
SUMS="$(curl -fsSL "$BASE/checksums.txt")"
LINE="$(printf '%s\n' "$SUMS" | awk '$2 ~ /^\*?dfemu-.*-py3-none-any\.whl$/ { print; exit }')"
[ -n "$LINE" ] || { echo "checksums.txt no lista el wheel de dfemu" >&2; exit 1; }
EXPECTED="$(printf '%s\n' "$LINE" | awk '{print $1}')"
ASSET="$(printf '%s\n' "$LINE" | awk '{n=$2; sub(/^\*/, "", n); print n}')"

# pip valida el nombre del wheel: se conserva el real.
WHL="$TMPDIR_DFEMU/$ASSET"
echo "Descargando $ASSET ..."
curl -fsSL "$BASE/$ASSET" -o "$WHL"
if command -v sha256sum >/dev/null 2>&1; then ACTUAL="$(sha256sum "$WHL" | awk '{print $1}')"; else ACTUAL="$(shasum -a 256 "$WHL" | awk '{print $1}')"; fi
[ "$ACTUAL" = "$EXPECTED" ] || { echo "El checksum no coincide (esperado $EXPECTED, obtenido $ACTUAL). No se instala." >&2; exit 1; }

mkdir -p "$ROOT" "$BIN"
if [ ! -x "$VENV/bin/python" ]; then
  "$PY" -m venv "$VENV" || { echo "No se pudo crear el entorno en $VENV. En Debian/Ubuntu: instala el paquete python3-venv." >&2; exit 1; }
fi
"$VENV/bin/python" -m pip install --disable-pip-version-check --upgrade "$WHL" || {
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
