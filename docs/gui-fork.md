# Desktop GUI fork

The application name is **f*ck_data_broker GUI**. Its GitHub repository is
<https://github.com/ramyabidi/f-ck_data_broker-GUI>.

The desktop interface is an independently developed GUI for the existing
`f*ck_data_brokers.py` project. It calls the original local Python services and
preserves the upstream project's licensing and attribution.

## Credits

### Original project

- Original author: Gary23W
- Repository: <https://github.com/gary23w/f-ck_data_brokers>
- Acknowledgment: Gary23W and the original project contributors

### GUI fork

- Creator: ramyabidi
- Maintainer: ramyabidi
- Project type: independent GUI fork with Windows 11-inspired Fluent styling

The GUI fork is not affiliated with or endorsed by Gary23W. The original project
and its command-line tools remain the upstream authors' work.

## Windows appearance

The GUI is implemented with Python's built-in Tkinter so it can invoke the
existing backend directly without adding a GUI runtime dependency. On Windows,
it applies a Fluent-inspired palette, Segoe UI typography, a custom app mark,
and supported Windows DWM title-bar, corner, and backdrop attributes. Unsupported
Windows versions and non-Windows platforms fall back to the regular Tk window.

Dark is the default theme. Choose **Dark**, **Light**, or **Use Windows system
setting** in **Settings → Appearance**. System appearance changes are polled
while the app is running.

The refreshed shell has grouped navigation, clearer page titles, a blue-accent
dark/light palette, color-coded dashboard metrics, responsive action grids, and
a collapsible live activity log. Data tables retain horizontal scrolling when
the window is narrow.

On Windows, recreate the README screenshots from the live application with:

```text
python -m fuck_data_brokers.gui_launcher --capture-screenshots docs/screenshots
```

This is not a WinUI 3 / Windows App SDK program. Tkinter does not provide WinUI
controls, Acrylic surfaces, NavigationView, or WinUI animations, and this fork
does not claim those native framework features. The native Windows styling is
an enhancement around the retained Tkinter interface.
