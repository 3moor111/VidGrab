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
# Pinned, not floating: no -U, no >= floors. requirements.txt names exact versions, and
# requirements.lock (tools\lock-requirements.ps1) pins the exact wheels with hashes.
$lock = Join-Path $root "requirements.lock"
if (Test-Path $lock) {
    & "$venv\Scripts\python" -m pip install -q --require-hashes -r $lock
} else {
    Write-Host "No requirements.lock - installing the pinned versions in requirements.txt." -ForegroundColor Yellow
    Write-Host "Run tools\lock-requirements.ps1 once to pin the exact wheels for this machine." -ForegroundColor Yellow
    & "$venv\Scripts\python" -m pip install -q -r "$root\requirements.txt"
    & "$venv\Scripts\python" -m pip install -q "pyinstaller==6.22.3"
}

# The preview player's engine (libmpv), fetched once into vendor\mpv (git-ignored). Pinned build.
$mpvDll = Join-Path $root "vendor\mpv\libmpv-2.dll"
if (-not (Test-Path $mpvDll)) {
    $mpvUrl = "https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261111/mpv-dev-x86_64-20261111-git-bcde6b93cc.7z"
    $tmp = Join-Path $env:TEMP "vidgrab-mpv.7z"
    Write-Host "Fetching libmpv for the preview player..."
    Invoke-WebRequest -Uri $mpvUrl -OutFile $tmp -UseBasicParsing
    New-Item -ItemType Directory -Force (Split-Path $mpvDll) | Out-Null
    # Windows' own tar reads 7z (Python's py7zr can't: this archive uses the BCJ2 filter)
    & "$env:SystemRoot\System32\tar.exe" -xf $tmp -C (Split-Path $mpvDll) libmpv-2.dll
    Remove-Item $tmp -Force
    if (-not (Test-Path $mpvDll)) { throw "Couldn't unpack libmpv-2.dll" }
}

Push-Location $root
try {
    & "$venv\Scripts\pyinstaller" --noconfirm --clean --windowed --name VidGrab `
        --icon "$root\vidgrab\assets\icon.ico" `
        --collect-data customtkinter `
        --collect-data imageio_ffmpeg `
        --collect-all yt_dlp_ejs `
        --collect-all webview `
        --add-data "$root\vidgrab\assets;vidgrab\assets" `
        --add-data "$root\vidgrab\webui;vidgrab\webui" `
        --add-data "$root\extension;extension" `
        --add-binary "$mpvDll;mpv" `
        --workpath "$env:LOCALAPPDATA\VidGrab-build\work" `
        --specpath "$env:LOCALAPPDATA\VidGrab-build" `
        main.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
    Write-Host "`nBuilt: $root\dist\VidGrab\VidGrab.exe" -ForegroundColor Green
} finally {
    Pop-Location
}
