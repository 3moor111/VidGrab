"""Interface language: English (the source) and Arabic.

The Arabic is written for Arabic readers, not translated word for word: short, plain Modern
Standard Arabic, the terms people already see in their phones and browsers, and the same
names for the same buttons everywhere (a hint that says «تنزيل» means the button «تنزيل»).

tr(english, **fields) gives the text in the current language. English strings are the keys, so
a string missing from the table simply shows in English instead of failing.

Shared by the desktop window and the download engine (the Android app runs the engine too:
its messages come out in the language the app sends with its settings).
"""
from __future__ import annotations

import os
import re
import sys

LANGUAGES = ("auto", "en", "ar")
_lang = "en"


def system_language() -> str:
    """'ar' when the computer's own display language is Arabic, else 'en'."""
    env = os.environ.get("VIDGRAB_LANG", "")
    if env in ("en", "ar"):
        return env
    if sys.platform == "win32":
        try:
            import ctypes
            if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x01:   # LANG_ARABIC
                return "ar"
        except Exception:
            pass
        return "en"
    import locale
    try:
        code = (locale.getlocale()[0] or os.environ.get("LANG", "")).lower()
    except Exception:
        code = ""
    return "ar" if code.startswith("ar") else "en"


def set_language(code: str | None) -> str:
    """'en', 'ar', or 'auto'/'' (follow the system). Returns the language now in use."""
    global _lang
    _lang = code if code in ("en", "ar") else system_language()
    return _lang


def language() -> str:
    return _lang


def is_rtl() -> bool:
    return _lang == "ar"


def tr(text: str, **fields) -> str:
    s = AR.get(text, text) if _lang == "ar" else text
    return s.format(**fields) if fields else s


# --------------------------------------------------------------------------- numbers and dates
_MONTHS_EN = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر",
              "أكتوبر", "نوفمبر", "ديسمبر"]


def nice_date(yyyymmdd) -> str:
    """"20261130" -> "30 Nov 2026" / "30 نوفمبر 2026"."""
    try:
        y, m, d = int(yyyymmdd[:4]), int(yyyymmdd[4:6]), int(yyyymmdd[6:8])
        return f"{d} {(_MONTHS_AR if _lang == 'ar' else _MONTHS_EN)[m - 1]} {y}"
    except (TypeError, ValueError, IndexError):
        return ""


def count(n, noun) -> str:
    """12345 -> "12K views" / "12 ألف مشاهدة". noun: "view" or "like"."""
    if not n:
        return ""
    if _lang == "ar":
        word = {"view": "مشاهدة", "like": "إعجاب"}.get(noun, noun)
        for div, suffix in ((1e9, "مليار"), (1e6, "مليون"), (1e3, "ألف")):
            if n >= div:
                v = n / div
                num = f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"
                return f"{num} {suffix} {word}"
        return f"{n} {word}"
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            v = n / div
            num = f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"
            return f"{num}{suffix} {noun}s"
    return f"{n} {noun}{'s' if n != 1 else ''}"


# --------------------------------------------------------------------------- right-to-left text
# Tk (8.6.15 on Windows) runs the Unicode bidi algorithm on every line it draws, but always as a
# left-to-right paragraph: an Arabic sentence comes out with its full stop on the wrong side and
# any English words or numbers in it out of place. visual() wraps a right-to-left line in an
# RLE…PDF embedding, which makes Tk lay it out as a right-to-left paragraph. Only for text Tk
# draws: native Windows dialogs (message boxes, the folder picker) take plain text.
_RTL = re.compile(r"[֐-ࣿיִ-﷿ﹰ-﻿]")
_LTR = re.compile(r"[A-Za-z0-9À-ɏЀ-ӿ٠-٩۰-۹]")
RLE, PDF, LRM, RLM = "\u202b", "\u202c", "\u200e", "\u200f"
# An Arabic stretch inside a left-to-right line: from its first to its last Arabic letter, taking
# in the spaces, digits and punctuation between, but stopping at Latin or Cyrillic letters.
_RTL_RUN = re.compile(rf"{_RTL.pattern}(?:[^A-Za-zÀ-ɏЀ-ӿ\n]*{_RTL.pattern})?")
_NUMBER = re.compile(r"(?<![\w.,:~])(?=~?\d)")


def has_rtl(text) -> bool:
    return bool(text) and bool(_RTL.search(text))


def starts_rtl(text) -> bool:
    for ch in text:
        if _RTL.match(ch):
            return True
        if _LTR.match(ch):
            return False
    return False


def visual(text, rtl=None):
    """A line as Tk should be given it. rtl: the line's base direction; by default its first
    strong letter decides, and in the Arabic interface any line with Arabic in it reads right
    to left."""
    if not text or not _RTL.search(text) or RLE in text:   # already laid out
        return text
    if rtl is None:
        rtl = starts_rtl(text) or _lang == "ar"
    if not rtl:
        # Inside a left-to-right line Tk keeps each Arabic word whole but puts the words left
        # to right, so an Arabic file name after "MP4 · " read backwards. Each Arabic stretch
        # gets its own right-to-left embedding.
        return _RTL_RUN.sub(lambda m: f"{RLE}{m.group(0)}{PDF}", text)
    # Windows draws digits after Arabic letters as Arabic-Indic ones, so one line could mix
    # "٤K" with "1080p": a left-to-right mark before each number keeps them all Western, as in
    # the sizes and qualities. A right-to-left mark around each " · " keeps every item of a
    # list in its own place (a date's day would otherwise join the English word before it).
    text = _NUMBER.sub(LRM, text).replace(" · ", f"{RLM} · {RLM}")
    return f"{RLE}{text}{PDF}"


def wrap_visual(text, font, px):
    """Wrap an Arabic text into lines no wider than px (font.measure units), each its own
    right-to-left line. Lines Tk wraps itself lose the embedding after the first one."""
    out = []
    for para in str(text).split("\n"):
        lines, line = [], ""
        for word in para.split():
            trial = f"{line} {word}" if line else word
            if line and font.measure(trial) > px:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
        out.extend(visual(l) for l in lines)
    return "\n".join(out)


