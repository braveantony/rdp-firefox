"""Workspace mode: the parts that need no X server.

The dock shows up to three tools. Firefox runs here; VSCodium and JupyterLab
run in other containers of the pod and are started by asking their launcher
over a unix socket. Those containers are optional: a tool whose container
serves no socket gets no tab and no shortcut.
"""
import os
import re
import socket
import stat
from dataclasses import dataclass

# The dock's colours: the same whichever tool is in front; the user picks
THEMES = ("light", "dark")
# How the dock behaves; the user picks, the first is the default
DOCK_MODES = ("pinned", "autohide")
STATES = ("closed", "starting", "failed", "open", "active")


@dataclass(frozen=True)
class Tool:
    id: str
    label: str
    icon: str            # image file (relative to this directory)
    classes: tuple       # WM_CLASS names of its windows, lower case
    socket: str = ""     # launcher socket, for tools in other containers

    def owns(self, wm_class):
        return (wm_class or "").lower() in self.classes


TOOLS = (
    Tool("firefox", "Firefox", "/usr/share/icons/hicolor/128x128/apps/firefox.png",
         ("firefox", "firefox-default", "navigator")),
    Tool("vscode", "VSCodium", "icons/vscodium.png", ("vscodium", "codium", "com.visualstudio.codeoss"),
         socket=os.environ.get("VSCODE_SOCKET", "/run/rdp-workspace/vscode.sock")),
    Tool("jupyter", "JupyterLab", "icons/jupyterlab.svg", ("jupyterlab-desktop", "jupyterlab"),
         socket=os.environ.get("JUPYTER_SOCKET", "/run/rdp-workspace/jupyter.sock")),
)


def available(t):
    """A tool from another container is offered only while that container serves
    its socket, so a container left out of the pod has no tab."""
    return not t.socket or os.path.exists(t.socket)


def numbers(tools):
    """Shortcut number of each offered tool: Ctrl+Alt+1, 2, 3 in toolbar order.
    `tools` are the offered ones, so a missing container leaves no gap."""
    return {t.id: n for n, t in enumerate(tools, 1)}


def tooltip(label, state, number):
    """The bubble over a tool's icon: its name, then its shortcut, or what is
    going on while it starts or after it failed to."""
    rest = {"starting": "啟動中…", "failed": "啟動失敗，按一下重試"}.get(state, f"Ctrl+Alt+{number}")
    return f"{label} · {rest}"


