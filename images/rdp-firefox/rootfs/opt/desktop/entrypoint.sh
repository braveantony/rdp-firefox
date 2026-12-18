#!/bin/bash
# Started by tini as root: xrdp-sesman needs root for PAM and to switch to the login user.
# The xrdp listener itself drops to the xrdp user (runtime_user in xrdp.ini).
set -eu
USERS_FILE="${USERS_FILE:-/etc/firefox-rdp/users}"
MAX_SESSIONS="${MAX_SESSIONS:-4}"
# RDP_MODE=kiosk (default): every login gets a full-screen Firefox of its own.
# RDP_MODE=workspace: every account gets one desktop with cards for Firefox,
#   VSCodium and JupyterLab; the last two run in other containers of the pod
#   (rdp-vscode / rdp-jupyter with RDP_MODE=attached) and draw on this desktop.
RDP_MODE="${RDP_MODE:-kiosk}"
# TKCDC_TERMINAL=1 brings back the tkcdc web terminal (localhost:2210) and its bookmark
TKCDC_TERMINAL="${TKCDC_TERMINAL:-0}"
DISCONNECTED_TIMEOUT="${DISCONNECTED_TIMEOUT:-28800}"
case "$RDP_MODE" in
  kiosk|workspace) ;;
  *) echo "[entrypoint] invalid RDP_MODE: $RDP_MODE (use kiosk or workspace)" >&2; exit 1 ;;
esac
case "$DISCONNECTED_TIMEOUT" in
  ''|*[!0-9]*) echo "[entrypoint] invalid DISCONNECTED_TIMEOUT: $DISCONNECTED_TIMEOUT" >&2; exit 1 ;;
esac
case "$TKCDC_TERMINAL" in
  0|1) ;;
  *) echo "[entrypoint] invalid TKCDC_TERMINAL: $TKCDC_TERMINAL (use 0 or 1)" >&2; exit 1 ;;
esac

# /home and /dev/shm may be volumes the accounts share (a Kubernetes emptyDir
# is 0777): without this, one account could rename another's home and put its
# own in place, or delete another's shared-memory files
chown root:root /home /dev/shm
chmod 755 /home
chmod 1777 /dev/shm

# Login accounts: one "user:password" per line in $USERS_FILE (mounted from a
# Secret; blank lines and # comments ignored), or a single RDP_USER/RDP_PASSWORD
accounts=$(mktemp)
trap 'rm -f "$accounts"' EXIT
if [ -s "$USERS_FILE" ]; then
  grep -vE '^[[:space:]]*(#|$)' "$USERS_FILE" > "$accounts" || true
else
  : "${RDP_PASSWORD:?set RDP_PASSWORD or mount a users file at $USERS_FILE}"
  printf '%s:%s\n' "${RDP_USER:-k8suser}" "$RDP_PASSWORD" > "$accounts"
fi
unset RDP_PASSWORD

# Each account gets a fixed UID (1000, 1001, ...) and a home from /etc/skel
users=""
uid=1000
while IFS=: read -r user pass; do
  case "$user" in
    root|xrdp|webterm) echo "[entrypoint] account name not allowed: $user" >&2; exit 1 ;;
  esac
  if ! echo "$user" | grep -Eq '^[a-z_][a-z0-9_-]{0,31}$'; then
    echo "[entrypoint] invalid account name: $user" >&2
    exit 1
  fi
  if [ -z "$pass" ]; then
    echo "[entrypoint] empty password for account: $user" >&2
    exit 1
  fi
  case " $users " in
    *" $user "*) echo "[entrypoint] duplicate account: $user" >&2; exit 1 ;;
  esac
  id "$user" >/dev/null 2>&1 || adduser -D -u "$uid" -s /bin/bash "$user"
  echo "${user}:${pass}" | chpasswd
  users="$users $user"
  uid=$((uid + 1))
