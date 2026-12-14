"""Launch the optional Tkinter interface with a clear missing-desktop-dependency message."""

import sys


def main():
    try:
        from .gui import main as launch
    except ImportError as problem:
        print('The desktop app needs a Python installation with Tkinter: ' + str(problem), file=sys.stderr)
        return 1
    try:
        return launch()
    except Exception as problem:
        try:
            import tkinter
        except ImportError:
            tkinter = None
        if tkinter is not None and isinstance(problem, tkinter.TclError):
            print('Could not open a desktop window: ' + str(problem), file=sys.stderr)
            return 1
        raise


if __name__ == '__main__':
    raise SystemExit(main())
