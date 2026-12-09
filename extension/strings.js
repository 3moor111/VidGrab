/* Every word the extension says, in both languages, in one place.

   The Arabic source string is the key: the page script and the popup were written in Arabic, so
   `T("تنزيل")` is the same string that used to be typed inline, and the English sits beside it.
   A key with no English, or with an empty one, is a test failure (tests/test_extension_i18n.py),
   not a blank label in the window.

   `{name}` fields are filled by the second argument: T("بلاي ليست فيها {n}", {n: 12}).

   Language resolution, in the order the person would expect:
     1. the override in the popup (chrome.storage.sync.language: "ar" or "en"),
     2. the app's own language (the desktop window's setting, read from the bridge),
     3. the browser's language (chrome.i18n.getUILanguage()).
   "auto" in storage means "no override", which is not the same as "not set": both mean the same
   thing here, so a fresh install and a reset behave alike. */
const VIDGRAB_STRINGS = {
  /* --- the on-video button (content.js) -------------------------------------------------- */
  "تنزيل الفيديو بـ VidGrab": "Download the video with VidGrab",
  "جيجا": "GB",
  "ميجا": "MB",
  "جرّب تاني": "Try again",
  "إخفاء الزرار على الفيديوهات": "Hide the button on videos",
  "اتقفل": "Turned off",
  "الزرار مش هيظهر تاني. ترجعه من أيقونة VidGrab في المتصفح.":
    "The button will not show again. Bring it back from the VidGrab icon in the browser.",
  "بدون عنوان": "No title",
  "بلاي ليست فيها {n}": "Playlist of {n}",
  "فيديو": "Video",
  "صوت": "Audio",
  "أفضل جودة": "Best quality",
  "المتاح: {list}": "Available: {list}",
  "تنزيل": "Download",
  "هينزل في VidGrab على جهازك.": "It downloads in VidGrab on your computer.",
  "بيضيف…": "Adding…",
  "اتضاف للتحميل ✓": "Added to downloads ✓",
  "هتلاقيه في VidGrab على طول.": "You'll find it in VidGrab right away.",
  "VidGrab مش بيرد. اتأكد إنه مفتوح.": "VidGrab isn't answering. Check that it's open.",
  "اربط المتصفح بـ VidGrab من أيقونة الإضافة الأول.":
    "Pair the browser with VidGrab from the extension icon first.",
  "مش قادر أضيف التحميل.": "Couldn't add the download.",
  "بيسأل VidGrab…": "Asking VidGrab…",
  "VidGrab مقفول": "VidGrab is closed",
  "افتح VidGrab على الجهاز وسيبه مفتوح، وبعدين جرّب تاني.":
    "Open VidGrab on your computer, leave it open, then try again.",
  "مش مربوط": "Not paired",
  "افتح أيقونة VidGrab في المتصفح واكتب كود الربط من إعدادات البرنامج.":
    "Open the VidGrab icon in the browser and type the pairing code from the app's settings.",
  "مش قادر أنزّل الفيديو ده": "Can't download this video",
  "الفيديو ده جاي من داخل الصفحة نفسها (blob) مش من لينك أنزّله منه. جرّب تنزّل من صفحة الموقع في VidGrab نفسه.":
    "This video comes from inside the page itself (blob), not from a link to download. Try the site's page in VidGrab itself.",
  "مش قادر أقرا الفيديو ده": "Can't read this video",
  "VidGrab مش عارف يستخرج الفيديو من الصفحة دي. جرّب لينك الصفحة في البرنامج نفسه.":
    "VidGrab can't extract the video from this page. Try the page's link in the app itself.",

  /* --- the popup ------------------------------------------------------------------------- */
  "نسخة تجريبية": "Test build",
  "افتح فيديو في تاب عادي، وبعدين اضغط أيقونة VidGrab.":
    "Open a video in a normal tab, then click the VidGrab icon.",
  "مفيش حاجة أنزّلها هنا": "Nothing to download here",
  "لو الصفحة فيها فيديو مشغّل، جرّب تشغّله الأول وبعدين اضغط الأيقونة تاني.":
    "If the page has a video player, start it, then click the icon again.",
  "افتح VidGrab على الجهاز، وسيبه مفتوح وانت بتستخدم المتصفح. البرنامج هو اللي بينزّل، مش المتصفح.":
    "Open VidGrab on your computer and leave it open while you browse. The app does the downloading, not the browser.",
  "دوّر عليه تاني": "Look for it again",
  "اربط المتصفح بـ VidGrab": "Pair the browser with VidGrab",
  "في VidGrab: الإعدادات ← إضافة المتصفح. هتلاقي كود من ٦ أرقام. اكتبه هنا مرة واحدة بس.":
    "In VidGrab: Settings → Browser extension. You'll find a six-digit code. Type it here once.",
  "ربط": "Pair",
  "الكود ٦ أرقام.": "The code is six digits.",
  "محاولات غلط كتير. استنى ٥ دقايق، أو اعمل كود جديد من VidGrab.":
    "Too many wrong tries. Wait 5 minutes, or make a new code in VidGrab.",
  "الكود غلط. اتأكد منه من VidGrab.": "Wrong code. Check it in VidGrab.",
  "مش قادر أربط. اتأكد إن VidGrab مفتوح وجرّب تاني.":
    "Couldn't pair. Check VidGrab is open and try again.",
  "هينزل الفيديو اللي في اللينك لوحده. البلاي ليست كلها من VidGrab نفسه.":
    "Only the video in the link downloads. The whole playlist comes from VidGrab itself.",
  "هينزل بـ VidGrab على {where}، مش هنا في المتصفح.":
    "It downloads with VidGrab on {where}, not here in the browser.",
  "جهازك": "your computer",
  "الجهاز": "the computer",
  "الجلسة اتلغت من VidGrab. اربط من جديد.": "The session ended in VidGrab. Pair again.",
  "طلبات كتير في وقت قصير. استنى دقيقة وجرّب.":
    "Too many requests in a short time. Wait a minute and try.",
  "مش قادر أضيف التحميل. اتأكد إن VidGrab لسه مفتوح.":
    "Couldn't add the download. Check VidGrab is still open.",
  "هتلاقيه في VidGrab على طول، والملف بينزل في فولدر التحميل بتاعك.":
    "You'll find it in VidGrab right away, and the file lands in your download folder.",
  "تمام": "Done",
  "لقيت الفيديو ده في الصفحة": "Found this video on the page",
  "VidGrab مش بيعرف الصفحة دي بنفسه، فاختار اللينك اللي فيه الفيديو:":
    "VidGrab doesn't recognise this page on its own, so pick the link with the video:",
  "جرّب": "Try",
  "بيدوّر على الفيديو…": "Looking for the video…",
  "الفيديو ده مش مدعوم، أو محتاج تسجيل دخول.": "This video isn't supported, or needs a sign-in.",
  "مش قادر أقرا الصفحة دي من هنا.": "Can't read this page from here.",
  "الصفحة دي بتمنع القراءة، أو مش صفحة ويب عادية.":
    "This page blocks reading, or isn't an ordinary web page.",
  "الفيديو في الصفحة دي بيتشغّل من مشغل مخفي (blob)، ومفيش لينك مباشر أنزّله منه.":
    "The video on this page plays from a hidden player (blob), with no direct link to download.",
  "مش لاقي فيديو في الصفحة دي.": "I can't find a video on this page.",
  "مش قادر أقرا التاب ده.": "Can't read this tab.",
  "الصفحة دي مش صفحة ويب عادية.": "This isn't an ordinary web page.",
  "VidGrab مش بيرد. اتأكد إنه لسه مفتوح.": "VidGrab isn't answering. Check that it's still open.",
  "VidGrab مشغول بفيديو تاني. استنى لحظة وجرّب.":
    "VidGrab is busy with another video. Wait a moment and try.",
  "بدوّر على VidGrab…": "Looking for VidGrab…",

  /* --- the popup's own chrome ------------------------------------------------------------ */
  "ربط تاني": "Pair again",
  "الزرار على الفيديوهات": "Button on videos",
  "اللغة": "Language",
  "تلقائي": "Automatic",
  "عربي": "Arabic",
  "English": "English",
};

