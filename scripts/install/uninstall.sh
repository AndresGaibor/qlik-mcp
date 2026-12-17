#!/usr/bin/env sh
# Desinstala Qlik MCP (dfemu) en Linux o macOS: quita la entrada de los clientes MCP y la carpeta de instalacion.
#   curl -fsSL https://github.com/AndresGaibor/qlik-mcp/releases/latest/download/uninstall.sh | sh
# Variables: DFEMU_HOME (carpeta, por omision ~/.dfemu), DFEMU_YES=1 (sin confirmacion),
#            DFEMU_KEEP_STATE=1 (conservar dfemu.local.json, out/ y el estado del MCP)
set -eu
ROOT="${DFEMU_HOME:-$HOME/.dfemu}"
BIN="$ROOT/bin"
VENV="$ROOT/venv"
MARKER="$ROOT/.dfemu-install"

# Sin la marca del instalador no se borra nada: un DFEMU_HOME apuntando a un repositorio no se toca.
if [ ! -f "$MARKER" ]; then
  echo "No se encontro una instalacion de dfemu hecha con el instalador en $ROOT."
  exit 0
fi

if [ -z "${DFEMU_YES:-}" ]; then
  ANSWER=""
  if [ -r /dev/tty ]; then
    printf "Se quitara dfemu de los clientes MCP y se borrara %s. Continuar? [s/N] " "$ROOT" >/dev/tty
    IFS= read -r ANSWER </dev/tty || ANSWER=""
  fi
  case "$ANSWER" in
    s|S|si|Si|y|Y|yes|Yes) ;;
    *) echo "Cancelado."; exit 0 ;;
  esac
fi

if [ -x "$VENV/bin/python" ]; then
  echo "Quitando dfemu de los clientes MCP..."
  if ! "$VENV/bin/python" -m emulator mcp remove; then
    echo "No se pudieron quitar todas las entradas de los clientes MCP." >&2
    echo "Revisa cada cliente a mano o ejecuta: dfemu mcp remove --client <id>" >&2
  fi
else
  echo "No se encontro el entorno; se omite la limpieza de los clientes MCP."
fi

if [ -n "${DFEMU_KEEP_STATE:-}" ]; then
  rm -rf "$VENV" "$BIN" "$MARKER"
else
  rm -rf "$ROOT"
fi

echo "dfemu desinstalado."
echo "Quita $BIN del PATH de tu shell si lo anadiste a mano."
echo "La API key sigue en el contexto de la CLI de Qlik (~/.qlik): revocala en Qlik Cloud si ya no la usas."
