# Instala o actualiza Qlik MCP (dfemu) en Windows (volver a ejecutarlo actualiza).
#   irm https://github.com/AndresGaibor/qlik-mcp/releases/latest/download/install.ps1 | iex
# Variables: DFEMU_RELEASE_URL (otra fuente), DFEMU_PYTHON (interprete), DFEMU_HOME (carpeta, por omision ~\.dfemu),
#            DFEMU_NO_PATH=1, DFEMU_NO_SETUP=1
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$base = if ($env:DFEMU_RELEASE_URL) { $env:DFEMU_RELEASE_URL.TrimEnd('/') } else { 'https://github.com/AndresGaibor/qlik-mcp/releases/latest/download' }
$root = if ($env:DFEMU_HOME) { $env:DFEMU_HOME } else { Join-Path $HOME '.dfemu' }
$venv = Join-Path $root 'venv'
$bin = Join-Path $root 'bin'
$venvPython = Join-Path $venv 'Scripts\python.exe'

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

# Sin checksum no se instala: el paquete corre con tu API key de Qlik en el contexto de la CLI.
$sums = (Invoke-WebRequest "$base/checksums.txt" -UseBasicParsing).Content
if ($sums -is [byte[]]) { $sums = [Text.Encoding]::UTF8.GetString($sums) }
$line = ($sums -split "`n" | Where-Object { $_ -match 'dfemu-\S+-py3-none-any\.whl\s*$' } | Select-Object -First 1)
if (-not $line) { throw 'checksums.txt no lista el wheel de dfemu' }
$parts = $line.Trim() -split '\s+'
$expected = $parts[0].ToLower()
$asset = $parts[-1].TrimStart('*')

$tmpDir = Join-Path ([IO.Path]::GetTempPath()) ('dfemu-' + [guid]::NewGuid())
New-Item -ItemType Directory -Force $tmpDir | Out-Null
$whl = Join-Path $tmpDir $asset  # pip valida el nombre del wheel: se conserva el real
try {
  Write-Host "Descargando $asset ..."
  Invoke-WebRequest "$base/$asset" -OutFile $whl -UseBasicParsing
  $actual = (Get-FileHash $whl -Algorithm SHA256).Hash.ToLower()
  if ($actual -ne $expected) { Remove-Item $whl -Force; throw "El checksum no coincide (esperado $expected, obtenido $actual). No se instala." }

  New-Item -ItemType Directory -Force $root, $bin | Out-Null
  if (-not (Test-Path $venvPython)) {
    & $pyExe @pyRest -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "No se pudo crear el entorno en $venv." }
  }
  & $venvPython -m pip install --disable-pip-version-check --upgrade $whl
  if ($LASTEXITCODE -ne 0) { throw 'No se pudo instalar. Si un cliente MCP tiene el servidor abierto, cierralo y repite.' }
} finally {
  Remove-Item $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
}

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
