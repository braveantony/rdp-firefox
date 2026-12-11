#!/usr/bin/python3
"""Workspace mode desktop: the dock that switches between the tools.

  workspace.py            run the desktop (started by session.sh)
  workspace.py windows    print "name<TAB>active|-<TAB>WxH<TAB>class" for every window;
                          name is the tool's id, or the window class for other windows

Firefox opens by itself once per desktop. Clicking an icon in the dock, or
Ctrl+Alt+<its number> (openbox writes the number into the control pipe),
switches to the tool's window, or starts the tool when it has none.

The dock hides itself (core.Dock): the tools fill the whole screen, and the
dock comes up over their bottom when the pointer rests on the bottom edge.
It is drawn by hand: a rounded panel of icons, a dot under each open tool,
a bubble with the name over the icon under the pointer.
"""
import math
import os
import subprocess
import sys
import threading

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Wnck", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, GdkX11, GLib, Gtk, Pango, PangoCairo, Wnck  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
START_TIMEOUT = 180   # seconds a tool may take to show its window
CONTROL = "workspace-ctl"        # pipe in the session dir, written by the shortcuts
FIREFOX_OPENED = "firefox-opened"  # marker in the session dir
POINTER_POLL = 100    # ms between looks at the pointer
FAILED_PEEK = 5       # s the dock shows a tool that failed to start
BOUNCE = 0.9          # s per hop of a starting tool's icon
FRAME = 40            # ms between frames while an icon hops

# The home window behind the tools (seen only when none is open)
CSS = b"""
window.ws { background-color: #f4f4f1; color: #1f2328; font-family: "DejaVu Sans"; }
window.ws.dark { background-color: #1e1f22; color: #e8e8e6; }
.empty { font-size: 20px; color: #5f6670; }
.dark .empty { color: #a0a6ad; }
"""

# Dock colours (r, g, b, a). The panel is see-through over a blurred copy of
# what is behind it: X here has no compositor, so the dock takes that copy
# itself each time it comes up (and is solid when the copy is out of date).
LOOK = {
    "light": dict(panel=(0.96, 0.96, 0.97, 0.80), edge=(0, 0, 0, 0.14), dot=(0.15, 0.15, 0.17, 0.85),
                  bubble=(0.97, 0.97, 0.97, 1), bubble_edge=(0, 0, 0, 0.16), text=(0.1, 0.1, 0.12, 1),
                  hover=(0, 0, 0, 0.07), divider=(0, 0, 0, 0.18)),
    "dark": dict(panel=(0.16, 0.16, 0.17, 0.80), edge=(1, 1, 1, 0.14), dot=(0.92, 0.92, 0.94, 0.9),
                 bubble=(0.2, 0.2, 0.21, 1), bubble_edge=(1, 1, 1, 0.16), text=(0.93, 0.93, 0.95, 1),
                 hover=(1, 1, 1, 0.10), divider=(1, 1, 1, 0.22)),
}
BADGE = (0.92, 0.2, 0.2, 1)
TOGGLE_GLYPH = {"light": "☾", "dark": "☀"}          # what a press switches to
TOGGLE_TIP = {"light": "切換成深色", "dark": "切換成淺色"}
FONT = "DejaVu Sans, WenQuanYi Zen Hei"


def now():
    return GLib.get_monotonic_time() / 1e6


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


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def text_layout(cr, text, size, bold=False):
    layout = PangoCairo.create_layout(cr)
    font = Pango.FontDescription(FONT)
    font.set_absolute_size(size * Pango.SCALE)
    if bold:
        font.set_weight(Pango.Weight.BOLD)
    layout.set_font_description(font)
    layout.set_text(text, -1)
    return layout


