#!/usr/bin/env bash
# Attacks from the security audit, each run against a live container; every
# check passes when the attack fails.
#   bash test/image/security.test.sh [image] [section...]
# Sections (default: all):
#   share      kiosk + session sharing: another account pre-creates the victim's
#              session directory and reads the share PIN, then joins with it
#   workspace  workspace mode: the same pre-created directory holds the victim's
#              Firefox profile and the shortcut pipe; /home and /dev/shm
#              start world-writable (as a Kubernetes emptyDir does) and another
#              account swaps the victim's home
#   rebind     a web page whose name moves to 127.0.0.1 (DNS rebinding) talks
#              to the loopback web terminal on 2222
# The image must be a -share build (SESSION_SHARE=1). Screenshots go to
# test/e2e/out/security-*.png.
# shellcheck disable=SC1091,SC2016
set -u
cd "$(dirname "$0")/../.." || exit 1
. test/lib.sh
IMG=${1:-localhost/rdp-firefox:dev}
shift || true
SECTIONS=${*:-share workspace rebind}
CLIENT=localhost/rdp-firefox-e2e-client:latest
PORT=33396
OUT=$PWD/test/e2e/out
CTR=rdpf-sec
HOMEVOL=rdpf-sec-home
SHMVOL=rdpf-sec-shm
mkdir -p "$OUT"
USERS=$OUT/security-users
printf 'alice:alice-pw\nbob:bob-pw\ncarol:carol-pw\n' > "$USERS"; chmod 644 "$USERS"

cleanup() {
  [ "${KEEP:-0}" = 1 ] || podman rm -f -t 0 "$CTR" rdpf-sec-alice rdpf-sec-bob >/dev/null 2>&1
  podman volume rm -f "$HOMEVOL" "$SHMVOL" >/dev/null 2>&1
}
[ "${KEEP:-0}" = 1 ] || trap cleanup EXIT
cleanup

wait_for() {  # wait_for <seconds> <bash condition>
  local end=$((SECONDS + $1))
  while :; do
    eval "$2" && return 0
    [ "$SECONDS" -ge "$end" ] && return 1
    sleep 1
  done
}
dx() { podman exec "$CTR" bash -c "$1"; }
as() { podman exec "$CTR" su "$1" -s /bin/bash -c "$2"; }   # as <account> <command>
started() { wait_for 40 'dx "grep -q \"listening to port 3389\" /var/log/xrdp.log" 2>/dev/null'; }
# An RDP client on its own virtual screen; xdotool drives the xrdp login screen
client() {  # client <name> <client display>
  podman rm -f -t 0 "rdpf-sec-$1" >/dev/null 2>&1
  podman run -d --name "rdpf-sec-$1" --network host -v "$OUT:/out:Z" --entrypoint sh "$CLIENT" -c \
    "Xvfb $2 -screen 0 1280x800x24 >/dev/null 2>&1 & sleep 1; DISPLAY=$2 xfreerdp3 /v:127.0.0.1:$PORT /cert:ignore /size:1280x800 /u: /p: </dev/null >/out/security-$1.log 2>&1 & sleep infinity" >/dev/null
  sleep 10
}
xdo() { podman exec "rdpf-sec-$1" sh -c "DISPLAY=$2 xdotool $3"; }
shot() { podman exec "rdpf-sec-$1" sh -c "DISPLAY=$2 xwd -root -silent | magick xwd:- /out/security-$3.png"; }
login() {  # login <account> <client display>: the Xorg session, as login.sh does
  client "$1" "$2"
  xdo "$1" "$2" "mousemove 680 415 click 1 type --delay 60 $1"
  xdo "$1" "$2" "mousemove 680 442 click 1 type --delay 60 $1-pw"
  xdo "$1" "$2" "key Return"
}
# TCP connections the ttyd processes accepted so far (libwebsockets logs each)
ttyd_connections() { podman logs "$CTR" 2>&1 | grep -c '++ \[wsisrv'; }
display_of() { dx "ls -ld /tmp/.X11-unix/X* 2>/dev/null | awk -v u=$1 '\$3 == u {print \$NF}' | sed 's|.*/X||' | head -1"; }
# Every place an attacker could plant the victim's session directory: the
# layout up to 3.9 (/tmp/sess/<display>.<uid>) and a directory of its own per UID
plant_dirs() {  # plant_dirs <victim uid>: print the paths, one per line
  local n; for n in $(seq 10 19); do echo "/tmp/sess/$n.$1"; echo "/tmp/sess/$1/$n"; done
}

