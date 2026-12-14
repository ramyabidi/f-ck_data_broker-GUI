"""A desktop interface for the existing f*ck_data_brokers services."""

import json
import os
import queue
import struct
import threading
import tkinter as tk
import webbrowser
import zlib
import binascii
from pathlib import Path
from tkinter import (
    filedialog, font as tkfont, messagebox as native_messagebox,
    simpledialog as native_simpledialog, ttk,
)

from . import addresses, commands, errors, inbound, laws, outbound, person, records, replies, tracker
from . import __version__, gui_config
from .gui_backend import Backend, OperationCancelled


FONT_CANDIDATES = ('Segoe UI Variable', 'Segoe UI')
THEME_LABELS = {
    'dark': 'Dark',
    'light': 'Light',
    'system': 'Use Windows system setting',
}
THEME_IDS = {label: theme for theme, label in THEME_LABELS.items()}
PALETTES = {
    'dark': {
        'mode': 'dark', 'bg': '#1b1b1b', 'canvas': '#1b1b1b', 'sidebar': '#151719',
        'panel': '#24272b', 'panel_alt': '#2d333b', 'field': '#202327',
        'hero': '#1e3146', 'text': '#f5f7fa', 'secondary': '#c9d1da', 'muted': '#a0a9b5',
        'accent': '#4aa3ff', 'accent_hover': '#72b7ff', 'accent_pressed': '#2878c7',
        'accent_text': '#071e36', 'selected': '#173a5f', 'hover': '#303943',
        'pressed': '#3a4653', 'border': '#3a424c', 'divider': '#323840',
        'focus': '#72b7ff', 'error': '#ff8792', 'success': '#73d99a',
        'warning': '#ffcb66', 'info': '#64bdff', 'disabled_bg': '#2c3035',
        'disabled_text': '#858e99', 'info_surface': '#1b344c',
        'success_surface': '#1f392b', 'warning_surface': '#43371f',
        'error_surface': '#46282d',
    },
    'light': {
        'mode': 'light', 'bg': '#f4f7fa', 'canvas': '#f4f7fa', 'sidebar': '#eef2f6',
        'panel': '#ffffff', 'panel_alt': '#eaf0f6', 'field': '#ffffff',
        'hero': '#e4f2ff', 'text': '#19212a', 'secondary': '#44505e', 'muted': '#647181',
        'accent': '#0067c0', 'accent_hover': '#005a9e', 'accent_pressed': '#004578',
        'accent_text': '#ffffff', 'selected': '#d9edff', 'hover': '#e5eef7',
        'pressed': '#d4e5f7', 'border': '#d6dee7', 'divider': '#dce4ec',
        'focus': '#0067c0', 'error': '#b42332', 'success': '#0f7a3d',
        'warning': '#8c5900', 'info': '#0067c0', 'disabled_bg': '#e9edf1',
        'disabled_text': '#7b8794', 'info_surface': '#e0f0ff',
        'success_surface': '#e5f5eb', 'warning_surface': '#fff3d6',
        'error_surface': '#ffeaec',
    },
}
SPACING = {'xs': 4, 'sm': 8, 'md': 12, 'lg': 16, 'xl': 24}
FONT_SIZES = {'caption': 10, 'body': 11, 'section': 15, 'title': 29}


class DialogDispatcher:
    """Keep the existing messagebox call sites while rendering theme-aware dialogs."""

    def __init__(self):
        self.app = None

    def _show(self, kind, title, message, **options):
        if self.app is None:
            method = native_messagebox.askyesno if kind == 'yesno' else getattr(
                native_messagebox, 'show' + kind)
            return method(title, message, **options)
        return self.app._show_dialog(kind, title, message, options.get('parent'))

    def showinfo(self, title, message, **options):
        return self._show('info', title, message, **options)

    def showwarning(self, title, message, **options):
        return self._show('warning', title, message, **options)

    def showerror(self, title, message, **options):
        return self._show('error', title, message, **options)

    def askyesno(self, title, message, **options):
        return self._show('yesno', title, message, **options)


class InputDialogDispatcher:
    def __init__(self):
        self.app = None

    def _ask(self, kind, title, prompt, **options):
        if self.app is None:
            return getattr(native_simpledialog, 'ask' + kind)(title, prompt, **options)
        return self.app._show_input_dialog(kind, title, prompt, options)

    def askstring(self, title, prompt, **options):
        return self._ask('string', title, prompt, **options)

    def askinteger(self, title, prompt, **options):
        return self._ask('integer', title, prompt, **options)


messagebox = DialogDispatcher()
simpledialog = InputDialogDispatcher()


class ScrollableFrame(ttk.Frame):
    def __init__(self, parent, background):
        ttk.Frame.__init__(self, parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, background=background)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.content = ttk.Frame(self.canvas)
        self.window = self.canvas.create_window((0, 0), window=self.content, anchor='nw')
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.content.bind('<Configure>', self._changed)
        self.canvas.bind('<Configure>', self._width)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.scrollbar.pack(side='right', fill='y')
        self.canvas.bind_all('<MouseWheel>', self._wheel)

    def _changed(self, _event):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _width(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)

    def _wheel(self, event):
        if self.winfo_exists():
            self.canvas.yview_scroll(int(-event.delta / 120), 'units')