class Desktop:
    def __init__(self):
        self.session = os.environ.get("WORKSPACE_SESSION_DIR") or GLib.get_user_runtime_dir()
        self.display = core.display_name(os.environ.get("DISPLAY"))
        self.theme_file = os.path.join(GLib.get_user_config_dir(), "rdp-workspace", "theme")
        self.theme = core.load_theme(self.theme_file)
        self.offered = ()      # tools with an icon, in dock order
        self.numbers = {}      # tool id -> shortcut number
        self.states = {}       # tool id -> one of core.STATES
        self.starting = {}     # tool id -> GLib timeout source
        self.failed = set()
        self.dock = core.Dock()
        self.geometry = core.Geometry(0)
        self.introduced = False  # the dock showed itself once a tool was up
        self.hover = None        # tool index or "toggle" under the pointer
        self.pressed = None
        self.backdrop = None     # blurred copy of the screen behind the panel
        self.animation = None
        self.icons = {t.id: GdkPixbuf.Pixbuf.new_from_file_at_size(
            os.path.join(HERE, t.icon), core.Geometry.ICON, core.Geometry.ICON) for t in core.TOOLS}

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        self.gdk_screen = Gdk.Screen.get_default()
        Gtk.StyleContext.add_provider_for_screen(
            self.gdk_screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.home = self.build_home()
        self.bar = self.build_bar()
        self.home.show_all()
        self.bar.get_child().show()
        self.layout()

        self.gdk_screen.connect("size-changed", lambda *_: self.layout())
        self.wnck = wnck_screen()
        for signal in ("window-opened", "window-closed", "active-window-changed"):
            self.wnck.connect(signal, lambda *_: self.windows_changed())
        self.refresh()
        self.listen()
        # An attached container may serve its socket only after the desktop is up
        GLib.timeout_add_seconds(2, lambda: self.refresh() or True)
        self.open_firefox_once()
        self.pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        GLib.timeout_add(POINTER_POLL, self.follow_pointer)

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
        win.set_keep_above(True)
        win.set_accept_focus(False)
        win.set_app_paintable(True)
        area = Gtk.DrawingArea()
        area.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
                        | Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
        area.connect("draw", self.draw)
        area.connect("motion-notify-event", lambda _w, e: self.point_at(self.geometry.hit(e.x, e.y)))
        area.connect("leave-notify-event", lambda *_: self.point_at(None))
        area.connect("button-press-event", self.on_press)
        area.connect("button-release-event", self.on_release)
        win.add(area)
        win.connect("realize", lambda *_: self.shape())
        return win

    # ---- layout --------------------------------------------------------

    def screen_size(self):
        display = Gdk.Display.get_default()
        area = (display.get_primary_monitor() or display.get_monitor(0)).get_geometry()
        return area.width, area.height

    def bar_origin(self):
        width, height = self.screen_size()
        w, h = self.geometry.size
        return (width - w) // 2, height - h

    def layout(self):
        width, height = self.screen_size()
        self.home.move(0, 0)
        self.home.resize(width, height)
        w, h = self.geometry.size
        self.bar.set_size_request(w, h)
        self.bar.resize(w, h)
        x, y = self.bar_origin()
        self.bar.move(x, y)
        px, py, pw, _ = self.geometry.panel
        self.dock.place(height, x + px, x + px + pw, y + py)
        self.shape()

    def shape(self):
        """Only the panel, and the bubble while it shows, belong to the
        window: the rest lets the tool behind it be seen and clicked."""
        if self.bar.get_window() is None:
            return
        region = cairo.Region([cairo.RectangleInt(*r) for r in self.shape_rows()])
        self.bar.shape_combine_region(region)
        self.bar.input_shape_combine_region(region)

    def shape_rows(self):
        g = self.geometry
        rows = core.rounded_rows(*g.panel, g.RADIUS)
        bubble = self.bubble_box()
        if bubble:
            x, y, w, h = bubble
            rows += core.rounded_rows(x, y, w, h, 7)
            rows += [(x + w // 2 - 6 + i, y + h + i, 12 - 2 * i, 1) for i in range(6)]
        return rows

    # ---- drawing -------------------------------------------------------

    def tip(self):
        if self.hover == "toggle":
            return TOGGLE_TIP[self.theme]
        if isinstance(self.hover, int) and self.hover < len(self.offered):
            t = self.offered[self.hover]
            return core.tooltip(t.label, self.states.get(t.id, "closed"), self.numbers[t.id])
        return None

    def bubble_box(self):
        """x, y, w, h of the bubble over the hovered item, kept inside the window."""
        text = self.tip()
        if text is None:
            return None
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        tw, th = text_layout(cr, text, 13).get_pixel_size()
        w, h = tw + 24, th + 12
        tools, toggle = self.geometry.centres()
        cx = toggle if self.hover == "toggle" else tools[self.hover]
        x = min(max(cx - w // 2, 2), self.geometry.size[0] - w - 2)
        return x, self.geometry.ABOVE - h - 9, w, h

    def draw(self, _area, cr):
        g = self.geometry
        look = LOOK[self.theme]
        px, py, pw, ph = g.panel
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        rounded(cr, px + 0.5, py + 0.5, pw - 1, ph - 1, g.RADIUS)
        if self.backdrop is not None:
            cr.save()
            cr.clip_preserve()
            Gdk.cairo_set_source_pixbuf(cr, self.backdrop, px, py)
            cr.paint()
            cr.restore()
        r, gr, b, a = look["panel"]
        cr.set_source_rgba(r, gr, b, a if self.backdrop is not None else 1)
        cr.fill_preserve()
        cr.set_source_rgba(*look["edge"])
        cr.set_line_width(1)
        cr.stroke()

        tools, toggle = g.centres()
        top = py + 8
        for i, t in enumerate(self.offered):
            cx, state = tools[i], self.states.get(t.id, "closed")
            lift = 0
            if state == "starting":
                lift = abs(math.sin(math.pi * now() / BOUNCE)) * 12
            Gdk.cairo_set_source_pixbuf(cr, self.icons[t.id], cx - g.ICON // 2, top - lift)
            cr.paint()
            if state in ("open", "active"):
                cr.set_source_rgba(*look["dot"])
                cr.arc(cx, py + ph - 8, 2.5, 0, 2 * math.pi)
                cr.fill()
            if state == "failed":
                bx, by = cx + g.ICON // 2 - 4, top + 2
                cr.set_source_rgba(*BADGE)
                cr.arc(bx, by, 10, 0, 2 * math.pi)
                cr.fill()
                layout = text_layout(cr, "!", 13, bold=True)
                lw, lh = layout.get_pixel_size()
                cr.set_source_rgba(1, 1, 1, 1)
                cr.move_to(bx - lw / 2, by - lh / 2)
                PangoCairo.show_layout(cr, layout)

        dx = g.divider() + 0.5
        cr.set_source_rgba(*look["divider"])
        cr.move_to(dx, py + 14)
        cr.line_to(dx, py + ph - 14)
        cr.stroke()

        cy = py + ph // 2 - 2
        if self.hover == "toggle":
            cr.set_source_rgba(*look["hover"])
            cr.arc(toggle, cy, 18, 0, 2 * math.pi)
            cr.fill()
        layout = text_layout(cr, TOGGLE_GLYPH[self.theme], 20)
        lw, lh = layout.get_pixel_size()
        cr.set_source_rgba(*look["text"])
        cr.move_to(toggle - lw / 2, cy - lh / 2)
        PangoCairo.show_layout(cr, layout)

        bubble = self.bubble_box()
        if bubble:
            x, y, w, h = bubble
            rounded(cr, x + 0.5, y + 0.5, w - 1, h - 1, 7)
            cr.set_source_rgba(*look["bubble"])
            cr.fill_preserve()
            cr.set_source_rgba(*look["bubble_edge"])
            cr.stroke()
            mx = x + w // 2
            cr.move_to(mx - 6, y + h - 1)
            cr.line_to(mx, y + h + 5)
            cr.line_to(mx + 6, y + h - 1)
            cr.set_source_rgba(*look["bubble"])
            cr.fill()
            layout = text_layout(cr, self.tip(), 13)
            cr.set_source_rgba(*look["text"])
            cr.move_to(x + 12, y + 6)
            PangoCairo.show_layout(cr, layout)
        return True

    def take_backdrop(self):
        """A blurred copy of the screen where the panel will be (taken before
        the dock is mapped, so it shows the tool, not the dock)."""
        x, y = self.bar_origin()
        px, py, pw, ph = self.geometry.panel
        try:
            shot = Gdk.pixbuf_get_from_window(Gdk.get_default_root_window(), x + px, y + py, pw, ph)
            small = shot.scale_simple(max(pw // 12, 1), max(ph // 12, 1), GdkPixbuf.InterpType.BILINEAR)
            self.backdrop = small.scale_simple(pw, ph, GdkPixbuf.InterpType.BILINEAR)
        except Exception:   # noqa: BLE001 - only the look suffers: an opaque panel
            self.backdrop = None

    def windows_changed(self):
        # What is behind a dock already up has changed, and the dock cannot
        # copy it again while it covers it: solid until it next comes up
        if self.bar.get_visible():
            self.backdrop = None
        self.refresh()

    def redraw(self):
        self.shape()
        self.bar.queue_draw()

    def animate(self):
        """Keep frames coming while a starting icon hops on a visible dock."""
        wanted = self.bar.get_visible() and "starting" in self.states.values()
        if wanted and self.animation is None:
            self.animation = GLib.timeout_add(FRAME, self.frame)
        elif not wanted and self.animation is not None:
            GLib.source_remove(self.animation)
            self.animation = None

    def frame(self):
        self.bar.queue_draw()
        return True

    # ---- pointer -------------------------------------------------------

    def point_at(self, item):
        if item != self.hover:
            self.hover = item
            self.redraw()

    def on_press(self, _w, event):
        self.pressed = self.geometry.hit(event.x, event.y)
        return True

    def on_release(self, _w, event):
        item = self.geometry.hit(event.x, event.y)
        if event.button != 1 or item is None or item != self.pressed:
            return True
        if item == "toggle":
            self.toggle_theme()
        elif item < len(self.offered):
            self.activate(self.offered[item])
        return True

    # ---- showing and hiding the dock -----------------------------------
    # No strut: maximized tools keep the full height whether the dock is up
    # or not, so showing or hiding it never resizes a window.

    def follow_pointer(self):
        _, x, y = self.pointer.get_position()
        self.dock.pointer(x, y, now())
        self.show_bar()
        return True

    def show_bar(self):
        if self.dock.shown != self.bar.get_visible():
            if self.dock.shown:
                self.take_backdrop()
                self.bar.move(*self.bar_origin())
                self.bar.show()
                self.shape()
            else:
                self.bar.hide()
                self.hover = None
        self.animate()

    # ---- theme ---------------------------------------------------------

    def apply_theme(self):
        context = self.home.get_style_context()
        (context.add_class if self.theme == "dark" else context.remove_class)("dark")
        self.redraw()

    def toggle_theme(self):
        self.theme = core.other_theme(self.theme)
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
        offered = tuple(t for t in core.TOOLS if core.available(t))
        if offered != self.offered:
            self.offered = offered
            self.geometry = core.Geometry(len(offered))
            self.hover = None
            self.layout()
        self.numbers = core.numbers(self.offered)
        any_window = False
        for t in core.TOOLS:
            s = core.state(t, classes, active, t.id in self.starting, t.id in self.failed)
            if s in ("open", "active"):
                self.settle(t)
                any_window = True
            self.states[t.id] = s
        # Up while a tool starts, and while no tool is open (the home screen
        # points at the dock); once the first tool is up, a few seconds so a
        # new user sees where the dock is
        self.dock.hold(bool(self.starting) or not any_window, now())
        if any_window and not self.introduced:
            self.introduced = True
            self.dock.peek(now(), core.Dock.INTRO)
        self.show_bar()
        last = len(self.offered)
        self.empty.set_text("" if any_window else
                            f"按下方的圖示，或按 Ctrl+Alt+1～{last}，開啟程式" if last > 1 else
                            "按下方的圖示，或按 Ctrl+Alt+1，開啟 Firefox")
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
        self.dock.peek(now(), FAILED_PEEK)
        self.refresh()

    def activate(self, t):
        self.dock.picked()    # a tool that has to start holds it up again in refresh()
        windows = self.tool_windows(t)
        if windows:
            # A shortcut comes without a Gtk event; with timestamp 0 openbox
            # raises the window but leaves the focus where it was. The home
            # window, as the dock may be hidden.
            when = Gtk.get_current_event_time() or GdkX11.x11_get_server_time(self.home.get_window())
            windows[-1].activate(when)
            self.show_bar()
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
