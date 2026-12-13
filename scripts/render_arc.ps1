# Project-local Intel Arc entry point. Remaining arguments are passed to Videofy.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$arcPython = Join-Path $projectRoot '.venv-arc/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $arcPython)) {
    throw 'Intel Arc environment is missing. See docs/INTEL_ARC.md.'
}
$savedEnvironment = @{}
foreach ($key in @('VOICEOVER_PYTHON', 'VIDEOFY_TTS_DEVICE', 'PYTHONUNBUFFERED', 'NUMBA_CACHE_DIR')) {
    $savedEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
$env:VOICEOVER_PYTHON = $arcPython
# Qwen generation currently aborts inside the Intel runtime on this 140V.
# Keep encoding on Arc while selecting reliable CPU speech by default.
if (-not $env:VIDEOFY_TTS_DEVICE) { $env:VIDEOFY_TTS_DEVICE = 'cpu' }
$env:PYTHONUNBUFFERED = '1'
$env:NUMBA_CACHE_DIR = Join-Path $projectRoot '.videofy_cache/numba'
New-Item -ItemType Directory -Force -Path $env:NUMBA_CACHE_DIR | Out-Null
Push-Location $projectRoot
try {
    & $arcPython (Join-Path $projectRoot 'scripts/check_arc.py')
    if ($LASTEXITCODE -ne 0) {
        throw 'Intel Arc preflight failed; render was not started. See docs/INTEL_ARC.md.'
    }
    & $arcPython (Join-Path $projectRoot 'render_template.py') --accel qsv --voiceover-speed 1.0 @args
    $renderExitCode = $LASTEXITCODE
} finally {
    Pop-Location
    foreach ($key in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process')
    }
}
exit $renderExitCode
