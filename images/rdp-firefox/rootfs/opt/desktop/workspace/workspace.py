#!/usr/bin/python3
"""Workspace mode desktop: the home page (one card per tool) and the dock.

  workspace.py            run the desktop (started by session.sh)
  workspace.py windows    print "name<TAB>active|-<TAB>WxH<TAB>class" for every window;
                          name is the tool's id, or the window class for other windows

After login the home page shows a card per deployed tool; nothing opens by
itself. Clicking a card, an icon in the dock, or Ctrl+Alt+<its number>
(openbox writes the number into the control pipe) switches to the tool's
window, or starts the tool when it has none.

The dock (core.Dock) is a slim bar across the bottom of the screen. Pinned,
the default, tools end above it; auto-hide, they fill the screen and the bar
comes up over their bottom when the pointer rests on the bottom edge. The
home page has no dock: the cards do its job. It is drawn by hand: the icons
in the middle of the bar, a dot under each open tool, a bubble with the name
over the icon under the pointer.
"""
import math
import os
import subprocess
import sys
import threading
import time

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
POINTER_POLL = 100    # ms between looks at the pointer
FAILED_PEEK = 5       # s the dock shows a tool that failed to start
BOUNCE = 0.9          # s per hop of a starting tool's icon
FRAME = 40            # ms between frames while an icon hops

CARD_ICON = 128
CARD = 320

