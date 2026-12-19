#!/usr/bin/env bash
# Renders every documented way to deploy and checks the scheduling and Service
# defaults: the Deployment has nodeSelector app=taroko and the Service has
# externalTrafficPolicy: Local. No cluster needed: the kustomize entry points
# go through `kubectl kustomize`, install.sh through a fake kubectl that
# renders what it would apply, and the install.sh options and their errors.
#   bash test/unit/manifests.test.sh
# Needs kubectl (for its built-in kustomize), curl and python3 with PyYAML.
# shellcheck disable=SC1091
set -u
cd "$(dirname "$0")/../.." || exit 1
root=$PWD
. test/lib.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Prints "<Deployment nodeSelector as JSON> <Service externalTrafficPolicy>"
# for rdp-firefox in the multi-document YAML on stdin
defaults() {
  python3 -c '
import json, sys, yaml
docs = [d for d in yaml.safe_load_all(sys.stdin) if d]
by_kind = {d["kind"]: d for d in docs if d["metadata"]["name"] == "rdp-firefox"}
sel = by_kind["Deployment"]["spec"]["template"]["spec"].get("nodeSelector")
print(json.dumps(sel, sort_keys=True), by_kind["Service"]["spec"].get("externalTrafficPolicy"))
'
}

expect() {  # expect <label> <want> <rendered YAML file>
  local got
  got=$(defaults < "$3" 2>&1)
  if [ "$got" = "$2" ]; then pass "$1: $got"; else bad "$1: want '$2', got '$got'"; fi
}

want='{"app": "taroko"} Local'

say "kustomize entry points"
for d in manifests/base manifests/multi-user manifests/workspace manifests/workspace/firefox; do
  if kubectl kustomize "$d" > "$work/out.yaml" 2>"$work/err"; then
    expect "$d" "$want" "$work/out.yaml"
  else
    bad "kubectl kustomize $d: $(cat "$work/err")"
  fi
done

# Your own kustomization.yaml with firefox as a resource and one app component,
# as docs/workspace-mode.md shows (a local path in place of the URL)
mkdir -p "$work/own"
cat > "$work/own/kustomization.yaml" <<EOF
resources:
- $(realpath --relative-to="$work/own" "$root/manifests/workspace/firefox")
components:
- $(realpath --relative-to="$work/own" "$root/manifests/workspace/apps/vscode")
EOF
kubectl kustomize "$work/own" > "$work/out.yaml" && expect "firefox + apps/vscode" "$want" "$work/out.yaml"

say "overrides shown in docs/install.md"
override() {  # override <label> <want> <patch YAML>
  rm -rf "$work/ov" && mkdir -p "$work/ov"
  { echo "resources:"
    echo "- $(realpath --relative-to="$work/ov" "$root/manifests/multi-user")"
    echo "patches:"
    printf '%s\n' "$3"
  } > "$work/ov/kustomization.yaml"
  if kubectl kustomize "$work/ov" > "$work/out.yaml" 2>"$work/err"; then
    expect "$1" "$2" "$work/out.yaml"
  else
    bad "$1: $(cat "$work/err")"
  fi
}
override "another label" '{"node-pool": "desktop"} Local' '- target: {kind: Deployment, name: rdp-firefox}
  patch: |-
    - {op: replace, path: /spec/template/spec/nodeSelector, value: {node-pool: desktop}}'
override "no nodeSelector" 'null Local' '- target: {kind: Deployment, name: rdp-firefox}
  patch: |-
    - {op: remove, path: /spec/template/spec/nodeSelector}'
override "back to Cluster" '{"app": "taroko"} Cluster' '- target: {kind: Service, name: rdp-firefox}
  patch: |-
    - {op: replace, path: /spec/externalTrafficPolicy, value: Cluster}'

say "install.sh"
# Fake kubectl: renders `apply -k` to $FAKE_APPLIED with the real kustomize,
# logs which node label install.sh checks, and answers its other queries
mkdir -p "$work/bin"
cat > "$work/bin/kubectl" <<'EOF'
#!/usr/bin/env bash
case "$*" in
  version*|"get namespace "*|*"rollout status"*) ;;
  "get nodes -l "*" -o name")
    echo "$4" >> "$FAKE_LABEL_CHECKS"
    [ -n "${FAKE_NO_LABELED_NODE:-}" ] || echo node/worker-1 ;;
  "get nodes -o jsonpath="*) echo "192.0.2.11 192.0.2.12 " ;;
  "apply -k "*) "$REAL_KUBECTL" kustomize "$3" > "$FAKE_APPLIED" ;;
  *"get svc rdp-firefox"*) echo 30389 ;;
  *"get pod -l app=rdp-firefox"*) echo 192.0.2.11 ;;
  *) ;;