@dataclass(frozen=True)
class Geometry:
    """Where things are in the dock's window: a slim bar across the bottom
    of the screen with the icons centred on it, and room above it for the
    bubble. Only the bar (and the bubble, while it shows) are part of the
    window's shape; pinned, the bar's height is what tools give up.
    """
    count: int              # tools with an icon
    width: int = 1280       # the screen's
    ICON = 32
    CELL = 44               # one icon and the space around it
    PAD = 8                 # space before the first and after the last item
    PANEL = 46              # bar height
    DIVIDER = 13            # the line before the two buttons, with its space
    TOGGLE = 36             # each button: pinned / auto-hide, then light / dark
    ABOVE = 40              # room for the bubble

    @property
    def items_width(self):
        return 2 * self.PAD + self.count * self.CELL + self.DIVIDER + 2 * self.TOGGLE

    @property
    def size(self):
        return self.width, self.ABOVE + self.PANEL

    @property
    def panel(self):
        """x, y, width, height of the bar in the window."""
        return 0, self.ABOVE, self.width, self.PANEL

    def start(self):
        """x of the first item's cell: the items sit in the middle."""
        return (self.width - self.items_width) // 2 + self.PAD

    def centres(self):
        """x of the middle of each tool's icon, and of each button by name."""
        x0 = self.start()
        tools = [x0 + i * self.CELL + self.CELL // 2 for i in range(self.count)]
        b0 = x0 + self.count * self.CELL + self.DIVIDER + self.TOGGLE // 2
        return tools, {"pin": b0, "theme": b0 + self.TOGGLE}

    def divider(self):
        return self.start() + self.count * self.CELL + self.DIVIDER // 2

    def hit(self, x, y):
        """What (x, y) in the window points at: a tool's index, a button's
        name ("pin", "theme") or None."""
        px, py, pw, ph = self.panel
        if not (px <= x < px + pw and py <= y < py + ph):
            return None
        tools, buttons = self.centres()
        for i, cx in enumerate(tools):
            if abs(x - cx) < self.CELL // 2:
                return i
        return next((name for name, cx in buttons.items() if abs(x - cx) < self.TOGGLE // 2), None)


def rounded_rows(x, y, w, h, r):
    """A rounded rectangle as rectangles (x, y, w, h), one per row near the
    corners: the window's shape, which an X server without a compositor
    needs to show what is behind the corners."""
    rows = []
    for dy in range(r):
        inset = r - int(round((r * r - (r - dy - 0.5) ** 2) ** 0.5))
        rows.append((x + inset, y + dy, w - 2 * inset, 1))
        rows.append((x + inset, y + h - 1 - dy, w - 2 * inset, 1))
    rows.append((x, y + r, w, h - 2 * r))
    return rows


def command(line, numbers):
    """The tool id a shortcut asks for ("2" or "vscode"), or None."""
    line = line.strip()
    for tool_id, n in numbers.items():
        if line in (tool_id, str(n)):
            return tool_id
    return None


def owner(wm_class):
    """The tool a window belongs to, or None."""
    return next((t for t in TOOLS if t.owns(wm_class)), None)


def tool(tool_id):
    return next(t for t in TOOLS if t.id == tool_id)


SETTLE = 3.0   # s a tool's first window may still take the focus by itself


def give_back(wanted, active, settling, at):
    """The tool to bring back to the front, or None.

    openbox focuses a new window, and Firefox asks for the focus again once
    it has loaded. When the user asked for another tool (`wanted`) while
    this one started, that request is the newer one. settling: tool id ->
    time until which its first window counts as new; active: the tool in
    front; at: now.
    """
    if wanted is None or active is None or active == wanted:
        return None
    return wanted if settling.get(active, 0) > at else None


def display_name(display):
    """":10.0" -> ":10". The launchers accept a local display without a screen."""
    m = re.fullmatch(r":(\d{1,4})(\.\d+)?", display or "")
    if not m:
        raise ValueError(f"not a local X display: {display!r}")
    return f":{m.group(1)}"


def private_dir(path):
    """Create the directory `path` for this account alone, or take the one
    already there only when this account owns it and nobody else can use it.
    Raises PermissionError otherwise: a directory another account made could
    be read or swapped by it (a Firefox profile, the session directory)."""
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    return _private(path, stat.S_ISDIR, "directory")


def private_fifo(path):
    """private_dir for a named pipe: the shortcut pipe of the session."""
    try:
        os.mkfifo(path, 0o600)
    except FileExistsError:
        pass
    return _private(path, stat.S_ISFIFO, "pipe")


def _private(path, is_kind, kind):
    st = os.lstat(path)
    if not is_kind(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError(f"{path} is not a {kind} of this account alone")
    return path


def request(path, display, timeout=5.0):
    """Ask a launcher to start its program on `display`. Returns (ok, reason)."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(f"{display}\n".encode())
            reply = s.makefile().readline().strip()
    except OSError as e:
        return False, str(e) or e.__class__.__name__
    if reply == "OK":
        return True, ""
    if reply.startswith("ERR"):
        return False, reply[3:].strip() or "refused"
    return False, f"unexpected reply: {reply!r}" if reply else "no reply"


def state(t, classes, active, starting, failed):
    """One of closed / starting / failed / open / active.

    classes: WM_CLASS of every open window; active: WM_CLASS of the focused one.
    A window of the tool wins over an earlier "starting" or "failed" mark.
    """
    if any(t.owns(c) for c in classes):
        return "active" if t.owns(active) else "open"
    if starting:
        return "starting"
    if failed:
        return "failed"
    return "closed"


def load_choice(path, choices):
    """A choice the user made, kept in a file of the account; the first of
    `choices` when there is none or it is not one of them."""
    try:
        with open(path) as f:
            value = f.read().strip()
    except OSError:
        return choices[0]
    return value if value in choices else choices[0]


def save_choice(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(value + "\n")


def other(choices, value):
    """The other one of a pair of choices."""
    return choices[1] if value == choices[0] else choices[0]


def load_theme(path):
    return load_choice(path, THEMES)


save_theme = save_choice


def other_theme(theme):
    return other(THEMES, theme)


def strut(screen_width, height):
    """_NET_WM_STRUT_PARTIAL value that keeps `height` px free at the bottom."""
    return f"0, 0, 0, {height}, 0, 0, 0, 0, 0, 0, 0, {screen_width - 1}"


class Dock:
    """When the dock shows.

    Never while no tool window is open: the home page's cards do its job.
    Pinned (the default), it is always up and the tools end above it.
    Auto-hide, it is hidden like a dock that hides itself: the pointer
    resting on the bottom edge brings it up over the tool in front; it goes
    when a tool is picked or the pointer has been off it for LINGER seconds.
    Nothing at the edge takes clicks: the pointer is sampled. Time and
    pointer come in as arguments, so this needs no X server.
    """
    EDGE = 2        # px at the bottom of the screen that call the bar
    DWELL = 0.15    # s on the edge before it comes, so a pass over it does not
    LINGER = 1.0    # s it stays after the pointer leaves it
    INTRO = 3.0     # s it shows after login, so a new user sees it once

    def __init__(self, pinned=True):
        self.pinned = pinned
        self.enabled = False    # a tool window is open
        self.screen_height = 0
        self.area = (0, 0, 0)   # left, right, top of the panel on the screen
        self.shown = False
        self.held = False       # shown whatever the pointer does
        self.hide_at = None     # when it goes, while the pointer is off it
        self.edge_since = None
        self.armed = True       # the edge calls it again only once the pointer left the edge

    @property
    def up(self):
        return self.enabled and (self.pinned or self.shown)

    def pin(self, pinned):
        """Switch between pinned and auto-hide. Pressed on the dock itself,
        so auto-hide starts hidden, like after a pick."""
        self.pinned = pinned
        self.shown = False
        self.hide_at = None
        self.armed = False

    def place(self, screen_height, left, right, top):
        """Where the panel is: the pointer on it (or below it) keeps it up."""
        self.screen_height = screen_height
        self.area = (left, right, top)

    def peek(self, now, seconds):
        """Show it for `seconds` (or longer, if it was going to stay longer)."""
        self.shown = True
        self.hide_at = max(self.hide_at or now, now + seconds)

    def hold(self, held, now):
        """Keep it up while `held`, e.g. while the tool picked starts; once
        released (its window is up) it goes, as after any pick."""
        was = self.held
        self.held = held
        if held:
            self.shown = True
        elif was:
            self.picked()

    def picked(self):
        """A tool was chosen: out of the way at once, unless held."""
        if self.held:
            return
        self.shown = False
        self.hide_at = None
        self.armed = False

    def pointer(self, x, y, now):
        """Feed the pointer's position; returns whether the dock is up."""
        self.follow(x, y, now)
        return self.up

    def follow(self, x, y, now):
        at_edge = y >= self.screen_height - self.EDGE
        if not at_edge:
            self.armed = True
            self.edge_since = None
        if not self.shown:
            if at_edge and self.armed:
                self.edge_since = now if self.edge_since is None else self.edge_since
                if now - self.edge_since >= self.DWELL:
                    self.shown, self.hide_at = True, None
            return self.shown
        if self.held:
            return True
        left, right, top = self.area
        if left <= x < right and y >= top:   # on the panel
            self.hide_at = None
            return True
        if self.hide_at is None:
            self.hide_at = now + self.LINGER
        elif now >= self.hide_at:
            self.shown, self.hide_at = False, None
        return self.shown
