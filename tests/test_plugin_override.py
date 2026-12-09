"""A site fix dropped in the plugins folder must win over the copy bundled in the app.

That is the whole point of the plugin folder: when a host changes, one small file in
%APPDATA%\\VidGrab\\plugins fixes it on the next start, with no rebuild and no new release.
This runs in a subprocess because yt-dlp reads sys.path for plugins once, at import.
"""
import pathlib
import subprocess
import sys
import textwrap

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent

PLUGIN = '''\
from yt_dlp.extractor.common import InfoExtractor


class AbyssIE(InfoExtractor):
    IE_NAME = "Abyss"
    _VALID_URL = r"https?://abyss\\.to/\\?v=(?P<id>[\\w-]+)"

    def _real_extract(self, url):
        return {"id": "from-plugin", "title": "from-plugin"}
'''

SCRIPT = '''
import sys
sys.path.insert(0, {plugins!r})
sys.path.insert(0, {root!r})
import yt_dlp
from vidgrab import extractors

ydl = yt_dlp.YoutubeDL({{"quiet": True, "no_warnings": True}})
print("before:", ydl._ies["Abyss"].__module__)
extractors.register(ydl)
print("after:", ydl._ies["Abyss"].__module__)
'''


def test_plugin_wins_over_the_bundled_extractor(tmp_path):
    folder = tmp_path / "yt_dlp_plugins" / "extractor"
    folder.mkdir(parents=True)
    (folder / "fix_abyss.py").write_text(PLUGIN, encoding="utf-8")
    script = textwrap.dedent(SCRIPT).format(plugins=str(tmp_path), root=str(ROOT))
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=180)
    lines = [ln for ln in out.stdout.splitlines() if ln.startswith(("before:", "after:"))]
    assert out.returncode == 0, out.stderr[-2000:]
    assert lines == ["before: yt_dlp_plugins.extractor.fix_abyss",
                     "after: yt_dlp_plugins.extractor.fix_abyss"], (lines, out.stderr[-1500:])