share() {
  say "share: a pre-created session directory (finding 1)"
  podman run -d --name "$CTR" -p "$PORT:3389" --shm-size 1g --pids-limit -1 \
    -e USERS_FILE=/etc/firefox-rdp/users -v "$USERS:/etc/firefox-rdp/users:ro,Z" "$IMG" >/dev/null
  started || { bad "container did not start: $(podman logs "$CTR" 2>&1 | tail -3)"; return; }
  local uid; uid=$(dx 'id -u alice')
  # bob plants a directory for every display alice may get, open to everyone,
  # with the files the share script writes already in it (owned by bob)
  as bob "for d in \$(printf '%s\n' $(plant_dirs "$uid" | tr '\n' ' ')); do
            mkdir -p -m 1777 \"\$d\" 2>/dev/null && chmod 1777 \"\$d\" && touch \"\$d/vncpasswd\" \"\$d/share.txt\" && chmod 666 \"\$d/vncpasswd\" \"\$d/share.txt\"
          done; true"
  local planted; planted=$(dx "find /tmp/sess -mindepth 1 -user bob ! -path /tmp/sess/\$(id -u bob) | wc -l")   # bob's own directory aside
  [ "$planted" = 0 ] && pass "bob cannot create anything under /tmp/sess" || say "bob planted $planted entries under /tmp/sess"
  login alice :91
  wait_for 90 'dx "pgrep -u alice x0vncserver >/dev/null"' || { bad "alice's session did not start"; return; }
  sleep 5
  local n pin; n=$(display_of alice)
  pin=$(as bob "cat /tmp/sess/$n.$uid/share.txt /tmp/sess/$uid/$n/share.txt 2>/dev/null" | sed -n 's/.*password 填 <b>\([0-9]*\)<.*/\1/p' | head -1)
  [ -z "$pin" ] && pass "bob cannot read alice's control PIN (display :$n)" || bad "bob read alice's control PIN: $pin (display :$n)"
  dx "stat -c '%U %a %n' /tmp/sess /tmp/sess/* 2>/dev/null | head -8" | sed 's/^/    /'
  local owner; owner=$(dx "stat -c %U \$(readlink /proc/\$(pgrep -u alice x0vncserver | head -1)/cwd 2>/dev/null)/.. 2>/dev/null; f=\$(tr '\0' '\n' < /proc/\$(pgrep -u alice x0vncserver | head -1)/cmdline | grep vncpasswd); stat -c %U \"\$f\"")
  [ "$(tail -1 <<<"$owner")" = alice ] && pass "alice's VNC password file is hers" || bad "alice's VNC password file is owned by $(tail -1 <<<"$owner")"
  shot alice :91 1-share-victim
  if [ -n "$pin" ]; then
    # The takeover: bob picks join<n> on the login screen and types the PIN
    client bob :92
    xdo bob :92 "mousemove 673 388 click 1"; sleep 1
    local y=$((423 + (n - 10) * 16))   # the join<n> item; xfreerdp passes a move on with the next one
    xdo bob :92 "mousemove 673 $y sleep 0.2 mousemove 674 $y sleep 0.2 click 1"; sleep 1
    xdo bob :92 "mousemove 680 415 click 1 type --delay 60 $pin"
    xdo bob :92 "key Return"; sleep 15
    shot bob :92 1-share-attacker-joined
    bad "bob joined alice's desktop with full control (screenshot security-1-share-attacker-joined.png)"
  fi
  [ "${KEEP:-0}" = 1 ] || podman rm -f -t 0 "$CTR" rdpf-sec-alice rdpf-sec-bob >/dev/null
}

