# Builds dist\VidGrab\VidGrab.exe (a folder you can zip and share).
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
# Build env lives in a short path: PyInstaller's hook files break Windows' 260-char path limit.
$venv = Join-Path $env:LOCALAPPDATA "VidGrab-build\venv"

if (-not (Test-Path "$venv\Scripts\python.exe")) {
    python -m venv $venv
}
& "$venv\Scripts\python" -m pip install -q --upgrade pip
& "$venv\Scripts\python" -m pip install -q -U -r "$root\requirements.txt" pyinstaller

Push-Location $root
try {
    & "$venv\Scripts\pyinstaller" --noconfirm --clean --windowed --name VidGrab `
        --icon "$root\vidgrab\assets\icon.ico" `
        --collect-data customtkinter `
        --collect-data imageio_ffmpeg `
        --collect-all yt_dlp_ejs `
        --add-data "$root\vidgrab\assets;vidgrab\assets" `
        --workpath "$env:LOCALAPPDATA\VidGrab-build\work" `
        --specpath "$env:LOCALAPPDATA\VidGrab-build" `
        main.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
    Write-Host "`nBuilt: $root\dist\VidGrab\VidGrab.exe" -ForegroundColor Green
} finally {
    Pop-Location
}
