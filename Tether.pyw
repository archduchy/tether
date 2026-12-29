"""Double-click launcher of the PC window (no console window). Problems go to data/app.log.
python Tether.pyw --selftest: the real window, hidden, with a view-only server on a spare port."""
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
CHECK = len(sys.argv) > 1 and sys.argv[1].startswith("--selftest")  # a check: nothing may pop up

try:
    if CHECK:
        from tether.selftest import main
    else:
        from tether.window import main
    sys.exit(main())
except Exception:
    if CHECK:
        raise
    try:
        (HERE / "data").mkdir(exist_ok=True)
        with open(HERE / "data" / "app.log", "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} [launcher]\n{traceback.format_exc()}")
        import ctypes
        try:
            from tether.about import NAME
        except Exception:
            NAME = "Tether"
        ctypes.windll.user32.MessageBoxW(None, f"{NAME} could not start.\n\nDetails: {HERE / 'data' / 'app.log'}",
                                         NAME, 0x10010)
    except Exception:
        pass