# --------------------------------------------------------------------------- Arabic
AR = {
    # the library
    "Library": "المكتبة",
    "Back": "رجوع",
    "Delete": "حذف",
    "Search by name or site": "دوّر بالاسم أو الموقع",
    "Everything": "كل حاجة",
    "Any state": "أي حالة",
    "On disk": "موجود",
    "File is gone": "الملف مش موجود",
    "Downloading": "بينزل",
    "Paused": "موقوف",
    "Failed": "فشل",
    "Newest first": "الأحدث الأول",
    "Oldest first": "الأقدم الأول",
    "Largest first": "الأكبر الأول",
    "Name": "الاسم",
    "Show more": "اعرض أكتر",
    "Find file": "دوّر على الملف",
    "Find files": "دوّر على الملفات",
    "Nothing was missing": "مفيش ملفات ناقصة",
    "Videos in this folder will show in your library too.": "الفيديوهات اللي في الفولدر ده هتظهر في مكتبتك كمان.",
    "No files found there": "ملقيتش الملفات هناك",
    "None of the {n} missing files are in this folder or the folders inside it. Try the folder you moved them to.":
        "ولا ملف من الـ {n} الناقصين موجود في الفولدر ده أو الفولدرات اللي جواه. جرّب الفولدر اللي نقلتهم له.",
    "All files found": "لقيت كل الملفات",
    "The missing file is back in your library.": "الملف الناقص رجع لمكتبتك.",
    "All {n} missing files are back in your library.": "الـ {n} ملفات الناقصين رجعوا لمكتبتك كلهم.",
    "Found {found} of {missing}": "لقيت {found} من {missing}",
    "1 file is still missing. If it was renamed, use Find file on its row.":
        "لسه فيه ملف واحد ناقص. لو اتغير اسمه، دوس «دوّر على الملف» اللي جنبه.",
    "{n} files are still missing. If they were renamed, use Find file on their rows.":
        "لسه فيه {n} ملفات ناقصة. لو اتغيرت أساميهم، دوس «دوّر على الملف» اللي جنب كل واحد.",
    "Folder: {path}": "الفولدر: {path}",
    "File found": "لقيت الملف",
    "File found, and {n} more in the same folder": "لقيت الملف، و{n} كمان في نفس الفولدر",
    "Remove row": "شيله من اللستة",
    "{n} items": "{n} عنصر",
    "{n} gone": "{n} مش موجود",
    "{n} downloading": "{n} بينزل",
    "{n} paused": "{n} موقوف",
    "Nothing here yet. Download something and it will show up here.":
        "مفيش حاجة هنا لسه. نزّل حاجة وهتلاقيها هنا.",
    "Delete “{title}” from your disk?": "تحذف «{title}» من جهازك؟",
    "File: {path}": "الملف: {path}",
    "  ·  {size}": "  ·  {size}",
    "“{title}” is already gone from the disk. Removing it only clears the row.":
        "«{title}» مش موجود على الجهاز خلاص. شيله من اللستة بس.",
    "VidGrab could not delete this file: {reason}": "VidGrab مش قادر يحذف الملف ده: {reason}",
    "Browser extension": "إضافة المتصفح",
    "Download the video you are watching in Chrome or Edge. It pairs with a code shown here, and only this computer can reach it.":
        "نزّل الفيديو اللي بتتفرج عليه من Chrome أو Edge. بيتربط بكود بيظهر هنا، والجهاز ده بس اللي بيوصله.",
    "Pair…": "الربط…",
    "Disconnect": "فصل",
    "No browser connected": "مفيش متصفح متوصل",
    "One browser connected": "متصفح واحد متوصل",
    "{n} browsers connected": "{n} متصفحات متوصلة",
    "Couldn't start on this computer": "مش قادر يشتغل على الجهاز ده",
    "VidGrab couldn't open its local door: another program is using the ports it needs. Close what's using them and try again.":
        "VidGrab مش قادر يفتح الباب المحلي: برنامج تاني واخد البورتات اللي محتاجها. اقفل اللي واخدها وجرّب تاني.",
    "In Chrome or Edge, open the VidGrab popup and type this code:": "في Chrome أو Edge، افتح نافذة VidGrab واكتب الكود ده:",
    "The code changes when VidGrab closes. A new one costs nothing: press «New code».":
        "الكود بيتغير لما VidGrab يتقفل. وتقدر تعمل واحد جديد في أي وقت: دوس «كود جديد».",
    "New code": "كود جديد",
    "Done": "تمام",
    "OK": "تمام",
    # ---- header, link card
    "Download": "تنزيل",
    "Settings": "الإعدادات",
    "Link": "الرابط",
    "Format": "الصيغة",
    "Quality": "الجودة",
    "Playlist": "قائمة التشغيل",
    "Paste a video link, or several": "الصق رابط فيديو أو أكثر",
    "Paste": "لصق",
    "MP4 video": "فيديو MP4",
    "MP3 audio": "صوت MP3",
    "Whole playlist": "القائمة كاملة",
    "Best": "الأفضل",
    "Watch preview": "شاهد المعاينة",
    "Hide preview": "إخفاء المعاينة",
    "Downloads": "التحميلات",
    "Back to the video": "ارجع للفيديو",
    "Saving to": "الحفظ في",
    "Change": "تغيير",
    "Open folder": "فتح المجلد",
    "File name": "اسم الملف",
    "Named after the video": "باسم الفيديو",
    "PASTE A LINK  ·  GET THE FILE": "الصق الرابط  ·  واحصل على الملف",

    # ---- preview card
    "Checking the link…": "جارٍ قراءة الرابط…",
    "This link can't be read": "تعذّرت قراءة هذا الرابط",
    "You can still press Download to try.": "يمكنك مع ذلك الضغط على «تنزيل» للمحاولة.",
    "copy-protected, no preview": "محمي من النسخ، لا تتوفر معاينة",
    "LIVE": "بث مباشر",
    "playlist of {n}": "قائمة تشغيل ({n})",
    "up to {q}": "حتى {q}",
    "{n} fps": "{n} إطار/ث",
    "audio {n} kbps": "الصوت {n} kbps",

    # ---- the board
    "Departures": "التنزيلات",
    "Nothing on the board yet": "لا توجد تنزيلات بعد",
    "Paste a link above and press Download. Ctrl+V then Enter is the fastest way.":
        "الصق رابطًا في الأعلى ثم اضغط «تنزيل». أسرع طريقة: Ctrl+V ثم Enter.",
    "NO.": "#",
    "TITLE": "العنوان",
    "STATUS": "الحالة",
    "SIZE": "الحجم",
    "ACTIONS": "الإجراءات",
    "Clear finished": "مسح المنتهية",
    "Clear list": "مسح القائمة",
    "Your downloads": "التنزيلات",
    "Nothing downloading yet.": "لا توجد تنزيلات بعد.",
    "Remove from the list": "إزالة من القائمة",
    "{n} in progress": "قيد التنزيل: {n}",
    "{n} active": "قيد التنزيل: {n}",
    "{n} waiting": "في الانتظار: {n}",
    "{n} paused": "متوقفة: {n}",
    "{n} ready": "جاهزة: {n}",
    "{n} failed": "تعذّرت: {n}",
    "WAITING": "في الانتظار",
    "BOARDING": "جارٍ البدء",
    "DOWNLOADING": "جارٍ التنزيل",
    "FINISHING": "جارٍ الإنهاء",
    "PROCESSING": "جارٍ المعالجة",
    "SAVING": "جارٍ الحفظ",
    "READY": "جاهز",
    "FAILED": "تعذّر",
    "PAUSED": "متوقف",
    "CANCELLED": "أُلغي",
    "Cancel": "إلغاء",
    "Pause": "إيقاف مؤقت",
    "Resume": "استئناف",
    "Remove": "إزالة",
    "Play": "تشغيل",
    "Show in folder": "عرض في المجلد",
    "Download again": "تنزيل مجددًا",
    "Retry": "إعادة المحاولة",
    "Share": "مشاركة",
    "Open link": "فتح الرابط",
    "Resuming…": "جارٍ الاستئناف…",
    "Stopped at {p}% when VidGrab closed · Resume continues it":
        "توقف عند {p}% عند إغلاق VidGrab · اضغط «استئناف» للمتابعة",

    # ---- first run
    "WELCOME TO VIDGRAB": "أهلًا بك في VidGrab",
    "STEP {n} OF {total}": "الخطوة {n} من {total}",
    "Where should your downloads go?": "أين تريد حفظ التنزيلات؟",
    "Pick a folder once. You can change it any time in Settings.":
        "اختر المجلد مرة واحدة، ويمكنك تغييره متى شئت من الإعدادات.",
    "Choose another folder": "اختيار مجلد آخر",
    "Use this folder": "استخدام هذا المجلد",
    "Start downloading": "ابدأ التنزيل",
    "Next": "التالي",
    "Back": "السابق",
    "Skip tips": "تخطي النصائح",
    "Choose where downloads go": "اختر مكان حفظ التنزيلات",
    "Paste, then Download": "الصق الرابط، ثم نزّل",
    "Copy a video link in your browser, come back here, and press Ctrl+V then Enter. "
    "You can paste several links at once.":
        "انسخ رابط الفيديو من المتصفح، ثم عُد إلى هنا واضغط Ctrl+V ثم Enter. "
        "يمكنك لصق عدة روابط دفعة واحدة.",
    "A moment after you paste, VidGrab reads the link: the Quality list then shows the sizes "
    "that video really has, with how big each file will be.":
        "بعد اللصق بلحظات يقرأ VidGrab الرابط، فتعرض قائمة «الجودة» الدقّات المتوفرة فعلًا "
        "لهذا الفيديو مع حجم الملف لكل منها.",
    "Watch the board": "تابِع قائمة التنزيلات",
    "Every download gets its own row on the board below, with its progress.":
        "لكل تنزيل سطر خاص في القائمة بالأسفل يُظهر مدى تقدّمه.",
    "When it says READY, use Play or Show in folder. If it says FAILED, the reason is written "
    "under the title and Retry tries again.":
        "عندما تظهر «جاهز» اضغط «تشغيل» أو «عرض في المجلد». وإن ظهرت «تعذّر» فستجد السبب "
        "تحت العنوان، واضغط «إعادة المحاولة» للمحاولة من جديد.",
    "Two more things": "أمران أخيران",
    "For music, pick MP3 audio next to the link before you press Download: you get just the sound.":
        "للموسيقى: اختر «صوت MP3» بجوار الرابط قبل الضغط على «تنزيل»، فتحصل على الصوت وحده.",
    "If a video only plays when you're signed in, open Settings and pick your browser under "
    "“Use cookies from browser”.":
        "إذا كان الفيديو لا يعمل إلا بعد تسجيل الدخول، فافتح الإعدادات واختر متصفحك من "
        "«استخدام تسجيل الدخول من المتصفح».",

    # ---- update card
    "VidGrab {v} is ready": "إصدار جديد من VidGrab متاح: {v}",
    "You have {v}. It takes a few seconds.": "إصدارك الحالي {v}. لن يستغرق التحديث سوى ثوانٍ.",
    "What's new": "ما الجديد",
    "Update now": "تحديث الآن",
    "Later": "لاحقًا",
    "Stop downloads and update?": "إيقاف التنزيلات والتحديث؟",
    "{n} download is still running.": "هناك تنزيل لم ينتهِ بعد.",
    "{n} downloads are still running.": "تنزيلات لم تنتهِ بعد: {n}.",
    "They stop when VidGrab restarts and pick up where they left off if you download the same "
    "link again.":
        "ستتوقف عند إعادة تشغيل VidGrab، وتُستكمل من حيث توقفت إذا نزّلت الرابط نفسه مجددًا.",
    "Update anyway": "التحديث على أي حال",
    "Not now": "ليس الآن",
    "Updating to {v}": "جارٍ التحديث إلى {v}",
    "Downloading… keep VidGrab open.": "جارٍ التنزيل… أبقِ VidGrab مفتوحًا.",
    "Connection lost — retrying…": "انقطع الاتصال، جارٍ إعادة المحاولة…",
    "Installing": "جارٍ التثبيت",
    "VidGrab restarts in a moment.": "سيُعاد تشغيل VidGrab بعد لحظات.",
    "The update didn't finish": "لم يكتمل التحديث",
    "Try again": "حاول مجددًا",
    "Close": "إغلاق",
    "The update package doesn't contain VidGrab.exe": "حزمة التحديث لا تحتوي على VidGrab.exe",
    "VidGrab can't update itself from this folder": "لا يستطيع VidGrab تحديث نفسه من هذا المجلد",

    # ---- settings
    "Download folder": "مجلد التنزيلات",
    "Where new videos and MP3s are saved.": "حيث تُحفظ مقاطع الفيديو وملفات MP3 الجديدة.",
    "Downloads at the same time": "عدد التنزيلات في الوقت نفسه",
    "More is faster on a quick connection.": "العدد الأكبر أسرع إذا كان اتصالك سريعًا.",
    "Prefer H.264 video": "تفضيل فيديو H.264",
    "Plays everywhere: Windows player, phones, editors. Turn off to get 4K and other high "
    "resolutions where only newer formats exist.":
        "يعمل في كل مكان: مشغّل ويندوز والهواتف وبرامج المونتاج. أوقفه للحصول على دقة 4K "
        "والدقّات العالية المتوفرة بصيغ أحدث فقط.",
    "Add cover art to MP3s": "إضافة صورة غلاف لملفات MP3",
    "Uses the video thumbnail, plus title and artist tags.":
        "تُستخدم صورة الفيديو المصغّرة، مع اسم المقطع والفنان.",
    "Use cookies from browser": "استخدام تسجيل الدخول من المتصفح",
    "For videos that need you to be signed in. Firefox works best; close the browser first if it fails.":
        "للفيديوهات التي تتطلب تسجيل الدخول. يعمل Firefox بأفضل شكل، وإن لم ينجح فأغلق المتصفح أولًا.",
    "None": "بدون",
    "Appearance": "المظهر",
    "Light": "فاتح",
    "Dark": "داكن",
    "System": "حسب النظام",
    "Language / اللغة": "اللغة / Language",
    "Automatic": "تلقائي",
    "Restart VidGrab now to switch the language?": "إعادة تشغيل VidGrab الآن لتغيير اللغة؟",
    "Downloads in progress pause and wait on the board: Resume continues them.":
        "ستتوقف التنزيلات الجارية مؤقتًا وتبقى في القائمة، ويمكنك متابعتها بزر «استئناف».",
    "Updates": "التحديثات",
    "VidGrab looks for a new version when it starts and asks before installing it.":
        "يبحث VidGrab عن إصدار جديد عند تشغيله، ويستأذنك قبل تثبيته.",
    "You have {v}": "إصدارك الحالي {v}",
    "Check now": "التحقق الآن",
    "Check for updates on start": "البحث عن تحديثات عند التشغيل",
    "download engine {v}": "محرك التنزيل {v}",
    "MP3 and MP4 converter ready": "محوّل MP3 وMP4 جاهز",
    "Converter missing: MP3 and merging will fail": "المحوّل غير موجود: سيتعذّر إنشاء MP3 ودمج الفيديو",
    "YouTube support ready": "دعم يوتيوب جاهز",
    "For YouTube, install Node.js from nodejs.org": "لتنزيل فيديوهات يوتيوب، ثبّت Node.js من nodejs.org",
    "Checking…": "جارٍ التحقق…",
    "Couldn't reach GitHub. Check your connection.": "تعذّر الوصول إلى GitHub. تحقق من اتصالك بالإنترنت.",
    "{v} is the latest version": "لديك أحدث إصدار ({v})",
    "Version {v} is available": "الإصدار {v} متاح",
    "Install {v}": "تثبيت {v}",
    "Waiting to retry {v}…": "بانتظار إعادة محاولة تنزيل {v}…",
    "Downloading {v}… {p}": "جارٍ تنزيل {v}… {p}",
    "Update failed: {msg}": "فشل التحديث: {msg}",
    "Restarting…": "جارٍ إعادة التشغيل…",
    "{n} download is still running. Quit anyway?": "هناك تنزيل لم ينتهِ بعد. هل تريد الخروج؟",
    "{n} downloads are still running. Quit anyway?": "تنزيلات لم تنتهِ بعد: {n}. هل تريد الخروج؟",
    "They wait on the board, paused, for next time: Resume continues where they stopped.":
        "ستبقى في القائمة متوقفة مؤقتًا حتى المرة القادمة، وزر «استئناف» يكملها من حيث توقفت.",

    # ---- the player
    "Normal": "عادية",
    "Audio lab": "مختبر الصوت",
    "File": "الملف",
    "Choose a file…": "اختر ملفًا…",
    "Any audio or video file": "أي ملف صوت أو فيديو",
    "Tool": "الأداة",
    "Split": "تقسيم",
    "Compress": "ضغط",
    "Convert": "تحويل",
    "Start": "ابدأ",
    "Split into": "قسّم إلى",
    "Level": "المستوى",
    "Convert to": "حوّل إلى",
    "Equal parts of the same format, cut without losing quality.": "أجزاء متساوية بنفس الصيغة، بدون فقد في الجودة.",
    "Smaller file at a lower quality. A file that is already small is not made bigger.": "ملف أصغر بجودة أقل. الملف الصغير أصلًا لا يكبر.",
    "The sound of the file, in the format you choose.": "صوت الملف بالصيغة التي تختارها.",
    "Medium": "متوسط",
    "High": "عالي",
    "Small": "صغير",
    "Tiny": "أصغر",
    "Audio and video": "صوت وفيديو",
    "All files": "كل الملفات",
    "Cancelling…": "جارٍ الإلغاء…",
    "Choose a file first.": "اختر ملفًا أولًا.",
    "ffmpeg is needed for this and could not be found.": "هذه الأداة تحتاج ffmpeg ولم يُعثر عليه.",
    "Working…": "جارٍ العمل…",
    "Done: {n} files saved next to the original.": "تم: حُفظ {n} ملفات بجانب الأصلي.",
    "Done: {before} → {after} ({kbps} kbps).": "تم: {before} ← {after} ({kbps} كيلوبت/ث).",
    "Done: saved next to the original.": "تم: حُفظ بجانب الأصلي.",
    "Cancelled.": "أُلغي.",
    "Something went wrong: {why}": "حدث خطأ: {why}",
    "That file is gone.": "الملف لم يعد موجودًا.",
    "This file has no sound to work on.": "هذا الملف لا يحتوي على صوت.",
    "This file can't be read.": "تعذّرت قراءة هذا الملف.",
    "Added ✓": "تمت الإضافة ✓",
    "Already downloading": "يجري تنزيله بالفعل",
    "Couldn't read how long this file is.": "تعذّرت قراءة مدة الملف.",
    "Split into 2 to 10 parts.": "قسّم من ٢ إلى ١٠ أجزاء.",
    "Pick a length.": "اختر مدة.",
    "That makes too many parts. Pick a longer length.": "هذا يجعل الأجزاء كثيرة جدًا. اختر مدة أطول.",
    "That part is not in this split.": "هذا الجزء ليس ضمن هذا التقسيم.",
    "Pick a level.": "اختر مستوى.",
    "Pick a format.": "اختر صيغة.",
    "This copy of ffmpeg can't write that format.": "نسخة ffmpeg هذه لا تستطيع كتابة هذه الصيغة.",
    "ffmpeg could not process this file.": "تعذّرت معالجة هذا الملف.",
    "Off": "إيقاف",
    "Fit": "ملائم",
    "Play / pause": "تشغيل / إيقاف مؤقت",
    "Back / forward 5 s": "للخلف / للأمام ٥ ثوانٍ",
    "Fullscreen": "ملء الشاشة",
    "Leave fullscreen": "الخروج من ملء الشاشة",
    "Mute": "كتم الصوت",
    "Double-click": "نقر مزدوج",
    "Click": "نقرة",
    "1×": "1×",
    "Original shape": "الشكل الأصلي",
    "Stretch to 16:9": "مدّ الصورة إلى 16:9",
    "Stretch to 4:3": "مدّ الصورة إلى 4:3",
    "Back 10 seconds": "رجوع ١٠ ثوانٍ",
    "Forward 10 seconds": "تقديم ١٠ ثوانٍ",
    "Volume": "مستوى الصوت",
    "Sound on": "تشغيل الصوت",
    "Picture shape": "شكل الصورة",
    "Video quality": "جودة الفيديو",
    "Playback speed": "سرعة التشغيل",
    "Subtitles": "الترجمة",
    "Audio track": "مسار الصوت",
    "This video won't stream here. You can still download it.": "لا يمكن تشغيل هذا الفيديو هنا، لكن يمكنك تنزيله.",
    "This file can't be played. It may be damaged or not a video.": "لا يمكن تشغيل هذا الملف. قد يكون تالفًا أو ليس فيديو.",

    # ---- the download engine (its messages show under each title on the board)
    "Waiting…": "في الانتظار…",
    "Cancelled": "تم الإلغاء",
    "The download stopped unexpectedly": "توقف التنزيل على نحو غير متوقع",
    "Audio": "الصوت",
    "Video": "الفيديو",
    "{done} of {total}": "{done} من {total}",
    "{t} left": "متبقٍ {t}",
    "Download finished": "اكتمل التنزيل",
    "Merging video and audio…": "جارٍ دمج الصوت والصورة…",
    "Converting to MP3…": "جارٍ التحويل إلى MP3…",
    "Converting to MP4…": "جارٍ التحويل إلى MP4…",
    "Adding cover art…": "جارٍ إضافة صورة الغلاف…",
    "Writing tags…": "جارٍ كتابة بيانات الملف…",
    "Preparing cover art…": "جارٍ تجهيز صورة الغلاف…",
    "Converting so it plays on every device…": "جارٍ التحويل ليعمل على كل الأجهزة…",
    "Fetching video info…": "جارٍ جلب معلومات الفيديو…",
    "Download engine failed to load: {e}": "تعذّر تشغيل محرك التنزيل: {e}",
    "Scanning page for a video…": "جارٍ البحث عن فيديو في الصفحة…",
    "Nothing was downloaded": "لم يُنزَّل أي شيء",
    "{n} item saved to {dir}": "حُفظ عنصر واحد في {dir}",
    "{n} items saved to {dir}": "عناصر محفوظة في {dir}: {n}",
    "Saved": "تم الحفظ",
    "{n} files": "ملفات: {n}",
    "The site refused the download. Trying again as a browser…":
        "الموقع رفض التنزيل. جارٍ المحاولة من جديد كمتصفح…",
    "The site sent damaged data. Downloading again, more slowly…":
        "أرسل الموقع بيانات تالفة. جارٍ التنزيل من جديد بوتيرة أهدأ…",
    "Converting to MP4 (this one needs re-encoding)…": "جارٍ التحويل إلى MP4 (يحتاج هذا المقطع إلى إعادة ترميز)…",
    "Connection dropped. Trying again…": "انقطع الاتصال. جارٍ المحاولة مجددًا…",
    "The connection to the site kept dropping. Check your internet and try again.":
        "ظل الاتصال بالموقع ينقطع. تحقق من اتصالك بالإنترنت وحاول مجددًا.",
    "Your internet couldn't find {host}. Your provider may be blocking this site, or the site may have moved to a new address.":
        "تعذّر على اتصالك بالإنترنت العثور على {host}. ربما يحجب مزوّد الخدمة هذا الموقع، أو ربما انتقل الموقع إلى عنوان جديد.",
    "This site only answers connections that look like a web browser, which this version can't make.":
        "هذا الموقع لا يستجيب إلا لمتصفحات الويب، وهذا الإصدار لا يستطيع الاتصال به بهذه الطريقة.",
    "This site isn't supported (no video found on the page).":
        "هذا الموقع غير مدعوم (لم يُعثر على فيديو في الصفحة).",
    "X hides this post, and the service VidGrab reads such posts through is busy. "
    "Wait a minute, then try again.":
        "X يُخفي هذا المنشور، والخدمة التي يقرأ VidGrab هذه المنشورات من خلالها مشغولة الآن. انتظر دقيقة ثم حاول مرة أخرى.",
    "X wouldn't show this video: the post may be deleted, from a private account you "
    "don't follow, or have no video.":
        "لم يعرض X هذا الفيديو: ربما حُذف المنشور، أو أنه من حساب خاص لا تتابعه، أو لا يحتوي على فيديو.",
    "X account": "حساب X",
    "Optional: most X videos download without it. Sign in only for private accounts you follow; your password goes to X only.":
        "اختياري: معظم فيديوهات X تُنزَّل بدونه. سجّل الدخول فقط للحسابات الخاصة التي تتابعها؛ كلمة المرور تذهب إلى X فقط.",
    "Sign in…": "تسجيل الدخول…",
    "Sign out": "تسجيل الخروج",
    "Signed in": "تم تسجيل الدخول",
    "Not signed in": "غير مسجّل",
    "Sign in to X": "تسجيل الدخول إلى X",
    "Signed in to X ✓": "تم تسجيل الدخول إلى X ✓",
    "X sign-in closed before it finished.": "أُغلقت نافذة X قبل أن ينتهي تسجيل الدخول.",
    "Signed out of X": "تم تسجيل الخروج من X",
    "Try Settings → 'Use cookies from browser'.": "جرّب: الإعدادات ← «استخدام تسجيل الدخول من المتصفح».",
    "In Settings → Cookies, import a cookies.txt exported from a browser where you're signed in.":
        "من الإعدادات ← «تسجيل الدخول للفيديوهات الخاصة»، استورد ملف cookies.txt من متصفح "
        "سجّلت فيه الدخول.",
    # ---- file hosts: the honest reason a site stopped working
    "a Cloudflare check instead of the player": "فحص Cloudflare بدلًا من المشغّل",
    "no answer": "لا يوجد رد",
    "the video isn't there": "الفيديو غير موجود هناك",
    "refused the request (HTTP {s})": "رفض الطلب (HTTP {s})",
    "a player VidGrab couldn't read": "مشغّل تعذّر على VidGrab قراءته",
    "a page without the player on it": "صفحة لا يوجد بها المشغّل",
    "Abyss answered every address VidGrab tried with a Cloudflare check, so it can't read the "
    "Abyss didn't serve its player to VidGrab, so it can't read this video. The site has "
    "probably changed: VidGrab needs an update to read it again.":
        "لم يقدّم Abyss مشغّله إلى VidGrab، فلا يستطيع قراءة هذا الفيديو. غالبًا تغيّر الموقع: "
        "VidGrab يحتاج تحديثًا ليقرأه مجددًا.",
    "Abyss lists this video's files, but none of them can be downloaded yet (it is probably "
    "still processing there).":
        "لدى Abyss ملفات هذا الفيديو، لكن لا يوجد ملف قابل للتنزيل بعد (غالبًا ما زال قيد "
        "المعالجة هناك).",
    "Abyss returned no video files for this link. The site has probably changed: VidGrab needs "
    "an update to read it again.":
        "لم يُرجع Abyss أي ملف فيديو لهذا الرابط. غالبًا تغيّر الموقع: VidGrab يحتاج تحديثًا "
        "ليقرأه مجددًا.",
    "Abyss didn't serve its player data on this page. The site has probably changed: VidGrab "
    "needs an update to read it again.":
        "لم يقدّم Abyss بيانات المشغّل في هذه الصفحة. غالبًا تغيّر الموقع: VidGrab يحتاج "
        "تحديثًا ليقرأه مجددًا.",
    "Abyss changed its player; this video can't be read yet":
        "غيّر Abyss مشغّله؛ لا يمكن قراءة هذا الفيديو بعد.",
    "Streamtape didn't serve a readable player page. The link may be gone, or the site changed "
    "and VidGrab needs an update to read it.":
        "لم يقدّم Streamtape صفحة مشغّل مقروءة. ربما انتهى الرابط، أو تغيّر الموقع ويحتاج "
        "VidGrab تحديثًا ليقرأه.",
    "DoodStream didn't serve a readable player page. The link may be gone, or the site changed "
    "and VidGrab needs an update to read it.":
        "لم يقدّم DoodStream صفحة مشغّل مقروءة. ربما انتهى الرابط، أو تغيّر الموقع ويحتاج "
        "VidGrab تحديثًا ليقرأه.",
    "No video was found on this page. If it plays in your browser, the site changed and VidGrab "
    "needs an update to read it.":
        "لم يُعثر على فيديو في هذه الصفحة. إذا كان يعمل في المتصفح، فتغيّر الموقع ويحتاج "
        "VidGrab تحديثًا ليقرأه.",
    "No video source found; the file may be removed or the site changed":
        "لم يُعثر على مصدر فيديو؛ ربما حُذف الملف أو تغيّر الموقع.",
    "This is a test copy: it doesn't update itself": "هذه نسخة تجريبية: لا تحدّث نفسها.",
    "Abyss has no video at this link: its player answered \"not found\", so the file was "
    "probably removed. If it still plays in your browser, the site has changed and VidGrab needs "
    "an update.":
        "لا يوجد فيديو على هذا الرابط عند Abyss: مشغّله أجاب «غير موجود»، أي أن الملف حُذف غالبًا. "
        "إذا كان لا يزال يعمل في المتصفح، فتغيّر الموقع ويحتاج VidGrab تحديثًا.",
    "Abyss is blocking VidGrab's request with a Cloudflare check, so it can't read the video. "
    "That is the site, not a deleted video: VidGrab needs an update to get past it.":
        "يمنع Abyss طلب VidGrab بفحص Cloudflare، فلا يستطيع قراءة الفيديو. هذا من الموقع وليس "
        "حذفًا للفيديو: VidGrab يحتاج تحديثًا لتجاوزه.",
    # --- the first-run extension guide (install_guide.py) -----------------------------------
    "Install the browser extension": "تركيب إضافة المتصفح",
    "One time setup. The button then appears on any video you point at.":
        "مرة واحدة بس. بعد كده الزرار بيظهر على أي فيديو تحوم عليه.",
    "Pairing code": "كود الربط",
    "Copy code": "انسخ الكود",
    "Copied": "اتنسخ",
    "Couldn't copy": "مش قادر أنسخ",
    "Click the code to copy it": "دوس على الكود ينتسخ",
    "The code changes when VidGrab closes. A new one comes from Settings.":
        "الكود بيتغير لما VidGrab يتقفل. تقدر تجيب واحد جديد من الإعدادات.",
    "More browsers": "باقي المتصفحات",
    "Got it": "تمام",
    "Install guide": "دليل التركيب",
    "Four steps, one time only. Then a download button appears on videos in your browser.":
        "أربع خطوات ومرة واحدة بس. بعدها هيظهر زرار تحميل على الفيديوهات في المتصفح.",
    "Your browser": "متصفحك",
    "Developer mode": "وضع المطوّر / Developer mode",
    "Load unpacked": "تحميل غير مضغوط / Load unpacked",
    "Copy": "انسخ",
    "Copy the extension's folder": "انسخ مكان فولدر الإضافة",
    "Open this page in {name}": "افتح الصفحة دي في {name}",
    "Paste it in the address bar and press Enter.": "الصقها في شريط العنوان ودوس Enter.",
    "Turn on «{dev}», then press «{load}»": "شغّل «{dev}»، وبعدها دوس «{load}»",
    "Paste the folder path in the window that opens, then press «Select Folder».":
        "في الشباك اللي هيفتح، الصق مكان الفولدر فوق في شريط العنوان، ودوس «Select Folder / تحديد مجلد».",
    "Click the VidGrab icon and type this code": "دوس على أيقونة VidGrab واكتب الكود ده",
    "No VidGrab icon? Click the puzzle piece in the toolbar and pin it.":
        "مش لاقي أيقونة VidGrab؟ دوس على حتة البازل في شريط الأدوات وثبّتها.",
    "This copy of VidGrab doesn't carry the extension. Download it again from the releases page.":
        "النسخة دي من VidGrab مفيهاش الإضافة. نزّله تاني من صفحة الإصدارات.",
    "Type this address in the browser": "اكتب العنوان ده في شريط العنوان",
    "Turn on {dev}": "شغّل «{dev}»",
    "Top right of the page.": "من أعلى يمين الصفحة.",
    "Press «{load}»": "دوس «{load}»",
    "Choose the «{folder}» folder from the zip you unpacked. Keep the folder where it is: the "
    "browser reads the extension from that path every time.":
        "اختار فولدر «{folder}» اللي فكيته من الزيب. سيب الفولدر في مكانه: المتصفح بيقرا الإضافة "
        "من المسار ده كل مرة.",
    "Pin the icon": "ثبّت الأيقونة",
    "Click the puzzle piece in the toolbar, then the pin next to VidGrab.":
        "دوس على حتة البازل في شريط الأدوات، وبعدها الدبوس اللي جنب VidGrab.",
    "Type this code in the VidGrab icon": "اكتب الكود ده في أيقونة VidGrab",
    "Firefox is not covered yet": "فايرفوكس مش مدعوم لسه",
    "Firefox does not load an unpacked extension the way Chrome does, and VidGrab does not ship a "
    "signed Firefox build. Nothing to install here yet.":
        "فايرفوكس مش بيحمّل إضافة غير موقّعة زي كروم، وVidGrab مش بينزل نسخة موقّعة لفايرفوكس. "
        "مفيش حاجة تتركب هنا دلوقتي.",
    "Use Chrome, Edge, Brave, Opera or Vivaldi": "استخدم كروم أو إيدج أو بريف أو أوبرا أو فيفالدي",
    "One of those gets the button on videos today. When a Firefox build exists it will be listed "
    "here.":
        "أي واحد من دول بيجيب الزرار على الفيديوهات دلوقتي. ولما تبقى فيه نسخة لفايرفوكس هتلاقيها هنا.",

    # Audio lab, rebuilt (Dec 2026)
    '1 file': 'ملف واحد',
    'A file that is already small is not made bigger. Lossless files (WAV, FLAC) become M4A.': 'الملف الصغير أصلًا لا يُكبَّر. الملفات بدون فقد (WAV وFLAC) تصبح M4A.',
    'About the same size': 'بنفس الحجم تقريبًا',
    'About {size}': 'حوالي {size}',
    'Best for speech': 'الأفضل للكلام',
    'By length': 'حسب المدة',
    'Choose a file to see its parts here. Each part can be saved on its own.': 'اختر ملفًا لترى أجزاءه هنا. يمكن حفظ كل جزء وحده.',
    'Choose an audio or video file': 'اختر ملف صوت أو فيديو',
    'Clear list': 'مسح القائمة',
    'Compress · {level}': 'ضغط · {level}',
    'Convert to {fmt}': 'تحويل إلى {fmt}',
    "Couldn't save: {why}": 'تعذّر الحفظ: {why}',
    'Cut it into parts, without losing quality.': 'قسّمه إلى أجزاء بدون فقد في الجودة.',
    'Done: part saved.': 'تم: حُفظ الجزء.',
    'Done: saved.': 'تم: حُفظ الملف.',
    'Done: {n} files saved.': 'تم: حُفظت {n} ملفات.',
    'Equal parts': 'أجزاء متساوية',
    'Every split, compress and convert shows up here, with its files.': 'كل تقسيم وضغط وتحويل يظهر هنا مع ملفاته.',
    'FILE': 'الملف',
    'FILES': 'الملفات',
    'FORMAT': 'الصيغة',
    'FROM': 'من',
    'Good for music.': 'جيد للموسيقى.',
    'HOW': 'الطريقة',
    'Hard to tell from the original.': 'يصعب تمييزه عن الأصل.',
    'Lossless, large': 'بدون فقد، حجم كبير',
    'Lossless: every detail is kept, so there is no quality to pick.': 'بدون فقد: تُحفظ كل التفاصيل، فلا توجد جودة للاختيار.',
    'MP3, M4A, WAV, FLAC, MP4, MKV and more. Nothing is changed in the original.': 'MP3 وM4A وWAV وFLAC وMP4 وMKV وغيرها. لا يتغيّر شيء في الملف الأصلي.',
    'Make it smaller, for sharing or a phone.': 'صغّر حجمه للمشاركة أو للهاتف.',
    'Mono': 'أحادي',
    'Moved or deleted': 'نُقل أو حُذف',
    'NUMBER OF PARTS': 'عدد الأجزاء',
    'Next to the original': 'بجانب الأصل',
    'Next to the original file': 'بجانب الملف الأصلي',
    'Not in this ffmpeg': 'غير متاح في ffmpeg هذا',
    'Nothing here yet': 'لا شيء هنا بعد',
    'ONE PART EVERY': 'جزء كل',
    'Older Windows players': 'مشغلات ويندوز القديمة',
    'One job at a time. Wait for this one to finish, or cancel it.': 'مهمة واحدة في كل مرة. انتظر حتى تنتهي هذه أو ألغها.',
    'Open format': 'صيغة مفتوحة',
    'PARTS': 'الأجزاء',
    'Part {i} of {n}': 'الجزء {i} من {n}',
    'Part {i} only': 'الجزء {i} فقط',
    'Plain AAC': 'AAC عادي',
    'Plays everywhere': 'يعمل في كل مكان',
    'QUALITY': 'الجودة',
    'RESULT': 'النتيجة',
    'Reading the file…': 'جارٍ قراءة الملف…',
    'Remove from list': 'إزالة من القائمة',
    'SAVE TO': 'الحفظ في',
    'SAVED TO': 'حُفظ في',
    'SESSIONS': 'الجلسات',
    'Save a copy…': 'حفظ نسخة…',
    'Save all to a folder…': 'حفظ الكل في مجلد…',
    'Save this part': 'حفظ هذا الجزء',
    'Save to': 'الحفظ في',
    'Saved {n} of {total}.': 'حُفظ {n} من {total}.',
    'Saved ✓': 'تم الحفظ ✓',
    'Saved.': 'تم الحفظ.',
    'Saving…': 'جارٍ الحفظ…',
    'Show older': 'عرض الأقدم',
    'Small, good quality': 'صغير وجودة جيدة',
    'Speech and casual music.': 'للكلام والموسيقى العادية.',
    'Speech only, one channel.': 'للكلام فقط، قناة واحدة.',
    'Split into {n} parts': 'تقسيم إلى {n} أجزاء',
    'Split · a part every {n} min': 'تقسيم · جزء كل {n} دقيقة',
    'Stereo': 'ستيريو',
    'TOOK': 'استغرق',
    'TOOL': 'الأداة',
    'The app was closed while this was running.': 'أُغلق البرنامج أثناء العمل.',
    'The sound only, in the format you pick.': 'الصوت فقط، بالصيغة التي تختارها.',
    'Uncompressed, Apple': 'غير مضغوط، من آبل',
    'Uncompressed, largest': 'غير مضغوط، الأكبر حجمًا',
    'Use this file again': 'استخدام هذا الملف مجددًا',
    'Working': 'جارٍ العمل',
    'video': 'فيديو',
    '{n} min': '{n} د',
    '{n} parts · press one to save just that part': '{n} أجزاء · اضغط على جزء لحفظه وحده',
    '{t} long': 'مدته {t}',
    '{t} s': '{t} ث',
    # the web window (vidgrab/webapp.py, vidgrab/webui)
    "DEPARTURES": "التحميلات",
    "LINK": "الرابط",
    "PLAYLIST": "قائمة التشغيل",
    "Buffering…": "جارٍ التحميل…",
    "Stalled…": "الاتصال متوقف…",
    "Clear the list?": "مسح القائمة؟",
    "The files stay where they are. Only this list is cleared.": "تبقى الملفات في مكانها. تُمسح القائمة فقط.",
    "Couldn't delete": "تعذّر الحذف",
    "FILES · {n}": "الملفات · {n}",
    "Nothing matches. Try other words or another filter.": "لا شيء مطابق. جرّب كلمات أخرى أو عامل تصفية آخر.",
    "On": "تشغيل",
    "Pair the browser extension": "ربط إضافة المتصفح",
    "Quit": "إنهاء",
    "Restart": "إعادة التشغيل",
    "That doesn't look like a video link": "لا يبدو هذا رابط فيديو",
    "Working {p}%": "جارٍ العمل {p}%",
    "{t} long · ≈ {size}": "مدته {t} · ≈ {size}",
    "Animations": "الحركة",
    "{n} item": "عنصر واحد",
    "Off makes every change instant. Automatic follows Windows' own setting.": "الإيقاف يجعل كل تغيير فوريًا. التلقائي يتبع إعداد ويندوز نفسه.",
    "WHAT'S NEW · VERSION {v}":
        'الجديد · الإصدار {v}',
    "What's new in VidGrab":
        'الجديد في VidGrab',
    'What changed in this version, with a picture for each.':
        'ما الذي تغيّر في هذا الإصدار، مع صورة لكل تغيير.',
    'Show':
        'عرض',
    'A new, smoother window':
        'نافذة جديدة أكثر سلاسة',
    'Every screen was rebuilt. Tabs, the library and the player now move at a steady 60 frames a second, without the stutter.':
        'أُعيد بناء كل الشاشات. التبويبات والمكتبة والمشغّل تتحرك الآن بثبات بمعدل 60 إطارًا في الثانية، دون تقطيع.',
    'Watch before you download':
        'شاهِد قبل أن تنزّل',
    'The preview plays right in the card or full screen, with quality, speed and subtitle menus.':
        'تعمل المعاينة داخل البطاقة نفسها أو بملء الشاشة، مع قوائم للجودة والسرعة والترجمة.',
    'Every download in the library':
        'كل التنزيلات في المكتبة',
    'Finished downloads slide into the library, which keeps all of them with search, filters and sorting.':
        'تنتقل التنزيلات المكتملة إلى المكتبة، التي تحتفظ بها كلها مع البحث والتصفية والترتيب.',
    'A clearer Audio Lab':
        'معمل صوت أوضح',
    'Split, compress or convert a file from one page, with the parts and their sizes shown before you save.':
        'قسّم ملفًا أو اضغطه أو حوّله من صفحة واحدة، مع عرض الأجزاء وأحجامها قبل الحفظ.',
    'Easier extension setup':
        'إعداد أسهل للإضافة',
    'Four short steps for your browser, and a code to pair it with VidGrab.':
        'أربع خطوات قصيرة لمتصفحك، ورمز لربطه بـ VidGrab.',
    'Paste any link':
        'الصق أي رابط',
    "Older links from Windows' clipboard history (Win+V), and links copied without https://, now paste straight in.":
        'الروابط الأقدم من سجل حافظة Windows \u200f(Win+V)، والروابط المنسوخة بدون https://، تُلصق الآن مباشرة.',
    'Sites your internet blocks':
        'مواقع يحجبها اتصالك',
    "When your provider can't find a site's address, VidGrab looks it up another way, so those file hosts can work again.":
        'حين يعجز مزوّد الخدمة عن إيجاد عنوان موقع، يبحث عنه VidGrab بطريقة أخرى، فتعمل مواقع الملفات هذه من جديد.',
    'X videos without an account':
        'فيديوهات X بدون حساب',
    'Videos in posts X hides from visitors now download without signing in. When X is slow to show one, VidGrab keeps trying for you.':
        'الفيديوهات في المنشورات التي يُخفيها X عن الزوار تُنزَّل الآن بدون تسجيل دخول. وإذا تأخر ظهور أحدها، يواصل VidGrab المحاولة نيابةً عنك.',
    'Smoother videos':
        'فيديوهات أسلس',
    'A video from your library now grows out of its picture and shrinks back into it. Full screen is one button away.':
        'الفيديو من مكتبتك صار يكبر من صورته ويعود إليها عند الإغلاق. ملء الشاشة بزر واحد.',
    'Updates show up properly':
        'التحديثات تظهر كما يجب',
    'After an update VidGrab now shows its new screens, so buttons like Find files are there.':
        'بعد التحديث يعرض VidGrab شاشاته الجديدة، فتظهر أزرار مثل «دوّر على الملفات».',
    'Find your moved videos':
        'اعثر على فيديوهاتك المنقولة',
    'Moved your download folder? Press Find files in the Library and pick the new folder: VidGrab finds your videos there.':
        'نقلت مجلد التنزيلات؟ اضغط «دوّر على الملفات» في المكتبة واختر المجلد الجديد، فيجد VidGrab فيديوهاتك هناك.',
    'No more closing by itself':
        'لن يُغلق وحده بعد الآن',
    "VidGrab no longer closes on its own while a video plays or downloads when a site's server drops the connection.":
        'لم يعد VidGrab يُغلق وحده أثناء تشغيل فيديو أو تحميله عندما يقطع خادم الموقع الاتصال.',
    'A cleaner player':
        'مشغّل أوضح',
    'The buttons now sit over the video and step aside while you watch. Click the video to pause or play.':
        'الأزرار الآن فوق الفيديو وتختفي وأنت تشاهد. انقر الفيديو لإيقافه أو تشغيله.',
    'A tidier list':
        'قائمة أكثر ترتيبًا',
    'Each download has its own x to remove it, Clear list empties the list, and your downloads show next to a playing preview.':
        'لكل تنزيل زر × لإزالته، وزر مسح القائمة يفرغها كلها، وتظهر تنزيلاتك بجانب المعاينة وهي تعمل.',
    'A new, smoother player':
        'مشغّل جديد أكثر سلاسة',
    "Videos now play in the window's own player: smooth at 1080p, quick to jump around in, and steady in full screen.":
        'الفيديوهات تعمل الآن في مشغّل النافذة نفسها: سلسة بدقة 1080p، سريعة عند التنقّل فيها، وثابتة في ملء الشاشة.',
    'Downloads while you watch':
        'التنزيلات وأنت تشاهد',
    'The Downloads button under a playing preview takes you down to your downloads, and Back to the video brings you up again.':
        'زر التحميلات بجانب المعاينة ينزل بك إلى تنزيلاتك، وزر ارجع للفيديو يعيدك إليه.',
    'Nothing skipped, nothing stale':
        'لا شيء يُتخطّى، ولا شيء قديم',
    'A video with the same name as one you have is saved as a new copy, and the library notices files you moved or deleted.':
        'الفيديو الذي يحمل اسم ملف عندك يُحفظ كنسخة جديدة، والمكتبة تلاحظ الملفات التي نقلتها أو حذفتها.',
    'Fewer surprises':
        'مفاجآت أقل',
    "Hide preview stays hidden, a file that can't play says so, and a stopped download can pick up where it left off.":
        'إخفاء المعاينة يبقيها مخفية، والملف الذي لا يعمل يخبرك بذلك، والتنزيل الموقوف يكمل من حيث توقف.',
    'Player buttons that work':
        'أزرار المشغّل تعمل',
    'The video keeps playing while a menu is open, and full screen no longer closes a video from your library.':
        'يستمر الفيديو في العمل والقائمة مفتوحة، ولم يعد زر ملء الشاشة يغلق فيديو من مكتبتك.',
    'A steadier start':
        'بداية أثبت',
    'VidGrab no longer stops at its first screen when it opens.':
        'لم يعد VidGrab يتوقف عند شاشته الأولى عند فتحه.',
    'Updates that finish, and faster':
        'تحديثات تكتمل، وأسرع',
    'Updates inside VidGrab install again, and they download over several connections at once, so they arrive much sooner.':
        'التحديثات من داخل VidGrab تُثبَّت من جديد، وتُنزَّل عبر عدة اتصالات في وقت واحد، فتصل أسرع بكثير.',
    'Sign in to X once':
        'سجّل الدخول إلى X مرة واحدة',
    'Some X posts show only to people who are signed in. Settings > X account signs you in with your own account, and those posts open.':
        'بعض منشورات X لا تظهر إلا لمن سجّل الدخول. من الإعدادات ← حساب X تسجّل الدخول بحسابك، فتفتح هذه المنشورات.',
    'More file-host links work':
        'روابط أكثر من مواقع الملفات تعمل',
    'Newer LuluStream addresses open and download, and Loom previews play.':
        'عناوين LuluStream الأحدث تُفتح وتُنزَّل، ومعاينات Loom تعمل.',
    'A steadier library while downloading':
        'مكتبة أثبت أثناء التنزيل',
    'The library updates in place as downloads move on, without jumping back to the top.':
        'تتحدّث المكتبة في مكانها مع تقدّم التنزيلات، دون أن تقفز إلى الأعلى.',
    'Truer file sizes':
        'أحجام ملفات أدق',
    "The sizes in the Quality menu now come from the site's own server, for the exact files the download will fetch.":
        'الأحجام في قائمة الجودة تأتي الآن من خادم الموقع نفسه، للملفات نفسها التي سيجلبها التنزيل.',
}
