package app.vidgrab

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.Locale

/**
 * Interface language: English (the source) and Arabic, as on the desktop (vidgrab/i18n.py).
 *
 * The Arabic is written for Arabic readers, not translated word for word: short, plain Modern
 * Standard Arabic, the words people already see on their phones, and the same name for the same
 * button everywhere. English strings are the keys, so a missing one simply shows in English.
 *
 * The download engine gets the language with its settings, so its messages (under each title on
 * the board) come out in the same language.
 */
object I18n {
    /** "en" or "ar": the language in use. Compose state, so the whole screen redraws on a change. */
    var lang by mutableStateOf("en")
    val rtl: Boolean get() = lang == "ar"

    /** The setting is "" (follow the phone), "en" or "ar". */
    fun apply(setting: String) {
        lang = when (setting) {
            "en", "ar" -> setting
            else -> if (Locale.getDefault().language == "ar") "ar" else "en"
        }
    }

    fun tr(text: String, vararg fields: Pair<String, Any?>): String {
        var s = if (rtl) AR[text] ?: text else text
        for ((k, v) in fields) s = s.replace("{$k}", v.toString())
        return s
    }

    private val ARABIC = Regex("[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")

    /**
     * A line that mixes Arabic with English words or numbers ("MP4 1080p · الفيديو · 12 MB من 40 MB")
     * reads right to left in the Arabic interface, even when an English word comes first.
     */
    fun line(text: String): String {
        if (!rtl) return text
        // all English: a line that starts with a number ("128 kbps · 297 KB", "10 tips…") would
        // otherwise come out scrambled in the right-to-left layout
        if (!ARABIC.containsMatchIn(text)) return if (text.firstOrNull()?.isLetter() == false) "⁦$text⁩" else text
        // Each item of a "a · b · c" list keeps its own place: an English item is isolated as a
        // left-to-right run (so "320×240" stays as it is and a date's day doesn't join the name
        // before it), and the separators sit between right-to-left marks.
        val sep = if ("  ·  " in text) "  ·  " else " · "
        return "‏" + text.split(sep).joinToString("‏$sep‏") { part ->
            if (ARABIC.containsMatchIn(part)) part.replace("~", "‎~") else "⁦$part⁩"
        }
    }

    private val MONTHS_EN = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")
    private val MONTHS_AR = listOf("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس",
        "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")

    /** "20261130" -> "30 Nov 2026" / "30 نوفمبر 2026". */
    fun niceDate(d: String?): String = runCatching {
        val m = d!!.substring(4, 6).toInt() - 1
        "${d.substring(6, 8).toInt()} ${(if (rtl) MONTHS_AR else MONTHS_EN)[m]} ${d.substring(0, 4)}"
    }.getOrDefault("")

    /** 12345 -> "12K views" / "12 ألف مشاهدة". noun: "view" or "like". */
    fun count(n: Long, noun: String): String {
        if (n <= 0) return ""
        val units = if (rtl) listOf(1e9 to " مليار", 1e6 to " مليون", 1e3 to " ألف") else listOf(1e9 to "B", 1e6 to "M", 1e3 to "K")
        val word = if (rtl) (if (noun == "view") "مشاهدة" else "إعجاب") else noun + "s"
        for ((div, suf) in units) {
            if (n >= div) {
                val v = n / div
                val num = if (v < 10) "%.1f".format(Locale.US, v).trimEnd('0').trimEnd('.') else "%.0f".format(Locale.US, v)
                return "$num$suf $word"
            }
        }
        return if (rtl) "$n $word" else "$n $noun" + if (n != 1L) "s" else ""
    }