# The home page behind the tools. Light first; .dark overrides.
CSS = b"""
window.ws { background-color: #f4f4f1; color: #1f2328; font-family: "DejaVu Sans"; }
window.ws.dark { background-color: #1e1f22; color: #e8e8e6; }

.ws button { background-image: none; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none;
  color: inherit; padding: 0; outline-color: #1f5fbf; outline-width: 2px; outline-offset: 4px; }
.dark button { outline-color: #7fb0ff; }

button.card { background-color: #ffffff; border: 1px solid #d9d9d3; border-radius: 12px;
  font-size: 32px; font-weight: bold; }
button.card:hover { border-color: #1f5fbf; box-shadow: inset 0 0 0 1px #1f5fbf; }
button.card:active { background-color: #e6edf9; }
button.card.starting { color: #5f6670; }
button.card.starting image { opacity: 0.35; }
button.card.failed { border-color: #1f2328; box-shadow: inset 0 0 0 1px #1f2328; }
.dark button.card { background-color: #2a2c30; border-color: #3c3f45; }
.dark button.card:hover { border-color: #7fb0ff; box-shadow: inset 0 0 0 1px #7fb0ff; }
.dark button.card:active { background-color: #363b45; }
.dark button.card.starting { color: #a0a6ad; }
.dark button.card.failed { border-color: #e8e8e6; box-shadow: inset 0 0 0 1px #e8e8e6; }

.badge { background-color: #1f2328; color: #ffffff; border-radius: 16px;
  min-width: 32px; min-height: 32px; font-size: 20px; font-weight: bold; }
.dark .badge { background-color: #e8e8e6; color: #1e1f22; }

progressbar trough { min-height: 4px; min-width: 128px; border: none; border-radius: 2px; background-color: #d9d9d3; }
progressbar progress { min-height: 4px; border: none; border-radius: 2px; background-color: #1f5fbf; }
.dark progressbar trough { background-color: #3c3f45; }
.dark progressbar progress { background-color: #7fb0ff; }

button.toggle { background-color: transparent; border: 1px solid #d9d9d3; border-radius: 12px; font-size: 20px; }
button.toggle:hover { border-color: #1f5fbf; }
.dark button.toggle { border-color: #3c3f45; }
.dark button.toggle:hover { border-color: #7fb0ff; }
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
PIN_TIP = {"pinned": "固定顯示 · 按一下改成自動隱藏", "autohide": "自動隱藏 · 按一下改成固定顯示"}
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
        self.mode_file = os.path.join(GLib.get_user_config_dir(), "rdp-workspace", "dock")
        self.mode = core.load_choice(self.mode_file, core.DOCK_MODES)
        self.offered = ()      # tools with an icon, in dock order
        self.numbers = {}      # tool id -> shortcut number
        self.states = {}       # tool id -> one of core.STATES
        self.starting = {}     # tool id -> GLib timeout source
        self.failed = set()
        self.wanted = None     # tool id the user asked for last (card, dock or shortcut)
        self.settling = {}     # tool id -> until when its first window counts as new
        self.dock = core.Dock(pinned=self.mode == "pinned")
        self.geometry = core.Geometry(0)
        self.introduced = False  # the dock showed itself once a tool was up
        self.hover = None        # tool index or button name under the pointer
        self.pressed = None
        self.backdrop = None     # blurred copy of the screen behind the panel
        self.animation = None
        self.pulsing = None
        self.cards = {}          # tool id -> widgets of its card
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
        """The home page behind the tools: a card per deployed tool, and the
        theme toggle at the top right. Seen after login and whenever no tool
        window covers it."""
        win = self.window("workspace-home", Gdk.WindowTypeHint.DESKTOP)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=32)
        row.set_halign(Gtk.Align.CENTER)
        row.set_valign(Gtk.Align.CENTER)
        for t in core.TOOLS:
            image = Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(
                os.path.join(HERE, t.icon), CARD_ICON, CARD_ICON))
            label = Gtk.Label(label=t.label)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=40)
            box.set_valign(Gtk.Align.CENTER)
            box.pack_start(image, False, False, 0)
            box.pack_start(label, False, False, 0)
            progress = Gtk.ProgressBar()
            progress.set_halign(Gtk.Align.CENTER)
            progress.set_valign(Gtk.Align.END)
            progress.set_margin_bottom(24)
            progress.set_no_show_all(True)
            badge = Gtk.Label(label="!")
            badge.get_style_context().add_class("badge")
            badge.set_halign(Gtk.Align.END)
            badge.set_valign(Gtk.Align.START)
            badge.set_margin_top(16)
            badge.set_margin_end(16)
            badge.set_no_show_all(True)
            overlay = Gtk.Overlay()
            overlay.add(box)
            overlay.add_overlay(progress)
            overlay.add_overlay(badge)
            button = Gtk.Button()
            button.add(overlay)
            button.set_size_request(CARD, CARD)
            button.get_style_context().add_class("card")
            button.connect("clicked", lambda _b, tool=t: self.activate(tool))
            button.set_no_show_all(True)
            overlay.show_all()
            row.pack_start(button, False, False, 0)
            self.cards[t.id] = dict(button=button, progress=progress, badge=badge)
        self.home_toggle = Gtk.Button()
        self.home_toggle.get_style_context().add_class("toggle")
        self.home_toggle.set_size_request(48, 48)
        self.home_toggle.get_accessible().set_name("切換深色與淺色")
        self.home_toggle.connect("clicked", lambda *_: self.toggle_theme())
        self.home_toggle.set_halign(Gtk.Align.END)
        self.home_toggle.set_valign(Gtk.Align.START)
        self.home_toggle.set_margin_top(24)
        self.home_toggle.set_margin_end(24)
        overlay = Gtk.Overlay()
        overlay.add(row)
        overlay.add_overlay(self.home_toggle)
        win.add(overlay)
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
        win.connect("realize", lambda *_: (self.shape(), self.reserve()))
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
        self.home.set_size_request(width, height)
        self.home.resize(width, height)
        w, h = self.geometry.size
        self.geometry = core.Geometry(self.geometry.count, width)
        w, h = self.geometry.size
        self.bar.set_size_request(w, h)
        self.bar.resize(w, h)
        x, y = self.bar_origin()
        self.bar.move(x, y)
        px, py, pw, _ = self.geometry.panel
        self.dock.place(height, x + px, x + px + pw, y + py)
        self.shape()
        self.reserve()

    def reserve(self):
        """Pinned, the window manager keeps maximized tools above the bar
        (a strut); auto-hide, they take the whole screen and the dock comes
        over them."""
        gdk_window = self.bar.get_window()
        if gdk_window is None:
            return
        g = self.geometry
        height = g.PANEL if self.mode == "pinned" else 0
        value = core.strut(self.screen_size()[0], height)
        for prop, cells in (("_NET_WM_STRUT_PARTIAL", value), ("_NET_WM_STRUT", ", ".join(value.split(", ")[:4]))):
            subprocess.run(["xprop", "-id", str(gdk_window.get_xid()), "-f", prop, "32c", "-set", prop, cells],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def shape(self):
        """Only the bar, and the bubble while it shows, belong to the
        window: the rest lets the tool behind it be seen and clicked."""
        if self.bar.get_window() is None:
            return
        region = cairo.Region([cairo.RectangleInt(*r) for r in self.shape_rows()])
        self.bar.shape_combine_region(region)
        self.bar.input_shape_combine_region(region)

    def shape_rows(self):
        g = self.geometry
        rows = [g.panel]
        bubble = self.bubble_box()
        if bubble:
            x, y, w, h = bubble
            rows += core.rounded_rows(x, y, w, h, 7)
            rows += [(x + w // 2 - 6 + i, y + h + i, 12 - 2 * i, 1) for i in range(6)]
        return rows

    # ---- drawing -------------------------------------------------------

    def tip(self):
        if self.hover == "theme":
            return TOGGLE_TIP[self.theme]
        if self.hover == "pin":
            return PIN_TIP[self.mode]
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
        tools, buttons = self.geometry.centres()
        cx = buttons[self.hover] if self.hover in buttons else tools[self.hover]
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

        if self.backdrop is not None:
            Gdk.cairo_set_source_pixbuf(cr, self.backdrop, px, py)
            cr.paint()
        r, gr, b, a = look["panel"]
        cr.set_source_rgba(r, gr, b, a if self.backdrop is not None else 1)
        cr.rectangle(px, py, pw, ph)
        cr.fill()
        cr.set_source_rgba(*look["edge"])       # a hairline along the top, no frame
        cr.set_line_width(1)
        cr.move_to(px, py + 0.5)
        cr.line_to(px + pw, py + 0.5)
        cr.stroke()

        tools, buttons = g.centres()
        top = py + 4
        for i, t in enumerate(self.offered):
            cx, state = tools[i], self.states.get(t.id, "closed")
            lift = 0
            if state == "starting":
                lift = abs(math.sin(math.pi * now() / BOUNCE)) * 7
            Gdk.cairo_set_source_pixbuf(cr, self.icons[t.id], cx - g.ICON // 2, top - lift)
            cr.paint()
            if state in ("open", "active"):
                cr.set_source_rgba(*look["dot"])
                cr.arc(cx, py + ph - 4, 2, 0, 2 * math.pi)
                cr.fill()
            if state == "failed":
                bx, by = cx + g.ICON // 2 - 4, top + 2
                cr.set_source_rgba(*BADGE)
                cr.arc(bx, by, 8, 0, 2 * math.pi)
                cr.fill()
                layout = text_layout(cr, "!", 11, bold=True)
                lw, lh = layout.get_pixel_size()
                cr.set_source_rgba(1, 1, 1, 1)
                cr.move_to(bx - lw / 2, by - lh / 2)
                PangoCairo.show_layout(cr, layout)

        dx = g.divider() + 0.5
        cr.set_source_rgba(*look["divider"])
        cr.move_to(dx, py + 9)
        cr.line_to(dx, py + ph - 9)
        cr.stroke()

        cy = py + ph // 2 - 2
        for name, bx in buttons.items():
            if self.hover == name:
                cr.set_source_rgba(*look["hover"])
                cr.arc(bx, cy, 15, 0, 2 * math.pi)
                cr.fill()
        self.draw_pin(cr, buttons["pin"], cy, look)
        layout = text_layout(cr, TOGGLE_GLYPH[self.theme], 16)
        lw, lh = layout.get_pixel_size()
        cr.set_source_rgba(*look["text"])
        cr.move_to(buttons["theme"] - lw / 2, cy - lh / 2)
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

    def draw_pin(self, cr, x, y, look):
        """A push pin: upright and filled when pinned, tilted and hollow
        when the dock hides itself."""
        cr.save()
        cr.translate(x, y)
        if self.mode != "pinned":
            cr.rotate(math.pi / 4)
        cr.set_source_rgba(*look["text"])
        cr.set_line_width(1.4)
        cr.move_to(-4, -7)          # head
        cr.line_to(4, -7)
        cr.line_to(2, -1)
        cr.line_to(5, 2)
        cr.line_to(-5, 2)
        cr.line_to(-2, -1)
        cr.close_path()
        if self.mode == "pinned":
            cr.fill_preserve()
        cr.stroke()
        cr.move_to(0, 2)            # needle
        cr.line_to(0, 8)
        cr.stroke()
        cr.restore()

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
        if item == "theme":
            self.toggle_theme()
        elif item == "pin":
            self.toggle_mode()
        elif item < len(self.offered):
            self.activate(self.offered[item])
        return True

    # ---- showing and hiding the dock -----------------------------------
    # Auto-hide sets no strut: maximized tools keep the full height whether
    # the dock is up or not, so showing or hiding it never resizes a window.

    def follow_pointer(self):
        _, x, y = self.pointer.get_position()
        self.dock.pointer(x, y, now())
        self.show_bar()
        return True

    def show_bar(self):
        if self.dock.up != self.bar.get_visible():
            if self.dock.up:
                # Pinned, only the home page is behind it: no copy to blur
                self.backdrop = None
                if self.mode != "pinned":
                    self.take_backdrop()
                self.bar.move(*self.bar_origin())
                self.bar.show()
                self.shape()
            else:
                self.bar.hide()
                self.hover = None
        self.animate()

    def toggle_mode(self):
        self.mode = core.other(core.DOCK_MODES, self.mode)
        try:
            core.save_choice(self.mode_file, self.mode)
        except OSError as e:
            print(f"[workspace] cannot save the dock mode: {e}", file=sys.stderr, flush=True)
        self.dock.pin(self.mode == "pinned")
        self.backdrop = None
        self.reserve()
        self.show_bar()
        self.redraw()

    # ---- theme ---------------------------------------------------------

    def apply_theme(self):
        context = self.home.get_style_context()
        (context.add_class if self.theme == "dark" else context.remove_class)("dark")
        # set_label rebuilds the button's child even for the same text, and
        # refresh() comes here every 2 s: the repaint, joined with a card's,
        # left a faint rectangle on the home page (the RDP codecs are lossy)
        if self.home_toggle.get_label() != TOGGLE_GLYPH[self.theme]:
            self.home_toggle.set_label(TOGGLE_GLYPH[self.theme])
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
            self.geometry = core.Geometry(len(offered), self.screen_size()[0])
            self.hover = None
            self.layout()
        self.numbers = core.numbers(self.offered)
        any_window = False
        for t in core.TOOLS:
            s = core.state(t, classes, active, t.id in self.starting, t.id in self.failed)
            if s in ("open", "active"):
                if self.settle(t):
                    self.settling[t.id] = now() + core.SETTLE
                any_window = True
            self.states[t.id] = s
            card = self.cards[t.id]
            context = card["button"].get_style_context()
            for name in core.STATES:
                (context.add_class if name == s else context.remove_class)(name)
            card["progress"].set_visible(s == "starting")
            card["badge"].set_visible(s == "failed")
            card["button"].set_visible(t in self.offered)
        # No dock on the home page: the cards do its job. Auto-hide, it is up
        # while a tool starts over another tool's window, and when the first
        # tool is up, a few seconds so a new user sees where it is
        self.dock.enabled = any_window
        self.dock.hold(bool(self.starting) and any_window, now())
        if any_window and not self.introduced:
            self.introduced = True
            self.dock.peek(now(), core.Dock.INTRO)
        self.show_bar()
        self.apply_theme()
        # Ctrl+Alt+3 right after the Firefox card: Firefox, still starting,
        # takes the focus from JupyterLab; give it back
        front = core.owner(active) if active else None
        back = core.give_back(self.wanted, front.id if front else None, self.settling, now())
        if back:
            self.raise_tool(core.tool(back))

    def settle(self, t):
        """Ends a start; True if the tool was starting."""
        source = self.starting.pop(t.id, None)
        if source:
            GLib.source_remove(source)
        self.failed.discard(t.id)
        return bool(source)

    def fail(self, t, why):
        print(f"[workspace] {t.id}: {why}", file=sys.stderr, flush=True)
        self.settle(t)
        self.failed.add(t.id)
        self.dock.peek(now(), FAILED_PEEK)
        self.refresh()

    def raise_tool(self, t):
        """Brings the tool's newest window to the front; False if it has none."""
        windows = self.tool_windows(t)
        if not windows:
            return False
        # A shortcut comes without a Gtk event; with timestamp 0 openbox
        # raises the window but leaves the focus where it was. The home
        # window, as the dock may be hidden.
        when = Gtk.get_current_event_time() or GdkX11.x11_get_server_time(self.home.get_window())
        windows[-1].activate(when)
        self.show_bar()
        return True

    def activate(self, t):
        self.wanted = t.id
        self.dock.picked()    # a tool that has to start holds it up again in refresh()
        if self.raise_tool(t):
            return
        if t.id in self.starting:
            return
        self.failed.discard(t.id)
        if self.pulsing is None:
            self.pulsing = GLib.timeout_add(150, self.pulse)
        self.starting[t.id] = GLib.timeout_add_seconds(
            START_TIMEOUT, lambda: self.fail(t, f"no window after {START_TIMEOUT}s") or False)
        self.refresh()
        threading.Thread(target=self.launch, args=(t,), daemon=True).start()

    def pulse(self):
        for tool_id in self.starting:
            self.cards[tool_id]["progress"].pulse()
        if not self.starting:
            self.pulsing = None
        return bool(self.starting)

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
        try:
            profile = core.private_dir(os.path.join(core.private_dir(self.session), f"firefox-{t.id}"))
            command = ["firefox", "--new-instance", "--profile", profile]
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            return False, str(e)
        return True, ""

    # ---- shortcuts -----------------------------------------------------

    def listen(self):
        """Ctrl+Alt+<n> in openbox's rc.xml writes "<n>" into this pipe."""
        try:
            path = core.private_fifo(os.path.join(core.private_dir(self.session), CONTROL))
        except OSError as e:
            print(f"[workspace] no shortcuts: {e}", file=sys.stderr)
            return
        # Opened for writing too, so the pipe never reports end-of-file
        self.control = os.fdopen(os.open(path, os.O_RDWR | os.O_NONBLOCK), "r")
        GLib.io_add_watch(self.control, GLib.PRIORITY_DEFAULT, GLib.IO_IN, self.on_command)

    def on_command(self, *_):
        for line in self.control.read().splitlines():
            tool_id = core.command(line, self.numbers)
            if tool_id:
                self.activate(core.tool(tool_id))
        return True


def wait_for_window_manager(seconds=15):
    """session.sh starts openbox and this together; a window mapped while
    openbox is still starting up can be lost, so let it come up first."""
    screen = Gdk.Screen.get_default()
    end = time.monotonic() + seconds
    while GdkX11.X11Screen.get_window_manager_name(screen) == "unknown" and time.monotonic() < end:
        time.sleep(0.2)
    time.sleep(0.5)   # openbox announces itself before it has taken the existing windows


def main():
    if sys.argv[1:] == ["windows"]:
        Gtk.init([])
        list_windows()
        return
    Gtk.init([])
    wait_for_window_manager()
    Desktop()
    Gtk.main()


if __name__ == "__main__":
    main()
