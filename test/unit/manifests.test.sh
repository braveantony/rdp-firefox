#!/usr/bin/env bash
# Renders every documented way to deploy and checks the scheduling and Service
# defaults: the Deployment has nodeSelector app=taroko and the Service has
# externalTrafficPolicy: Local. No cluster needed: the kustomize entry points
# go through `kubectl kustomize`, install.sh through a fake kubectl that
# renders what it would apply.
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
# Fake kubectl: renders `apply -k` to $work/applied.yaml with the real kustomize,
# and answers the few queries install.sh makes
mkdir -p "$work/bin"
cat > "$work/bin/kubectl" <<'EOF'
#!/usr/bin/env bash
case "$*" in
  version*|"get namespace "*|*"rollout status"*) ;;
  "get nodes -l app=taroko -o name") [ -n "${FAKE_NO_LABELED_NODE:-}" ] || echo node/worker-1 ;;
  "apply -k "*) "$REAL_KUBECTL" kustomize "$3" > "$FAKE_APPLIED" ;;
  *"get svc rdp-firefox"*) echo 30389 ;;
  *"get pod -l app=rdp-firefox"*) echo 192.0.2.11 ;;
  *) ;;
esac
EOF
chmod +x "$work/bin/kubectl"
export REAL_KUBECTL FAKE_APPLIED=$work/applied.yaml
REAL_KUBECTL=$(command -v kubectl)
install() {  # install <label> <install.sh args>...
  local label=$1
  shift
  rm -f "$FAKE_APPLIED"
  if PATH="$work/bin:$PATH" RDP_FIREFOX_RAW="file://$root" bash install.sh "$@" > "$work/log" 2>&1; then
    expect "install.sh $label" "$want" "$FAKE_APPLIED"
  else
    bad "install.sh $label"; tail -20 "$work/log"
  fi
}
install "(kiosk)"
install "--mode workspace" --mode workspace
install "--mode workspace --apps none" --mode workspace --apps none
if grep -qx '    192.0.2.11:30389' "$work/log"; then
  pass "install.sh prints only the address of the pod's node"
else
  bad "install.sh connection address"; cat "$work/log"
fi

rm -f "$FAKE_APPLIED"
if FAKE_NO_LABELED_NODE=1 PATH="$work/bin:$PATH" RDP_FIREFOX_RAW="file://$root" bash install.sh > "$work/log" 2>&1; then
  bad "install.sh with no node labeled app=taroko should fail"
elif [ ! -e "$FAKE_APPLIED" ] && grep -q 'kubectl label node <node name> app=taroko' "$work/log"; then
  pass "install.sh with no node labeled app=taroko stops before applying and says how to label one"
else
  bad "install.sh with no node labeled app=taroko"; cat "$work/log"
fi
finish
