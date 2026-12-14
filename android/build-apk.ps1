# Builds dist\VidGrab-<version>-android.apk (signed, installable, updatable in place).
# Usage:  powershell -ExecutionPolicy Bypass -File android\build-apk.ps1 [-Install]
#   -Install   also installs it on the plugged-in Android device (USB debugging on).
param([switch]$Install)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$root = Split-Path $here

if (-not $env:JAVA_HOME) {
    foreach ($jdk in @("C:\Program Files\Android\Android Studio\jbr", "$env:LOCALAPPDATA\Programs\Android Studio\jbr")) {
        if (Test-Path "$jdk\bin\java.exe") { $env:JAVA_HOME = $jdk; break }
    }
}
if (-not $env:JAVA_HOME) { throw "No JDK found: install Android Studio or set JAVA_HOME" }
if (-not $env:ANDROID_HOME) { $env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk" }
$adb = "$env:ANDROID_HOME\platform-tools\adb.exe"

# Release key: made once, kept outside the repo. Every future APK must be signed with it,
# or Android refuses to install updates over the old one. Back up this folder.
$keyDir = Join-Path $env:LOCALAPPDATA "VidGrab-build"
$props = Join-Path $keyDir "android-signing.properties"
if (-not (Test-Path $props)) {
    New-Item -ItemType Directory -Force $keyDir | Out-Null
    $store = Join-Path $keyDir "android-release.jks"
    $pass = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ })
    $ErrorActionPreference = "Continue"     # keytool reports progress on stderr
    & "$env:JAVA_HOME\bin\keytool.exe" -genkeypair -keystore $store -alias vidgrab -keyalg RSA -keysize 3072 `
        -validity 36500 -storepass $pass -keypass $pass -dname "CN=VidGrab" *> $null
    $ok = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    if (-not $ok) { throw "keytool failed" }
    @("storeFile=$($store -replace '\\','/')", "storePassword=$pass", "keyAlias=vidgrab", "keyPassword=$pass") |
        Set-Content -Encoding ascii $props
    Write-Host "Created release key in $keyDir (back it up)." -ForegroundColor Yellow
}

Push-Location $here
try {
    $ErrorActionPreference = "Continue"
    & .\gradlew.bat assembleRelease --console=plain
    $ok = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    if (-not $ok) { throw "Gradle build failed" }
} finally { Pop-Location }

$init = Get-Content "$root\vidgrab\__init__.py" -Raw
$version = [regex]::Match($init, 'APP_VERSION\s*=\s*"([^"]+)"').Groups[1].Value
New-Item -ItemType Directory -Force "$root\dist" | Out-Null
$apk = "$root\dist\VidGrab-$version-android.apk"
Copy-Item "$here\app\build\outputs\apk\release\app-release.apk" $apk -Force
Write-Host "`nBuilt: $apk" -ForegroundColor Green
# The release lists this in SHA256SUMS.txt (the phone refuses an update it can't check): it is
# copied, so it can be pasted straight into the release's apk_sha256 box or a chat.
$sha = (Get-FileHash $apk -Algorithm SHA256).Hash.ToLower()
Write-Host "SHA-256: $sha"
try { Set-Clipboard -Value $sha; Write-Host "(copied to the clipboard)" } catch { }

if ($Install) {
    & $adb install -r $apk
    if ($LASTEXITCODE -ne 0) { throw "adb install failed" }
}