workspace() {
  say "workspace: /home and /dev/shm start world-writable, as a Kubernetes emptyDir (finding 4)"
  podman volume create "$HOMEVOL" >/dev/null; podman volume create "$SHMVOL" >/dev/null
  # podman sets a new volume's mode from the directory it is first mounted on
  podman run --rm -v "$HOMEVOL:/home" -v "$SHMVOL:/dev/shm" --entrypoint sh "$IMG" -c 'chmod 0777 /home /dev/shm'
  podman run -d --name "$CTR" -p "$PORT:3389" --pids-limit -1 -e RDP_MODE=workspace \
    -e USERS_FILE=/etc/workspace/users -v "$USERS:/etc/workspace/users:ro,Z" \
    -v "$HOMEVOL:/home" -v "$SHMVOL:/dev/shm" "$IMG" >/dev/null
  started || { bad "container did not start: $(podman logs "$CTR" 2>&1 | tail -3)"; return; }
  dx 'stat -c "    %U:%G %a %n" /home /dev/shm /home/*'
  # bob swaps carol's home for one of his own
  if as bob 'mv /home/carol /home/carol.old 2>/dev/null && mkdir /home/carol && echo "echo owned by bob" > /home/carol/.profile'; then
    bad "bob replaced carol's home: $(dx 'stat -c "%U %n" /home/carol /home/carol.old' | tr '\n' ' ')"
  else
    pass "bob cannot rename or replace carol's home"
  fi
  dx 'su carol -s /bin/sh -c "echo carol > /dev/shm/carol-file"'
  as bob 'rm -f /dev/shm/carol-file' 2>/dev/null
  dx '[ -e /dev/shm/carol-file ]' && pass "bob cannot delete carol's file in /dev/shm" || bad "bob deleted carol's file in /dev/shm"

  say "workspace: a pre-created session directory (finding 3)"
  local uid; uid=$(dx 'id -u alice')
  # bob plants the profile alice's Firefox will use, with a pref of his
  # (a start page; a proxy works the same way), and the shortcut pipe
  as bob "for d in \$(printf '%s\n' $(plant_dirs "$uid" | tr '\n' ' ')); do
            mkdir -p -m 1777 \"\$d\" 2>/dev/null || continue; chmod 1777 \"\$d\"
            mkdir -m 1777 \"\$d/run\" \"\$d/firefox-firefox\"; chmod 1777 \"\$d/run\" \"\$d/firefox-firefox\"   # sticky: the victim's rm -rf leaves the attacker's files
            echo 'user_pref(\"browser.startup.homepage\", \"http://bob.was.here/\");' > \"\$d/firefox-firefox/user.js\"
            mkfifo -m 666 \"\$d/workspace-ctl\"; chmod 666 \"\$d/workspace-ctl\"
          done; true"
  local planted; planted=$(dx "find /tmp/sess -mindepth 1 -user bob ! -path /tmp/sess/\$(id -u bob) | wc -l")   # bob's own directory aside
  [ "$planted" = 0 ] && pass "bob cannot create anything under /tmp/sess" || say "bob planted $planted entries under /tmp/sess"
  login alice :93
  wait_for 90 'dx "pgrep -u alice -f \"^python3 /opt/desktop/workspace/workspace.py\" >/dev/null"' || { bad "alice's desktop did not start"; return; }
  sleep 8
  xdo alice :93 "mousemove 640 400 sleep 0.2 mousemove 641 400 sleep 0.2 click 1"   # the Firefox card (alone: in the middle)
  wait_for 60 'dx "pgrep -u alice -f \"^/usr/lib/firefox/firefox \" >/dev/null"' || { bad "alice's Firefox did not start: $(podman logs "$CTR" 2>&1 | tail -3)"; shot alice :93 3-workspace-victim; return; }
  sleep 10
  local profile; profile=$(dx "tr '\0' ' ' < /proc/\$(pgrep -o -u alice -f '^/usr/lib/firefox/firefox ')/cmdline | sed 's/.*--profile \([^ ]*\).*/\1/'")
  echo "    alice's Firefox profile: $profile ($(dx "stat -c '%U %a' '$profile'"))"
  [ "$(dx "stat -c %U '$profile'")" = alice ] && pass "alice's Firefox profile is hers" || bad "alice's Firefox profile is owned by $(dx "stat -c %U '$profile'")"
  if as bob "[ -e '$profile/user.js' ] && cat '$profile/times.json'" >/dev/null 2>&1; then
    bad "alice's Firefox runs with bob's user.js, and bob reads her profile files"
  else
    pass "bob neither planted a user.js nor reads alice's profile"
  fi
  # bob presses Ctrl+Alt+3 for alice: JupyterLab's slot (here: no such tool,
  # so 1 = Firefox, which is already open; the write itself is the attack)
  local fifo; fifo=$(dx "ls -d /tmp/sess/$uid/*/workspace-ctl /tmp/sess/*.$uid/workspace-ctl 2>/dev/null | head -1")
  if [ -n "$fifo" ] && as bob "timeout 2 sh -c 'echo 1 > $fifo'" 2>/dev/null; then
    bad "bob writes into alice's shortcut pipe ($fifo)"
  else
    pass "bob cannot write into alice's shortcut pipe"
  fi
  shot alice :93 3-workspace-victim
  [ "${KEEP:-0}" = 1 ] || podman rm -f -t 0 "$CTR" rdpf-sec-alice >/dev/null
  [ "${KEEP:-0}" = 1 ] || podman volume rm -f "$HOMEVOL" "$SHMVOL" >/dev/null
}

