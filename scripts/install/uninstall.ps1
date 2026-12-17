# Desinstala Qlik MCP (dfemu) en Windows: quita la entrada de los clientes MCP, el PATH y la carpeta de instalacion.
#   irm https://github.com/AndresGaibor/qlik-mcp/releases/latest/download/uninstall.ps1 | iex
# Variables: DFEMU_HOME (carpeta, por omision ~\.dfemu), DFEMU_YES=1 (sin confirmacion),
#            DFEMU_KEEP_STATE=1 (conservar dfemu.local.json, out\ y el estado del MCP)
$ErrorActionPreference = 'Stop'
$root = if ($env:DFEMU_HOME) { $env:DFEMU_HOME } else { Join-Path $HOME '.dfemu' }
$bin = Join-Path $root 'bin'
$venv = Join-Path $root 'venv'
$marker = Join-Path $root '.dfemu-install'
$venvPython = Join-Path $venv 'Scripts\python.exe'

# Sin la marca del instalador no se borra nada: un DFEMU_HOME apuntando a un repositorio no se toca.
if (-not (Test-Path $marker)) {
  Write-Host "No se encontro una instalacion de dfemu hecha con el instalador en $root."
  return
}

if (-not $env:DFEMU_YES) {
  $answer = Read-Host "Se quitara dfemu de los clientes MCP y se borrara $root. Continuar? [s/N]"
  if ($answer -notmatch '^(s|si|y|yes)$') { Write-Host 'Cancelado.'; return }
}

if (Test-Path $venvPython) {
  Write-Host 'Quitando dfemu de los clientes MCP...'
  & $venvPython -m emulator mcp remove
  if ($LASTEXITCODE -ne 0) {
    Write-Warning 'No se pudieron quitar todas las entradas de los clientes MCP.'
    Write-Host 'Revisa cada cliente a mano o ejecuta: dfemu mcp remove --client <id>'
  }
} else {
  Write-Host 'No se encontro el entorno; se omite la limpieza de los clientes MCP.'
}

# El instalador anadio esta carpeta al PATH de usuario: se quita para no dejar una ruta muerta.
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if ($userPath) {
  $all = @($userPath -split ';' | Where-Object { $_ })
  $kept = @($all | Where-Object { $_.TrimEnd('\') -ne $bin.TrimEnd('\') })
  if ($kept.Count -lt $all.Count) {
    [Environment]::SetEnvironmentVariable('Path', ($kept -join ';'), 'User')
    Write-Host "Se quito $bin del PATH de usuario."
  }
}

try {
  if ($env:DFEMU_KEEP_STATE) {
    foreach ($p in @($venv, $bin, $marker)) { if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction Stop } }
  } else {
    Remove-Item $root -Recurse -Force -ErrorAction Stop
  }
} catch {
  Write-Warning "No se pudieron borrar todos los archivos: $($_.Exception.Message)"
  Write-Host 'Cierra los clientes MCP que tengan el servidor abierto y vuelve a ejecutar este comando.'
  throw
}

Write-Host 'dfemu desinstalado.'
Write-Host 'La API key sigue en el contexto de la CLI de Qlik (~/.qlik): revocala en Qlik Cloud si ya no la usas.'
Write-Host 'Abre una terminal nueva para que el PATH actualizado tenga efecto.'
