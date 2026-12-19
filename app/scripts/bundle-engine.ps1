# Builds the CAD engine that ships with the app: its own Python with the
# ftccad-engine wheel installed, in app/src-tauri/resources/engine (not in git).
# Its packages are exactly those in engine/requirements-windows.lock, each checked
# against its SHA-256, so a release can be built again with the same parts.
#   WorkerCommand.python     = resources/engine/python.exe
#   WorkerCommand.engine_dir = resources/engine
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads very slow

$url = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
# From SHA256SUMS of that release.
$sha256 = '51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da'

$app = Split-Path -Parent $PSScriptRoot
$wheelSource = Join-Path (Split-Path -Parent $app) 'engine'
$lock = Join-Path $wheelSource 'requirements-windows.lock'
$out = Join-Path $app 'src-tauri\resources\engine'

function Invoke-Checked([string]$program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program failed with exit code $LASTEXITCODE" }
}

if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Recurse -Force }
New-Item -ItemType Directory -Path $out | Out-Null
Push-Location -LiteralPath $out  # relative names below: tar is picky about unusual folder names
try {
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile 'python.tar.gz'
    $actual = (Get-FileHash -LiteralPath 'python.tar.gz' -Algorithm SHA256).Hash
    if ($actual -ne $sha256) { throw "The Python download is not the expected file (SHA-256 $actual)." }
    Invoke-Checked "$env:SystemRoot\System32\tar.exe" @('-xzf', 'python.tar.gz', '--strip-components=1')
    Remove-Item -LiteralPath 'python.tar.gz'

    $python = Join-Path $out 'python.exe'
    $pip = @('-I', '-m', 'pip', 'install', '--disable-pip-version-check', '--no-warn-script-location',
        '--no-compile', '--no-deps')
    # Every package of the lock, and nothing else: each must match a hash in it.
    Invoke-Checked $python ($pip + @('--require-hashes', '--only-binary', ':all:', '-r', $lock))
    # The engine itself, built with the setuptools just installed: nothing more is downloaded.
    Invoke-Checked $python ($pip + @('--no-index', '--no-build-isolation', $wheelSource))
    # setuptools was only needed for that, and its .pth file would run at every start.
    Invoke-Checked $python @('-I', '-m', 'pip', 'uninstall', '--disable-pip-version-check', '--yes', 'setuptools')
    # The lock was complete: every package has what it needs.
    Invoke-Checked $python @('-I', '-m', 'pip', 'check', '--disable-pip-version-check')
    # The locked-down worker cannot write here, so all bytecode is made now. "unchecked"
    # keeps it valid when an installer changes the file times.
    Invoke-Checked $python @('-I', '-m', 'compileall', '-q', '-f', '-j', '0',
        '--invalidation-mode', 'unchecked-hash', 'Lib')
}
catch {
    Pop-Location
    Remove-Item -LiteralPath $out -Recurse -Force  # never leave a half-made engine behind
    throw
}
Pop-Location
Write-Host "Engine ready in $out"
