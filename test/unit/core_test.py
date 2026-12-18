"""Tests for /opt/desktop/workspace/core.py (run inside the image)."""
import os
import socket
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, "/opt/desktop/workspace")
import core  # noqa: E402


def serve_once(path, reply, got):
    """A stand-in for the launcher of an attached container."""
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def run():
        conn, _ = srv.accept()
        got.append(conn.makefile().readline())
        if reply is not None:
            conn.sendall(reply.encode())
        conn.close()
        srv.close()

    threading.Thread(target=run, daemon=True).start()


class DisplayTest(unittest.TestCase):
    def test_screen_suffix_is_dropped(self):
        # sesman sets DISPLAY=:10.0; the launcher only accepts ":10"
        self.assertEqual(core.display_name(":10.0"), ":10")

    def test_plain_display_is_kept(self):
        self.assertEqual(core.display_name(":11"), ":11")

    def test_remote_or_empty_display_is_refused(self):
        for bad in ("", "host:10", ":x", None):
            with self.assertRaises(ValueError):
                core.display_name(bad)


class PrivateTest(unittest.TestCase):
    """The session directory, the Firefox profile and the shortcut pipe must be
    this account's alone: another account may have made them first."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "p")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_new_directory_is_private(self):
        core.private_dir(self.path)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o700)

    def test_a_new_pipe_is_private(self):
        core.private_fifo(self.path)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_its_own_are_taken_again(self):
        # workspace.py restarts within a session and finds both in place
        core.private_dir(self.path)
        self.assertEqual(core.private_dir(self.path), self.path)
        pipe = os.path.join(self.path, "ctl")
        core.private_fifo(pipe)
        self.assertEqual(core.private_fifo(pipe), pipe)

    def test_another_accounts_are_refused(self):
        os.mkdir(self.path, 0o700)
        os.chown(self.path, 4321, 4321)   # the tests run as root
        with self.assertRaises(PermissionError):
            core.private_dir(self.path)
        pipe = os.path.join(self.tmp.name, "ctl")
        os.mkfifo(pipe, 0o600)
        os.chown(pipe, 4321, 4321)
        with self.assertRaises(PermissionError):
            core.private_fifo(pipe)

    def test_ones_others_can_use_are_refused(self):
        os.mkdir(self.path)
        os.chmod(self.path, 0o1777)
        with self.assertRaises(PermissionError):
            core.private_dir(self.path)
        pipe = os.path.join(self.tmp.name, "ctl")
        os.mkfifo(pipe)
        os.chmod(pipe, 0o666)
        with self.assertRaises(PermissionError):
            core.private_fifo(pipe)

    def test_the_wrong_kind_is_refused(self):
        os.symlink(self.tmp.name, self.path)   # a link to a private directory is not one
        with self.assertRaises(PermissionError):
            core.private_dir(self.path)
        with self.assertRaises(PermissionError):
            core.private_fifo(self.path)


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.dir.name, "app.sock")

    def tearDown(self):
        self.dir.cleanup()

    def test_ok_reply(self):
        got = []
        serve_once(self.sock, "OK\n", got)
        self.assertEqual(core.request(self.sock, ":10"), (True, ""))
        self.assertEqual(got, [":10\n"])

    def test_err_reply_carries_the_reason(self):
        serve_once(self.sock, "ERR alice has no access to display :10\n", [])
        self.assertEqual(core.request(self.sock, ":10"),
                         (False, "alice has no access to display :10"))

    def test_missing_socket_is_a_failure_not_an_exception(self):
        ok, why = core.request(self.sock, ":10")
        self.assertFalse(ok)
        self.assertTrue(why)

    def test_silent_server_times_out(self):
        serve_once(self.sock, None, [])
        ok, why = core.request(self.sock, ":10", timeout=0.5)
        self.assertFalse(ok)
        self.assertTrue(why)


class ToolsTest(unittest.TestCase):
    def test_three_tools_in_toolbar_order(self):
        self.assertEqual([t.id for t in core.TOOLS], ["firefox", "vscode", "jupyter"])

    def test_window_class_matching_ignores_case(self):
        vscode = core.tool("vscode")
        self.assertTrue(vscode.owns("VSCodium"))
        self.assertTrue(vscode.owns("vscodium"))
        self.assertFalse(vscode.owns("firefox"))

    def test_vscodium_reports_its_upstream_class(self):
        # VSCodium 1.x windows carry the Code OSS application id as WM_CLASS
        self.assertEqual(core.owner("com.visualstudio.CodeOSS").id, "vscode")

    def test_windows_of_no_tool(self):
        self.assertIsNone(core.owner("Workspace-home"))
        self.assertIsNone(core.owner(None))


class AvailableTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tool = core.Tool("app", "App", "", ("app",), socket=os.path.join(self.dir.name, "app.sock"))

    def tearDown(self):
        self.dir.cleanup()

    def test_firefox_runs_here_and_is_always_offered(self):
        self.assertTrue(core.available(core.tool("firefox")))

    def test_a_container_left_out_of_the_pod_has_no_tab(self):
        self.assertFalse(core.available(self.tool))

    def test_offered_once_its_container_serves_the_socket(self):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.tool.socket)
        self.addCleanup(srv.close)
        self.assertTrue(core.available(self.tool))


class StateTest(unittest.TestCase):
    def state(self, **kw):
        args = dict(classes=[], active=None, starting=False, failed=False)
        args.update(kw)
        return core.state(core.tool("jupyter"), **args)

    def test_closed(self):
        self.assertEqual(self.state(classes=["firefox"]), "closed")

    def test_open(self):
        self.assertEqual(self.state(classes=["jupyterlab-desktop"], active="firefox"), "open")

    def test_active(self):
        self.assertEqual(self.state(classes=["jupyterlab-desktop"], active="jupyterlab-desktop"), "active")

    def test_starting_until_its_window_shows(self):
        self.assertEqual(self.state(starting=True), "starting")
        self.assertEqual(self.state(starting=True, classes=["jupyterlab-desktop"]), "open")

    def test_failed_until_it_runs(self):
        self.assertEqual(self.state(failed=True), "failed")
        self.assertEqual(self.state(failed=True, classes=["jupyterlab-desktop"]), "open")


class ShortcutTest(unittest.TestCase):
    def test_numbers_follow_the_offered_tools(self):
        self.assertEqual(core.numbers(core.TOOLS), {"firefox": 1, "vscode": 2, "jupyter": 3})

    def test_a_missing_tool_leaves_no_gap(self):
        # Only Firefox and JupyterLab deployed: JupyterLab is Ctrl+Alt+2
        offered = (core.tool("firefox"), core.tool("jupyter"))
        self.assertEqual(core.numbers(offered), {"firefox": 1, "jupyter": 2})

    def test_command_takes_a_number_or_an_id(self):
        numbers = {"firefox": 1, "jupyter": 2}
        self.assertEqual(core.command("2\n", numbers), "jupyter")
        self.assertEqual(core.command("firefox", numbers), "firefox")

    def test_a_number_without_a_tab_does_nothing(self):
        numbers = {"firefox": 1, "jupyter": 2}
        self.assertIsNone(core.command("3", numbers))
        self.assertIsNone(core.command("vscode", numbers))
        self.assertIsNone(core.command("", numbers))


class TooltipTest(unittest.TestCase):
    def test_name_and_shortcut(self):
        self.assertEqual(core.tooltip("VSCodium", "closed", 2), "VSCodium · Ctrl+Alt+2")
        self.assertEqual(core.tooltip("Firefox", "active", 1), "Firefox · Ctrl+Alt+1")

    def test_starting_and_failed_say_so(self):
        self.assertEqual(core.tooltip("JupyterLab", "starting", 3), "JupyterLab · 啟動中…")
        self.assertEqual(core.tooltip("JupyterLab", "failed", 3), "JupyterLab · 啟動失敗，按一下重試")


class GeometryTest(unittest.TestCase):
    def test_a_slim_bar_across_the_screen(self):
        g = core.Geometry(3, 1280)
        self.assertEqual(g.panel, (0, g.ABOVE, 1280, 46))
        self.assertEqual(g.size, (1280, g.ABOVE + 46))       # nothing under the bar

    def test_the_items_sit_in_the_middle(self):
        g = core.Geometry(3, 1280)
        tools, buttons = g.centres()
        first = tools[0] - g.CELL // 2 - g.PAD
        last = buttons["theme"] + g.TOGGLE // 2 + g.PAD
        self.assertEqual(last - first, g.items_width)
        self.assertLessEqual(abs(first - (1280 - last)), 1)
        self.assertEqual(core.Geometry(3, 1920).centres()[0][0] - tools[0], 320)

    def test_hit(self):
        g = core.Geometry(3)
        tools, buttons = g.centres()
        y = g.panel[1] + 20
        self.assertEqual([g.hit(cx, y) for cx in tools], [0, 1, 2])
        self.assertEqual(g.hit(buttons["pin"], y), "pin")
        self.assertEqual(g.hit(buttons["theme"], y), "theme")
        self.assertLess(buttons["pin"], buttons["theme"])
        self.assertIsNone(g.hit(g.divider(), y))
        self.assertIsNone(g.hit(tools[0], 5))        # above the bar
        self.assertIsNone(g.hit(2, y))                # on the bar, left of the items

    def test_rounded_rows_cut_the_corners(self):
        rows = core.rounded_rows(0, 0, 100, 40, 10)
        top = min(rows, key=lambda r: r[1])
        self.assertGreater(top[0], 0)
        self.assertEqual(max(r[2] for r in rows), 100)
        self.assertEqual(sum(r[3] for r in rows), 40)                 # every row once
        self.assertLess(sum(r[2] * r[3] for r in rows), 100 * 40)


class ThemeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = os.path.join(self.dir.name, "sub", "theme")

    def tearDown(self):
        self.dir.cleanup()

    def test_light_by_default(self):
        self.assertEqual(core.load_theme(self.file), "light")

    def test_saved_choice_is_read_back(self):
        core.save_theme(self.file, "dark")
        self.assertEqual(core.load_theme(self.file), "dark")

    def test_garbage_falls_back_to_light(self):
        # "auto" was written by an earlier build that followed the tool in front
        os.makedirs(os.path.dirname(self.file))
        for value in ("purple", "auto"):
            with open(self.file, "w") as f:
                f.write(value + "\n")
            self.assertEqual(core.load_theme(self.file), "light")

    def test_toggle(self):
        self.assertEqual(core.other_theme("light"), "dark")
        self.assertEqual(core.other_theme("dark"), "light")


class DockTest(unittest.TestCase):
    H = 800          # screen height
    MIDDLE = 400     # pointer somewhere in the tool
    ON_BAR = 770     # pointer on the bar, above the edge
    EDGE = 799       # pointer on the bottom edge

    X = 640          # under the panel
    BESIDE = 50      # left of the panel

    def setUp(self):
        self.dock = core.Dock(pinned=False)
        self.dock.enabled = True             # a tool window is open
        self.dock.place(self.H, 470, 810, 730)

    def at(self, y, t, x=X):
        return self.dock.pointer(x, y, t)

    def rest_on_edge(self, t):
        self.at(self.EDGE, t)
        return self.at(self.EDGE, t + core.Dock.DWELL + 0.01)

    def test_never_on_the_home_page(self):
        self.dock.enabled = False
        self.assertFalse(self.rest_on_edge(0))
        self.dock.pin(True)
        self.assertFalse(self.at(self.EDGE, 1))
        self.dock.peek(2, core.Dock.INTRO)
        self.assertFalse(self.at(self.MIDDLE, 2.1))

    def test_pinned_it_is_always_up(self):
        self.dock.pin(True)
        self.assertTrue(self.at(self.MIDDLE, 0))
        self.dock.picked()
        self.assertTrue(self.at(self.MIDDLE, 10))

    def test_switching_to_auto_hide_from_the_dock_hides_it(self):
        self.dock.pin(True)
        self.at(self.ON_BAR, 0)
        self.dock.pin(False)
        self.assertFalse(self.at(self.ON_BAR, 0.1))
        self.at(self.MIDDLE, 1)
        self.assertTrue(self.rest_on_edge(2))

    def test_pinned_by_default(self):
        self.assertTrue(core.Dock().pinned)

    def test_hidden_at_first(self):
        self.assertFalse(self.at(self.MIDDLE, 0))

    def test_resting_on_the_bottom_edge_shows_it(self):
        self.assertTrue(self.rest_on_edge(0))

    def test_passing_over_the_edge_does_not(self):
        self.assertFalse(self.at(self.EDGE, 0))
        self.assertFalse(self.at(self.MIDDLE, 0.05))
        self.assertFalse(self.at(self.EDGE, 0.1))

    def test_the_bar_itself_is_no_trigger_while_hidden(self):
        self.assertFalse(self.at(self.ON_BAR, 0))
        self.assertFalse(self.at(self.ON_BAR, 5))

    def test_stays_while_the_pointer_is_on_it(self):
        self.rest_on_edge(0)
        self.assertTrue(self.at(self.ON_BAR, 1))
        self.assertTrue(self.at(self.ON_BAR, 60))

    def test_goes_a_second_after_the_pointer_leaves(self):
        self.rest_on_edge(0)
        self.at(self.ON_BAR, 1)
        self.assertTrue(self.at(self.MIDDLE, 2))
        self.assertTrue(self.at(self.MIDDLE, 2 + core.Dock.LINGER - 0.1))
        self.assertFalse(self.at(self.MIDDLE, 2 + core.Dock.LINGER))

    def test_beside_the_panel_counts_as_off_it(self):
        self.rest_on_edge(0)
        self.at(self.ON_BAR, 1, x=self.BESIDE)
        self.assertFalse(self.at(self.ON_BAR, 1 + core.Dock.LINGER + 0.1, x=self.BESIDE))

    def test_the_whole_bottom_edge_calls_it(self):
        self.at(self.EDGE, 0, x=self.BESIDE)
        self.assertTrue(self.at(self.EDGE, core.Dock.DWELL, x=self.BESIDE))

    def test_coming_back_in_time_keeps_it(self):
        self.rest_on_edge(0)
        self.at(self.MIDDLE, 1)
        self.at(self.ON_BAR, 1.5)
        self.assertTrue(self.at(self.MIDDLE, 3))

    def test_picking_a_tool_hides_it_at_once(self):
        self.rest_on_edge(0)
        self.at(self.ON_BAR, 1)
        self.dock.picked()
        self.assertFalse(self.at(self.ON_BAR, 1.1))

    def test_after_a_pick_on_the_edge_the_pointer_must_leave_the_edge_first(self):
        self.rest_on_edge(0)
        self.dock.picked()
        self.assertFalse(self.at(self.EDGE, 5))
        self.at(self.ON_BAR, 6)
        self.assertTrue(self.rest_on_edge(7))

    def test_shows_itself_for_a_few_seconds_after_login(self):
        self.dock.peek(0, core.Dock.INTRO)
        self.assertTrue(self.at(self.MIDDLE, 0.1))
        self.assertTrue(self.at(self.MIDDLE, core.Dock.INTRO - 0.1))
        self.assertFalse(self.at(self.MIDDLE, core.Dock.INTRO))

    def test_held_while_a_tool_starts_then_goes_when_it_is_up(self):
        self.dock.hold(True, 0)
        self.dock.picked()
        self.assertTrue(self.at(self.ON_BAR, 30))
        self.dock.hold(False, 30)
        self.assertFalse(self.at(self.ON_BAR, 30.1))   # even with the pointer still on it

    def test_the_login_intro_follows_the_first_window(self):
        self.dock.hold(True, 0)                         # nothing open yet
        self.dock.hold(False, 5)
        self.dock.peek(5, core.Dock.INTRO)
        self.assertTrue(self.at(self.MIDDLE, 5 + core.Dock.INTRO - 0.1))
        self.assertFalse(self.at(self.MIDDLE, 5 + core.Dock.INTRO))

    def test_the_trigger_zone_is_a_few_pixels(self):
        self.assertLessEqual(core.Dock.EDGE, 3)
        self.assertFalse(self.rest_on_edge_at(self.H - core.Dock.EDGE - 1))

    def rest_on_edge_at(self, y):
        self.at(y, 0)
        return self.at(y, 1)


class DockModeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "rdp-workspace", "dock")

    def test_pinned_until_the_user_chooses(self):
        self.assertEqual(core.load_choice(self.path, core.DOCK_MODES), "pinned")

    def test_the_choice_is_remembered(self):
        core.save_choice(self.path, "autohide")
        self.assertEqual(core.load_choice(self.path, core.DOCK_MODES), "autohide")

    def test_garbage_falls_back_to_pinned(self):
        core.save_choice(self.path, "sideways")
        self.assertEqual(core.load_choice(self.path, core.DOCK_MODES), "pinned")

    def test_toggle(self):
        self.assertEqual(core.other(core.DOCK_MODES, "pinned"), "autohide")
        self.assertEqual(core.other(core.DOCK_MODES, "autohide"), "pinned")


class StrutTest(unittest.TestCase):
    def test_reserves_the_bottom_edge_across_the_screen(self):
        # left right top bottom, then start/end pairs for each edge
        self.assertEqual(core.strut(1280, 80), "0, 0, 0, 80, 0, 0, 0, 0, 0, 0, 0, 1279")


class GiveBackTest(unittest.TestCase):
    """Firefox right after its card, then Ctrl+Alt+3: Firefox takes the focus
    when its window maps and again once it has loaded. JupyterLab is the newer
    request, so it comes back to the front."""

    def test_a_tool_that_just_started_gives_the_focus_back(self):
        self.assertEqual(core.give_back("jupyter", "firefox", {"firefox": 13.0}, 10.0), "jupyter")

    def test_not_after_it_has_settled(self):
        self.assertIsNone(core.give_back("jupyter", "firefox", {"firefox": 13.0}, 13.5))

    def test_not_when_it_is_what_the_user_asked_for(self):
        self.assertIsNone(core.give_back("firefox", "firefox", {"firefox": 13.0}, 10.0))

    def test_not_for_a_tool_that_was_already_open(self):
        self.assertIsNone(core.give_back("jupyter", "vscode", {"firefox": 13.0}, 10.0))

    def test_not_before_the_user_asked_for_anything(self):
        self.assertIsNone(core.give_back(None, "firefox", {"firefox": 13.0}, 10.0))

    def test_not_when_the_home_page_is_in_front(self):
        self.assertIsNone(core.give_back("jupyter", None, {"firefox": 13.0}, 10.0))


if __name__ == "__main__":
    unittest.main()
