# إصلاح موقع من غير release

`%APPDATA%\VidGrabTest\plugins\` بيتقرأ قبل `import yt_dlp`، وyt-dlp بيحمّل أي باكدج اسمه
`yt_dlp_plugins` يلاقيه في المسار ده. والأهم: أي extractor جاي من البلجن بيتسجّل **قبل** النسخة
اللي جوّه التطبيق، فبيكسب (اتأكدت من ده: `tests/test_plugin_override.py`).

يعني لما موقع يتغيّر، الإصلاح بيبقى ملف واحد صغير في الفولدر ده + إعادة تشغيل التطبيق.

الفولدرات بتتعمل لوحدها أول مرة التطبيق يشتغل، فمحتاج بس تحط الملف في مكانه.

## الشكل

```
%APPDATA%\VidGrabTest\plugins\
└── yt_dlp_plugins\
    └── extractor\
        └── fix_abyss.py
```

## مثال: تغيير ترتيب عناوين Abyss

```python
# %APPDATA%\VidGrabTest\plugins\yt_dlp_plugins\extractor\fix_abyss.py
from vidgrab.extractors import AbyssIE as _Bundled


class AbyssIE(_Bundled):
    IE_NAME = "Abyss"
    _PLAYERS = ("https://abyssplayer.com/e/{id}", "https://mirror-new.example/e/{id}")
```

ده بيورّث كل حاجة من النسخة اللي جوّه التطبيق ويغيّر سطر واحد بس. لو الأسماء أو الصفحة اتغيّرت
أكتر من كده، تقدر تكتب `_real_extract` كامل من الأول في نفس الملف.

## ملاحظتين

- اسم الكلاس لازم يكون زي اسم الـextractor المدمج (`AbyssIE`, `StreamtapeIE`, `DoodStreamIE`,
  `LuluStreamIE`, `VidaraIE`) عشان يستبدله.
- بعد أي تعديل: اقفل التطبيق وافتحه من جديد (البلجنز بتتحمّل مرة واحدة عند بداية التشغيل).
