import ctypes
import sys

from vidgrab import EXE_NAME

if sys.platform == "win32":
    try:  # crisp text on high-DPI screens + own taskbar icon group
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{EXE_NAME}.App")
    except Exception:
        pass

from vidgrab.ui import run

if __name__ == "__main__":
    run()
