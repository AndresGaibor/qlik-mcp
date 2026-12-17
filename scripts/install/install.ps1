# Instala o actualiza Qlik MCP (dfemu) en Windows desde esta carpeta (volver a ejecutarlo actualiza).
#   powershell -ExecutionPolicy Bypass -File scripts\install\install.ps1
# Fuente, en este orden: DFEMU_WHEEL (ruta a un .whl), un .whl junto a este script (con su checksums.txt, que se
# verifica) o, si no hay, el codigo de esta carpeta del proyecto. No descarga nada del proyecto: pip solo baja
# sus dependencias (duckdb).
# Variables: DFEMU_WHEEL, DFEMU_PYTHON (interprete), DFEMU_HOME (carpeta, por omision ~\.dfemu),
#            DFEMU_PIP_ARGS (argumentos extra de pip, p. ej. "--no-index --find-links C:\ruedas"),
#            DFEMU_NO_PATH=1, DFEMU_NO_SETUP=1
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$here = $PSScriptRoot
if (-not $here) { throw 'Ejecuta este script desde su archivo (powershell -File scripts\install\install.ps1), no por tuberia.' }
$root = if ($env:DFEMU_HOME) { $env:DFEMU_HOME } else { Join-Path $HOME '.dfemu' }
$venv = Join-Path $root 'venv'
$bin = Join-Path $root 'bin'
$venvPython = Join-Path $venv 'Scripts\python.exe'
$pipExtra = @()
if ($env:DFEMU_PIP_ARGS) { $pipExtra = @($env:DFEMU_PIP_ARGS -split '\s+' | Where-Object { $_ }) }

# Un candidato sirve si es Python 3.11 o superior; esto descarta tambien el acceso directo de la Microsoft Store.
function Test-Python($cmd) {
  $exe = $cmd[0]
  $rest = @()
  if ($cmd.Count -gt 1) { $rest = $cmd[1..($cmd.Count - 1)] }
  try {
    & $exe @rest -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
    return ($LASTEXITCODE -eq 0)
  } catch { return $false }
}
$candidates = if ($env:DFEMU_PYTHON) { @(, @($env:DFEMU_PYTHON)) } else { @(@('py', '-3.12'), @('py', '-3.11'), @('py', '-3'), @('python'), @('python3')) }
$py = $null
foreach ($c in $candidates) { if (Test-Python $c) { $py = $c; break } }
if (-not $py) { throw 'Hace falta Python 3.11 o superior: winget install Python.Python.3.12 (o python.org) y repite.' }
$pyExe = $py[0]
$pyRest = @()
if ($py.Count -gt 1) { $pyRest = $py[1..($py.Count - 1)] }

# Que instalar: un wheel (el indicado o el que acompana al script) o el codigo de la carpeta del proyecto.
$source = $null
$wheel = $null
if ($env:DFEMU_WHEEL) {
  $wheel = $env:DFEMU_WHEEL
  if (-not (Test-Path $wheel)) { throw "No existe DFEMU_WHEEL: $wheel" }
} else {
  $wheel = (Get-ChildItem -Path $here -Filter 'dfemu-*-py3-none-any.whl' -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName)
}
if ($wheel) {
  # Si junto al wheel hay un checksums.txt, no se instala sin que coincida.
  $sums = Join-Path (Split-Path -Parent $wheel) 'checksums.txt'
  if (Test-Path $sums) {
    $name = Split-Path -Leaf $wheel
    $line = (Get-Content $sums | Where-Object { $_ -match [regex]::Escape($name) + '\s*$' } | Select-Object -First 1)
    if (-not $line) { throw "checksums.txt no lista $name" }
    $expected = ($line.Trim() -split '\s+')[0].ToLower()
    $actual = (Get-FileHash $wheel -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $expected) { throw "El checksum no coincide (esperado $expected, obtenido $actual). No se instala." }
  }
  $source = $wheel
} else {
  $project = Split-Path -Parent (Split-Path -Parent $here)
  if (-not (Test-Path (Join-Path $project 'pyproject.toml'))) { throw "No se encontro un wheel ni el proyecto (pyproject.toml) en $project." }
  $source = $project
}

New-Item -ItemType Directory -Force $root, $bin | Out-Null
if (-not (Test-Path $venvPython)) {
  & $pyExe @pyRest -m venv $venv
  if ($LASTEXITCODE -ne 0) { throw "No se pudo crear el entorno en $venv." }
}
Write-Host "Instalando desde $source ..."
& $venvPython -m pip install --disable-pip-version-check --upgrade @pipExtra $source
if ($LASTEXITCODE -ne 0) { throw 'No se pudo instalar. Si un cliente MCP tiene el servidor abierto, cierralo y repite.' }

# El lanzador de pip lleva la ruta absoluta del Python del venv: la copia funciona desde bin\.
$exe = Join-Path $bin 'dfemu.exe'
Copy-Item -Force (Join-Path $venv 'Scripts\dfemu.exe') $exe
$version = (& $exe --version)
Set-Content -Path (Join-Path $root '.dfemu-install') -Value ($version -replace '^dfemu\s+', '') -Encoding ascii
Write-Host "Instalado: $version"

if (-not $env:DFEMU_NO_PATH) {
  $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
  if (($userPath -split ';') -notcontains $bin) {
    [Environment]::SetEnvironmentVariable('Path', ($userPath.TrimEnd(';') + ';' + $bin), 'User')
    Write-Host "Se anadio $bin al PATH de usuario (abre una terminal nueva)."
  }
}
if ($env:DFEMU_NO_SETUP) {
  Write-Host 'Se omitio la configuracion automatica de clientes (DFEMU_NO_SETUP esta definido).'
} else {
  & $exe mcp setup
  if ($LASTEXITCODE -ne 0) {
    Write-Warning 'dfemu quedo instalado, pero no se pudo configurar un cliente automaticamente.'
    Write-Host 'Cuando tengas el cliente instalado, ejecuta: dfemu mcp setup --client <claude-code,claude-desktop,vscode,copilot,cursor,gemini,codex>'
  }
}
Write-Host 'Listo. Reinicia el cliente y pidele: ejecuta dfemu_guide con mode overview.'
Write-Host 'Para conectar Qlik Cloud: dfemu setup (pide la API key sin mostrarla) y dfemu doctor --online.'
