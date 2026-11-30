# Product

<!-- impeccable:product-schema 1 -->

## Platform

desktop (Windows native window; not web, iOS or Android)

## Stack

Python 3.12 + CustomTkinter (Tkinter) UI, yt-dlp download engine, ffmpeg via imageio-ffmpeg, packaged with PyInstaller (`build.ps1`). The UI must stay native Tkinter — no embedded web view.

## Users

The general public: people who download and install VidGrab themselves, mostly non-technical. Their situation: they have a link to a video (YouTube, TikTok, Facebook, X, file hosts) and want the video or its audio saved on their PC, quickly, without learning anything.

## Product Purpose

Turn a pasted link into an MP4 or MP3 on disk. Success: a first-time user goes from launching the app to a finished file without reading anything or opening settings.

## Positioning

Paste-and-done simplicity: one box, one click, no settings jungle, no ads, no watermark on TikTok. Competing downloaders are cluttered, ad-laden or web-based; VidGrab is calm and local.

## Operating Context

- Usually used next to a browser: copy a link, switch to VidGrab, paste, download, then open the file or its folder.
- Batch use: several links pasted at once; playlists optionally.
- Secondary jobs: converting local files (video → MP3/M4A/WAV/MP4) in the Convert view; occasional settings (download folder, parallel downloads, browser cookies for sign-in-only videos, H.264 preference, cover art).

## Capabilities and Constraints

- Sites: everything yt-dlp supports (YouTube, TikTok without watermark, Facebook, X/Twitter verified), plus custom DoodStream and LuluStream extractors and a generic page scanner (untested against live links).
- Download modes: Video (MP4, quality cap Best…360p) and Audio (MP3, 320–128 kbps).
- Queue with progress, speed, ETA, cancel, retry, play, show in folder.
- More features will be added later (undecided), so the layout must accept new tools without a rebuild.
- Future: Arabic / right-to-left text support. Avoid layouts and fonts that can't take Arabic.

## Brand Commitments

- Name: **VidGrab** (fixed). Its visual treatment is open.
- No other wording, assets or identity is fixed.

## Evidence on Hand

None: no logo, screenshots for marketing, testimonials or user counts. Do not fabricate any.

## Product Principles

1. The link box is the product; everything else is secondary and can wait behind a click.
2. Never make a first-time user choose something they don't understand; defaults must just work.
3. Progress and outcomes are always visible and actionable (play it, find it, retry it).
4. Room to grow: new tools join without crowding the main flow.

## Accessibility & Inclusion

Readable contrast in both light and dark themes; keyboard use for the main flow (paste, Enter to download); future right-to-left support.