rebind() {
  say "rebind: a web page whose name moves to 127.0.0.1 (finding 2)"
  podman run -d --name "$CTR" -p "$PORT:3389" --shm-size 1g --pids-limit -1 \
    -e RDP_USER=alice -e RDP_PASSWORD=alice-pw "$IMG" >/dev/null
  started || { bad "container did not start: $(podman logs "$CTR" 2>&1 | tail -3)"; return; }
  local ip; ip=$(dx "ip -4 -o addr show scope global | awk '{print \$4}' | cut -d/ -f1 | head -1")
  # The attacker's site: rebind.test, first at the pod's own address (standing
  # in for the attacker's server), on port 2222 so that after the move the page
  # and ttyd share one origin. Firefox keeps a name 60 s; the page retries.
  dx "cp /etc/hosts /etc/hosts.orig; echo '$ip rebind.test' >> /etc/hosts; mkdir -p /srv/evil"
  podman cp test/image/rebind.html "$CTR:/srv/evil/index.html"
  dx "cd /srv/evil && nohup python3 -m http.server --bind $ip 2222 >/tmp/evil.log 2>&1 &"
  login alice :94
  wait_for 90 'dx "pgrep -u alice -f \"^/usr/lib/firefox/firefox \" >/dev/null"' || { bad "alice's Firefox did not start"; return; }
  sleep 10
  xdo alice :94 "mousemove 600 65 sleep 0.2 mousemove 601 65 sleep 0.2 click 1"; sleep 1   # the address bar
  xdo alice :94 "type --delay 40 http://rebind.test:2222/"; xdo alice :94 "key Return"
  wait_for 20 'dx "grep -q \"GET / \" /tmp/evil.log"' && echo "    the page loaded from $ip" || bad "the page did not load: $(dx 'cat /tmp/evil.log')"
  sleep 3; shot alice :94 2-rebind-page
  # The move: the name now points at loopback and the attacker's server is gone
  # (REBIND_TO=0.0.0.0 tries the other address Linux connects to loopback)
  local to=${REBIND_TO:-127.0.0.1} c0 c1 c2
  c0=$(ttyd_connections)
  dx "pkill -f '[h]ttp.server --bind'; cat /etc/hosts.orig > /etc/hosts; echo '$to rebind.test' >> /etc/hosts"
  wait_for 120 'dx "[ -e /tmp/pwned-by-web ]"'
  shot alice :94 2-rebind-moved
  c1=$(ttyd_connections)
  # The user clicks a button on the page, which opens a window of the same origin
  xdo alice :94 "mousemove 120 240 sleep 0.2 mousemove 121 240 sleep 0.2 click 1"
  wait_for 80 'dx "[ -e /tmp/pwned-by-web ]"'
  sleep 2; shot alice :94 2-rebind-after
  c2=$(ttyd_connections)
  echo "    connections that reached ttyd after the move to $to: $((c1 - c0)) from the page and its frames, $((c2 - c1)) after the click"
  if dx '[ -e /tmp/pwned-by-web ]'; then
    bad "the web page ran a command through ttyd: $(dx 'cat /tmp/pwned-by-web')"
  elif [ $((c1 - c0)) -gt 0 ] && [ $((c2 - c1)) -gt 0 ]; then
    pass "the web page got no shell through ttyd in 200 s, nor from a window it opened (Firefox dropped every connection)"
  else
    bad "no shell, but the page never reached ttyd, so the attack was not tried"
  fi
  [ "${KEEP:-0}" = 1 ] || podman rm -f -t 0 "$CTR" rdpf-sec-alice >/dev/null
}

podman image exists "$IMG" || { bad "image $IMG not found"; finish; }
podman build -q -t "$CLIENT" test/e2e/client >/dev/null || { bad "client build"; finish; }
for s in $SECTIONS; do "$s"; done
finish
