# One time only: lets the release on GitHub build and sign the phone app by itself, so the
# APK no longer has to be built on this PC and attached by hand.
# It copies the signing key (made by build-apk.ps1, kept in %LOCALAPPDATA%\VidGrab-build) as one
# block of text and opens the repository's page for a new Actions secret. There, name it
# ANDROID_SIGNING, paste, and press "Add secret". The copied text IS the key: paste it there only.
# Usage:  powershell -ExecutionPolicy Bypass -File android\github-key.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$props = Join-Path $env:LOCALAPPDATA "VidGrab-build\android-signing.properties"
if (-not (Test-Path $props)) { throw "No signing key on this PC ($props)" }
$p = @{}
foreach ($line in Get-Content $props) {
    $i = $line.IndexOf("=")
    if ($i -gt 0) { $p[$line.Substring(0, $i).Trim()] = $line.Substring($i + 1).Trim() }
}
$store = $p["storeFile"] -replace '\\:', ':' -replace '\\\\', '\'
if (-not (Test-Path $store)) { throw "The key file is missing: $store" }
$b64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($store))
$text = "storePassword=$($p['storePassword'])`nkeyAlias=$($p['keyAlias'])`nkeyPassword=$($p['keyPassword'])`nkeystore=$b64"
Set-Clipboard -Value $text
$init = Get-Content "$root\vidgrab\__init__.py" -Raw
$repo = [regex]::Match($init, 'GITHUB_REPO\s*=\s*"([^"]+)"').Groups[1].Value
Write-Host "Copied. In the page that opens: Name = ANDROID_SIGNING, paste into Secret, press Add secret." -ForegroundColor Green
Start-Process "https://github.com/$repo/settings/secrets/actions/new"
