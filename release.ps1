# Builds VidGrab, zips it and publishes it as a GitHub Release, which the in-app updater picks up.
# Usage:  powershell -ExecutionPolicy Bypass -File release.ps1 [-Notes "What changed"] [-SkipBuild]
# Before running: raise APP_VERSION in vidgrab\__init__.py and commit.
param([string]$Notes = "", [switch]$SkipBuild)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
if (-not $gh) { $gh = "C:\Program Files\GitHub CLI\gh.exe" }

$init = Get-Content "$root\vidgrab\__init__.py" -Raw
$version = [regex]::Match($init, 'APP_VERSION\s*=\s*"([^"]+)"').Groups[1].Value
$repo = [regex]::Match($init, 'GITHUB_REPO\s*=\s*"([^"]+)"').Groups[1].Value
if (-not $version -or -not $repo) { throw "APP_VERSION / GITHUB_REPO not found in vidgrab\__init__.py" }
$tag = "v$version"

# Windows PowerShell treats anything a native tool writes to stderr as an error under "Stop"
$ErrorActionPreference = "Continue"
& $gh release view $tag --repo $repo *> $null
$exists = $LASTEXITCODE -eq 0
$ErrorActionPreference = "Stop"
if ($exists) { throw "Release $tag already exists. Raise APP_VERSION in vidgrab\__init__.py first." }
if (git -C $root status --porcelain) { throw "Uncommitted changes. Commit them before releasing." }

if (-not $SkipBuild) { & "$root\build.ps1" }
$zip = "$root\dist\VidGrab-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "$root\dist\VidGrab" -DestinationPath $zip -CompressionLevel Optimal

# Both updaters (Windows and Android) refuse a package they cannot check: publish the digest of
# every package next to it. The APK comes from android\build-apk.ps1; build it before releasing,
# or the phone app will not be able to install this release.
$apk = "$root\dist\VidGrab-$version-android.apk"
$assets = @($zip)
if (Test-Path $apk) { $assets += $apk }
else { Write-Host "No $apk - this release will have no Android update. Run android\build-apk.ps1 first." -ForegroundColor Yellow }
$sums = "$root\dist\SHA256SUMS.txt"
$lines = foreach ($a in $assets) {
    $hash = (Get-FileHash $a -Algorithm SHA256).Hash.ToLower()
    Write-Host "SHA-256 $hash  $(Split-Path $a -Leaf)" -ForegroundColor Green
    "$hash  $(Split-Path $a -Leaf)"
}
Set-Content -Path $sums -Value $lines -Encoding ASCII
$assets += $sums

cmd /c "git -C `"$root`" push origin HEAD 2>&1"
if ($LASTEXITCODE -ne 0) { throw "git push failed" }
if (-not $Notes) { $Notes = "VidGrab $version" }
& $gh release create $tag @assets --repo $repo --title "VidGrab $version" --notes $Notes --target (git -C $root rev-parse HEAD)
if ($LASTEXITCODE -ne 0) { throw "gh release create failed" }
Write-Host "`nPublished $tag to https://github.com/$repo/releases/tag/$tag" -ForegroundColor Green
