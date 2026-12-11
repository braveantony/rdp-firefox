#!/usr/bin/python3
"""Workspace mode desktop: the toolbar that switches between the tools.

  workspace.py            run the desktop (started by session.sh)
  workspace.py windows    print "name<TAB>active|-<TAB>WxH<TAB>class" for every window;
                          name is the tool's id, or the window class for other windows

Firefox opens by itself once per desktop. Clicking a tab, or Ctrl+Alt+<its
number> (openbox writes the number into the control pipe), switches to the
tool's window, or starts the tool when it has none.
"""
import os
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, GdkPixbuf, GdkX11, GLib, Gtk, Wnck  # noqa: E402,F401

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BAR_HEIGHT = 64
TOGGLE_WIDTH = 128    # right end of the bar; the tabs share the rest in thirds
ICON = 24
START_TIMEOUT = 180   # seconds a tool may take to show its window
CONTROL = "workspace-ctl"        # pipe in the session dir, written by the shortcuts
FIREFOX_OPENED = "firefox-opened"  # marker in the session dir

# Light first; .dark overrides. The current tab takes the colour of the tool
# above it and an accent line on the edge it shares with that tool.
CSS = b"""
window.ws { background-color: #f4f4f1; color: #1f2328; font-family: "DejaVu Sans"; }
window.ws.dark { background-color: #1e1f22; color: #e8e8e6; }
.empty { font-size: 20px; color: #5f6670; }
.dark .empty { color: #a0a6ad; }

window.bar { background-color: #f0f0f4; color: #15141a; border-top: 1px solid #d7d7db; }
window.bar.dark { background-color: #181818; color: #cccccc; border-top-color: #2b2b2b; }

.ws button { background-image: none; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none;
  color: inherit; padding: 0; border: none; border-radius: 0; background-color: transparent;
  outline-color: #0061e0; outline-width: 2px; outline-offset: -4px; }
.dark button { outline-color: #4daafc; }

button.tab { border-right: 1px solid #d7d7db; font-size: 15px; }
button.tab:hover { background-color: #e4e4e8; }
button.tab.active { background-color: #ffffff; box-shadow: inset 0 3px 0 #0061e0; }
.dark button.tab { border-right-color: #2b2b2b; }
.dark button.tab:hover { background-color: #222222; }
.dark button.tab.active { background-color: #1f1f1f; box-shadow: inset 0 3px 0 #0078d4; }
button.tab.active .name { font-weight: bold; }
button.tab.closed image, button.tab.closed .name { opacity: 0.5; }

.caption { font-size: 11px; color: #5b5b66; }
.dark .caption { color: #9d9d9d; }
button.tab.failed .caption { color: #d70022; font-weight: bold; }
.dark button.tab.failed .caption { color: #ff6b6b; }
.dot { font-size: 9px; color: #0061e0; }
.dark .dot { color: #4daafc; }
.badge { font-size: 12px; font-weight: bold; color: #ffffff; background-color: #d70022;
  border-radius: 9px; min-width: 18px; min-height: 18px; }

button.toggle { border: 1px solid #d7d7db; border-radius: 12px; font-size: 13px; padding: 0 12px; }
button.toggle:hover { border-color: #0061e0; }
.dark button.toggle { border-color: #3c3c3c; }
.dark button.toggle:hover { border-color: #4daafc; }
"""

STATES = tuple(core.STATE_TEXT)
TOGGLE_LABEL = {"auto": "◐ 自動", "light": "☀ 淺色", "dark": "☾ 深色"}


def window_class(win):
    return win.get_class_group_name() or win.get_class_instance_name() or ""


def wnck_screen():
    screen = Wnck.Screen.get_default()
    screen.force_update()
    return screen


def list_windows():
    screen = wnck_screen()
    active = screen.get_active_window()
    for win in screen.get_windows():
        _, _, w, h = win.get_client_window_geometry()
        mark = "active" if active is not None and win.get_xid() == active.get_xid() else "-"
        cls = window_class(win)
        t = core.owner(cls)
        print(f"{t.id if t else cls.lower()}\t{mark}\t{w}x{h}\t{cls}")


