"""Workspace mode: the parts that need no X server.

The toolbar shows up to three tools. Firefox runs here; VSCodium and JupyterLab
run in other containers of the pod and are started by asking their launcher
over a unix socket. Those containers are optional: a tool whose container
serves no socket gets no tab and no shortcut.
"""
import os
import re
import socket
from dataclasses import dataclass

# Toolbar look: "auto" follows the current tool, the other two pin it
THEMES = ("auto", "light", "dark")
STATE_TEXT = {"closed": "未開啟", "starting": "啟動中…", "failed": "啟動失敗，按一下重試",
              "open": "已開啟", "active": "使用中"}


@dataclass(frozen=True)
class Tool:
    id: str
    label: str
    icon: str            # image file (relative to this directory)
    classes: tuple       # WM_CLASS names of its windows, lower case
    look: str            # "light" or "dark": its default colours, which the toolbar copies
    socket: str = ""     # launcher socket, for tools in other containers

    def owns(self, wm_class):
        return (wm_class or "").lower() in self.classes


TOOLS = (
    Tool("firefox", "Firefox", "/usr/share/icons/hicolor/128x128/apps/firefox.png",
         ("firefox", "firefox-default", "navigator"), "light"),
    Tool("vscode", "VSCodium", "icons/vscodium.png", ("vscodium", "codium", "com.visualstudio.codeoss"), "dark",
         socket=os.environ.get("VSCODE_SOCKET", "/run/rdp-workspace/vscode.sock")),
    Tool("jupyter", "JupyterLab", "icons/jupyterlab.svg", ("jupyterlab-desktop", "jupyterlab"), "light",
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


def caption(state, number):
    """The small line under a tool's name: its state and its shortcut."""
    return f"{STATE_TEXT[state]}  ·  Ctrl+Alt+{number}"


def command(line, numbers):
    """The tool id a shortcut asks for ("2" or "vscode"), or None."""
    line = line.strip()
    for tool_id, n in numbers.items():
        if line in (tool_id, str(n)):
            return tool_id
    return None


def look(theme, current):
    """light or dark for the toolbar: the current tool's own look under "auto"
    (light when no tool is in front), otherwise the pinned one."""
    if theme != "auto":
        return theme
    return current.look if current else "light"


def owner(wm_class):
    """The tool a window belongs to, or None."""
    return next((t for t in TOOLS if t.owns(wm_class)), None)


def tool(tool_id):
    return next(t for t in TOOLS if t.id == tool_id)


def display_name(display):
    """":10.0" -> ":10". The launchers accept a local display without a screen."""
    m = re.fullmatch(r":(\d{1,4})(\.\d+)?", display or "")
    if not m:
        raise ValueError(f"not a local X display: {display!r}")
    return f":{m.group(1)}"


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


def load_theme(path):
    try:
        with open(path) as f:
            value = f.read().strip()
    except OSError:
        return "auto"
    return value if value in THEMES else "auto"


def save_theme(path, theme):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(theme + "\n")


def next_theme(theme):
    """The toggle cycles auto -> light -> dark -> auto."""
    return THEMES[(THEMES.index(theme) + 1) % len(THEMES)]


def strut(screen_width, height):
    """_NET_WM_STRUT_PARTIAL value that keeps `height` px free at the bottom."""
    return f"0, 0, 0, {height}, 0, 0, 0, 0, 0, 0, 0, {screen_width - 1}"