done < "$accounts"
rm -f "$accounts"
set -- $users
if [ $# -eq 0 ]; then
  echo "[entrypoint] no accounts defined in $USERS_FILE" >&2
  exit 1
fi
echo "[entrypoint] accounts: $*"

# Per-pod TLS certificate and RDP RSA keys (the Dockerfile removes the ones
# apk generated at build time); readable by the unprivileged xrdp listener
cd /etc/xrdp
if [ ! -s key.pem ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$(hostname)" \
    -keyout key.pem -out cert.pem 2>/dev/null
fi
[ -s rsakeys.ini ] || xrdp-keygen xrdp rsakeys.ini >/dev/null
chown root:xrdp key.pem cert.pem rsakeys.ini
chmod 640 key.pem cert.pem rsakeys.ini
cd /

rm -rf /run/xrdp/*.pid /tmp/.X*-lock /tmp/.X11-unix/X* /tmp/sess /tmp/term.*

# Session directories (see startwm.sh) live in /tmp/sess/<uid>, one directory
# per account that only that account can enter; no account can write
# /tmp/sess itself, so none can create another's directory before it
mkdir -m 755 /tmp/sess
for user in "$@"; do
  install -d -m 700 -o "$user" -g "$user" "/tmp/sess/$(id -u "$user")"
done
case "$MAX_SESSIONS" in
  ''|*[!0-9]*) echo "[entrypoint] invalid MAX_SESSIONS: $MAX_SESSIONS" >&2; exit 1 ;;
esac
sed -i "s/^MaxSessions=.*/MaxSessions=${MAX_SESSIONS}/" /etc/xrdp/sesman.ini
# startwm.sh runs with the environment sesman builds, so it reads the mode here
echo "$RDP_MODE" > /run/rdp-mode
if [ "$RDP_MODE" = workspace ]; then
  # One desktop per account that a reconnect gets back (Policy=Default); a
  # desktop nobody is connected to is closed after DISCONNECTED_TIMEOUT seconds
  sed -i -e 's/^Policy=.*/Policy=Default/' \
         -e "s/^DisconnectedTimeLimit=.*/DisconnectedTimeLimit=${DISCONNECTED_TIMEOUT}/" /etc/xrdp/sesman.ini
  # Homes hold each account's own files and are shared with the attached
  # containers; adduser leaves them readable by every account
  for user in "$@"; do chmod 700 "/home/$user"; done
  # The attached containers put their launcher sockets here (a shared volume)
  install -d -m 755 /run/rdp-workspace
fi

if [ "$TKCDC_TERMINAL" = 1 ]; then
  # Before any login: Firefox reads the bookmarks when a session starts it
  python3 - <<'PY'
import json
path = "/usr/lib/firefox/distribution/policies.json"
with open(path) as f:
    policies = json.load(f)
marks = policies["policies"]["Bookmarks"]
if not any(m["URL"] == "http://localhost:2210" for m in marks):
    marks.insert(0, {"Title": "tkcdc", "URL": "http://localhost:2210", "Placement": "toolbar"})
    with open(path, "w") as f:
        json.dump(policies, f, indent=2)
PY
fi

xrdp-sesman --nodaemon &
xrdp --nodaemon &

# Web terminals: loopback only, one process per browser tab; each is a
# bookmark on Firefox's toolbar (Bookmarks in distribution/policies.json).
# -O rejects WebSocket connections from other origins (web pages in Firefox).
# A page whose own name moves to 127.0.0.1 (DNS rebinding) passes -O; Firefox
# blocks it instead (network.lna.blocking in policies.json).
TTYD_OPTS=(-W -O -i lo -t scrollback=10000)
SSH_LOOK=(-t fontWeight=bold -t fontSize=20 -t 'theme={"foreground":"#ffffff","background":"#000000"}')
if [ $# -eq 1 ]; then
  # One account: the bash terminal opens straight into that account
  ttyd "${TTYD_OPTS[@]}" -t fontSize=18 -u "$(id -u "$1")" -g "$(id -g "$1")" -p 2222 /opt/desktop/term.sh bash -l &
else
  # Several accounts share this pod: each tab logs in, so nobody gets a shell
  # as someone else
  ttyd "${TTYD_OPTS[@]}" -t fontSize=18 -p 2222 login &
fi
# The SSH terminals only run the ssh client, which asks for the account on the
# target, so they run as an unprivileged account without a password
id webterm >/dev/null 2>&1 || adduser -S -D -H -s /sbin/nologin webterm
ssh_term() {  # ssh_term <port> <command...>
  ttyd "${TTYD_OPTS[@]}" "${SSH_LOOK[@]}" -u "$(id -u webterm)" -g "$(id -g webterm)" -p "$1" \
    /opt/desktop/term.sh "${@:2}" &
}
if [ "$TKCDC_TERMINAL" = 1 ]; then
  ssh_term 2210 /usr/bin/myssh tkcdc.taroko 22
fi
ssh_term 2211 /usr/bin/myssh tkadm.taroko 22100
ssh_term 2212 /usr/bin/sshlkh lkhadm.lkh 22101

# Any daemon exiting stops the container so K8s restarts it
wait -n
echo "[entrypoint] a service exited, stopping container" >&2
exit 1