class Desktop:
    def __init__(self):
        self.session = os.environ.get("WORKSPACE_SESSION_DIR") or GLib.get_user_runtime_dir()
        self.display = core.display_name(os.environ.get("DISPLAY"))
        self.theme_file = os.path.join(GLib.get_user_config_dir(), "rdp-workspace", "theme")
        self.theme = core.load_theme(self.theme_file)
        self.current = None    # the tool whose window is in front, or None
        self.offered = ()      # tools with a tab, in toolbar order
        self.numbers = {}      # tool id -> shortcut number
        self.starting = {}     # tool id -> GLib timeout source
        self.failed = set()
        self.tabs = {}         # tool id -> widgets of its tab

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        self.gdk_screen = Gdk.Screen.get_default()
        Gtk.StyleContext.add_provider_for_screen(
            self.gdk_screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.home = self.build_home()
        self.bar = self.build_bar()
        self.home.show_all()
        self.bar.show_all()
        self.layout()

        self.gdk_screen.connect("size-changed", lambda *_: self.layout())
        self.wnck = wnck_screen()
        for signal in ("window-opened", "window-closed", "active-window-changed"):
            self.wnck.connect(signal, lambda *_: self.refresh())
        self.refresh()
        self.listen()
        # An attached container may serve its socket only after the desktop is up
        GLib.timeout_add_seconds(2, lambda: self.refresh() or True)
        self.open_firefox_once()

    # ---- widgets -------------------------------------------------------

    def window(self, name, hint):
        win = Gtk.Window()
        win.set_wmclass(name, name.capitalize())
        win.set_title(name)
        win.set_type_hint(hint)
        win.set_decorated(False)
        win.set_skip_taskbar_hint(True)
        win.get_style_context().add_class("ws")
        win.connect("delete-event", lambda *_: True)
        return win

    def build_home(self):
        """The desktop behind the tools; seen only when every tool is closed."""
        win = self.window("workspace-home", Gdk.WindowTypeHint.DESKTOP)
        self.empty = Gtk.Label()
        self.empty.get_style_context().add_class("empty")
        win.add(self.empty)
        return win

    def build_bar(self):
        win = self.window("workspace-bar", Gdk.WindowTypeHint.DOCK)
        win.get_style_context().add_class("bar")
        win.set_keep_above(True)
        win.set_accept_focus(False)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        for t in core.TOOLS:
            image = Gtk.Image.new_from_pixbuf(
                GdkPixbuf.Pixbuf.new_from_file_at_size(os.path.join(HERE, t.icon), ICON, ICON))
            name = Gtk.Label(label=t.label, xalign=0)
            name.get_style_context().add_class("name")
            dot = Gtk.Label(label="●")
            dot.get_style_context().add_class("dot")
            spinner = Gtk.Spinner()
            badge = Gtk.Label(label="!")
            badge.get_style_context().add_class("badge")
            badge.set_valign(Gtk.Align.CENTER)
            title = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            for w in (name, dot, spinner, badge):
                title.pack_start(w, False, False, 0)
            for w in (dot, spinner, badge):
                w.set_no_show_all(True)
            caption = Gtk.Label(xalign=0)
            caption.get_style_context().add_class("caption")
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.set_valign(Gtk.Align.CENTER)
            text.pack_start(title, False, False, 0)
            text.pack_start(caption, False, False, 0)
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_halign(Gtk.Align.CENTER)
            box.pack_start(image, False, False, 0)
            box.pack_start(text, False, False, 0)
            button = Gtk.Button()
            button.add(box)
            button.get_style_context().add_class("tab")
            button.connect("clicked", lambda _b, tool=t: self.activate(tool))
            button.set_no_show_all(True)
            box.show_all()
            row.pack_start(button, False, False, 0)
            self.tabs[t.id] = dict(button=button, dot=dot, spinner=spinner, badge=badge, caption=caption)
        self.toggle = Gtk.Button()
        self.toggle.get_style_context().add_class("toggle")
        self.toggle.set_valign(Gtk.Align.CENTER)
        self.toggle.set_size_request(-1, 40)
        self.toggle.set_tooltip_text("工具列配色：自動跟著目前的程式，或固定淺色／深色")
        self.toggle.connect("clicked", lambda *_: self.toggle_theme())
        row.pack_end(self.toggle, False, False, 12)
        win.add(row)
        win.connect("realize", lambda *_: self.reserve())
        return win

    # ---- layout and theme ----------------------------------------------

    def screen_size(self):
        display = Gdk.Display.get_default()
        area = (display.get_primary_monitor() or display.get_monitor(0)).get_geometry()
        return area.width, area.height

    def layout(self):
        width, height = self.screen_size()
        self.home.move(0, 0)
        self.home.resize(width, height)
        self.bar.set_size_request(width, BAR_HEIGHT)
        self.bar.resize(width, BAR_HEIGHT)
        self.bar.move(0, height - BAR_HEIGHT)
        # Always a third, so one or two tabs keep the size they have among three
        for widgets in self.tabs.values():
            widgets["button"].set_size_request((width - TOGGLE_WIDTH) // len(core.TOOLS), BAR_HEIGHT - 1)
        self.reserve()

    def reserve(self):
        """Tell the window manager to keep maximized windows above the toolbar."""
        gdk_window = self.bar.get_window()
        if gdk_window is None:
            return
        value = core.strut(self.screen_size()[0], BAR_HEIGHT)
        for prop, cells in (("_NET_WM_STRUT_PARTIAL", value), ("_NET_WM_STRUT", ", ".join(value.split(", ")[:4]))):
            subprocess.run(["xprop", "-id", str(gdk_window.get_xid()), "-f", prop, "32c", "-set", prop, cells],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def apply_theme(self):
        dark = core.look(self.theme, self.current) == "dark"
        for win in (self.home, self.bar):
            context = win.get_style_context()
            (context.add_class if dark else context.remove_class)("dark")
        self.toggle.set_label(TOGGLE_LABEL[self.theme])

    def toggle_theme(self):
        self.theme = core.next_theme(self.theme)
        try:
            core.save_theme(self.theme_file, self.theme)
        except OSError as e:
            print(f"[workspace] cannot save the theme: {e}", file=sys.stderr, flush=True)
        self.apply_theme()

    # ---- tools ---------------------------------------------------------

    def tool_windows(self, t):
        return [w for w in self.wnck.get_windows() if t.owns(window_class(w))]

    def refresh(self):
        classes = [window_class(w) for w in self.wnck.get_windows()]
        active_window = self.wnck.get_active_window()
        active = window_class(active_window) if active_window is not None else None
        self.current = core.owner(active)
        self.offered = tuple(t for t in core.TOOLS if core.available(t))
        self.numbers = core.numbers(self.offered)
        any_window = False
        for t in core.TOOLS:
            s = core.state(t, classes, active, t.id in self.starting, t.id in self.failed)
            if s in ("open", "active"):
                self.settle(t)
                any_window = True
            w = self.tabs[t.id]
            context = w["button"].get_style_context()
            for name in STATES:
                (context.add_class if name == s else context.remove_class)(name)
            w["dot"].set_visible(s in ("open", "active"))
            w["spinner"].set_visible(s == "starting")
            (w["spinner"].start if s == "starting" else w["spinner"].stop)()
            w["badge"].set_visible(s == "failed")
            n = self.numbers.get(t.id)
            w["button"].set_visible(n is not None)
            if n is not None:
                w["caption"].set_text(core.caption(s, n))
        last = len(self.offered)
        self.empty.set_text("" if any_window else
                            f"按下方的分頁，或按 Ctrl+Alt+1～{last}，開啟程式" if last > 1 else
                            "按下方的分頁，或按 Ctrl+Alt+1，開啟 Firefox")
        self.apply_theme()

    def settle(self, t):
        source = self.starting.pop(t.id, None)
        if source:
            GLib.source_remove(source)
        self.failed.discard(t.id)

    def fail(self, t, why):
        print(f"[workspace] {t.id}: {why}", file=sys.stderr, flush=True)
        self.settle(t)
        self.failed.add(t.id)
        self.refresh()

    def activate(self, t):
        windows = self.tool_windows(t)
        if windows:
            # A shortcut comes without a Gtk event; with timestamp 0 openbox
            # raises the window but leaves the focus where it was
            when = Gtk.get_current_event_time() or GdkX11.x11_get_server_time(self.bar.get_window())
            windows[-1].activate(when)
            return
        if t.id in self.starting:
            return
        self.failed.discard(t.id)
        self.starting[t.id] = GLib.timeout_add_seconds(
            START_TIMEOUT, lambda: self.fail(t, f"no window after {START_TIMEOUT}s") or False)
        self.refresh()
        threading.Thread(target=self.launch, args=(t,), daemon=True).start()

    def launch(self, t):
        """Runs off the main loop: a launcher that does not answer must not freeze the desktop."""
        if t.socket:
            ok, why = core.request(t.socket, self.display)
        else:
            ok, why = self.start_firefox(t)
        if not ok:
            GLib.idle_add(lambda: self.fail(t, why) or False)

    def start_firefox(self, t):
        # The profile is per session, so it goes away with the desktop. No URL:
        # one blank tab (Homepage policy); the web terminals are toolbar bookmarks
        profile = os.path.join(self.session, f"firefox-{t.id}")
        command = ["firefox", "--new-instance", "--profile", profile]
        try:
            os.makedirs(profile, mode=0o700, exist_ok=True)
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            return False, str(e)
        return True, ""

    def open_firefox_once(self):
        """Firefox comes up after login; not again when this process restarts
        or the user reconnects to the same desktop."""
        marker = os.path.join(self.session, FIREFOX_OPENED)
        if os.path.exists(marker):
            return
        open(marker, "w").close()
        self.activate(core.tool("firefox"))

    # ---- shortcuts -----------------------------------------------------

    def listen(self):
        """Ctrl+Alt+<n> in openbox's rc.xml writes "<n>" into this pipe."""
        path = os.path.join(self.session, CONTROL)
        if not os.path.exists(path):
            os.mkfifo(path, 0o600)
        # Opened for writing too, so the pipe never reports end-of-file
        self.control = os.fdopen(os.open(path, os.O_RDWR | os.O_NONBLOCK), "r")
        GLib.io_add_watch(self.control, GLib.PRIORITY_DEFAULT, GLib.IO_IN, self.on_command)

    def on_command(self, *_):
        for line in self.control.read().splitlines():
            tool_id = core.command(line, self.numbers)
            if tool_id:
                self.activate(core.tool(tool_id))
        return True


def main():
    if sys.argv[1:] == ["windows"]:
        Gtk.init([])
        list_windows()
        return
    Gtk.init([])
    Desktop()
    Gtk.main()


if __name__ == "__main__":
    main()
