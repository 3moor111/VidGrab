# VidGrab

Paste a link, get an MP4 or MP3. A calm, local Windows downloader built on yt-dlp.

## Download

Get the latest `VidGrab-x.y.z-win64.zip` from [Releases](../../releases/latest), unzip it anywhere you can write to (for example `Documents\VidGrab`) and run `VidGrab.exe`.
VidGrab checks for new versions when it starts and updates itself after asking (Settings → Updates).

For YouTube, install [Node.js](https://nodejs.org).

## Run from source

```powershell
pip install -r requirements.txt
python main.py
```

## Build and release

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1      # dist\VidGrab\VidGrab.exe
```

To publish an update: raise `APP_VERSION` in `vidgrab/__init__.py`, commit, then

```powershell
powershell -ExecutionPolicy Bypass -File release.ps1 -Notes "What changed"
```

This builds, zips `dist\VidGrab` as `VidGrab-<version>-win64.zip` and creates the GitHub Release `v<version>`. Installed copies find it on their next start.
