#!/usr/bin/env bash
# Workspace mode (RDP_MODE=workspace) in a podman pod with three containers:
# this image as the desktop, rdp-vscode and rdp-jupyter in attached mode.
#   bash test/image/workspace.test.sh [image]
# Other images: VSCODE_IMAGE, JUPYTER_IMAGE (default: the :dev builds).
# Logins go through the xrdp login screen; the dock are clicked with
# the mouse of the RDP client. Screenshots go to test/e2e/out/.
# shellcheck disable=SC1091,SC2015,SC2016  # pass() never fails; single-quoted conditions are eval'd later
set -u
cd "$(dirname "$0")/../.." || exit 1
. test/lib.sh
IMG=${1:-localhost/rdp-firefox:dev}
VSCODE_IMAGE=${VSCODE_IMAGE:-localhost/rdp-vscode:dev}
JUPYTER_IMAGE=${JUPYTER_IMAGE:-localhost/rdp-jupyter:dev}
CLIENT=localhost/rdp-firefox-e2e-client:latest
POD=rdpf-workspace-test
HOMEVOL=rdpf-workspace-home
RUNVOL=rdpf-workspace-run
PORT=33395
OUT=$PWD/test/e2e/out
USERS=$OUT/workspace-users
# The client's screen is 1280x800 (test/e2e/client/login.sh)
W=1280; H=800
# The dock: a panel centred at the bottom, its icons, the pin (pinned /
# auto-hide) and the theme toggle at the positions core.Geometry gives for
# three tools. Pinned (the default), tools end RESERVE px above the bottom;
# auto-hide, the pointer resting on the bottom edge brings it up (reveal).
# shellcheck disable=SC2046
read -r TAB1 TAB2 TAB3 PIN_X TOGGLE_X BAR_Y PANEL_Y DIVIDER_X RESERVE < <(python3 -c '
import sys; sys.path.insert(0, "images/rdp-firefox/rootfs/opt/desktop/workspace"); import core
W, H = map(int, sys.argv[1:]); g = core.Geometry(3); w, h = g.size; x0, y0 = (W - w) // 2, H - h
tools, buttons = g.centres(); _, py, _, ph = g.panel
print(*[x0 + c for c in tools], x0 + buttons["pin"], x0 + buttons["theme"], y0 + py + ph // 2, y0 + py,
      x0 + g.divider(), g.PANEL + g.BELOW)' $W $H)
# The home page: three 320 px cards 32 px apart, centred (one card alone: in the middle)
CARD1=288; CARD2=640; CARD3=992; CARD_Y=400
# busybox pgrep -x does not match Firefox by name; match its command line
FIREFOX_RE='^/usr/lib/firefox/firefox '
mkdir -p "$OUT"
printf 'alice:alice-pw\nbob:bob-pw\n' > "$USERS"; chmod 644 "$USERS"

cleanup() {
  podman rm -f -t 0 rdpf-ws-alice rdpf-ws-bob rdpf-ws-solo >/dev/null 2>&1
  podman pod rm -f -t 0 "$POD" >/dev/null 2>&1
  podman volume rm -f "$HOMEVOL" "$RUNVOL" >/dev/null 2>&1
}
trap cleanup EXIT
cleanup

wait_for() {  # wait_for <seconds> <bash condition>
  local end=$((SECONDS + $1))
  while :; do
    eval "$2" && return 0
    [ "$SECONDS" -ge "$end" ] && return 1
    sleep 1
  done
}
dx() { podman exec "$POD-desktop" bash -c "$1"; }
vx() { podman exec "$POD-vscode" bash -c "$1"; }
jx() { podman exec "$POD-jupyter" bash -c "$1"; }
login() {  # login <account> <client display>
  podman rm -f -t 0 "rdpf-ws-$1" >/dev/null 2>&1
  podman run -d --name "rdpf-ws-$1" --network host -v "$OUT:/out:Z" \
    "$CLIENT" "127.0.0.1:$PORT" "$1" "$1-pw" "workspace-$1" "$2" >/dev/null
}
click() {  # click <account> <client display> <x> <y>
  podman exec "rdpf-ws-$1" sh -c "DISPLAY=$2 xdotool mousemove $3 $4 click 1"
}
shot() {   # shot <account> <client display> <name>
  podman exec "rdpf-ws-$1" sh -c "DISPLAY=$2 xwd -root -silent | magick xwd:- /out/workspace-$3.png"
}
key() {    # key <account> <client display> <keys>: typed on the RDP client
  podman exec "rdpf-ws-$1" sh -c "DISPLAY=$2 xdotool key $3"
}
point() {  # point <account> <client display> <x> <y>: move the RDP client's pointer
  # xfreerdp passes a move on with the next one, so nudge it a pixel
  podman exec "rdpf-ws-$1" sh -c "DISPLAY=$2 xdotool mousemove $3 $4 sleep 0.1 mousemove $(($3 + 1)) $4"
}
# Wait (up to 3 s) for the desktop's dock to be up or gone, as the window manager sees it
# (wait_for evals its condition with its own $1, hence the globals)
bar_up() { BAR_USER=$1 BAR_DISPLAY=$2; wait_for 3 'has_window "$BAR_USER" "$BAR_DISPLAY" workspace-bar'; }
bar_gone() { BAR_USER=$1 BAR_DISPLAY=$2; wait_for 3 '! has_window "$BAR_USER" "$BAR_DISPLAY" workspace-bar'; }
reveal() { # reveal <account> <client display> <desktop display>: pointer to the bottom edge
  # (from above it: after a pick the edge calls the dock again only once the pointer left it)
  point "$1" "$2" $((W / 2)) $((H / 2)); point "$1" "$2" $((W / 2)) $((H - 1)); bar_up "$1" "$3"
}
tab() {    # tab <account> <client display> <desktop display> <x>: bring the bar up, click there
  reveal "$1" "$2" "$3"; click "$1" "$2" "$4" $BAR_Y
}
tall() {  # tall <account> <desktop display> <height>: every tool window is W x height (Firefox rounds to a pixel less)
  windows "$1" "$2" | awk -F'\t' -v w=$W -v h="$3" '$1 ~ /^(firefox|vscode|jupyter)$/ {n++; split($3, s, "x"); if (s[1] != w || s[2] < h - 1 || s[2] > h) bad = 1} END {exit bad || !n}'
}
full_height() { tall "$1" "$2" $H; }               # auto-hide: the whole screen
above_dock() { tall "$1" "$2" $((H - RESERVE)); }  # pinned: down to the dock
level() {  # level <account> <client display> <x> <y>: grey level 0-255 of a pixel on the client's screen
  podman exec "rdpf-ws-$1" sh -c "DISPLAY=$2 xwd -root -silent | magick xwd:- -crop 1x1+$3+$4 -colorspace gray -format '%[fx:int(255*u)]' info:"
}
# light or dark: the dock's panel, beside the divider
bar_look() {
  local l; l=$(level "$1" "$2" $((DIVIDER_X + 6)) $((PANEL_Y + 12)))
  [ "${l:-0}" -gt 128 ] && echo light || echo dark
}
display_of() { dx "ls -ld /tmp/.X11-unix/X* 2>/dev/null | awk -v u=$1 '\$3 == u {print \$NF}' | sed 's|.*/X|:|' | head -1"; }
# The desktop's own view of its windows: "name<TAB>active|-<TAB>WxH<TAB>class"
# per line; name is firefox, vscode, jupyter, workspace-home or workspace-bar
windows() { dx "su $1 -s /bin/sh -c 'DISPLAY=$2 XAUTHORITY=/home/$1/.Xauthority python3 /opt/desktop/workspace/workspace.py windows'" 2>/dev/null; }
active() { windows "$1" "$2" | awk -F'\t' '$2 == "active" {print $1}'; }
has_window() { windows "$1" "$2" | awk -F'\t' '{print $1}' | grep -qx "$3"; }
ui_pid() { dx "pgrep -u $1 -f '^python3 /opt/desktop/workspace/workspace.py\$' || true"; }
codium_pids() { vx "pgrep -u $1 -f 'codium.*--user-data-dir' | head -1 || true"; }

podman image exists "$IMG" || { bad "image $IMG not found"; finish; }
for i in "$VSCODE_IMAGE" "$JUPYTER_IMAGE"; do podman image exists "$i" || { bad "image $i not found"; finish; }; done
podman build -q -t "$CLIENT" test/e2e/client >/dev/null || { bad "client build"; finish; }

say invalid-mode
out=$(timeout 20 podman run --rm --name rdpf-ws-solo -e RDP_PASSWORD=x -e RDP_MODE=bogus "$IMG" 2>&1); rc=$?
podman rm -f -t 0 rdpf-ws-solo >/dev/null 2>&1
[ "$rc" -ne 124 ] || rc=0   # still running after 20s: the mode was not rejected
[ "$rc" -ne 0 ] && grep -q "RDP_MODE" <<<"$out" && pass "an unknown RDP_MODE stops the container with a message" \
  || bad "RDP_MODE=bogus: rc=$rc out=$(tail -2 <<<"$out")"

say kiosk-default
# Without RDP_MODE the image behaves as before: a full-screen Firefox per login
podman run -d --name rdpf-ws-solo -p "$PORT:3389" --shm-size 1g -e RDP_USER=alice -e RDP_PASSWORD=alice-pw "$IMG" >/dev/null
sx() { podman exec rdpf-ws-solo bash -c "$1"; }
wait_for 30 'sx "grep -q \"listening to port 3389\" /var/log/xrdp.log" 2>/dev/null' || bad "default mode did not start"
sx 'grep -q "^Policy=Separate" /etc/xrdp/sesman.ini' \
  && pass "every connection still gets its own desktop (Policy=Separate)" || bad "default mode changed sesman's Policy"
login alice :80
wait_for 90 'sx "pgrep -u alice -f \"$FIREFOX_RE\" >/dev/null"' && pass "a login starts Firefox by itself" || bad "no firefox in default mode"
sx '! pgrep -u alice -f workspace.py >/dev/null' && pass "and no workspace desktop" || bad "workspace.py runs in default mode"
sx "su alice -s /bin/sh -c 'readlink /proc/\$(pgrep -u alice -x openbox | head -1)/cwd'" | grep -q '^/tmp/sess/' \
  && pass "with a throwaway home per connection" || bad "kiosk session home is not under /tmp/sess"
podman rm -f -t 0 rdpf-ws-alice rdpf-ws-solo >/dev/null

say pod
podman volume create "$HOMEVOL" >/dev/null; podman volume create "$RUNVOL" >/dev/null
podman pod create --name "$POD" --shm-size 1g -p "$PORT:3389" >/dev/null
common=(-e USERS_FILE=/etc/workspace/users -v "$USERS:/etc/workspace/users:ro,Z" -v "$HOMEVOL:/home" -v "$RUNVOL:/run/rdp-workspace")
podman run -d --pod "$POD" --name "$POD-desktop" -e RDP_MODE=workspace "${common[@]}" "$IMG" >/dev/null
wait_for 30 'dx "grep -q \"listening to port 3389\" /var/log/xrdp.log" 2>/dev/null' && pass "desktop up" || { bad "desktop did not start: $(podman logs "$POD-desktop" 2>&1 | tail -3)"; finish; }
podman run -d --pod "$POD" --name "$POD-vscode" -e RDP_MODE=attached "${common[@]}" "$VSCODE_IMAGE" >/dev/null
podman run -d --pod "$POD" --name "$POD-jupyter" -e RDP_MODE=attached "${common[@]}" "$JUPYTER_IMAGE" >/dev/null
wait_for 30 "dx '[ -S /run/rdp-workspace/vscode.sock ] && [ -S /run/rdp-workspace/jupyter.sock ]'" \
  && pass "both attached containers serve their sockets" || { bad "sockets missing: $(dx 'ls /run/rdp-workspace')"; finish; }
dx 'grep -q "^Policy=Default" /etc/xrdp/sesman.ini' && pass "a reconnect gets the same desktop back (Policy=Default)" || bad "sesman Policy: $(dx 'grep ^Policy= /etc/xrdp/sesman.ini')"
[ "$(vx 'pgrep -x xrdp | wc -l')" = 0 ] && [ "$(jx 'pgrep -x xrdp | wc -l')" = 0 ] && [ "$(dx 'pgrep -x xrdp | wc -l')" -ge 1 ] \
  && pass "one xrdp in the pod (desktop only)" || bad "xrdp outside the desktop container"

say login
login alice :81
wait_for 60 '[ -n "$(display_of alice)" ]' || { bad "no desktop for alice"; finish; }
A=$(display_of alice)
wait_for 30 '[ -n "$(ui_pid alice)" ]' && pass "the workspace desktop runs as alice on $A" || { bad "workspace.py not running: $(dx 'ps -o user,args | grep -v grep | grep -E "workspace|openbox"')"; finish; }
sleep 8; point alice :81 $((W / 2)) 120
! has_window alice "$A" firefox && ! dx "pgrep -u alice -f '$FIREFOX_RE' >/dev/null" && pass "nothing opens by itself after login" || bad "a Firefox started by itself: $(windows alice "$A" | tr '\n' ' ')"
! has_window alice "$A" workspace-bar && pass "the home page shows without the dock" || bad "dock on the home page: $(windows alice "$A" | tr '\n' ' ')"
point alice :81 $((W / 2)) $((H - 1)); sleep 2
! has_window alice "$A" workspace-bar && pass "not even with the pointer on the bottom edge" || bad "the bottom edge brings a dock up over the cards"
point alice :81 $((W / 2)) 120
[ "$(level alice :81 $CARD1 260)" -ge 250 ] && [ "$(level alice :81 $CARD3 260)" -ge 250 ] && [ "$(level alice :81 60 $CARD_Y)" -lt 250 ] \
  && pass "with a card for each of the three tools" || bad "cards: $(level alice :81 $CARD1 260) $(level alice :81 $CARD3 260) background $(level alice :81 60 $CARD_Y)"
shot alice :81 0-home
click alice :81 $CARD1 $CARD_Y
wait_for 60 'has_window alice "$A" firefox' && pass "the Firefox card opens Firefox" || bad "no Firefox window: $(windows alice "$A" | tr '\n' ' ')"
wait_for 10 '[ "$(active alice "$A")" = firefox ]' && pass "and it is in front" || bad "active: $(active alice "$A")"
bar_up alice "$A" && pass "the dock comes once a tool is open" || bad "no dock after Firefox opened: $(windows alice "$A" | tr '\n' ' ')"
point alice :81 $((W / 2)) $((H / 2)); sleep 5
has_window alice "$A" workspace-bar && pass "pinned by default: it stays" || bad "the dock hid itself by default"
wait_for 5 'above_dock alice "$A"' && pass "and Firefox ends above it (${W}x$((H - RESERVE)))" || bad "sizes with the dock pinned: $(windows alice "$A" | tr '\n' ' ')"
shot alice :81 1-firefox
dock_mode() { dx "cat /home/alice/.config/rdp-workspace/dock 2>/dev/null"; }
point alice :81 $PIN_X $BAR_Y; sleep 1; shot alice :81 1a-pin-tooltip
click alice :81 $PIN_X $BAR_Y
wait_for 10 '[ "$(dock_mode)" = autohide ]' && pass "the pin switches to auto-hide and remembers it" || bad "dock mode after the pin: $(dock_mode)"
bar_gone alice "$A" && pass "the dock then goes" || bad "dock still up after switching to auto-hide"
wait_for 5 'full_height alice "$A"' && pass "and Firefox has the whole screen (${W}x${H})" || bad "sizes: $(windows alice "$A" | tr '\n' ' ')"
point alice :81 $((W / 2)) $((H / 2))
shot alice :81 1b-bar-hidden
reveal alice :81 "$A" && pass "the pointer on the bottom edge brings it up" || bad "no dock with the pointer on the bottom edge"
# One blank tab; the web terminals are bookmarks on the toolbar, opened only when clicked
sessions() { dx 'ps -o args' | grep -cE '^(/bin/bash /opt/desktop/term[.]sh |(/bin/)?login( |$))'; }
shot alice :81 1c-bar-revealed
full_height alice "$A" && pass "over Firefox, which keeps its size" || bad "sizes with the bar up: $(windows alice "$A" | tr '\n' ' ')"
[ "$(bar_look alice :81)" = light ] && pass "the dock is light by default" || bad "dock over Firefox is $(bar_look alice :81)"
dx "su alice -s /bin/sh -c 'readlink /proc/\$(pgrep -u alice -x openbox | head -1)/cwd'" | grep -qx /home/alice && pass "the session uses the account's real home" || bad "session home is not /home/alice"
dx '[ "$(stat -c %a /home/alice)" = 700 ]' && dx "! su bob -s /bin/sh -c 'ls /home/alice' >/dev/null 2>&1" && pass "other accounts cannot read alice's home" || bad "/home/alice mode $(dx 'stat -c %a /home/alice')"
point alice :81 $((W / 2)) $((H / 2))
sleep 0.5; has_window alice "$A" workspace-bar && pass "it stays a moment after the pointer leaves it" || bad "dock gone at once"
bar_gone alice "$A" && pass "and goes about a second later" || bad "dock still up after the pointer left"
sleep 3; [ "$(sessions)" = 0 ] && pass "Firefox opens no terminal by itself" || bad "terminal sessions after Firefox started: $(sessions)"
f1=$(dx "pgrep -o -u alice -f '$FIREFOX_RE'")

say open-vscode
key alice :81 ctrl+alt+2
wait_for 60 '[ -n "$(codium_pids alice)" ]' && pass "Ctrl+Alt+2 starts VSCodium in the vscode container, as alice" || bad "no codium for alice: $(podman logs "$POD-vscode" 2>&1 | tail -3)"
wait_for 60 'has_window alice "$A" vscode' && pass "its window is on alice's desktop" || bad "no VSCodium window: $(windows alice "$A" | tr '\n' ' ')"
wait_for 10 '[ "$(active alice "$A")" = vscode ]' && pass "VSCodium is the active window" || bad "active: $(active alice "$A")"
wait_for 5 'full_height alice "$A"' && pass "its window has the whole screen (${W}x${H})" || bad "VSCodium size: $(windows alice "$A" | grep vscode)"
bar_gone alice "$A" && pass "the dock goes once VSCodium is up" || bad "dock still up over VSCodium"
sleep 3; shot alice :81 2-vscode
reveal alice :81 "$A"; shot alice :81 2b-vscode-bar
[ "$(bar_look alice :81)" = light ] && pass "and stays light over the dark VSCodium" || bad "dock over VSCodium is $(bar_look alice :81)"
# Dots under the open tools (Firefox, VSCodium), none under JupyterLab
DOT_Y=$((PANEL_Y + 74 - 8))
[ "$(level alice :81 $TAB1 $DOT_Y)" -lt 100 ] && [ "$(level alice :81 $TAB2 $DOT_Y)" -lt 100 ] && [ "$(level alice :81 $TAB3 $DOT_Y)" -gt 180 ] \
  && pass "a dot under each open tool, none under JupyterLab" || bad "dot levels: $(level alice :81 $TAB1 $DOT_Y) $(level alice :81 $TAB2 $DOT_Y) $(level alice :81 $TAB3 $DOT_Y)"
point alice :81 $TAB2 $BAR_Y; sleep 1
[ "$(level alice :81 $TAB2 $((PANEL_Y - 20)))" -gt 180 ] && pass "the pointer on an icon shows a bubble with its name above it" || bad "no bubble over VSCodium's icon"
shot alice :81 2c-vscode-hover

say switch
c1=$(codium_pids alice)
key alice :81 ctrl+alt+1
wait_for 10 '[ "$(active alice "$A")" = firefox ]' && pass "Ctrl+Alt+1 moves the focus to Firefox" || bad "active after Ctrl+Alt+1: $(active alice "$A")"
key alice :81 ctrl+alt+2
wait_for 10 '[ "$(active alice "$A")" = vscode ]' && pass "Ctrl+Alt+2 moves it back to VSCodium" || bad "active after Ctrl+Alt+2: $(active alice "$A")"
tab alice :81 "$A" $TAB1
wait_for 10 '[ "$(active alice "$A")" = firefox ]' && pass "the Firefox tab switches to Firefox" || bad "active after the Firefox tab: $(active alice "$A")"
bar_gone alice "$A" && pass "and the dock goes as soon as a tool is picked" || bad "dock still up after a pick"
tab alice :81 "$A" $TAB2
wait_for 10 '[ "$(active alice "$A")" = vscode ]' && pass "the VSCodium tab switches back to it" || bad "active after the VSCodium tab: $(active alice "$A")"
full_height alice "$A" && pass "both windows still have the whole screen after switching" || bad "sizes after switching: $(windows alice "$A" | tr '\n' ' ')"
sleep 3; [ -n "$c1" ] && [ "$(codium_pids alice)" = "$c1" ] && pass "without starting a second VSCodium" || bad "codium before [$c1] after [$(codium_pids alice)]"
key alice :81 ctrl+alt+3
sleep 0.5; shot alice :81 3-jupyter-starting
wait_for 90 '[ -n "$(jx "pgrep -u alice -f \"^/opt/JupyterLab/jupyterlab-desktop\" || true")" ]' && pass "Ctrl+Alt+3 starts JupyterLab in the jupyter container" || bad "no JupyterLab for alice: $(podman logs "$POD-jupyter" 2>&1 | tail -3)"
wait_for 90 'has_window alice "$A" jupyter' && pass "its window is on alice's desktop" || bad "no JupyterLab window: $(windows alice "$A" | tr '\n' ' ')"
wait_for 10 '[ "$(active alice "$A")" = jupyter ]' && sleep 2 && reveal alice :81 "$A" && [ "$(bar_look alice :81)" = light ] && pass "the dock is still light over JupyterLab" || bad "dock over JupyterLab is $(bar_look alice :81), active $(active alice "$A")"
click alice :81 $TAB1 $BAR_Y
wait_for 10 '[ "$(active alice "$A")" = firefox ]' && pass "the Firefox tab switches back to Firefox" || bad "active: $(active alice "$A")"
full_height alice "$A" && pass "all three windows have the whole screen" || bad "sizes: $(windows alice "$A" | tr '\n' ' ')"
sleep 2; shot alice :81 4-all-open
[ "$(dx "pgrep -o -u alice -f '$FIREFOX_RE'")" = "$f1" ] && pass "still the Firefox that opened at login" || bad "Firefox was restarted"

say chinese-input
# fcitx5 + chewing: Ctrl+Space switches to 注音, "su3cl3" is ㄋㄧˇㄏㄠˇ (你好).
# The result is checked by eye on the screenshot.
tab alice :81 "$A" $TAB1; sleep 2
podman exec rdpf-ws-alice sh -c 'DISPLAY=:81 xdotool key ctrl+l; sleep 1; DISPLAY=:81 xdotool key ctrl+space; sleep 1; for k in s u 3 c l 3; do DISPLAY=:81 xdotool key $k; sleep 0.3; done; sleep 1; DISPLAY=:81 xdotool key Return; sleep 1'
shot alice :81 4b-chinese-input
podman exec rdpf-ws-alice sh -c 'DISPLAY=:81 xdotool key ctrl+space; DISPLAY=:81 xdotool key Escape'
pass "screenshot saved: workspace-4b-chinese-input.png (check 你好 in the address bar)"

say theme
theme() { dx "cat /home/alice/.config/rdp-workspace/theme 2>/dev/null"; }
dx '[ ! -e /home/alice/.config/rdp-workspace/theme ]' && pass "light until the user chooses" || bad "theme file exists before a toggle"
reveal alice :81 "$A"; click alice :81 $TOGGLE_X $BAR_Y
wait_for 10 '[ "$(theme)" = dark ]' && pass "the toggle switches to dark and remembers it" || bad "theme after one click: $(theme)"
sleep 1; [ "$(bar_look alice :81)" = dark ] && pass "the dock is dark over Firefox" || bad "dock after the toggle is $(bar_look alice :81)"
shot alice :81 5-dark
key alice :81 ctrl+alt+2
wait_for 10 '[ "$(active alice "$A")" = vscode ]' && sleep 1 && reveal alice :81 "$A" && [ "$(bar_look alice :81)" = dark ] && pass "and over VSCodium: switching tools leaves it alone" || bad "dock over VSCodium after the toggle is $(bar_look alice :81)"
key alice :81 ctrl+alt+1
wait_for 10 '[ "$(active alice "$A")" = firefox ]' || bad "Ctrl+Alt+1 did not bring Firefox back"
reveal alice :81 "$A"; click alice :81 $TOGGLE_X $BAR_Y
wait_for 10 '[ "$(theme)" = light ]' && pass "and back to light" || bad "theme after two clicks: $(theme)"
sleep 1; [ "$(bar_look alice :81)" = light ] && pass "light again" || bad "dock is $(bar_look alice :81)"

say two-accounts
login bob :82
wait_for 60 '[ -n "$(display_of bob)" ]' || bad "no desktop for bob"
B=$(display_of bob)
[ -n "$B" ] && [ "$B" != "$A" ] && pass "bob gets his own desktop ($B)" || bad "bob's display: [$B], alice's: [$A]"
wait_for 30 '[ -n "$(ui_pid bob)" ]'; sleep 5
click bob :82 $CARD1 $CARD_Y
wait_for 60 'has_window bob "$B" firefox' && pass "bob's Firefox card opens his own Firefox" || bad "bob has no Firefox"
bar_up bob "$B" && wait_for 5 'above_dock bob "$B"' && pass "bob's dock is pinned: alice's choice is hers alone" || bad "bob's dock: $(windows bob "$B" | tr '\n' ' ')"
! has_window bob "$B" vscode && pass "alice's VSCodium is not on bob's desktop" || bad "bob sees a VSCodium window"
key bob :82 ctrl+alt+2
wait_for 60 '[ -n "$(codium_pids bob)" ]' && pass "bob's Ctrl+Alt+2 starts a VSCodium of his own" || bad "no codium for bob"
[ "$(codium_pids alice)" = "$c1" ] && pass "alice's VSCodium is untouched" || bad "alice's codium changed"
wait_for 60 'has_window bob "$B" vscode' && pass "bob's VSCodium window is on bob's desktop" || bad "no VSCodium window for bob"
shot bob :82 6-bob

say reconnect
u1=$(ui_pid alice)
podman rm -f -t 0 rdpf-ws-alice >/dev/null; sleep 5
login alice :83
sleep 40
[ "$(display_of alice)" = "$A" ] && pass "alice is back on the same display ($A)" || bad "display after reconnect: $(display_of alice)"
[ -n "$u1" ] && [ "$(ui_pid alice)" = "$u1" ] && pass "the desktop was not restarted" || bad "workspace.py before [$u1] after [$(ui_pid alice)]"
[ "$(codium_pids alice)" = "$c1" ] && has_window alice "$A" vscode && pass "VSCodium is still open" || bad "VSCodium lost on reconnect"
[ "$(dx "pgrep -o -u alice -f '$FIREFOX_RE'")" = "$f1" ] && pass "no second Firefox on reconnect" || bad "Firefox restarted on reconnect"
point alice :83 $((W / 2)) $((H / 2)); bar_gone alice "$A"
! has_window alice "$A" workspace-bar && full_height alice "$A" && pass "the dock still hides itself after the reconnect" || bad "auto-hide lost on reconnect: $(windows alice "$A" | tr '\n' ' ')"
podman exec rdpf-ws-alice sh -c 'DISPLAY=:83 xwd -root -silent | magick xwd:- /out/workspace-7-reconnected.png'
u2=$(ui_pid alice)
dx "kill $u2"; sleep 8
[ -n "$(ui_pid alice)" ] && [ "$(ui_pid alice)" != "$u2" ] && pass "a restarted desktop process comes back" || bad "workspace.py did not come back"
point alice :83 $((W / 2)) $((H / 2)); sleep 6; [ "$(dock_mode)" = autohide ] && ! has_window alice "$A" workspace-bar && full_height alice "$A" && pass "still in auto-hide, read back from the account" || bad "dock after a desktop restart: $(windows alice "$A" | tr '\n' ' ')"
sleep 3; [ "$(dx "pgrep -o -u alice -f '$FIREFOX_RE'")" = "$f1" ] && pass "and does not open Firefox again" || bad "Firefox reopened after a desktop restart"
[ "$(dx "pgrep -u alice -f '^/usr/lib/firefox/firefox --new-instance' | wc -l")" = 1 ] && pass "one Firefox for alice, so no 'already running' dialog" || bad "Firefox main processes: $(dx "pgrep -u alice -f '^/usr/lib/firefox/firefox --new-instance' | wc -l")"
podman rm -f -t 0 rdpf-ws-alice rdpf-ws-bob >/dev/null

say firefox-only
# A desktop without attached containers: one tab, Ctrl+Alt+2 and 3 do nothing.
# Then a launcher socket nobody answers: JupyterLab gets tab 2 and fails to start.
podman pod rm -f -t 0 "$POD" >/dev/null 2>&1
podman run -d --name rdpf-ws-solo -p "$PORT:3389" --shm-size 1g -e RDP_MODE=workspace -e RDP_USER=alice -e RDP_PASSWORD=alice-pw "$IMG" >/dev/null
sx() { podman exec rdpf-ws-solo bash -c "$1"; }
wait_for 30 'sx "grep -q \"listening to port 3389\" /var/log/xrdp.log" 2>/dev/null' || bad "solo desktop did not start"
login alice :84
wait_for 60 '[ -n "$(sx "pgrep -u alice -f \"^python3 /opt/desktop/workspace/workspace.py\" || true")" ]'; sleep 8
! sx "pgrep -u alice -f \"$FIREFOX_RE\" >/dev/null" && pass "nothing opens by itself here either" || bad "a Firefox started by itself on the solo desktop"
[ "$(level alice :84 $CARD2 260)" -ge 250 ] && [ "$(level alice :84 $CARD1 260)" -lt 250 ] && pass "one card, Firefox's, in the middle" || bad "solo cards: $(level alice :84 $CARD1 260) $(level alice :84 $CARD2 260)"
shot alice :84 8a-home-firefox-only
click alice :84 $CARD2 $CARD_Y
wait_for 60 'sx "pgrep -u alice -f \"$FIREFOX_RE\" >/dev/null"' && pass "its card opens Firefox without the other containers" || bad "no Firefox on the solo desktop"
sleep 15; shot alice :84 8-firefox-only
key alice :84 ctrl+alt+2; key alice :84 ctrl+alt+3; sleep 3
! sx "pgrep -u alice -f codium >/dev/null" && ! podman logs rdpf-ws-solo 2>&1 | grep -q '\[workspace\] \(vscode\|jupyter\)' \
  && pass "Ctrl+Alt+2 and 3 do nothing when those tools are not deployed" || bad "a missing tool was started: $(podman logs rdpf-ws-solo 2>&1 | grep '\[workspace\]' | tail -2)"
sx 'python3 -c "import socket; socket.socket(socket.AF_UNIX).bind(\"/run/rdp-workspace/jupyter.sock\")"'
sleep 4; key alice :84 ctrl+alt+2
wait_for 15 'podman logs rdpf-ws-solo 2>&1 | grep -q "\[workspace\] jupyter:"' && pass "JupyterLab is tab 2 and its failed start is reported" || bad "no failure for a dead launcher"
sleep 2; shot alice :84 9-jupyter-failed
pass "screenshot saved: workspace-9-jupyter-failed.png (check 啟動失敗，按一下重試 on the JupyterLab tab)"
podman rm -f -t 0 rdpf-ws-alice rdpf-ws-solo >/dev/null

finish
