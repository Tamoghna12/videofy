param(
    [string]$ExePath = ""
)

$candidates = @()
if ($ExePath) {
    $candidates += $ExePath
}
$candidates += @(
    (Join-Path $env:LOCALAPPDATA "Programs\@openreeldesktop\OpenReel.exe"),
    (Join-Path $env:ProgramFiles "OpenReel\OpenReel.exe")
)

$resolved = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $resolved) {
    Write-Error "OpenReel Desktop executable not found. Pass -ExePath '<path>\OpenReel.exe'."
    exit 1
}

$running = Get-Process -Name "OpenReel" -ErrorAction SilentlyContinue
if ($running) {
    Write-Host "Closing existing OpenReel instance so OPENREEL_ALLOW_LOCAL_FETCH=1 takes effect..." -ForegroundColor Yellow
    $running | Stop-Process -Force
    Start-Sleep -Milliseconds 800
}

$env:OPENREEL_ALLOW_LOCAL_FETCH = "1"
Write-Host "Launching OpenReel Desktop with OPENREEL_ALLOW_LOCAL_FETCH=1 -> $resolved" -ForegroundColor Cyan
Write-Host "In OpenReel: open Settings -> MCP and enable 'Trusted local - auto-allow' for one-click Videofy imports." -ForegroundColor Green
Start-Process -FilePath $resolved