    private val AR = mapOf(
        // the home-screen widget and its glass window
        "Download the link you copied" to "نزّل الرابط الذي نسخته",
        "Copy a video link, then tap here" to "انسخ رابط فيديو، ثم اضغط هنا",
        "Reading the clipboard…" to "جارٍ قراءة الحافظة…",
        "No video link on the clipboard. Copy one, then tap again." to "لا يوجد رابط فيديو منسوخ. انسخ رابطًا، ثم اضغط مرة أخرى.",
        "Open VidGrab" to "فتح VidGrab",
        "Download started" to "بدأ التنزيل",
        // Audio lab
        "Audio lab" to "مختبر الصوت",
        "File" to "الملف",
        "Tool" to "الأداة",
        "Choose a file…" to "اختر ملفًا…",
        "Split" to "تقسيم",
        "Compress" to "ضغط",
        "Convert" to "تحويل",
        "Start" to "ابدأ",
        "Split into" to "قسّم إلى",
        "Level" to "المستوى",
        "Convert to" to "حوّل إلى",
        "Equal parts of the same format, cut without losing quality." to "أجزاء متساوية بنفس الصيغة، بدون فقد في الجودة.",
        "Smaller file at a lower quality. A file that is already small is not made bigger." to "ملف أصغر بجودة أقل. الملف الصغير أصلًا لا يكبر.",
        "The sound of the file, in the format you choose." to "صوت الملف بالصيغة التي تختارها.",
        "High" to "عالي",
        "Medium" to "متوسط",
        "Small" to "صغير",
        "Tiny" to "أصغر",
        "Cancelling…" to "جارٍ الإلغاء…",
        "Choose a file first." to "اختر ملفًا أولًا.",
        "Working…" to "جارٍ العمل…",
        "Cancelled." to "أُلغي.",
        "Something went wrong: {why}" to "حدث خطأ: {why}",
        "This file has no sound to work on." to "هذا الملف لا يحتوي على صوت.",
        "Reading the file…" to "جارٍ قراءة الملف…",
        "VidGrab couldn't read that file." to "لم يستطع VidGrab قراءة هذا الملف.",
        "An audio or video file from this phone." to "ملف صوت أو فيديو من هذا الهاتف.",
        "The download engine restarted. Try again." to "أُعيد تشغيل محرك التنزيل. حاول مرة أخرى.",
        "Done: {before} → {after} ({kbps} kbps). Saved to {dir}." to "تم: {before} ← {after} ({kbps} كيلوبت/ث). حُفظ في {dir}.",
        "Done: {n} files saved to {dir}." to "تم: حُفظ {n} ملفات في {dir}.",
        "Done: saved to {dir}." to "تم: حُفظ في {dir}.",
        "{n} of {total} files couldn't be saved" to "تعذّر حفظ {n} من {total} ملفات",
        "The original file is never changed. Results are saved to {dir}." to "الملف الأصلي لا يتغيّر أبدًا. النتائج تُحفظ في {dir}.",
        // ---- header, first run
        "Download" to "تنزيل",
        "Settings" to "الإعدادات",
        "Library" to "المكتبة",
        "Download engine updated" to "تم تحديث محرك التنزيل",
        "WELCOME TO VIDGRAB" to "أهلًا بك في VidGrab",
        "STEP {n} OF {total}" to "الخطوة {n} من {total}",
        "Where should your downloads go?" to "أين تريد حفظ التنزيلات؟",
        "Pick a folder once. You can change it any time in Settings." to
            "اختر المجلد مرة واحدة، ويمكنك تغييره متى شئت من الإعدادات.",
        "Choose another folder" to "اختيار مجلد آخر",
        "Use this folder" to "استخدام هذا المجلد",
        "Start downloading" to "ابدأ التنزيل",
        "Next" to "التالي",
        "Back" to "السابق",
        "Skip tips" to "تخطي النصائح",
        "Paste, then Download" to "الصق الرابط، ثم نزّل",
        "Copy a video link in your browser or an app, come back here, tap Paste, then Download. " +
            "You can also use Share → VidGrab straight from YouTube, TikTok or your browser." to
            "انسخ رابط الفيديو من المتصفح أو من أي تطبيق، ثم عُد إلى هنا واضغط «لصق» ثم «تنزيل». " +
            "ويمكنك أيضًا المشاركة مباشرةً إلى VidGrab من يوتيوب أو تيك توك أو المتصفح.",
        "A moment after you paste, VidGrab reads the link: the Quality list then shows the sizes " +
            "that video really has, with how big each file will be." to
            "بعد اللصق بلحظات يقرأ VidGrab الرابط، فتعرض قائمة «الجودة» الدقّات المتوفرة فعلًا " +
            "لهذا الفيديو مع حجم الملف لكل منها.",
        "Watch the board" to "تابِع قائمة التنزيلات",
        "Every download gets its own row on the board, with its progress. Downloads keep going " +
            "when you switch apps." to
            "لكل تنزيل سطر خاص في القائمة يُظهر مدى تقدّمه، ويستمر التنزيل حتى لو انتقلت إلى تطبيق آخر.",
        "When it says READY, use Play or Show in folder. If it says FAILED, the reason is written " +
            "under the title and Retry tries again." to
            "عندما تظهر «جاهز» اضغط «تشغيل» أو «عرض في المجلد». وإن ظهرت «تعذّر» فستجد السبب " +
            "تحت العنوان، واضغط «إعادة المحاولة» للمحاولة من جديد.",
        "Two more things" to "أمران أخيران",
        "For music, pick MP3 audio under the link before you tap Download: you get just the sound." to
            "للموسيقى: اختر «صوت MP3» أسفل الرابط قبل الضغط على «تنزيل»، فتحصل على الصوت وحده.",
        "If a video only plays when you're signed in, open Settings and import a cookies.txt " +
            "under “Cookies for signed-in videos”." to
            "إذا كان الفيديو لا يعمل إلا بعد تسجيل الدخول، فافتح الإعدادات واستورد ملف cookies.txt " +
            "من «تسجيل الدخول للفيديوهات الخاصة».",

        // ---- update card
        "VidGrab {v} is available" to "إصدار جديد من VidGrab متاح: {v}",
        "Not now" to "ليس الآن",
        "Update" to "تحديث",
        "Downloading {v}…" to "جارٍ تنزيل {v}…",
        "Ready to install {v}" to "الإصدار {v} جاهز للتثبيت",
        "Android will ask you to confirm the update." to "سيطلب منك أندرويد تأكيد التحديث.",
        "First allow VidGrab to install updates, then come back and tap Install." to
            "اسمح أولًا لـ VidGrab بتثبيت التحديثات، ثم عُد إلى هنا واضغط «تثبيت».",
        "Later" to "لاحقًا",
        "Install" to "تثبيت",
        "Update failed" to "تعذّر التحديث",
        "Close" to "إغلاق",
        "Couldn't reach GitHub: {e}" to "تعذّر الوصول إلى GitHub: {e}",
        "Download failed: {e}" to "تعذّر التنزيل: {e}",

        // ---- link card
        "LINK" to "الرابط",
        "FORMAT" to "الصيغة",
        "QUALITY" to "الجودة",
        "PLAYLIST" to "قائمة التشغيل",
        "Paste a video link (YouTube, TikTok, Facebook, X…)" to "الصق رابط فيديو (يوتيوب، تيك توك، فيسبوك، X…)",
        "Video link" to "رابط الفيديو",
        "Clear link" to "مسح الرابط",
        "Paste" to "لصق",
        "MP4 video" to "فيديو MP4",
        "MP3 audio" to "صوت MP3",
        "Quality" to "الجودة",
        "Best" to "الأفضل",
        "Whole playlist" to "القائمة كاملة",

        // ---- preview card
        "Reading the link…" to "جارٍ قراءة الرابط…",
        "Couldn't read this link" to "تعذّرت قراءة هذا الرابط",
        "You can still press Download to try anyway." to "يمكنك مع ذلك الضغط على «تنزيل» للمحاولة.",
        "Try again" to "حاول مجددًا",
        "LIVE" to "بث مباشر",
        "Play preview" to "تشغيل المعاينة",
        "Close preview" to "إغلاق المعاينة",
        "FILE NAME" to "اسم الملف",
        "File name" to "اسم الملف",
        "Named after the video" to "باسم الفيديو",
        "Clear file name" to "مسح اسم الملف",
        "playlist of {n}" to "قائمة تشغيل ({n})",
        "up to {q}" to "حتى {q}",
        "{n} fps" to "{n} إطار/ث",
        "audio {n} kbps" to "الصوت {n} kbps",
        "This video can't be previewed here ({code}). It can still be downloaded." to
            "لا يمكن معاينة هذا الفيديو هنا ({code})، لكن يمكنك تنزيله.",
        "Preview quality" to "جودة المعاينة",
        "Playback speed" to "سرعة التشغيل",
        "Full screen" to "ملء الشاشة",
        "Exit full screen" to "الخروج من ملء الشاشة",
        "Close player" to "إغلاق المشغّل",

        // ---- the board
        "Departures" to "التنزيلات",
        "Nothing downloading yet" to "لا توجد تنزيلات بعد",
        "Paste a link above and press Download. Each download gets a row here with its progress." to
            "الصق رابطًا في الأعلى ثم اضغط «تنزيل»، وسيظهر كل تنزيل هنا في سطر خاص مع مدى تقدّمه.",
        "Clear finished" to "مسح المنتهية",
        "{n} active" to "قيد التنزيل: {n}",
        "{n} paused" to "متوقفة: {n}",
        "{n} ready" to "جاهزة: {n}",
        "{n} failed" to "تعذّرت: {n}",
        "WAITING" to "في الانتظار",
        "DOWNLOADING" to "جارٍ التنزيل",
        "PROCESSING" to "جارٍ المعالجة",
        "SAVING" to "جارٍ الحفظ",
        "READY" to "جاهز",
        "FAILED" to "تعذّر",
        "PAUSED" to "متوقف",
        "CANCELLED" to "أُلغي",
        "Pause" to "إيقاف مؤقت",
        "Resume" to "استئناف",
        "Cancel" to "إلغاء",
        "Play" to "تشغيل",
        "Show in folder" to "عرض في المجلد",
        "Share" to "مشاركة",
        "Retry" to "إعادة المحاولة",
        "Download again" to "تنزيل مجددًا",
        "Open link" to "فتح الرابط",
        "Remove" to "إزالة",
        "That file was moved or deleted" to "نُقل هذا الملف أو حُذف",
        "Waiting…" to "في الانتظار…",
        "Paused at {p}%" to "متوقف عند {p}%",
        "Resuming…" to "جارٍ الاستئناف…",
        "Cancelled" to "تم الإلغاء",
        "Saving to {dir}…" to "جارٍ الحفظ في {dir}…",
        "No longer in {dir}: moved or deleted" to "لم يعد موجودًا في {dir}: نُقل أو حُذف",
        "Couldn't save the file: {e}" to "تعذّر حفظ الملف: {e}",
        "Nothing was saved" to "لم يُحفظ أي شيء",

        // ---- settings
        "Download folder" to "مجلد التنزيلات",
        "Where new videos and MP3s are saved: {dir}" to "حيث تُحفظ مقاطع الفيديو وملفات MP3 الجديدة: {dir}",
        "Reset" to "استعادة الافتراضي",
        "Change" to "تغيير",
        "Downloads at the same time" to "عدد التنزيلات في الوقت نفسه",
        "More is faster on a quick connection." to "العدد الأكبر أسرع إذا كان اتصالك سريعًا.",
        "Prefer H.264 video" to "تفضيل فيديو H.264",
        "Plays everywhere: phones, TVs, editors. Turn off to get 4K and other high resolutions " +
            "where only newer formats exist." to
            "يعمل في كل مكان: الهواتف والتلفزيونات وبرامج المونتاج. أوقفه للحصول على دقة 4K " +
            "والدقّات العالية المتوفرة بصيغ أحدث فقط.",
        "Add cover art to MP3s" to "إضافة صورة غلاف لملفات MP3",
        "Uses the video thumbnail, plus title and artist tags." to "تُستخدم صورة الفيديو المصغّرة، مع اسم المقطع والفنان.",
        "X account" to "حساب X",
        "Some X posts show only to people who are signed in. Sign in once with your own account; your password goes to X only." to
            "بعض منشورات X لا تظهر إلا لمن سجّل الدخول. سجّل الدخول مرة واحدة بحسابك؛ كلمة المرور تذهب إلى X فقط.",
        "Signed in" to "تم تسجيل الدخول",
        "Not signed in" to "لم يتم تسجيل الدخول",
        "Sign in…" to "تسجيل الدخول…",
        "Sign out" to "تسجيل الخروج",
        "Sign in to X" to "تسجيل الدخول إلى X",
        "Signed in to X ✓" to "تم تسجيل الدخول إلى X ✓",
        "X sign-in closed before it finished." to "أُغلق تسجيل الدخول إلى X قبل أن يكتمل.",
        "Signed out of X" to "تم تسجيل الخروج من X",
        "Cookies for signed-in videos" to "تسجيل الدخول للفيديوهات الخاصة",
        "For videos that need you to be signed in: import a cookies.txt exported from your browser." to
            "للفيديوهات التي تتطلب تسجيل الدخول: استورد ملف cookies.txt مُصدَّرًا من متصفحك.",
        "Using {name}" to "قيد الاستخدام: {name}",
        "Import" to "استيراد",
        "Appearance" to "المظهر",
        "Light" to "فاتح",
        "Dark" to "داكن",
        "System" to "حسب النظام",
        "Language / اللغة" to "اللغة / Language",
        "Automatic" to "تلقائي",
        "Updates" to "التحديثات",
        "VidGrab looks for a new version when it starts and asks before installing it." to
            "يبحث VidGrab عن إصدار جديد عند تشغيله، ويستأذنك قبل تثبيته.",
        "Checking…" to "جارٍ التحقق…",
        "Up to date ({v})" to "لديك أحدث إصدار ({v})",
        "{v} is available" to "الإصدار {v} متاح",
        "You have {v}" to "إصدارك الحالي {v}",
        "Check now" to "التحقق الآن",
        "Check for updates on start" to "البحث عن تحديثات عند التشغيل",
        "Download engine" to "محرك التنزيل",
        "yt-dlp: sites change often; a fresh engine keeps them working. It updates itself on start." to
            "yt-dlp: المواقع تتغير باستمرار، والمحرك المحدَّث يُبقيها تعمل. يُحدّث نفسه تلقائيًا عند التشغيل.",
        "Starting…" to "جارٍ البدء…",
        "Update now" to "تحديث الآن",
        "Updating…" to "جارٍ التحديث…",
        "Updated. Restarting the engine…" to "تم التحديث. جارٍ إعادة تشغيل المحرك…",
        "Already up to date" to "المحرك محدَّث بالفعل",
        "VidGrab {v} for Android" to "VidGrab {v} لأندرويد",
        "The download engine couldn't start: {e}" to "تعذّر تشغيل محرك التنزيل: {e}",
        "The download engine stopped (code {code})" to "توقف محرك التنزيل (الرمز {code})",
        "The download engine stopped" to "توقف محرك التنزيل",

        // ---- notification, share sheets
        "Downloads" to "التنزيلات",
        "Finished downloads" to "التنزيلات المكتملة",
        "Download finished" to "اكتمل التنزيل",
        "{n} downloads" to "تنزيلات: {n}",
        "{n} running" to "قيد التنزيل: {n}",
        "{n} waiting" to "في الانتظار: {n}",
        "Pause all" to "إيقاف الكل مؤقتًا",
        "Resume all" to "استئناف الكل",
        "Stop" to "إيقاف",
        "Stop all" to "إيقاف الكل",
        "Open with" to "فتح باستخدام",
        "Couldn't create {name} in the download folder" to "تعذّر إنشاء {name} في مجلد التنزيلات",
        "Couldn't save {name} to Downloads" to "تعذّر حفظ {name} في مجلد التنزيلات",
        "LIBRARY" to "المكتبة",
        "On disk" to "موجود",
        "File is gone" to "الملف مش موجود",
        "Downloading" to "بينزل",
        "Paused" to "موقوف",
        "Failed" to "فشل",
        "Delete" to "حذف",
        "Remove row" to "شيله من اللستة",
        "Search by name or site" to "دوّر بالاسم أو الموقع",
        "Clear search" to "مسح البحث",
        "Kind" to "النوع",
        "Everything" to "كل حاجة",
        "Video" to "فيديو",
        "Audio" to "صوت",
        "State" to "الحالة",
        "Any state" to "أي حالة",
        "Sort" to "الترتيب",
        "Newest first" to "الأحدث الأول",
        "Oldest first" to "الأقدم الأول",
        "Largest first" to "الأكبر الأول",
        "Name" to "الاسم",
        "Nothing here yet" to "مفيش حاجة هنا لسه",
        "Nothing matches" to "مفيش حاجة بالشكل ده",
        "Android didn't let VidGrab delete this file." to "أندرويد ما سابش VidGrab يمسح الملف ده.",
        "Download something and it will show up here." to "نزّل حاجة وهتلاقيها هنا.",
        "Change the search or the filters above." to "غيّر البحث أو الفلاتر اللي فوق.",
        "Delete this download?" to "تحذف التحميل ده؟",
        "The file is already gone. This only clears the row." to "الملف مش موجود خلاص. ده بيشيله من اللستة بس.",
        "The file will be deleted from this phone. This cannot be undone." to "الملف هيتحذف من التليفون. مش هتقدر ترجعه.",
        "{n} items" to "{n} عنصر",
        "{n} item" to "{n} عنصر",
        "{n} gone" to "{n} مش موجود",
    )
}

/** The text in the interface language; fields fill {name} placeholders. */
fun tr(text: String, vararg fields: Pair<String, Any?>): String = I18n.tr(text, *fields)