const VIDGRAB_LANGS = ["ar", "en"];

/** The two languages the extension speaks, from whatever is known about each source. */
function vidgrabPickLanguage({ override, app, ui } = {}) {
  if (VIDGRAB_LANGS.includes(override)) return override;
  if (VIDGRAB_LANGS.includes(app)) return app;
  const browser = String(ui || "").toLowerCase();
  return browser.startsWith("ar") ? "ar" : "en";
}

/** The chosen language for this moment: the override, else the app, else the browser. */
async function vidgrabLanguage(appLang) {
  let override = "auto";
  try {
    override = (await chrome.storage.sync.get({ language: "auto" })).language;
  } catch (e) {
    override = "auto";
  }
  let ui = "";
  try {
    ui = chrome.i18n.getUILanguage();
  } catch (e) {
    ui = "";
  }
  return vidgrabPickLanguage({ override, app: appLang, ui });
}

/** One word, in the language this document is speaking right now.

    The Arabic is the key itself, so a row is either the English string or a {ar, en} pair; a
    key with no English shows its Arabic rather than an empty label. */
function vidgrabT(lang, text, fields) {
  const row = VIDGRAB_STRINGS[text];
  let out = typeof row === "string" ? (lang === "en" ? row : text)
    : row && row[lang] ? row[lang] : text;
  if (fields) for (const [k, v] of Object.entries(fields)) out = out.split(`{${k}}`).join(String(v));
  return out;
}

globalThis.VidGrabStrings = {
  table: VIDGRAB_STRINGS,
  langs: VIDGRAB_LANGS,
  pick: vidgrabPickLanguage,
  language: vidgrabLanguage,
  t: vidgrabT,
};