esac
EOF
chmod +x "$work/bin/kubectl"
export REAL_KUBECTL FAKE_APPLIED=$work/applied.yaml FAKE_LABEL_CHECKS=$work/label-checks
REAL_KUBECTL=$(command -v kubectl)
run_install() {  # run_install <install.sh args>...; output in $work/log
  rm -f "$FAKE_APPLIED" "$FAKE_LABEL_CHECKS"
  PATH="$work/bin:$PATH" RDP_FIREFOX_RAW="file://$root" bash install.sh "$@" > "$work/log" 2>&1
}
install() {  # install <label> <want> <install.sh args>...
  local label=$1 w=$2
  shift 2
  if run_install "$@"; then
    expect "install.sh $label" "$w" "$FAKE_APPLIED"
  else
    bad "install.sh $label"; tail -20 "$work/log"
  fi
}
log_has() {  # log_has <label> <exact line>...: every line is in $work/log
  local l
  for l in "${@:2}"; do
    grep -qxF -- "$l" "$work/log" || { bad "$1: no line '$l'"; cat "$work/log"; return; }
  done
  pass "$1"
}
label_checks() {  # label_checks <label> <want>: the labels install.sh looked up, one per line
  local got
  got=$(cat "$FAKE_LABEL_CHECKS" 2>/dev/null)
  if [ "$got" = "$2" ]; then pass "$1"; else bad "$1: label checks were '$got', want '$2'"; fi
}

install "(kiosk)" "$want"
install "--mode workspace" "$want" --mode workspace
install "--mode workspace --apps none" "$want" --mode workspace --apps none
log_has "Local: prints only the address of the pod's node" '    192.0.2.11:30389'
label_checks "default: checks for a node labeled app=taroko" app=taroko

install "--node-label role=desktop" '{"role": "desktop"} Local' --node-label role=desktop
label_checks "--node-label role=desktop: checks for a node with that label" role=desktop
install "--node-label=node-role.kubernetes.io/desktop=true (prefixed key, a value YAML would read as a bool)" \
  '{"node-role.kubernetes.io/desktop": "true"} Local' --node-label=node-role.kubernetes.io/desktop=true
install "--mode workspace --node-label none" 'null Local' --mode workspace --node-label none
label_checks "--node-label none: no label check" ""

install "--traffic-policy Cluster" '{"app": "taroko"} Cluster' --traffic-policy Cluster
log_has "Cluster: says any node works and lists every node" \
  '  Connect with Windows Remote Desktop (mstsc) to any node (externalTrafficPolicy: Cluster):' \
  '    192.0.2.11:30389' '    192.0.2.12:30389'
install "--node-label role=desktop --traffic-policy=Cluster" '{"role": "desktop"} Cluster' \
  --node-label role=desktop --traffic-policy=Cluster
RDP_FIREFOX_NODEPORT=31389 install "RDP_FIREFOX_NODEPORT=31389 --traffic-policy Cluster" \
  '{"app": "taroko"} Cluster' --traffic-policy Cluster
if grep -q 'nodePort: 31389' "$FAKE_APPLIED"; then
  pass "RDP_FIREFOX_NODEPORT still applies next to --traffic-policy"
else
  bad "RDP_FIREFOX_NODEPORT=31389 is not in the rendered Service"
fi

rejected() {  # rejected <error text> <install.sh args>...: fails before applying, with the error
  local msg=$1
  shift
  if run_install "$@"; then
    bad "install.sh $* should fail"
  elif [ ! -e "$FAKE_APPLIED" ] && grep -qF -- "$msg" "$work/log"; then
    pass "install.sh ${*:-(no options)} is rejected: $(grep -F -- "$msg" "$work/log" | head -1)"
  else
    bad "install.sh $*: want '$msg' and nothing applied"; cat "$work/log"
  fi
}
rejected "--node-label needs KEY=VALUE or none, not 'taroko'" --node-label taroko
rejected "non-empty key and value, not '=taroko'" --node-label =taroko
rejected "non-empty key and value, not 'app='" --node-label app=
rejected "is not a valid label value" --node-label 'app=a b'
rejected "is not a valid label key" --node-label 'a"}=x'
rejected "--node-label needs KEY=VALUE or none" --node-label
rejected "--traffic-policy must be Local or Cluster, not 'local'" --traffic-policy local
rejected "--traffic-policy must be Local or Cluster, not 'NodePort'" --traffic-policy NodePort
rejected "--traffic-policy needs Local or Cluster" --traffic-policy

FAKE_NO_LABELED_NODE=1 rejected 'kubectl label node <node name> app=taroko'
FAKE_NO_LABELED_NODE=1 rejected 'no node has the label role=desktop' --node-label role=desktop
FAKE_NO_LABELED_NODE=1 install "--node-label none with no labeled node" 'null Local' --node-label none
finish