class DesktopApp:
    NAV = (
        ('Dashboard', 'Overview'),
        ('Brokers', 'Broker directory'),
        ('Requests', 'Requests & activity'),
        ('Personas', 'Persona browser'),
        ('Tools', 'Other tools'),
        ('Settings', 'Settings'),
        ('About', 'About this app'),
    )
    NAV_SECTIONS = (
        ('WORKSPACE', ('Dashboard', 'Brokers', 'Requests')),
        ('TOOLS', ('Personas', 'Tools')),
        ('APP', ('Settings', 'About')),
    )
    PAGE_SUBTITLES = {
        'Dashboard': 'Your opt-out workflow at a glance',
        'Brokers': 'Find companies, review details and choose your next action.',
        'Requests': 'Review local drafts, sent requests and reply history.',
        'Personas': 'Browse read-only research sessions.',
        'Tools': 'Platform directory and other privacy utilities.',
        'Settings': 'Appearance, profile and connection configuration.',
        'About': 'Project background and development credits.',
    }

    def __init__(self, root, screenshot_dir=None):
        self.root = root
        self.screenshot_dir = screenshot_dir
        self.backend = Backend()
        self.font_family = self._choose_font()
        self.events = queue.Queue()
        self.busy = False
        self.cancel_event = None
        self.cancel_button = None
        self.current_page = 'Dashboard'
        self.tree = None
        self.detail = None
        self.page_body = None
        self.log_box = None
        self.nav_buttons = {}
        self.nav_indicators = {}
        self.nav_icons = {}
        self.tables = []
        self._activity_expanded = False
        self.profile_vars = {}
        self.connection_vars = {}
        self.activity = []
        self.selected_broker = None
        self.selected_request = None
        try:
            self.settings = gui_config.load()
        except ValueError as problem:
            self.settings = dict(gui_config.DEFAULTS)
            self._config_error = str(problem)
        else:
            self._config_error = ''
        messagebox.app = self
        simpledialog.app = self
        self.root.bind('<Destroy>', self._release_dialog_dispatcher, add=True)
        gui_config.apply_environment(self.settings)
        self._load_activity()
        self._build()
        self._native_backdrop = self._apply_native_window_style()
        self.root.bind('<Map>', self._on_root_map, add='+')
        if self._config_error:
            messagebox.showwarning('Settings could not be loaded', self._config_error, parent=self.root)
        self._poll()
        self._watch_system_theme()
        self.show_page('Dashboard')
        if self.screenshot_dir:
            self.root.after(800, self._capture_screenshots)

    def _choose_font(self):
        available = set(tkfont.families(self.root))
        return next((family for family in FONT_CANDIDATES if family in available), 'TkDefaultFont')

    def _capture_screenshots(self):
        if os.name != 'nt':
            self.root.destroy()
            return
        output = Path(self.screenshot_dir)
        output.mkdir(parents=True, exist_ok=True)
        pages = ('Dashboard', 'Settings')
        captures = iter(pages)

        def capture_next():
            try:
                page = next(captures)
            except StopIteration:
                self.root.destroy()
                return
            self.show_page(page)
            self.root.lift()
            self.root.attributes('-topmost', True)
            self.root.update_idletasks()
            self.root.after(350, lambda: capture_page(page))

        def capture_page(page):
            filename = 'dashboard.png' if page == 'Dashboard' else 'settings.png'
            try:
                if page == 'Settings':
                    demo_profile = {
                        'name': 'Alex Morgan',
                        'email': 'alex.morgan@example.com',
                        'email2': '',
                        'alias_domain': '',
                        'city': '',
                        'region': '',
                        'country': '',
                    }
                    for key, value in demo_profile.items():
                        if key in self.profile_vars:
                            self.profile_vars[key].set(value)
                    if hasattr(self, 'profile_place'):
                        self.profile_place.set('')
                    self.root.update_idletasks()
                self._capture_window_png(output / filename)
            finally:
                self.root.attributes('-topmost', False)
                self.root.after(100, capture_next)

        capture_next()

    def _capture_window_png(self, path):
        if os.name != 'nt':
            return
        import ctypes
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [('left', wintypes.LONG), ('top', wintypes.LONG),
                        ('right', wintypes.LONG), ('bottom', wintypes.LONG)]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG),
                        ('biHeight', wintypes.LONG), ('biPlanes', wintypes.WORD),
                        ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                        ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                        ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD),
                        ('biClrImportant', wintypes.DWORD)]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wintypes.DWORD * 3)]

        frame = self.root.tk.call('wm', 'frame', self.root._w)
        hwnd = wintypes.HWND(int(str(frame), 0))
        rect = RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        screen_dc = ctypes.windll.user32.GetDC(0)
        memory_dc = ctypes.windll.gdi32.CreateCompatibleDC(screen_dc)
        bitmap = ctypes.windll.gdi32.CreateCompatibleBitmap(screen_dc, width, height)
        old_bitmap = ctypes.windll.gdi32.SelectObject(memory_dc, bitmap)
        ctypes.windll.user32.PrintWindow(hwnd, memory_dc, 0)

        bmi = BITMAPINFO()
        ctypes.memset(ctypes.byref(bmi), 0, ctypes.sizeof(bmi))
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        buffer = (ctypes.c_ubyte * (width * height * 4))()
        ctypes.windll.gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer,
                                      ctypes.byref(bmi), 0)

        def png_chunk(kind, data):
            return (struct.pack('>I', len(data)) + kind + data +
                    struct.pack('>I', binascii.crc32(kind + data) & 0xffffffff))

        raw = bytearray()
        row_size = width * 4
        for y in range(height):
            raw.append(0)
            row = bytes(buffer[y * row_size:(y + 1) * row_size])
            raw.extend(b''.join(
                bytes((row[x + 2], row[x + 1], row[x]))
                for x in range(0, row_size, 4)
            ))
        png = (b'\x89PNG\r\n\x1a\n' +
               png_chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) +
               png_chunk(b'IDAT', zlib.compress(bytes(raw), 9)) +
               png_chunk(b'IEND', b''))
        path.write_bytes(png)

        ctypes.windll.gdi32.SelectObject(memory_dc, old_bitmap)
        ctypes.windll.gdi32.DeleteObject(bitmap)
        ctypes.windll.gdi32.DeleteDC(memory_dc)
        ctypes.windll.user32.ReleaseDC(0, screen_dc)

    def _release_dialog_dispatcher(self, event):
        if event.widget is self.root and messagebox.app is self:
            messagebox.app = None
            simpledialog.app = None

    def _load_activity(self):
        try:
            saved = json.loads(gui_config.settings_path().read_text(encoding='utf-8'))
            rows = saved.get('activity', [])
            if isinstance(rows, list):
                self.activity = [row for row in rows if isinstance(row, dict) and
                                 set(row) >= {'at', 'action', 'status'}][:100]
        except (OSError, UnicodeDecodeError, ValueError, AttributeError):
            self.activity = []

    def _save_preferences(self):
        saved = gui_config.save(self.settings)
        self.settings = saved
        gui_config.apply_environment(saved)
        file = gui_config.settings_path()
        try:
            data = json.loads(file.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError, ValueError):
            data = {}
        data['activity'] = self.activity[:100]
        temporary = file.with_suffix('.tmp')
        try:
            temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, file)
        except OSError as problem:
            messagebox.showerror('Could not save activity history', str(problem), parent=self.root)

    def _build(self):
        self.root.title('f*ck_data_broker GUI')
        self.root.geometry('1240x820')
        self.root.minsize(860, 600)
        self._set_app_icon()
        self._style()
        self.shell = ttk.Frame(self.root, style='App.TFrame')
        self.shell.pack(fill='both', expand=True)
        self.sidebar = ttk.Frame(self.shell, style='Sidebar.TFrame', width=232)
        self.sidebar.pack(side='left', fill='y')
        self.sidebar.pack_propagate(False)
        brand = ttk.Frame(self.sidebar, style='Sidebar.TFrame')
        brand.pack(fill='x', padx=SPACING['lg'], pady=(24, 26))
        self.logo_mark = self._logo(brand, 42)
        self.logo_mark.pack(side='left', padx=(0, 12))
        brand_text = ttk.Frame(brand, style='Sidebar.TFrame')
        brand_text.pack(side='left', anchor='center')
        ttk.Label(brand_text, text='F*CK', style='Brand.TLabel').pack(anchor='w')
        ttk.Label(brand_text, text='DATA BROKER GUI', style='BrandSub.TLabel').pack(anchor='w', pady=(2, 0))
        labels = dict(self.NAV)
        for group, pages in self.NAV_SECTIONS:
            ttk.Label(self.sidebar, text=group, style='NavGroup.TLabel').pack(
                anchor='w', padx=24, pady=(10, 6))
            for key in pages:
                row = ttk.Frame(self.sidebar, style='Sidebar.TFrame')
                row.pack(fill='x', padx=10, pady=2)
                indicator = tk.Canvas(row, width=4, height=38, highlightthickness=0,
                                      background=self.palette()['sidebar'])
                indicator.pack(side='left', padx=(0, 5))
                icon = tk.Canvas(row, width=20, height=20, highlightthickness=0,
                                 background=self.palette()['sidebar'])
                icon.pack(side='left', padx=(0, 9))
                button = ttk.Button(row, text=labels[key], style='Nav.TButton',
                                    command=lambda page=key: self.show_page(page))
                button.pack(side='left', fill='x', expand=True)
                self.nav_buttons[key] = button
                self.nav_indicators[key] = indicator
                self.nav_icons[key] = icon
        ttk.Separator(self.sidebar, style='Sidebar.TSeparator').pack(
            fill='x', padx=SPACING['lg'], pady=(SPACING['lg'], 10))
        self.sidebar_status = ttk.Label(self.sidebar, text='●  LOCAL DATA',
                                        style='SidebarStatus.TLabel', wraplength=190)
        self.sidebar_status.pack(side='bottom', anchor='w', padx=22, pady=18)

        self.main = ttk.Frame(self.shell, style='App.TFrame')
        self.main.pack(side='left', fill='both', expand=True)
        self.header = ttk.Frame(self.main, style='App.TFrame')
        self.header.pack(fill='x', padx=30, pady=(24, 18))
        title_stack = ttk.Frame(self.header, style='App.TFrame')
        title_stack.pack(side='left', fill='x', expand=True)
        ttk.Label(title_stack, text='F*CK_DATA_BROKER GUI  /  PRIVACY WORKSPACE',
                  style='Eyebrow.TLabel').pack(anchor='w')
        self.page_title = ttk.Label(title_stack, text='', style='Title.TLabel')
        self.page_title.pack(anchor='w', pady=(2, 0))
        self.page_subtitle = ttk.Label(title_stack, text='', style='PageSubtitle.TLabel')
        self.page_subtitle.pack(anchor='w', pady=(3, 0))
        self.status_label = ttk.Label(self.header, text='Ready', style='Status.TLabel')
        self.status_label.pack(side='right', padx=(14, 0))
        self.progress = ttk.Progressbar(self.header, mode='indeterminate', length=130)
        self.progress.pack(side='right', padx=8)
        self.progress.pack_forget()
        self.cancel_button = ttk.Button(self.header, text='Cancel safely', command=self._cancel, state='disabled')
        self.cancel_button.pack(side='right')
        self.cancel_button.pack_forget()

        self.body_scroll = ScrollableFrame(self.main, self.palette()['canvas'])
        self.body_scroll.pack(fill='both', expand=True, padx=24, pady=(0, 10))
        self.page_body = self.body_scroll.content
        self.activity_frame = ttk.Frame(self.main, style='Activity.TFrame')
        self.activity_frame.pack(fill='x', padx=24, pady=(0, 12))
        activity_header = ttk.Frame(self.activity_frame, style='ActivityHeader.TFrame')
        activity_header.pack(fill='x')
        ttk.Label(activity_header, text='RECENT ACTIVITY', style='ActivityHeading.TLabel').pack(
            side='left', padx=14, pady=9)
        self.activity_toggle = ttk.Button(activity_header, text='Show activity',
                                          style='ActivityToggle.TButton',
                                          command=self._toggle_activity)
        self.activity_toggle.pack(side='right', padx=8, pady=3)
        self.log_box = tk.Text(self.activity_frame, height=4, wrap='word', borderwidth=0, relief='flat',
                               font=(self.font_family, FONT_SIZES['body']), padx=14, pady=8, state='disabled')
        self._style()
        self._set_activity_expanded(False)
        self._draw_log()

    def _logo(self, parent, size):
        colors = self.palette()
        mark = tk.Canvas(parent, width=size, height=size, highlightthickness=0,
                         background=colors['sidebar'])
        pad = max(1, size // 14)
        mark.create_rectangle(pad, pad, size - pad, size - pad,
                              fill=colors['accent'], outline='', tags='logo-mark')
        mark.create_text(size * 0.46, size * 0.5, text='F', fill=colors['accent_text'],
                         font=(self.font_family, max(14, size // 2), 'bold'), tags='logo-contrast')
        star_x, star_y = size * 0.76, size * 0.26
        outer, inner = size * 0.12, size * 0.045
        mark.create_polygon(star_x, star_y - outer, star_x + inner, star_y - inner,
                            star_x + outer, star_y, star_x + inner, star_y + inner,
                            star_x, star_y + outer, star_x - inner, star_y + inner,
                            star_x - outer, star_y, star_x - inner, star_y - inner,
                            fill=colors['accent_text'], outline='', tags='logo-contrast')
        return mark

    def _draw_nav_icon(self, canvas, name, selected=False):
        canvas.delete('all')
        color = self.palette()['accent'] if selected else self.palette()['muted']
        line = {'fill': color, 'width': 1.6, 'capstyle': 'round', 'joinstyle': 'round'}
        if name == 'Dashboard':
            for x, y in ((3, 3), (11, 3), (3, 11), (11, 11)):
                canvas.create_rectangle(x, y, x + 5, y + 5, outline=color, width=1.5)
        elif name == 'Brokers':
            canvas.create_oval(6, 3, 12, 9, outline=color, width=1.5)
            canvas.create_arc(2, 8, 15, 20, start=25, extent=130, style='arc',
                              outline=color, width=1.6)
            canvas.create_oval(13, 5, 17, 9, outline=color, width=1.3)
            canvas.create_arc(10, 9, 20, 19, start=20, extent=120, style='arc',
                              outline=color, width=1.6)
        elif name == 'Requests':
            canvas.create_rectangle(4, 2, 16, 18, outline=color, width=1.5)
            for y, right in ((7, 13), (11, 14), (15, 11)):
                canvas.create_line(7, y, right, y, **line)
        elif name == 'Personas':
            canvas.create_oval(7, 2, 13, 8, outline=color, width=1.5)
            canvas.create_arc(3, 7, 17, 20, start=0, extent=180, style='arc',
                              outline=color, width=1.6)
        elif name == 'Tools':
            for y, knob in ((5, 8), (10, 13), (15, 6)):
                canvas.create_line(3, y, 17, y, **line)
                canvas.create_oval(knob - 1.5, y - 1.5, knob + 1.5, y + 1.5,
                                   fill=self.palette()['sidebar'], outline=color, width=1.3)
        elif name == 'Settings':
            canvas.create_oval(5, 5, 15, 15, outline=color, width=1.5)
            canvas.create_oval(8, 8, 12, 12, outline=color, width=1.3)
            for x1, y1, x2, y2 in ((10, 1, 10, 4), (10, 16, 10, 19),
                                   (1, 10, 4, 10), (16, 10, 19, 10),
                                   (3.5, 3.5, 5.5, 5.5), (14.5, 14.5, 16.5, 16.5),
                                   (14.5, 5.5, 16.5, 3.5), (3.5, 16.5, 5.5, 14.5)):
                canvas.create_line(x1, y1, x2, y2, **line)
        else:
            canvas.create_oval(3, 3, 17, 17, outline=color, width=1.5)
            canvas.create_line(10, 8, 10, 14, **line)
            canvas.create_oval(9.3, 5, 10.7, 6.4, fill=color, outline=color)

    def _set_app_icon(self):
        colors = self.palette()
        icon = tk.PhotoImage(width=32, height=32)
        icon.put(colors['accent'], to=(0, 0, 32, 32))
        icon.put(colors['accent_text'], to=(8, 6, 12, 26))
        icon.put(colors['accent_text'], to=(8, 6, 24, 10))
        icon.put(colors['accent_text'], to=(8, 14, 21, 18))
        icon.put(colors['accent_hover'], to=(22, 21, 27, 26))
        self._app_icon = icon
        self.root.iconphoto(True, icon)

    def _apply_native_window_style(self, window=None, backdrop_type=2):
        if os.name != 'nt':
            return False
        try:
            import ctypes
            from ctypes import wintypes

            dwmapi = ctypes.WinDLL('dwmapi')
            dwmapi.DwmSetWindowAttribute.argtypes = (
                wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
            dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
            target = window or self.root
            frame = target.tk.call('wm', 'frame', target._w)
            hwnd = wintypes.HWND(int(str(frame), 0))
            dark = ctypes.c_int(1 if self.palette()['mode'] == 'dark' else 0)
            corner = ctypes.c_int(2)
            backdrop = ctypes.c_int(backdrop_type)

            def set_attribute(attribute, value):
                return dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0

            set_attribute(19, dark)
            set_attribute(20, dark)
            set_attribute(33, corner)

            def colorref(value):
                red, green, blue = (int(value[offset:offset + 2], 16) for offset in (1, 3, 5))
                return ctypes.c_int(red | (green << 8) | (blue << 16))

            set_attribute(34, colorref(self.palette()['border']))
            set_attribute(35, colorref(self.palette()['bg']))
            set_attribute(36, colorref(self.palette()['text']))
            user32 = ctypes.WinDLL('user32')
            user32.SetWindowPos.argtypes = (
                wintypes.HWND, wintypes.HWND, wintypes.INT, wintypes.INT,
                wintypes.INT, wintypes.INT, wintypes.UINT)
            user32.SetWindowPos.restype = wintypes.BOOL
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0027)
            return set_attribute(38, backdrop)
        except (AttributeError, OSError, tk.TclError):
            return False

    def _on_root_map(self, event):
        if event.widget is self.root:
            self._native_backdrop = self._apply_native_window_style()

    def _watch_system_theme(self):
        if self.settings.get('theme') == 'system':
            effective = self.palette()['mode']
            if effective != getattr(self, '_active_theme', None):
                draft = self._capture_settings_draft()
                self._style()
                if self.page_body is not None:
                    self.show_page(self.current_page)
                    self._restore_settings_draft(draft)
                self._set_app_icon()
                self._apply_native_window_style()
            self._active_theme = effective
        self.root.after(1800, self._watch_system_theme)

    def _capture_settings_draft(self):
        if self.current_page != 'Settings' or not hasattr(self, 'theme_var'):
            return None
        return {
            'theme': self.theme_var.get(),
            'profile': {key: value.get() for key, value in self.profile_vars.items()},
            'connection': {key: value.get() for key, value in self.connection_vars.items()},
            'reply_only': self.profile_reply_only.get(),
            'place': self.profile_place.get(),
            'smtp_ssl': self.smtp_ssl_var.get(),
        }

    def _restore_settings_draft(self, draft):
        if draft is None or self.current_page != 'Settings':
            return
        self.theme_var.set(draft['theme'])
        for key, value in draft['profile'].items():
            if key in self.profile_vars:
                self.profile_vars[key].set(value)
        for key, value in draft['connection'].items():
            if key in self.connection_vars:
                self.connection_vars[key].set(value)
        self.profile_reply_only.set(draft['reply_only'])
        self.profile_place.set(draft['place'])
        self.smtp_ssl_var.set(draft['smtp_ssl'])

    def palette(self):
        theme = getattr(self, 'settings', {}).get('theme', 'system')
        if theme == 'system':
            theme = gui_config.system_theme()
        colors = dict(PALETTES[theme])
        colors.update({'page': colors['bg'], 'surface': colors['panel'],
                       'surface_secondary': colors['panel_alt']})
        return colors

    def _style(self):
        colors = self.palette()
        self._active_theme = colors['mode']
        style = ttk.Style(self.root)
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass
        self.root.configure(background=colors['bg'])
        self._restyle_text_widgets(self.root, colors)
        style.configure('.', font=(self.font_family, FONT_SIZES['body']),
                        background=colors['bg'], foreground=colors['text'])
        style.configure('App.TFrame', background=colors['bg'])
        style.configure('Sidebar.TFrame', background=colors['sidebar'])
        style.configure('Activity.TFrame', background=colors['panel'], relief='solid',
                        borderwidth=1, bordercolor=colors['border'])
        style.configure('ActivityHeader.TFrame', background=colors['panel_alt'])
        style.configure('Hero.TFrame', background=colors['hero'], relief='solid',
                        borderwidth=1, bordercolor=colors['border'])
        style.configure('HeroContent.TFrame', background=colors['hero'])
        style.configure('Sidebar.TSeparator', background=colors['divider'])
        style.configure('NavGroup.TLabel', background=colors['sidebar'], foreground=colors['muted'],
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('Brand.TLabel', background=colors['sidebar'], foreground=colors['text'],
                        font=(self.font_family, 17, 'bold'))
        style.configure('BrandSub.TLabel', background=colors['sidebar'], foreground=colors['accent'],
                        font=(self.font_family, 9, 'bold'))
        style.configure('SidebarStatus.TLabel', background=colors['sidebar'],
                        foreground=colors['success'], font=(self.font_family, 9, 'bold'))
        style.configure('Title.TLabel', background=colors['bg'], foreground=colors['text'],
                        font=(self.font_family, FONT_SIZES['title'], 'bold'))
        style.configure('PageSubtitle.TLabel', background=colors['bg'], foreground=colors['secondary'],
                        font=(self.font_family, FONT_SIZES['body']))
        style.configure('Eyebrow.TLabel', background=colors['bg'], foreground=colors['muted'],
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('Section.TLabel', background=colors['panel'], foreground=colors['muted'],
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('Muted.TLabel', background=colors['sidebar'], foreground=colors['muted'])
        style.configure('Status.TLabel', background=colors['panel_alt'], foreground=colors['muted'],
                        padding=(10, 6), font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('StatusInfo.TLabel', background=colors['info_surface'], foreground=colors['info'],
                        padding=(10, 6), font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('StatusSuccess.TLabel', background=colors['success_surface'], foreground=colors['success'],
                        padding=(10, 6), font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('StatusWarning.TLabel', background=colors['warning_surface'], foreground=colors['warning'],
                        padding=(10, 6), font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('StatusError.TLabel', background=colors['error_surface'], foreground=colors['error'],
                        padding=(10, 6), font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('HeroEyebrow.TLabel', background=colors['hero'], foreground=colors['accent'],
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('HeroTitle.TLabel', background=colors['hero'], foreground=colors['text'],
                        font=(self.font_family, 23, 'bold'))
        style.configure('HeroBody.TLabel', background=colors['hero'], foreground=colors['secondary'],
                        font=(self.font_family, FONT_SIZES['body']))
        style.configure('HeroStatus.TLabel', background=colors['success_surface'],
                        foreground=colors['success'], padding=(9, 5),
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('ActivityHeading.TLabel', background=colors['panel_alt'],
                        foreground=colors['accent'], font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.configure('ActivityToggle.TButton', background=colors['panel_alt'], foreground=colors['text'],
                        borderwidth=0, focuscolor=colors['focus'], padding=(10, 5),
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'))
        style.map('ActivityToggle.TButton',
                  background=[('pressed', colors['pressed']), ('active', colors['hover'])],
                  foreground=[('disabled', colors['disabled_text'])])
        style.configure('Description.TLabel', background=colors['bg'], foreground=colors['secondary'])
        style.configure('Card.TLabel', background=colors['panel'], foreground=colors['text'])
        style.configure('CardMuted.TLabel', background=colors['panel'], foreground=colors['muted'])
        style.configure('CardHeading.TLabel', background=colors['panel'], foreground=colors['text'],
                        font=(self.font_family, FONT_SIZES['title'], 'bold'))
        for tone in ('accent', 'info', 'success', 'warning', 'error'):
            style.configure('CardValue.{}.TLabel'.format(tone), background=colors['panel'],
                            foreground=colors[tone], font=(self.font_family, 21, 'bold'))
        style.configure('CardLink.TLabel', background=colors['panel'], foreground=colors['accent'],
                        font=(self.font_family, FONT_SIZES['body']))
        style.map('CardLink.TLabel', foreground=[('active', colors['accent_hover'])])
        style.configure('Nav.TButton', background=colors['sidebar'], foreground=colors['text'],
                        anchor='w', borderwidth=0, focusthickness=2, focuscolor=colors['focus'],
                        padding=(10, 7), font=(self.font_family, FONT_SIZES['body']))
        style.map('Nav.TButton', background=[('active', colors['hover'])],
                  foreground=[('active', colors['text'])])
        style.configure('NavSelected.TButton', background=colors['selected'], foreground=colors['accent'],
                        anchor='w', borderwidth=0, focusthickness=2, focuscolor=colors['focus'],
                        padding=(10, 7),
                        font=(self.font_family, FONT_SIZES['body'], 'bold'))
        style.map('NavSelected.TButton',
                  background=[('pressed', colors['pressed']), ('active', colors['selected'])],
                  foreground=[('active', colors['accent'])])
        style.configure('TButton', background=colors['panel'], foreground=colors['text'],
                        padding=(12, 7), bordercolor=colors['border'], relief='flat',
                        focuscolor=colors['focus'], lightcolor=colors['border'],
                        darkcolor=colors['border'], font=(self.font_family, FONT_SIZES['body']))
        style.map('TButton',
                  background=[('disabled', colors['disabled_bg']), ('pressed', colors['pressed']),
                              ('active', colors['hover'])],
                  foreground=[('disabled', colors['disabled_text'])],
                  bordercolor=[('focus', colors['focus']), ('pressed', colors['accent_pressed'])])
        style.configure('Primary.TButton', background=colors['accent'], foreground=colors['accent_text'],
                        font=(self.font_family, FONT_SIZES['body'], 'bold'), padding=(14, 7),
                        bordercolor=colors['accent'], focuscolor=colors['focus'])
        style.map('Primary.TButton',
                  background=[('disabled', colors['disabled_bg']), ('pressed', colors['accent_pressed']),
                              ('active', colors['accent_hover'])],
                  foreground=[('disabled', colors['disabled_text'])],
                  bordercolor=[('focus', colors['focus'])])
        style.configure('Destructive.TButton', background=colors['panel'], foreground=colors['error'],
                        bordercolor=colors['border'], focuscolor=colors['focus'],
                        padding=(12, 7), font=(self.font_family, FONT_SIZES['body']))
        style.map('Destructive.TButton',
                  background=[('disabled', colors['disabled_bg']), ('pressed', colors['error']),
                              ('active', colors['hover'])],
                  foreground=[('disabled', colors['disabled_text']), ('pressed', colors['accent_text'])],
                  bordercolor=[('focus', colors['focus'])])
        style.configure('TLabel', background=colors['bg'], foreground=colors['text'])
        style.configure('Card.TFrame', background=colors['panel'], relief='solid',
                        borderwidth=1, bordercolor=colors['border'])
        style.configure('CardContent.TFrame', background=colors['panel'])
        style.configure('Dialog.TFrame', background=colors['panel'])
        style.configure('DialogBody.TLabel', background=colors['panel'], foreground=colors['text'],
                        font=(self.font_family, FONT_SIZES['body']))
        style.configure('DialogError.TLabel', background=colors['panel'], foreground=colors['error'],
                        font=(self.font_family, FONT_SIZES['caption']))
        style.configure('CardTitle.TLabel', background=colors['panel'], foreground=colors['muted'],
                        font=(self.font_family, FONT_SIZES['caption']))
        style.configure('Subhead.TLabel', background=colors['bg'], foreground=colors['text'],
                        font=(self.font_family, FONT_SIZES['section'], 'bold'))
        style.configure('TEntry', fieldbackground=colors['field'], foreground=colors['text'],
                        bordercolor=colors['border'], insertcolor=colors['text'], padding=(9, 7),
                        focuscolor=colors['focus'])
        style.map('TEntry', bordercolor=[('focus', colors['focus'])],
                  foreground=[('disabled', colors['disabled_text'])])
        style.configure('TCombobox', fieldbackground=colors['field'], foreground=colors['text'],
                        bordercolor=colors['border'], arrowcolor=colors['muted'],
                        padding=(9, 6), focuscolor=colors['focus'])
        style.map('TCombobox',
                  fieldbackground=[('readonly', colors['field']), ('disabled', colors['disabled_bg'])],
                  foreground=[('readonly', colors['text']), ('disabled', colors['disabled_text'])],
                  bordercolor=[('focus', colors['focus'])])
        style.configure('TCheckbutton', background=colors['bg'], foreground=colors['text'],
                        focuscolor=colors['focus'], focusthickness=2)
        style.map('TCheckbutton', background=[('active', colors['hover'])],
                  foreground=[('disabled', colors['disabled_text'])])
        style.configure('Card.TCheckbutton', background=colors['panel'], foreground=colors['text'],
                        focuscolor=colors['focus'], focusthickness=2)
        style.map('Card.TCheckbutton', background=[('active', colors['panel'])],
                  foreground=[('disabled', colors['disabled_text'])])
        style.configure('Treeview', background=colors['panel'], fieldbackground=colors['panel'],
                        foreground=colors['text'], rowheight=34, borderwidth=0, relief='flat',
                        font=(self.font_family, FONT_SIZES['body']))
        for table in self.tables:
            if table.winfo_exists():
                table.tag_configure('alternate', background=colors['panel_alt'])
        style.configure('Treeview.Heading', background=colors['panel_alt'], foreground=colors['text'],
                        font=(self.font_family, FONT_SIZES['caption'], 'bold'), padding=(10, 10))
        style.map('Treeview', background=[('selected', colors['selected']), ('active', colors['hover'])],
                  foreground=[('selected', colors['text'])])
        scrollbar_options = {'background': colors['panel_alt'], 'troughcolor': colors['bg'],
                             'bordercolor': colors['bg'], 'arrowcolor': colors['muted'],
                             'arrowsize': 8}
        style.configure('Vertical.TScrollbar', width=8, **scrollbar_options)
        style.configure('Horizontal.TScrollbar', **scrollbar_options)
        style.map('Vertical.TScrollbar', background=[('active', colors['accent'])])
        style.map('Horizontal.TScrollbar', background=[('active', colors['accent'])])
        style.configure('TProgressbar', background=colors['accent'], troughcolor=colors['panel_alt'],
                        bordercolor=colors['border'], lightcolor=colors['accent'],
                        darkcolor=colors['accent'])
        if hasattr(self, 'body_scroll'):
            self.body_scroll.canvas.configure(background=colors['canvas'])
            self.body_scroll.scrollbar.configure(style='Vertical.TScrollbar')
        self.root.configure(background=colors['bg'])
        if self.log_box is not None:
            self.log_box.configure(background=colors['panel'], foreground=colors['text'],
                                   insertbackground=colors['text'], selectbackground=colors['selected'],
                                   selectforeground=colors['text'])
        self.root.option_add('*TCombobox*Listbox.background', colors['field'])
        self.root.option_add('*TCombobox*Listbox.foreground', colors['text'])
        self.root.option_add('*TCombobox*Listbox.selectBackground', colors['selected'])
        self.root.option_add('*TCombobox*Listbox.selectForeground', colors['text'])
        self._set_app_icon()
        if hasattr(self, 'logo_mark'):
            self.logo_mark.configure(background=colors['sidebar'])
            self.logo_mark.itemconfigure('logo-mark', fill=colors['accent'])
            self.logo_mark.itemconfigure('logo-contrast', fill=colors['accent_text'])
        if os.name == 'nt' and hasattr(self, 'header'):
            self._apply_native_window_style()
        for key, indicator in getattr(self, 'nav_indicators', {}).items():
            selected = key == getattr(self, 'current_page', '')
            indicator.configure(background=colors['sidebar'])
            indicator.delete('all')
            if selected:
                indicator.create_rectangle(0, 4, 3, 30, fill=colors['accent'], outline='')
            self.nav_icons[key].configure(background=colors['sidebar'])
            self._draw_nav_icon(self.nav_icons[key], key, selected)
        for dialog in getattr(self, '_open_dialogs', ()):
            if dialog.winfo_exists():
                dialog.configure(background=colors['bg'])
                self._restyle_text_widgets(dialog, colors)
                self._apply_native_window_style(dialog, backdrop_type=3)
                icon = getattr(self, '_dialog_glyphs', {}).get(dialog)
                if icon:
                    glyph, severity = icon
                    glyph.configure(background=colors['panel'])
                    glyph.itemconfigure('icon-background', fill=colors[severity])
                    glyph.itemconfigure('icon-label', fill=colors['accent_text']
                                        if severity == 'info' else colors['bg'])

    def _restyle_text_widgets(self, parent, colors):
        for child in parent.winfo_children():
            if isinstance(child, tk.Text):
                child.configure(background=colors['field'], foreground=colors['text'],
                                insertbackground=colors['text'], selectbackground=colors['selected'],
                                selectforeground=colors['text'])
            self._restyle_text_widgets(child, colors)

    def _show_dialog(self, kind, title, message, parent=None):
        colors = self.palette()
        owner = parent if parent is not None and parent.winfo_exists() else self.root
        dialog = self._modal_window(title, owner)
        surface = ttk.Frame(dialog, style='Dialog.TFrame', padding=20)
        surface.pack(fill='both', expand=True)
        content = ttk.Frame(surface, style='Dialog.TFrame')
        content.pack(fill='both', expand=True)
        severity = {'error': 'error', 'warning': 'warning'}.get(kind, 'info')
        glyph_color = colors[severity]
        glyph = tk.Canvas(content, width=30, height=30, highlightthickness=0,
                          background=colors['panel'])
        glyph.pack(side='left', anchor='n', padx=(0, 14))
        glyph.create_oval(2, 2, 28, 28, fill=glyph_color, outline='', tags='icon-background')
        glyph.create_text(15, 15, text='!' if severity != 'info' else 'i',
                          fill=colors['accent_text'] if severity == 'info' else colors['bg'],
                          font=(self.font_family, 15, 'bold'), tags='icon-label')
        self._dialog_glyphs = getattr(self, '_dialog_glyphs', {})
        self._dialog_glyphs[dialog] = (glyph, severity)
        body_text = str(message)
        if len(body_text) > 800:
            message_frame = ttk.Frame(content, style='Dialog.TFrame')
            message_frame.pack(side='left', fill='both', expand=True)
            body = tk.Text(message_frame, wrap='word', height=14, width=58, borderwidth=0,
                           font=(self.font_family, FONT_SIZES['body']),
                           background=colors['field'], foreground=colors['text'],
                           insertbackground=colors['text'], selectbackground=colors['selected'],
                           selectforeground=colors['text'])
            scrollbar = ttk.Scrollbar(message_frame, orient='vertical', command=body.yview)
            body.configure(yscrollcommand=scrollbar.set)
            body.insert('1.0', body_text)
            body.configure(state='disabled')
            body.pack(side='left', fill='both', expand=True)
            scrollbar.pack(side='right', fill='y')
        else:
            body = ttk.Label(content, text=body_text, style='DialogBody.TLabel',
                             wraplength=460, justify='left')
            body.pack(side='left', fill='both', expand=True, anchor='w')
        buttons = ttk.Frame(surface, style='Dialog.TFrame')
        buttons.pack(fill='x', pady=(20, 0))
        answer = {'value': False}

        def finish(value):
            answer['value'] = value
            if dialog.winfo_exists():
                dialog.grab_release()
                dialog.destroy()
            self._open_dialogs.discard(dialog)
            self._dialog_glyphs.pop(dialog, None)

        if kind == 'yesno':
            ttk.Button(buttons, text='No', command=lambda: finish(False)).pack(
                side='right', padx=(8, 0), ipadx=8)
            affirmative = ttk.Button(buttons, text='Yes', style='Primary.TButton',
                                     command=lambda: finish(True))
            affirmative.pack(side='right', ipadx=8)
            dialog.bind('<Return>', lambda _event: finish(True))
            dialog.bind('<Escape>', lambda _event: finish(False))
            affirmative.focus_set()
        else:
            ttk.Button(buttons, text='OK', style='Primary.TButton',
                       command=lambda: finish(True)).pack(side='right', ipadx=8)
            dialog.bind('<Return>', lambda _event: finish(True))
            dialog.bind('<Escape>', lambda _event: finish(True))
        self._center_dialog(dialog, owner, surface)
        dialog.wait_window()
        self._open_dialogs.discard(dialog)
        self._dialog_glyphs.pop(dialog, None)
        return answer['value']

    def _modal_window(self, title, owner):
        dialog = tk.Toplevel(owner)
        self._open_dialogs = getattr(self, '_open_dialogs', set())
        self._open_dialogs.add(dialog)
        dialog.title(title)
        dialog.transient(owner)
        dialog.resizable(False, False)
        dialog.configure(background=self.palette()['bg'])
        self._apply_native_window_style(dialog, backdrop_type=3)
        dialog.bind('<Map>',
                    lambda event, target=dialog: self._apply_native_window_style(target, backdrop_type=3)
                    if event.widget is target else None, add='+')
        return dialog

    def _center_dialog(self, dialog, owner, surface):
        dialog.update_idletasks()
        width = max(400, min(600, surface.winfo_reqwidth() + 2))
        height = max(150, min(580, surface.winfo_reqheight() + 2))
        owner_x, owner_y = owner.winfo_rootx(), owner.winfo_rooty()
        owner_w, owner_h = owner.winfo_width(), owner.winfo_height()
        x = owner_x + max(0, (owner_w - width) // 2)
        y = owner_y + max(0, (owner_h - height) // 2)
        x = min(x, max(0, dialog.winfo_screenwidth() - width))
        y = min(y, max(0, dialog.winfo_screenheight() - height))
        dialog.geometry('{}x{}+{}+{}'.format(width, height, x, y))
        dialog.wait_visibility()
        dialog.grab_set()

    def _show_input_dialog(self, kind, title, prompt, options):
        owner = options.get('parent')
        if owner is None or not owner.winfo_exists():
            owner = self.root
        dialog = self._modal_window(title, owner)
        surface = ttk.Frame(dialog, style='Dialog.TFrame', padding=20)
        surface.pack(fill='both', expand=True)
        ttk.Label(surface, text=prompt, style='DialogBody.TLabel',
                  wraplength=500, justify='left').pack(anchor='w', pady=(0, 12))
        value = tk.StringVar(value=str(options.get('initialvalue') or ''))
        entry = ttk.Entry(surface, textvariable=value, show=options.get('show', ''))
        entry.pack(fill='x')
        validation = ttk.Label(surface, text='', style='DialogError.TLabel')
        validation.pack(anchor='w', pady=(5, 0))
        buttons = ttk.Frame(surface, style='Dialog.TFrame')
        buttons.pack(fill='x', pady=(18, 0))
        result = {'value': None}

        def finish(accept):
            if not accept:
                dialog.destroy()
                return
            text = value.get()
            if kind == 'integer':
                try:
                    number = int(text)
                except ValueError:
                    validation.configure(text='Enter a whole number.')
                    entry.focus_set()
                    return
                minimum = options.get('minvalue')
                maximum = options.get('maxvalue')
                if ((minimum is not None and number < minimum) or
                        (maximum is not None and number > maximum)):
                    validation.configure(text='Enter a value between {} and {}.'.format(minimum, maximum))
                    entry.focus_set()
                    return
                result['value'] = number
            else:
                result['value'] = text
            dialog.destroy()

        ttk.Button(buttons, text='Cancel', command=lambda: finish(False)).pack(
            side='right', padx=(8, 0), ipadx=8)
        ttk.Button(buttons, text='OK', style='Primary.TButton',
                   command=lambda: finish(True)).pack(side='right', ipadx=8)
        dialog.bind('<Return>', lambda _event: finish(True))
        dialog.bind('<Escape>', lambda _event: finish(False))
        dialog.protocol('WM_DELETE_WINDOW', lambda: finish(False))
        entry.focus_set()
        self._center_dialog(dialog, owner, surface)
        dialog.wait_window()
        self._open_dialogs.discard(dialog)
        return result['value']

    def _clear_page(self):
        for child in self.page_body.winfo_children():
            child.destroy()
        self.app_controls = None

    def show_page(self, name):
        self.current_page = name
        self.selected_request = None
        self.selected_broker = None
        self._clear_page()
        self.page_title.configure(text=name)
        self.page_subtitle.configure(text=self.PAGE_SUBTITLES[name])
        for key, button in self.nav_buttons.items():
            button.configure(style='NavSelected.TButton' if key == name else 'Nav.TButton')
            indicator = self.nav_indicators[key]
            indicator.delete('all')
            if key == name:
                indicator.create_rectangle(0, 4, 3, 30, fill=self.palette()['accent'], outline='')
            self._draw_nav_icon(self.nav_icons[key], key, key == name)
        render = {
            'Dashboard': self._dashboard,
            'Brokers': self._brokers,
            'Requests': self._requests,
            'Personas': self._personas,
            'Tools': self._tools,
            'Settings': self._settings_page,
            'About': self._about_page,
        }[name]
        render()

    def _section(self, parent, title, description=''):
        ttk.Label(parent, text=title, style='Subhead.TLabel').pack(
            anchor='w', pady=(SPACING['lg'], SPACING['xs'] - 1))
        if description:
            label = ttk.Label(parent, text=description, style='Description.TLabel', wraplength=900)
            self._responsive_wrap(label)
            label.pack(fill='x', pady=(0, 8))

    def _responsive_wrap(self, label, maximum=900):
        label._max_wraplength = maximum

        def resize(event):
            wraplength = max(80, min(maximum, event.width - 16))
            if int(label.cget('wraplength')) != wraplength:
                label.configure(wraplength=wraplength)

        label.bind('<Configure>', resize, add='+')

    def _button_row(self, parent):
        row = ttk.Frame(parent, style='App.TFrame')
        row.pack(fill='x', pady=SPACING['sm'])
        return row

    def _card(self, parent, title, value, note='', tone='accent'):
        card = ttk.Frame(parent, style='Card.TFrame', padding=SPACING['lg'])
        card.pack(side='left', fill='both', expand=True, padx=(0, SPACING['sm']))
        accent = tk.Frame(card, background=self.palette()[tone], width=4, highlightthickness=0)
        accent.pack(side='left', fill='y', padx=(0, 12))
        content = ttk.Frame(card, style='CardContent.TFrame')
        content.pack(side='left', fill='both', expand=True)
        ttk.Label(content, text=title.upper(), style='CardTitle.TLabel').pack(anchor='w')
        ttk.Label(content, text=str(value), style='CardValue.{}.TLabel'.format(tone)).pack(
            anchor='w', pady=(5, 2))
        if note:
            label = ttk.Label(content, text=note, style='CardTitle.TLabel', wraplength=180)
            self._responsive_wrap(label, 240)
            label.pack(fill='x')

    def _action_grid(self, parent, actions, columns=2):
        grid = ttk.Frame(parent, style='App.TFrame')
        grid.pack(fill='x', pady=SPACING['sm'])
        for index, (text, command, style) in enumerate(actions):
            button = ttk.Button(grid, text=text, command=command, style=style)
            button.grid(row=index // columns, column=index % columns, sticky='ew',
                        padx=(0, SPACING['sm']), pady=(0, SPACING['sm']))
        for column in range(columns):
            grid.columnconfigure(column, weight=1)
        return grid

    def _dashboard(self):
        try:
            status = self.backend.status()
        except Exception as problem:
            self._error('Could not load local status', problem)
            return
        hero = ttk.Frame(self.page_body, style='Hero.TFrame', padding=18)
        hero.pack(fill='x', pady=(2, SPACING['md']))
        stripe = tk.Frame(hero, background=self.palette()['accent'], width=4, highlightthickness=0)
        stripe.pack(side='left', fill='y', padx=(0, 16))
        message = ttk.Frame(hero, style='HeroContent.TFrame')
        message.pack(side='left', fill='x', expand=True)
        ttk.Label(message, text='LOCAL-FIRST PRIVACY WORKSPACE',
                  style='HeroEyebrow.TLabel').pack(anchor='w')
        headline = 'Your privacy, organized.' if status['you'] else 'Take control of your privacy.'
        ttk.Label(message, text=headline, style='HeroTitle.TLabel').pack(anchor='w', pady=(4, 3))
        explainer = ('Draft and track opt-out requests with your details kept on this device.'
                     if status['you'] else
                     'Set up a local profile, review each request, and choose what to send.')
        description = ttk.Label(message, text=explainer, style='HeroBody.TLabel',
                                wraplength=580, justify='left')
        self._responsive_wrap(description, 580)
        description.pack(fill='x')
        action = ttk.Frame(hero, style='HeroContent.TFrame')
        action.pack(side='right', padx=(14, 0))
        ttk.Label(action, text='●  NO AUTO-SEND', style='HeroStatus.TLabel').pack(anchor='e', pady=(0, 10))
        ttk.Button(action, text='Set up profile' if not status['you'] else 'Browse brokers',
                   style='Primary.TButton',
                   command=lambda: self.show_page('Settings' if not status['you'] else 'Brokers')).pack(anchor='e')

        cards = ttk.Frame(self.page_body, style='App.TFrame')
        cards.pack(fill='x', pady=(SPACING['sm'], 4))
        pending = sum(1 for row in self.backend.request_rows() if row['pending'])
        self._card(cards, 'Broker records', status['brokers_known'],
                   str(status['brokers_with_email']) + ' with email contact', 'accent')
        self._card(cards, 'Requests', status['requests'], 'tracked locally', 'info')
        self._card(cards, 'Overdue', status['overdue'], 'waiting for a reply or action', 'warning')
        self._card(cards, 'Needs attention', pending, 'drafts or forms not yet submitted', 'error')
        self._section(self.page_body, 'Application status')
        summary = ttk.Frame(self.page_body, style='Card.TFrame', padding=16)
        summary.pack(fill='x')
        ttk.Label(summary, text='Local profile: ' + (status['you'] or 'not configured'),
                  style='Card.TLabel').pack(anchor='w', pady=3)
        ttk.Label(summary, text='Work-contact sellers: ' + status['work_contact_sellers'],
                  style='Card.TLabel').pack(anchor='w', pady=3)
        ttk.Label(summary, text=status['note'], style='CardMuted.TLabel').pack(anchor='w', pady=(5, 0))
        self._section(self.page_body, 'Quick actions')
        self._action_grid(self.page_body, (
            ('Refresh broker list', self._import_brokers, 'TButton'),
            ('Write next letters', self._write_letters, 'Primary.TButton'),
            ('Read mailbox', self._read_inbox, 'TButton'),
            ('Review requests', lambda: self.show_page('Requests'), 'TButton'),
        ))
        self._section(self.page_body, 'Recent activity')
        self._activity_table(self.page_body)

    def _activity_table(self, parent):
        box = ttk.Frame(parent, style='Card.TFrame', padding=10)
        box.pack(fill='x', pady=(0, 12))
        rows = self.activity[:8]
        if not rows:
            ttk.Label(box, text='No desktop activity yet.', style='CardMuted.TLabel').pack(anchor='w')
            return
        for row in rows:
            label = ttk.Label(box, text='{}   {}   {}'.format(row.get('at', ''), row.get('status', '').title(),
                               row.get('action', '')), style='Card.TLabel', wraplength=900)
            self._responsive_wrap(label)
            label.pack(fill='x', pady=2)

    def _table(self, parent, columns, headings, height=11):
        frame = ttk.Frame(parent, style='Card.TFrame')
        frame.pack(fill='both', expand=True, pady=5)
        tree = ttk.Treeview(frame, columns=columns, show='headings', height=height, selectmode='browse')
        for column, heading, width in headings:
            tree.heading(column, text=heading)
            tree.column(column, width=width, anchor='w', stretch=True)
        tree.tag_configure('alternate', background=self.palette()['panel_alt'])
        scroll = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tables.append(tree)
        self.tree = tree
        return tree

    def _brokers(self):
        self._section(self.page_body, 'Browse the bundled and reviewed broker list',
                      'Search names, review contact details, then skip or re-include a broker. Refresh reads the official live California registry and uses the bundled copies when sources are unavailable.')
        controls = self._button_row(self.page_body)
        self.broker_search = tk.StringVar()
        search = ttk.Entry(controls, textvariable=self.broker_search, width=32)
        search.pack(side='left', padx=(0, 8))
        search.bind('<KeyRelease>', lambda _event: self._populate_brokers())
        self.broker_region = tk.StringVar(value='All regions')
        region_values = ['All regions'] + list(commands.BROKER_REGIONS) + ['Region unspecified']
        region = ttk.Combobox(controls, textvariable=self.broker_region, values=region_values,
                              state='readonly', width=20)
        region.pack(side='left', padx=4)
        region.bind('<<ComboboxSelected>>', lambda _event: self._populate_brokers())
        self.business_enabled = self.backend.read(lambda state: bool(state.get('business')))
        self._action_grid(self.page_body, (
            ('Refresh list', self._import_brokers, 'Primary.TButton'),
            ('Add broker', self._add_broker, 'TButton'),
            ('Skip / include selected', self._toggle_broker, 'TButton'),
            ('Work-contact sellers: ' + ('on' if self.business_enabled else 'off'),
             self._toggle_business, 'TButton'),
        ))
        self.broker_tree = self._table(self.page_body, ('name', 'email', 'source', 'status'),
                                       [('name', 'Broker', 260), ('email', 'Privacy email / form', 240),
                                        ('source', 'Source', 210), ('status', 'Request status', 240)], 15)
        self.broker_tree.bind('<<TreeviewSelect>>', self._broker_selected)
        self._populate_brokers()
        self.broker_detail = ttk.Label(self.page_body, text='Select a broker to review its details.',
                                       style='Description.TLabel', wraplength=720)
        self._responsive_wrap(self.broker_detail, 900)
        self.broker_detail.pack(fill='x', pady=8)

    def _populate_brokers(self):
        if not hasattr(self, 'broker_tree') or not self.broker_tree.winfo_exists():
            return
        try:
            rows = self.backend.broker_rows()
            requests = self.backend.request_rows()
        except Exception as problem:
            self._error('Could not load brokers', problem)
            return
        by_broker = {}
        for request in requests:
            by_broker.setdefault(request['broker'], []).append(request['state'])
        needle = self.broker_search.get().strip().casefold()
        selected_region = self.broker_region.get()
        known_places = set().union(*commands.BROKER_REGIONS.values())
        self.broker_tree.delete(*self.broker_tree.get_children())
        self._broker_map = {}
        visible_row = 0
        for row in rows:
            if needle not in row['name'].casefold():
                continue
            places = set(row.get('only') or ())
            if selected_region in commands.BROKER_REGIONS and not places.intersection(commands.BROKER_REGIONS[selected_region]):
                continue
            if selected_region == 'Region unspecified' and places.intersection(known_places):
                continue
            states = ', '.join(by_broker.get(row['name'], [])) or 'not asked'
            status = 'Skipped' if row['skipped'] else states
            contact = row.get('email') or addresses.form_url(row)
            tags = ('alternate',) if visible_row % 2 else ()
            item = self.broker_tree.insert('', 'end',
                                           values=(row['name'], contact, row.get('source', ''), status),
                                           tags=tags)
            self._broker_map[item] = row
            visible_row += 1

    def _broker_selected(self, _event=None):
        selection = self.broker_tree.selection()
        row = self._broker_map.get(selection[0]) if selection else None
        self.selected_broker = row
        if not row:
            return
        info = '{} | {} | {}{}'.format(row['name'], row.get('email') or 'form only',
                                       row.get('source', 'source not recorded'),
                                       ' | skipped' if row['skipped'] else '')
        if row.get('website'):
            info += ' | ' + row['website']
        self.broker_detail.configure(text=info)

    def _toggle_broker(self):
        row = getattr(self, 'selected_broker', None)
        if not row:
            messagebox.showinfo('Select a broker', 'Choose one broker in the list first.', parent=self.root)
            return
        self._submit('Update broker skip list', lambda _cancel: self.backend.toggle_skip(row['key'], not row['skipped']))

    def _toggle_business(self):
        enabled = not self.business_enabled
        if enabled and not messagebox.askyesno(
                'Include work-contact sellers',
                'These companies sell professional contact details. Include them in future batches?',
                parent=self.root):
            return
        self._submit('Update work-contact seller preference', lambda _cancel: self.backend.business(enabled))

    def _add_broker(self):
        name = simpledialog.askstring('Add broker', 'Broker name:', parent=self.root)
        if name is None:
            return
        email = simpledialog.askstring('Add broker', 'Privacy email address:', parent=self.root)
        if email is None:
            return
        website = simpledialog.askstring('Add broker', 'Website (optional):', parent=self.root)
        self._submit('Add broker', lambda _cancel: self.backend.add_broker(name, email, website or ''))

    def _requests(self):
        self._section(self.page_body, 'Track deletion requests',
                      'Select a request to inspect its draft, event history and next actions. Sending and mailbox checks need your email provider’s app password; manual form submission remains in your control.')
        actions = [
            ('Write letters', self._write_letters, 'Primary.TButton'),
            ('Prepare forms', self._write_forms, 'TButton'),
            ('Send reviewed mail', self._send_mail, 'TButton'),
            ('Mark sent', self._mark_sent, 'TButton'),
            ('Paste reply', self._paste_reply, 'TButton'),
            ('Read inbox', self._read_inbox, 'TButton'),
            ('Check form', self._check_form, 'TButton'),
            ('ID demand: continue', self._no_id, 'TButton'),
            ('Chase', self._chase, 'TButton'),
            ('Safe routine', self._routine, 'TButton'),
            ('Note broker ref', self._set_their_ref, 'TButton'),
            ('Leave selected out', self._skip_request, 'Destructive.TButton'),
        ]
        self._action_grid(self.page_body, actions, columns=3)
        self.request_filter = tk.StringVar()
        filter_row = self._button_row(self.page_body)
        ttk.Label(filter_row, text='Filter:').pack(side='left', padx=(0, 6))
        entry = ttk.Entry(filter_row, textvariable=self.request_filter, width=36)
        entry.pack(side='left')
        entry.bind('<KeyRelease>', lambda _event: self._populate_requests())
        self.request_tree = self._table(self.page_body, ('ref', 'broker', 'state', 'sent', 'due'),
                                        [('ref', 'Reference', 150), ('broker', 'Broker', 260),
                                         ('state', 'Status', 240), ('sent', 'Sent', 105), ('due', 'Due', 105)], 12)
        self.request_tree.bind('<<TreeviewSelect>>', self._request_selected)
        self.request_tree.bind('<Double-1>', lambda _event: self._paste_reply())
        self.request_detail = tk.Text(self.page_body, height=13, wrap='word', borderwidth=0, padx=12, pady=10,
                                      font=(self.font_family, FONT_SIZES['body']), state='disabled')
        self.request_detail.pack(fill='x', pady=(8, 14))
        self.request_detail.configure(background=self.palette()['panel'], foreground=self.palette()['text'],
                                      insertbackground=self.palette()['text'])
        self._populate_requests()

    def _populate_requests(self):
        if not hasattr(self, 'request_tree') or not self.request_tree.winfo_exists():
            return
        try:
            rows = self.backend.request_rows()
        except Exception as problem:
            self._error('Could not load requests', problem)
            return
        needle = self.request_filter.get().strip().casefold()
        self.request_tree.delete(*self.request_tree.get_children())
        self._request_map = {}
        visible_row = 0
        for row in rows:
            if needle and needle not in row['ref'].casefold() and needle not in row['broker'].casefold() and needle not in row['state'].casefold():
                continue
            sent = person_day(row['sent'])
            due = person_day(row['due'])
            tags = ('alternate',) if visible_row % 2 else ()
            item = self.request_tree.insert('', 'end',
                                            values=(row['ref'], row['broker'], row['state'], sent, due),
                                            tags=tags)
            self._request_map[item] = row
            visible_row += 1

    def _request_selected(self, _event=None):
        selection = self.request_tree.selection()
        row = self._request_map.get(selection[0]) if selection else None
        self.selected_request = row
        if not row:
            return
        text = '{}\n{}\n\n{}\n\n{}'.format(row['ref'], row['broker'] + ' — ' + row['state'],
                                           row['subject'] or 'Form submission text',
                                           '\n'.join(row['log']) or 'No activity recorded.')
        if row['body']:
            text += '\n\n--- Draft / form text (review before sending) ---\n' + row['body']
        self.request_detail.configure(state='normal')
        self.request_detail.delete('1.0', 'end')
        self.request_detail.insert('1.0', text)
        self.request_detail.configure(state='disabled')

    def _selected_request(self, required=True):
        row = getattr(self, 'selected_request', None)
        if required and not row:
            messagebox.showinfo('Select a request', 'Choose a request row first.', parent=self.root)
        return row

    def _limit_dialog(self, title, default):
        value = simpledialog.askinteger(title, 'Maximum number (1–500):', initialvalue=default,
                                        minvalue=1, maxvalue=500, parent=self.root)
        return value

    def _write_letters(self):
        limit = self._limit_dialog('Write letters', 20)
        if limit is None:
            return
        match = simpledialog.askstring('Write letters', 'Only broker names containing this text (leave blank for all):',
                                       parent=self.root)
        if match is None:
            match = ''
        everything = messagebox.askyesno('Platform account requests',
                                         'Also ask explicitly named platforms to close accounts and delete account data? '
                                         'This is irreversible at the platform. Download your data first.',
                                         parent=self.root)
        self._submit('Write legal letter drafts', lambda _cancel: self.backend.write_letters(limit, match, everything))

    def _write_forms(self):
        limit = self._limit_dialog('Prepare manual forms', 10)
        if limit is None:
            return
        match = simpledialog.askstring('Prepare manual forms', 'Only broker names containing this text (leave blank for all):',
                                       parent=self.root) or ''
        self._submit('Prepare form requests', lambda _cancel: self.backend.write_forms(limit, match))

    def _send_mail(self):
        unsent = records.unsent(self.backend.read(lambda state: state))
        if not unsent:
            messagebox.showinfo('Nothing to send', 'There are no email drafts waiting.', parent=self.root)
            return
        held = {ref for ref in self.backend.read(lambda state: tracker.held(state))}
        ready = [item for item in unsent if item['ref'] not in held]
        if not ready:
            messagebox.showwarning('Review required', 'All waiting messages are for manually added brokers whose addresses have not been confirmed. Review them on the send page and send them yourself.', parent=self.root)
            return
        limit = self._limit_dialog('Send reviewed mail', 20)
        if limit is None:
            return
        outgoing = [item for item in ready if item['label'] != 'request'] + [item for item in ready if item['label'] == 'request'][:limit]
        names = '\n'.join('• ' + item['broker'] + ' <' + item['to'] + '>' for item in outgoing[:8])
        more = '\n… and {} more'.format(len(outgoing) - 8) if len(outgoing) > 8 else ''
        if not messagebox.askyesno('Confirm email sending',
                                   'This sends {} message(s) from your own mailbox.\n\n{}\n{}\n\nYou are responsible for every message sent in your name.'.format(
                                       len(outgoing), names, more), parent=self.root):
            return
        try:
            profile = self.backend.read(lambda state: person.need_profile(state))
            outbound.check_sign_in(profile)
        except Exception as problem:
            self._error('Cannot send mail', problem)
            return
        password = simpledialog.askstring('App password', 'App password for {} (not saved):'.format(profile['email']),
                                          show='*', parent=self.root)
        if password is None:
            return
        cancel = threading.Event()

        def send(progress_cancel):
            def progress(item, bounced):
                self.events.put(('progress', 'Sent' if not bounced else 'Bounced', item['ref'] + ' — ' + item['broker']))
                if progress_cancel.is_set():
                    raise OperationCancelled('Stopped safely after the last completed message; sent messages are recorded.')
            return self.backend.send(limit, password, progress)

        self._submit('Send mail', send, cancelable=True, cancel_event=cancel)

    def _mark_sent(self):
        row = self._selected_request()
        if not row:
            return
        refs = [row['ref']]
        labels = row.get('mail_labels', [])
        if len(labels) > 1:
            label = simpledialog.askstring('Choose message', 'Several messages wait for this request:\n' +
                                           ', '.join(labels) + '\n\nWhich label did you send?',
                                           parent=self.root)
            if label is None:
                return
            if label not in labels:
                messagebox.showerror('Unknown message label', 'Choose one of: ' + ', '.join(labels), parent=self.root)
                return
            refs = [row['ref'] + ':' + label]
        prompt = 'Mark {} as sent/submitted?'.format(row['ref'])
        if not messagebox.askyesno('Confirm manual submission', prompt, parent=self.root):
            return
        self._submit('Record manual submission', lambda _cancel: self.backend.mark_sent(refs))

    def _skip_request(self):
        row = self._selected_request()
        if not row:
            return
        if not messagebox.askyesno('Leave request out',
                                   'Set aside unsent mail for {}? A first letter will also skip this broker.'.format(row['ref']),
                                   parent=self.root):
            return
        labels = row.get('mail_labels', [])
        label = ''
        if row['request_state'] != 'draft' and len(labels) > 1:
            label = simpledialog.askstring('Choose message to set aside',
                                           'Several messages wait for this request:\n' + ', '.join(labels) +
                                           '\n\nWhich label should be set aside?', parent=self.root)
            if label is None:
                return
            if label not in labels:
                messagebox.showerror('Unknown message label', 'Choose one of: ' + ', '.join(labels), parent=self.root)
                return
        self._submit('Set aside request mail', lambda _cancel: self.backend.skip_request(row['ref'], label))

    def _paste_reply(self):
        row = self._selected_request()
        if not row:
            return
        dialog = self._modal_window('Paste broker reply', self.root)
        surface = ttk.Frame(dialog, style='Dialog.TFrame', padding=16)
        surface.pack(fill='both', expand=True)
        ttk.Label(surface, text='Paste the reply text for ' + row['ref'] + '. The tool never follows links or sends ID.',
                  style='DialogBody.TLabel', wraplength=500).pack(anchor='w', pady=(0, 10))
        colors = self.palette()
        text = tk.Text(surface, wrap='word', height=18, width=62, padx=10, pady=8, borderwidth=1,
                       relief='solid', font=(self.font_family, FONT_SIZES['body']),
                       background=colors['field'], foreground=colors['text'],
                       insertbackground=colors['text'], selectbackground=colors['selected'],
                       selectforeground=colors['text'])
        text.pack(fill='both', expand=True, pady=4)
        row_buttons = ttk.Frame(surface, style='Dialog.TFrame')
        row_buttons.pack(fill='x', pady=(10, 0))

        def apply():
            content = text.get('1.0', 'end').strip()
            if not content:
                messagebox.showwarning('Empty reply', 'Paste the broker’s reply text first.', parent=dialog)
                return
            dialog.destroy()
            self._submit('Classify broker reply', lambda _cancel: self.backend.reply(row['ref'], content),
                         on_success=self._show_reply)

        ttk.Button(row_buttons, text='Classify reply', style='Primary.TButton', command=apply).pack(side='right')
        ttk.Button(row_buttons, text='Cancel', command=dialog.destroy).pack(side='right', padx=8)
        self._center_dialog(dialog, self.root, surface)

    def _show_reply(self, result):
        message = result['broker'] + ': ' + result['meaning']
        if result.get('answer'):
            answer = result['answer']
            message += '\n\nA response draft was written; it was not sent.\n\n' + answer.get('body', '')
        messagebox.showinfo('Reply classification: ' + result['kind'], message, parent=self.root)

    def _read_inbox(self):
        try:
            profile = self.backend.read(lambda state: person.need_profile(state))
            inbound.imap_host(profile)
        except Exception as problem:
            self._error('Mailbox is not configured', problem)
            return
        password = simpledialog.askstring('Read mailbox', 'App password for {} (not saved):'.format(profile['email']),
                                          show='*', parent=self.root)
        if password is None:
            return

        def done(result):
            replies = result['replies']
            text = '\n\n'.join(item['broker'] + ': ' + item['meaning'] for item in replies) or 'No new replies.'
            if result['missing']:
                text += '\n\nFolders not found: ' + ', '.join(result['missing'])
            messagebox.showinfo('Mailbox check', text, parent=self.root)
        self._submit('Read mailbox replies', lambda _cancel: self.backend.inbox(password), on_success=done)

    def _check_form(self):
        row = self._selected_request()
        if not row:
            return
        url = simpledialog.askstring('Check form', 'Optional alternate HTTPS form URL (blank uses the recorded page):',
                                     parent=self.root) or ''
        self._submit('Read broker form requirements', lambda _cancel: self.backend.check_form(row['ref'], url),
                     on_success=lambda result: messagebox.showinfo(
                         'Form review: ' + result['broker'], result['meaning'] + '\n\n' +
                         '\n'.join('{} — {} — {}'.format(field['required'], field['label'], field['asks'])
                                   for field in result['fields']), parent=self.root))

    def _no_id(self):
        row = self._selected_request()
        if not row:
            return
        if not messagebox.askyesno('Continue without ID', 'Do not upload an identity document. Continue the request in writing instead?', parent=self.root):
            return
        self._submit('Continue request without ID', lambda _cancel: self.backend.form_demands_id(row['ref']),
                     on_success=lambda result: messagebox.showinfo('Request updated', result['meaning'], parent=self.root))

    def _chase(self):
        self._submit('Write due reminders and complaint guidance', lambda _cancel: self.backend.chase(),
                     on_success=self._show_chase)

    def _show_chase(self, result):
        text = '{} reminder(s) written; {} complaint route(s) ready.'.format(len(result['reminders']), len(result['complaints']))
        for complaint in result['complaints'][:10]:
            text += '\n\n{} — {}. {}\n{}'.format(complaint['broker'], complaint['why'], complaint['regulator'], complaint['how'])
        if result['reminders']:
            text += '\n\nSend-page draft: ' + result['send_page']
        messagebox.showinfo('Chase status', text, parent=self.root)

    def _routine(self):
        limit = self._limit_dialog('Run safe routine', 20)
        if limit is None:
            return
        if not messagebox.askyesno('Run safe routine',
                                   'Refresh lists, write the next batch of drafts and reminders, and rebuild local pages? '
                                   'This routine does not send mail or read your inbox.', parent=self.root):
            return
        self._submit('Run safe routine', lambda _cancel: self.backend.routine(limit))

    def _set_their_ref(self):
        row = self._selected_request()
        if not row:
            return
        number = simpledialog.askstring('Note broker reference', 'Their case/ticket number for ' + row['ref'] + ':',
                                        parent=self.root)
        if number:
            self._submit('Save broker reference', lambda _cancel: self.backend.set_broker_reference(row['ref'], number))

    def _import_brokers(self):
        if not messagebox.askyesno('Refresh broker list',
                                   'Read the live California registry and combine it with the bundled reviewed lists?',
                                   parent=self.root):
            return
        self._submit('Refresh broker list', lambda _cancel: self.backend.import_brokers())

    def _personas(self):
        self._section(self.page_body, 'Persona browser',
                      'Uses a separate browser profile. It only reads public pages, respects robots.txt, and never clicks, types, signs in or downloads. Sites see your network address.')
        try:
            rows = list(self.backend.personas().values())
            history = self.backend.persona_history()
        except Exception as problem:
            self._error('Could not load personas', problem)
            return
        self._action_grid(self.page_body, (
            ('Run selected persona', self._run_persona, 'Primary.TButton'),
            ('Import persona JSON', self._import_persona, 'TButton'),
            ('Remove selected (custom only)', self._remove_persona, 'Destructive.TButton'),
        ))
        self.persona_tree = self._table(self.page_body, ('name', 'about', 'custom', 'activity'),
                                        [('name', 'Persona', 230), ('about', 'About', 420),
                                         ('custom', 'Type', 100), ('activity', 'History', 190)], 10)
        history_by_name = {row['persona']: row for row in history}
        self._persona_map = {}
        for index, who in enumerate(rows):
            record = history_by_name.get(who['key'])
            activity = '{} sessions · {} pages'.format(record['sessions'], record['pages_read']) if record else 'not run yet'
            tags = ('alternate',) if index % 2 else ()
            item = self.persona_tree.insert(
                '', 'end', values=(who['name'], who['about'], 'Custom' if who['yours'] else 'Included', activity),
                tags=tags)
            self._persona_map[item] = who
        self.persona_tree.bind('<<TreeviewSelect>>', self._persona_selected)
        self._section(self.page_body, 'Session options')
        options = self._button_row(self.page_body)
        self.persona_minutes = tk.StringVar(value='5')
        self.persona_show = tk.BooleanVar(value=True)
        ttk.Label(options, text='Duration (1–60 min):').pack(side='left')
        ttk.Entry(options, textvariable=self.persona_minutes, width=6).pack(side='left', padx=8)
        ttk.Checkbutton(options, text='Show browser window', variable=self.persona_show).pack(side='left', padx=12)
        self.persona_status = ttk.Label(self.page_body, text='Select a persona to see its pages and run history.',
                                        style='Description.TLabel', wraplength=720)
        self._responsive_wrap(self.persona_status, 900)
        self.persona_status.pack(fill='x', pady=8)
        label = ttk.Label(self.page_body, text='The browser may be stopped between pages. A page already loading can take up to about 30 seconds to finish.',
                          style='Description.TLabel', wraplength=900)
        self._responsive_wrap(label)
        label.pack(fill='x')

    def _persona_selected(self, _event=None):
        selection = self.persona_tree.selection()
        self.selected_persona = self._persona_map.get(selection[0]) if selection else None
        if self.selected_persona:
            who = self.selected_persona
            self.persona_status.configure(text=who['name'] + '\n' + who['about'] + '\n' + '\n'.join(who['sites']))

    def _run_persona(self):
        who = getattr(self, 'selected_persona', None)
        if not who:
            messagebox.showinfo('Select a persona', 'Choose a persona first.', parent=self.root)
            return
        try:
            minutes = int(self.persona_minutes.get())
        except ValueError:
            messagebox.showerror('Invalid duration', 'Enter a whole number from 1 to 60.', parent=self.root)
            return
        if not 1 <= minutes <= 60:
            messagebox.showerror('Invalid duration', 'Enter a whole number from 1 to 60.', parent=self.root)
            return
        if not messagebox.askyesno('Start persona session',
                                   'Open {} pages for up to {} minute(s) in an isolated browser profile?'.format(who['name'], minutes),
                                   parent=self.root):
            return
        cancel = threading.Event()
        self._submit('Run persona: ' + who['name'],
                     lambda event: self.backend.run_persona(who['key'], minutes, self.persona_show.get(),
                                                             lambda line: self.events.put(('progress', 'Persona', line)),
                                                             event.is_set()),
                     cancelable=True, cancel_event=cancel)

    def _import_persona(self):
        filename = filedialog.askopenfilename(parent=self.root, title='Choose persona JSON',
                                              filetypes=[('JSON files', '*.json'), ('All files', '*.*')])
        if not filename:
            return
        self._submit('Import persona', lambda _cancel: commands.persona.add(filename))

    def _remove_persona(self):
        who = getattr(self, 'selected_persona', None)
        if not who:
            messagebox.showinfo('Select a persona', 'Choose a persona first.', parent=self.root)
            return
        if not who['yours']:
            messagebox.showwarning('Included persona', 'Personas shipped with the application cannot be removed.', parent=self.root)
            return
        if messagebox.askyesno('Remove persona', 'Remove your custom persona "{}"?'.format(who['name']), parent=self.root):
            self._submit('Remove custom persona', lambda _cancel: commands.persona.remove(who['key']))

    def _tools(self):
        self._section(self.page_body, 'Platforms and other supported tools',
                      'Platform requests are opt-in. The application does not close your accounts; download data and review any platform letter first.')
        filter_row = self._button_row(self.page_body)
        self.app_filter = tk.StringVar()
        entry = ttk.Entry(filter_row, textvariable=self.app_filter, width=35)
        entry.pack(side='left', padx=(0, 8))
        entry.bind('<KeyRelease>', lambda _event: self._populate_apps())
        ttk.Button(filter_row, text='Refresh bundled platform list', command=self._import_brokers).pack(side='left')
        self.app_tree = self._table(self.page_body, ('name', 'letter', 'privacy', 'download', 'delete'),
                                    [('name', 'Company', 180), ('letter', 'Request action', 200),
                                     ('privacy', 'Privacy page', 240), ('download', 'Data export', 180),
                                     ('delete', 'Account deletion', 180)], 8)
        self._populate_apps()
        self._section(self.page_body, 'Free official steps')
        more = ttk.Frame(self.page_body, style='Card.TFrame', padding=12)
        more.pack(fill='x')
        try:
            steps = self.backend.more()
        except errors.Oops as problem:
            steps = [str(problem)]
        for text in steps:
            label = ttk.Label(more, text=text, style='Card.TLabel', wraplength=900, justify='left')
            self._responsive_wrap(label)
            label.pack(fill='x', pady=4)
        self._section(self.page_body, 'Teach a reply rule',
                      'Rules apply to every broker. Use a short phrase copied from a reply, without names, numbers, addresses or links.')
        row = self._button_row(self.page_body)
        kinds = [key for key in replies.MEANING if key != 'unclear']
        self.teach_kind = tk.StringVar(value=kinds[0])
        ttk.Combobox(row, textvariable=self.teach_kind, values=kinds, state='readonly', width=20).pack(side='left', padx=(0, 8))
        self.teach_phrase = tk.StringVar()
        ttk.Entry(row, textvariable=self.teach_phrase, width=32).pack(side='left', padx=(0, 8))
        actions = self._button_row(self.page_body)
        ttk.Button(actions, text='Teach', style='Primary.TButton', command=self._teach).pack(side='left')
        ttk.Button(actions, text='Show shared rules', command=self._show_learned).pack(side='left', padx=8)
        self._section(self.page_body, 'Password leak check',
                      'Only the first five characters of its SHA-1 fingerprint are sent to Have I Been Pwned. The password is not saved.')
        row = self._button_row(self.page_body)
        self.password_value = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.password_value, show='•', width=42)
        entry.pack(side='left', padx=(0, 8))
        ttk.Button(row, text='Check password', command=self._password_check).pack(side='left')
        self.password_result = ttk.Label(self.page_body, text='', style='Description.TLabel', wraplength=850)
        self._responsive_wrap(self.password_result)
        self.password_result.pack(fill='x', pady=4)
        self._section(self.page_body, 'Application version')
        ttk.Label(self.page_body, text=commands.version_line(),
                  style='Description.TLabel').pack(anchor='w')
        ttk.Button(self.page_body, text='Check for update', command=self._check_update).pack(anchor='w', pady=8)

    def _populate_apps(self):
        if not hasattr(self, 'app_tree') or not self.app_tree.winfo_exists():
            return
        try:
            apps = self.backend.apps(self.app_filter.get())
        except Exception as problem:
            self._error('Could not load platform list', problem)
            return
        self.app_tree.delete(*self.app_tree.get_children())
        self._app_map = {}
        for index, entry in enumerate(apps):
            values = (entry['name'], entry['letter'], entry['their_privacy_page'],
                      entry['download_your_data_first'], entry['close_your_account_yourself'])
            tags = ('alternate',) if index % 2 else ()
            item = self.app_tree.insert('', 'end', values=values, tags=tags)
            self._app_map[item] = entry
        self.app_tree.bind('<Double-1>', self._open_selected_app)
        if self.app_controls is None:
            self.app_controls = ttk.Frame(self.page_body, style='App.TFrame')
            self.app_controls.pack(fill='x', pady=6)
            primary_actions = ttk.Frame(self.app_controls, style='App.TFrame')
            primary_actions.pack(fill='x', pady=(0, 4))
            ttk.Button(primary_actions, text='Write opt-in platform letter',
                       style='Primary.TButton', command=self._write_selected_app).pack(
                           side='left', padx=(0, 8))
            ttk.Button(primary_actions, text='Open privacy page',
                       command=lambda: self._open_app_link('their_privacy_page')).pack(side='left', padx=4)
            additional_actions = ttk.Frame(self.app_controls, style='App.TFrame')
            additional_actions.pack(fill='x')
            ttk.Button(additional_actions, text='Open data export',
                       command=lambda: self._open_app_link('download_your_data_first')).pack(side='left', padx=4)
            ttk.Button(additional_actions, text='Open account deletion',
                       command=lambda: self._open_app_link('close_your_account_yourself')).pack(side='left', padx=4)

    def _open_selected_app(self, _event=None):
        selection = self.app_tree.selection()
        if not selection:
            return
        self._open_app_link('their_privacy_page')

    def _open_app_link(self, field):
        selection = self.app_tree.selection()
        if not selection:
            messagebox.showinfo('Select a platform', 'Choose a platform first.', parent=self.root)
            return
        url = self._app_map[selection[0]][field]
        if url:
            webbrowser.open(url)
        else:
            messagebox.showinfo('Page not listed', 'No page for this action is listed for the selected platform.', parent=self.root)

    def _write_selected_app(self):
        selection = self.app_tree.selection()
        if not selection:
            messagebox.showinfo('Select a platform', 'Choose a platform first.', parent=self.root)
            return
        entry = self._app_map[selection[0]]
        if not entry['letter'].startswith('letters'):
            messagebox.showinfo('No email contact', 'This platform publishes no privacy email. Use its privacy page and submit manually.', parent=self.root)
            return
        if not messagebox.askyesno('Write platform request',
                                   'Write a request to {}? The default letter leaves your account open. Nothing will be sent.'.format(entry['name']),
                                   parent=self.root):
            return
        self._submit('Write opt-in platform request',
                     lambda _cancel: self.backend.write_letters(1, entry['name'], False))

    def _teach(self):
        phrase = self.teach_phrase.get().strip()
        if not phrase:
            messagebox.showwarning('Phrase required', 'Enter 2–12 words from the reply.', parent=self.root)
            return
        if not messagebox.askyesno('Teach a shared rule',
                                   'This phrase will affect future replies for every broker. Add this rule?',
                                   parent=self.root):
            return
        self._submit('Teach reply rule', lambda _cancel: self.backend.teach(self.teach_kind.get(), phrase))

    def _show_learned(self):
        rules = self.backend.learned()
        messagebox.showinfo('Reply rules', '\n'.join(rules) if rules else 'No custom reply rules.', parent=self.root)

    def _password_check(self):
        password = self.password_value.get()
        if not password:
            messagebox.showwarning('Password required', 'Enter a password to check.', parent=self.root)
            return
        self.password_value.set('')
        self.password_result.configure(text='Checking. The password remains in memory only for this operation.')
        self._submit('Check password leak status', lambda _cancel: commands.verdict(commands.times_leaked(password)),
                     on_success=lambda result: self.password_result.configure(text=result))

    def _check_update(self):
        self._submit('Check application update', lambda _cancel: self._capture_update())

    def _capture_update(self):
        import contextlib
        import io
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            commands.do_update()
        return output.getvalue().strip()

    def _settings_page(self):
        state = self.backend.read(lambda value: value)
        profile = state.get('profile') or {}
        self._section(self.page_body, 'Appearance',
                      'Choose Dark, Light, or follow the Windows app-mode preference. Changes apply immediately after selecting Apply.')
        appearance = ttk.Frame(self.page_body, style='Card.TFrame', padding=14)
        appearance.pack(fill='x')
        ttk.Label(appearance, text='App theme', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 12))
        self.theme_var = tk.StringVar(value=THEME_LABELS[self.settings.get('theme', 'dark')])
        ttk.Combobox(appearance, textvariable=self.theme_var,
                     values=tuple(THEME_LABELS.values()), state='readonly', width=26).grid(
                         row=0, column=1, sticky='w')
        ttk.Button(appearance, text='Apply appearance', style='Primary.TButton',
                   command=self._save_theme).grid(row=0, column=2, sticky='w', padx=10)
        ttk.Label(appearance, text='Effective theme: ' + self.palette()['mode'].title(),
                  style='CardMuted.TLabel').grid(row=1, column=0, columnspan=3, sticky='w', pady=(8, 0))
        self._section(self.page_body, 'Your request profile',
                      'These details stay in the local state file. Each broker receives the profile details in its letter; no street address, birthday, phone number or ID is collected here.')
        profile_frame = ttk.Frame(self.page_body, style='Card.TFrame', padding=14)
        profile_frame.pack(fill='x')
        self.profile_vars = {}
        fields = [('name', 'Full legal name'), ('email', 'Primary email'), ('email2', 'Other known emails (comma-separated)'),
                  ('alias_domain', 'Your own catch-all domain (optional)'), ('city', 'City / locality (optional)'),
                  ('region', 'State / province / region (optional)'), ('country', 'Country / territory (optional)')]
        for row, (key, label) in enumerate(fields):
            ttk.Label(profile_frame, text=label, style='Card.TLabel', width=35).grid(
                row=row, column=0, sticky='w', padx=(0, 14), pady=5)
            variable = tk.StringVar(value=str(profile.get(key, '')))
            self.profile_vars[key] = variable
            ttk.Entry(profile_frame, textvariable=variable, width=36).grid(row=row, column=1, sticky='ew', pady=5)
        profile_frame.columnconfigure(1, weight=1)
        self.profile_reply_only = tk.BooleanVar(value=profile.get('reply_only') is True)
        ttk.Checkbutton(profile_frame, text='Primary email is new and used only for privacy requests (provide a known email above)',
                        variable=self.profile_reply_only, style='Card.TCheckbutton').grid(
                            row=len(fields), column=1, sticky='w', pady=5)
        place_keys = list(laws.PLACES)
        place_names = [laws.PLACES[key][0] for key in place_keys]
        self.profile_place = tk.StringVar(value=laws.PLACES.get(profile.get('place'), ('', ''))[0])
        ttk.Label(profile_frame, text='Legal jurisdiction', style='Card.TLabel', width=35).grid(
            row=len(fields) + 1, column=0, sticky='w', padx=(0, 14), pady=5)
        ttk.Combobox(profile_frame, textvariable=self.profile_place, values=place_names, state='readonly').grid(
            row=len(fields) + 1, column=1, sticky='ew', pady=5)
        ttk.Button(profile_frame, text='Save profile and rewrite unsent letters', style='Primary.TButton',
                   command=lambda: self._save_profile(place_keys, place_names)).grid(
                       row=len(fields) + 2, column=1, sticky='w', pady=(10, 2))
        self._section(self.page_body, 'Connection and application settings',
                      'Only supported environment settings are shown. App passwords are requested for each mail operation and are never saved. Proxy, retry and notification preferences are not supported by the backend.')
        frame = ttk.Frame(self.page_body, style='Card.TFrame', padding=14)
        frame.pack(fill='x')
        self.connection_vars = {}
        connection_fields = [
            ('data_home', 'Data folder (FDB_HOME)', 'Folder for local state, drafts and browser profile'),
            ('smtp_host', 'SMTP host', 'Blank uses the provider defaults for supported free mailboxes'),
            ('smtp_port', 'SMTP port', 'Default is 587; port 465 uses implicit TLS'),
            ('smtp_user', 'SMTP / IMAP username', 'Blank uses your primary email'),
            ('imap_host', 'IMAP host', 'Blank derives it from the sending server'),
            ('imap_folders', 'IMAP folders', 'Comma-separated; default INBOX'),
            ('browser_path', 'Browser executable (FDB_BROWSER)', 'Blank uses auto-detection for Chrome, Edge, Brave or Chromium'),
        ]
        grid_row = 0
        for key, label, help_text in connection_fields:
            ttk.Label(frame, text=label, style='Card.TLabel', width=35).grid(
                row=grid_row, column=0, sticky='w', padx=(0, 14), pady=(5, 0))
            variable = tk.StringVar(value=str(self.settings.get(key, '')))
            self.connection_vars[key] = variable
            ttk.Entry(frame, textvariable=variable, width=36).grid(row=grid_row, column=1, sticky='ew', pady=(5, 0))
            help_label = ttk.Label(frame, text=help_text, style='CardMuted.TLabel', wraplength=900)
            self._responsive_wrap(help_label)
            help_label.grid(row=grid_row + 1, column=1, sticky='ew')
            grid_row += 2
        frame.columnconfigure(1, weight=1)
        self.smtp_ssl_var = tk.BooleanVar(value=self.settings.get('smtp_ssl') is True)
        ttk.Checkbutton(frame, text='Use implicit TLS for SMTP (FDB_SMTP_SSL=1)',
                        variable=self.smtp_ssl_var, style='Card.TCheckbutton').grid(
                            row=grid_row, column=1, sticky='w', pady=8)
        settings_actions = ttk.Frame(frame, style='CardContent.TFrame')
        settings_actions.grid(row=grid_row + 1, column=1, sticky='w', pady=8)
        ttk.Button(settings_actions, text='Save connection settings', style='Primary.TButton',
                   command=self._save_connection_settings).pack(side='left')
        ttk.Button(settings_actions, text='Reset connection settings',
                   style='Destructive.TButton',
                   command=self._reset_connection_settings).pack(side='left', padx=8)
        folder_row = self._button_row(self.page_body)
        ttk.Button(folder_row, text='Open local data folder', command=self._open_data_folder).pack(side='left', padx=(0, 8))
        footer = ttk.Label(self.page_body, text='No API keys are used by this application. The mail app password is transient and not written to settings or logs.',
                           style='Description.TLabel', wraplength=900)
        self._responsive_wrap(footer)
        footer.pack(fill='x', pady=(4, 18))

    def _save_theme(self):
        selected = THEME_IDS.get(self.theme_var.get())
        if selected is None:
            messagebox.showwarning('Choose a theme', 'Select Dark, Light, or Use Windows system setting.',
                                   parent=self.root)
            return
        draft = self._capture_settings_draft()
        try:
            self.settings = gui_config.save({**self.settings, 'theme': selected})
            gui_config.apply_environment(self.settings)
            self._save_preferences()
        except (OSError, ValueError) as problem:
            messagebox.showerror('Appearance was not saved', str(problem), parent=self.root)
            return
        self._style()
        self.show_page('Settings')
        self._restore_settings_draft(draft)
        self._notify('Appearance saved.')

    def _save_profile(self, keys, names):
        selected = self.profile_place.get()
        place = keys[names.index(selected)] if selected in names else ''
        fields = {key: variable.get().strip() for key, variable in self.profile_vars.items()}
        fields['place'] = place
        fields['reply_only'] = self.profile_reply_only.get()
        self._submit('Save local profile', lambda _cancel: self.backend.save_profile(fields))

    def _save_connection_settings(self):
        values = {key: variable.get().strip() for key, variable in self.connection_vars.items()}
        values['smtp_ssl'] = self.smtp_ssl_var.get()
        values['theme'] = self.settings['theme']
        try:
            self.settings = gui_config.save({**self.settings, **values})
            gui_config.apply_environment(self.settings)
            self._save_preferences()
        except (OSError, ValueError) as problem:
            messagebox.showerror('Settings were not saved', str(problem), parent=self.root)
            return
        self._notify('Connection settings saved. Mail passwords are not stored.')

    def _reset_connection_settings(self):
        if not messagebox.askyesno('Reset connection settings',
                                   'Restore the application defaults for data folder, mail servers, folders and browser selection?',
                                   parent=self.root):
            return
        defaults = dict(gui_config.DEFAULTS)
        defaults['theme'] = self.settings['theme']
        try:
            self.settings = gui_config.save(defaults)
            gui_config.apply_environment(self.settings)
            self._save_preferences()
        except (OSError, ValueError) as problem:
            messagebox.showerror('Settings were not reset', str(problem), parent=self.root)
            return
        self.show_page('Settings')
        self._notify('Connection settings reset to defaults. Your profile and request history were not changed.')

    def _about_page(self):
        hero = ttk.Frame(self.page_body, style='Card.TFrame', padding=24)
        hero.pack(fill='x', pady=(8, 14))
        self._logo(hero, 64).pack(side='left', padx=(0, 18))
        identity = ttk.Frame(hero, style='CardContent.TFrame')
        identity.pack(side='left', fill='x', expand=True)
        ttk.Label(identity, text='f*ck_data_broker GUI', style='CardHeading.TLabel').pack(anchor='w')
        ttk.Label(identity, text='Desktop privacy tools  ·  Version ' + __version__,
                  style='CardMuted.TLabel').pack(anchor='w', pady=(3, 8))
        ttk.Label(identity, text='An independent desktop GUI fork built around the original project.',
                  style='Card.TLabel', wraplength=700).pack(anchor='w')

        self._section(self.page_body, 'Original project',
                      'The backend, broker data and original command-line application are from the upstream project.')
        original = ttk.Frame(self.page_body, style='Card.TFrame', padding=18)
        original.pack(fill='x')
        ttk.Label(original, text='Original project: f*ck_data_brokers.py',
                  style='Card.TLabel').pack(anchor='w', pady=3)
        ttk.Label(original, text='Original author: Gary23W', style='Card.TLabel').pack(anchor='w', pady=3)
        link = ttk.Label(original, text='github.com/gary23w/f-ck_data_brokers',
                         style='CardLink.TLabel', cursor='hand2')
        link.pack(anchor='w', pady=3)
        link.bind('<Button-1>', lambda _event: webbrowser.open(
            'https://github.com/gary23w/f-ck_data_brokers'))
        ttk.Label(original, text='Acknowledgment: Gary23W and the original project contributors.',
                  style='CardMuted.TLabel').pack(anchor='w', pady=(5, 0))

        self._section(self.page_body, 'Fork information / development credits',
                      'This interface is an independently developed fork and is not affiliated with or endorsed by the upstream author.')
        fork = ttk.Frame(self.page_body, style='Card.TFrame', padding=18)
        fork.pack(fill='x')
        for label, value in (
                ('Fork creator', 'ramyabidi'),
                ('Fork maintainer', 'ramyabidi'),
                ('Project type', 'Independent GUI fork with Windows 11-inspired Fluent styling'),
        ):
            row = ttk.Frame(fork, style='CardContent.TFrame')
            row.pack(fill='x', pady=3)
            ttk.Label(row, text=label, width=20, style='CardTitle.TLabel').pack(side='left', anchor='nw')
            ttk.Label(row, text=value, style='Card.TLabel', wraplength=760).pack(side='left', anchor='nw')
        technical = ttk.Label(
            fork,
            text='Windows presentation uses the existing Python/Tkinter application with native Windows window styling where available; this is not a WinUI 3 application.',
            style='CardMuted.TLabel', wraplength=900)
        self._responsive_wrap(technical)
        technical.pack(fill='x', pady=(12, 0))

    def _open_data_folder(self):
        try:
            path = Path(os.environ.get('FDB_HOME') or Path.home() / '.fuck_data_brokers')
            path.mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(path))
            else:
                webbrowser.open(path.as_uri())
        except OSError as problem:
            self._error('Could not open data folder', problem)

    def _submit(self, label, action, on_success=None, cancelable=False, cancel_event=None):
        if self.busy:
            messagebox.showinfo('Operation in progress', 'Wait for the current operation to finish.', parent=self.root)
            return
        self.busy = True
        cancellation = cancel_event or threading.Event()
        self.cancel_event = cancellation
        self._success_callback = on_success
        self.status_label.configure(text=label + '…', style='StatusInfo.TLabel')
        self.progress.pack(side='right', padx=8)
        self.progress.start(12)
        if cancelable:
            self.cancel_button.configure(state='normal')
            self.cancel_button.pack(side='right')
        else:
            self.cancel_button.pack_forget()
        self._log('Running', label)

        def worker():
            try:
                result = action(cancellation)
            except OperationCancelled as problem:
                self.events.put(('cancelled', label, str(problem), None))
            except Exception as problem:
                self.events.put(('error', label, str(problem) or type(problem).__name__, None))
            else:
                status = 'cancelled' if cancellation.is_set() else 'success'
                self.events.put((status, label, 'Finished' if status == 'success' else 'Stopped at a safe boundary', result))

        threading.Thread(target=worker, name='fdb-gui-operation', daemon=True).start()

    def _cancel(self):
        if self.busy and self.cancel_event is not None:
            self.cancel_event.set()
            self.status_label.configure(text='Cancellation requested; waiting for a safe stopping point…',
                                        style='StatusWarning.TLabel')

    def _poll(self):
        try:
            while True:
                item = self.events.get_nowait()
                kind = item[0]
                if kind == 'progress':
                    self._log(item[1], item[2])
                    self.status_label.configure(text=item[1] + ': ' + item[2][:100],
                                                style='StatusInfo.TLabel')
                    continue
                _, label, message, result = item
                self.busy = False
                self.progress.stop()
                self.progress.pack_forget()
                self.cancel_button.configure(state='disabled')
                self.cancel_button.pack_forget()
                self.cancel_event = None
                if kind == 'error':
                    self.status_label.configure(text='Failed', style='StatusError.TLabel')
                    self._log('Failed', label)
                    self._record_activity(label, 'failed')
                    self._success_callback = None
                    messagebox.showerror(label, message, parent=self.root)
                elif kind == 'cancelled':
                    self.status_label.configure(text='Stopped safely', style='StatusWarning.TLabel')
                    self._log('Stopped', message)
                    self._record_activity(label, 'cancelled')
                    self._success_callback = None
                    messagebox.showinfo('Operation stopped', message, parent=self.root)
                else:
                    self.status_label.configure(text='Ready', style='StatusSuccess.TLabel')
                    summary = self._result_summary(label, result)
                    self._log('Completed', summary)
                    self._record_activity(label, 'completed')
                    if self.current_page == 'Dashboard':
                        self.show_page('Dashboard')
                    elif self.current_page == 'Brokers':
                        self.show_page('Brokers')
                    elif self.current_page == 'Requests':
                        self.show_page('Requests')
                    elif self.current_page == 'Personas':
                        self.show_page('Personas')
                    elif self.current_page == 'Tools':
                        self.show_page('Tools')
                    callback = getattr(self, '_success_callback', None)
                    self._success_callback = None
                    if callback:
                        callback(result)
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _result_summary(self, label, result):
        if isinstance(result, dict):
            if 'made' in result:
                return '{}: {} created. {}'.format(label, len(result['made']), result.get('page', ''))
            if 'replies' in result:
                return '{}: {} new reply/replies'.format(label, len(result['replies']))
            if 'letters_written' in result:
                return '{}: {} letters, {} reminders; nothing sent'.format(
                    label, result['letters_written'], result['reminders_written'])
            if 'new' in result and 'in_registry' in result:
                return '{}: {} brokers in registry, {} new'.format(label, result['in_registry'], result['new'])
            if 'written' in result:
                return '{}: {} letter(s) created'.format(label, result['written'])
            if 'kind' in result:
                return '{}: {}'.format(label, result.get('meaning', result['kind'])[:140])
            if 'profile' in result:
                return 'Profile saved; {} unsent letter(s) updated'.format(len(result['rewritten']))
        if isinstance(result, list):
            return '{}: {} item(s)'.format(label, len(result))
        if isinstance(result, str):
            return result[:200]
        return label + ' completed.'

    def _record_activity(self, action, status):
        import datetime
        self.activity.insert(0, {'at': datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M'),
                                 'action': action, 'status': status})
        del self.activity[100:]
        self._save_preferences()

    def _log(self, label, message):
        if not self.log_box:
            return
        self._set_activity_expanded(True)
        self.log_box.configure(state='normal')
        self.log_box.insert('1.0', label + ' · ' + str(message) + '\n')
        self.log_box.delete('1.0 + 30 lines', 'end')
        self.log_box.configure(state='disabled')

    def _toggle_activity(self):
        self._set_activity_expanded(not self._activity_expanded)

    def _set_activity_expanded(self, expanded):
        self._activity_expanded = expanded
        if expanded:
            self.log_box.pack(fill='x', padx=4, pady=(0, 5))
            self.activity_toggle.configure(text='Hide activity')
        else:
            self.log_box.pack_forget()
            self.activity_toggle.configure(text='Show activity')

    def _draw_log(self):
        self.log_box.configure(state='normal')
        self.log_box.delete('1.0', 'end')
        for row in self.activity[:4]:
            self.log_box.insert('end', '{} · {} · {}\n'.format(row.get('at', ''), row.get('status', '').title(),
                                                               row.get('action', '')))
        self.log_box.configure(state='disabled')

    def _notify(self, message):
        self.status_label.configure(text=message, style='StatusInfo.TLabel')
        self._log('Info', message)

    def _error(self, label, problem):
        self.status_label.configure(text='Failed', style='StatusError.TLabel')
        self._log('Failed', label)
        messagebox.showerror(label, str(problem), parent=self.root)


def person_day(stamp):
    if not stamp:
        return ''
    from . import clock
    return clock.day(stamp)


def main(screenshot_dir=None):
    root = tk.Tk()
    DesktopApp(root, screenshot_dir=screenshot_dir)
    root.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
