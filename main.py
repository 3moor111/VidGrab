import ctypes
import sys

if sys.platform == "win32":
    try:  # crisp text on high-DPI screens + own taskbar icon group
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VidGrab.App")
    except Exception:
        pass

from vidgrab.ui import run

if __name__ == "__main__":
    run()
