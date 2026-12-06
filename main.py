"""Yamibo Reader entry point."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from yamibo.config import Config, appdata_dir  # noqa: E402
from yamibo.ui import App  # noqa: E402
from yamibo import history  # noqa: E402


def main():
    if "--selftest-history" in sys.argv:
        app = App(Config())
        app.open_online("579638", "selftest", 0)

        def done():
            app.refresh_history()
            out = appdata_dir() / "selftest.txt"
            out.write_text(
                f"path={history._path()}\ncount={len(history.load())}\n",
                encoding="utf-8",
            )
            app.destroy()

        app.after(12000, done)
        app.mainloop()
        return

    app = App(Config())
    if "--smoke" in sys.argv:
        app.after(1500, app.destroy)
    app.mainloop()


if __name__ == "__main__":
    main()
