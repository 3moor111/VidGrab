import ctypes
import sys

from vidgrab import EXE_NAME

if sys.platform == "win32":
    try:  # crisp text on high-DPI screens + own taskbar icon group
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{EXE_NAME}.App")
    except Exception:
        pass

# When the computer's DNS can't find a site (some providers block file hosts by name), ask
# DNS-over-HTTPS instead. Installed before anything opens a connection.
from vidgrab import dnsfix
dnsfix.install()

# The window is a web page drawn by WebView2 (vidgrab/webapp.py). Without WebView2 it falls back
# to the classic Tk window in vidgrab/ui.py, which stays complete for that case.
from vidgrab.webapp import run

if __name__ == "__main__":
    run()
