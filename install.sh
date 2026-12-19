#!/usr/bin/env bash
# rdp-firefox quick start for Kubernetes: one account, k8suser / k8suser.
#
#   curl -fsSL https://raw.githubusercontent.com/braveantony/rdp-firefox/v3.10.1-share/install.sh | bash
#   curl -fsSL .../install.sh | bash -s -- --mode workspace                 # Firefox, VSCodium, JupyterLab
#   curl -fsSL .../install.sh | bash -s -- --mode workspace --apps vscode   # Firefox and VSCodium
#   curl -fsSL .../install.sh | bash -s -- --mode workspace --apps none     # Firefox only
#
# Options:
#   --mode kiosk|workspace  kiosk (default): a full-screen Firefox per login.
#                           workspace: a home page with a card per tool and a Dock.
#   --apps LIST             workspace only: the tools besides Firefox, comma-separated
#                           from vscode,jupyter, or none (default: vscode,jupyter).
#                           A tool left out gets no container, so its image is never pulled.
#   --node-label KEY=VALUE|none
#                           run the pod only on nodes with this label (default: app=taroko);
#                           none lets it run on any node.
#   --traffic-policy Local|Cluster
#                           externalTrafficPolicy of the Service (default: Local).
#                           Local: only the pod's node answers and xrdp sees the client IP.
#                           Cluster: every node answers, xrdp sees a node IP.
#
# By default the pod only runs on a node labeled app=taroko; label one first:
#   kubectl label node <node name> app=taroko
# or pick another label, or none:
#   curl -fsSL .../install.sh | bash -s -- --node-label role=desktop --traffic-policy Cluster
#
# For several accounts or your own passwords, use the kustomize overlays in the
# repo instead (docs/install.md, docs/workspace-mode.md).
#
# Optional, mainly for testing:
#   RDP_FIREFOX_REF    branch or tag of github.com/braveantony/rdp-firefox to deploy (default: v3.10.1-share)
#   RDP_FIREFOX_IMAGE  rdp-firefox image to run instead of the one in the manifests
#   RDP_FIREFOX_RAW    where to fetch the manifests from (default: raw.githubusercontent.com)
#   RDP_FIREFOX_NAMESPACE  namespace to deploy to (default: taroko)
#   RDP_FIREFOX_NODEPORT   NodePort of the Service instead of 30389, e.g. for a second copy
#
# Uninstall (taroko is shared with other workloads; do not delete the namespace):
#   kubectl -n taroko delete deploy/rdp-firefox svc/rdp-firefox
#   kubectl -n taroko delete secret -l app.kubernetes.io/part-of=rdp-firefox
set -euo pipefail

main() {
  local mode=kiosk apps="" apps_set="" node_label=app=taroko policy=Local
  while [ $# -gt 0 ]; do
    case "$1" in
      --mode) [ $# -ge 2 ] || die "--mode needs kiosk or workspace"; mode=$2; shift 2 ;;
      --mode=*) mode=${1#*=}; shift ;;
      --apps) [ $# -ge 2 ] || die "--apps needs a list, e.g. vscode,jupyter or none"; apps=$2; apps_set=1; shift 2 ;;
      --apps=*) apps=${1#*=}; apps_set=1; shift ;;
      --node-label) [ $# -ge 2 ] || die "--node-label needs KEY=VALUE or none"; node_label=$2; shift 2 ;;
      --node-label=*) node_label=${1#*=}; shift ;;
      --traffic-policy) [ $# -ge 2 ] || die "--traffic-policy needs Local or Cluster"; policy=$2; shift 2 ;;
      --traffic-policy=*) policy=${1#*=}; shift ;;
      -h|--help) usage; exit 0 ;;
      *) die "unknown option: $1 (see --help)" ;;
    esac
  done
  case "$mode" in
    kiosk) [ -z "$apps_set" ] || die "--apps only works with --mode workspace (kiosk mode has no app containers)" ;;
    workspace) [ -n "$apps_set" ] || apps=vscode,jupyter ;;
    *) die "--mode must be kiosk or workspace, not '$mode'" ;;
  esac
  # The label ends up in YAML: allow only what a Kubernetes label may contain
  local label_key="" label_value=""
  case "$node_label" in
    none) ;;
    *=*)
      label_key=${node_label%%=*} label_value=${node_label#*=}
      [ -n "$label_key" ] && [ -n "$label_value" ] \
        || die "--node-label needs KEY=VALUE with a non-empty key and value, not '$node_label'"
      [[ $label_key =~ ^[A-Za-z0-9]([A-Za-z0-9._/-]*[A-Za-z0-9])?$ ]] \
        || die "--node-label: '$label_key' is not a valid label key"
      [[ $label_value =~ ^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$ ]] \
        || die "--node-label: '$label_value' is not a valid label value"
      ;;
    *) die "--node-label needs KEY=VALUE or none, not '$node_label'" ;;
  esac
  case "$policy" in
    Local|Cluster) ;;
    *) die "--traffic-policy must be Local or Cluster, not '$policy'" ;;
  esac
  local -a app_list=()
  if [ "$mode" = workspace ] && [ "$apps" != none ]; then
    local a
    IFS=, read -r -a app_list <<< "$apps"
    [ ${#app_list[@]} -gt 0 ] || die "--apps is empty; use none for Firefox only"
    for a in "${app_list[@]}"; do
      case "$a" in vscode|jupyter) ;; *) die "--apps: unknown app '$a' (choose from vscode, jupyter, or none)" ;; esac
    done
  fi

  local ref=${RDP_FIREFOX_REF:-v3.10.1-share}
  local raw=${RDP_FIREFOX_RAW:-https://raw.githubusercontent.com/braveantony/rdp-firefox/$ref}
  local ns=${RDP_FIREFOX_NAMESPACE:-taroko} nodeport=${RDP_FIREFOX_NODEPORT:-} secret
  case "$nodeport" in
    ""|[0-9]|[0-9][0-9]|[0-9][0-9][0-9]|[0-9][0-9][0-9][0-9]|[0-9][0-9][0-9][0-9][0-9]) ;;
    *) die "RDP_FIREFOX_NODEPORT must be a port number, not '$nodeport'" ;;
  esac

  need kubectl
  need curl
  kubectl version --request-timeout=10s >/dev/null 2>&1 \
    || die "kubectl cannot reach a cluster; check your kubeconfig/context"

  # Global, not local: the EXIT trap runs after main has returned
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT

  local base
  if [ "$mode" = kiosk ]; then
    base=base secret=firefox-rdp-users
    fetch manifests/base base kustomization.yaml deployment.yaml service.yaml
  else
    base=firefox secret=workspace-users
    fetch manifests/workspace/firefox firefox kustomization.yaml deployment.yaml service.yaml users.txt
    for a in "${app_list[@]}"; do
      fetch "manifests/workspace/apps/$a" "apps/$a" kustomization.yaml container.yaml
    done
  fi

  echo "k8suser:k8suser" > "$tmp/users.txt"
  {
    echo "apiVersion: kustomize.config.k8s.io/v1beta1"
    echo "kind: Kustomization"
    echo "namespace: $ns"
    echo "resources:"
    echo "- $base"
    if [ ${#app_list[@]} -gt 0 ]; then
      echo "components:"
      for a in "${app_list[@]}"; do echo "- apps/$a"; done
    fi
    echo "secretGenerator:"
    echo "- name: $secret"
    [ "$mode" = kiosk ] || echo "  behavior: replace"
    echo "  options:"
    echo "    labels:"
    echo "      app.kubernetes.io/part-of: rdp-firefox"
    echo "  files:"
    echo "  - users=users.txt"
    if [ -n "${RDP_FIREFOX_IMAGE:-}" ]; then
      # A tag is the part after the last ":" only if it has no "/" (registry ports have one after them)
      local name=$RDP_FIREFOX_IMAGE tag=""
      case "${RDP_FIREFOX_IMAGE##*:}" in
        */*|"$RDP_FIREFOX_IMAGE") ;;
        *) name=${RDP_FIREFOX_IMAGE%:*}; tag=${RDP_FIREFOX_IMAGE##*:} ;;
      esac
      echo "images:"
      echo "- name: ghcr.io/braveantony/rdp-firefox"
      echo "  newName: $name"
      [ -z "$tag" ] || echo "  newTag: $tag"
    fi
    echo "patches:"
    echo "- target: {kind: Deployment, name: rdp-firefox}"
    echo "  patch: |-"
    if [ -n "$label_key" ]; then
      echo "    - {op: replace, path: /spec/template/spec/nodeSelector, value: {\"$label_key\": \"$label_value\"}}"
    else
      echo "    - {op: remove, path: /spec/template/spec/nodeSelector}"
    fi
    echo "- target: {kind: Service, name: rdp-firefox}"
    echo "  patch: |-"
    echo "    - {op: replace, path: /spec/externalTrafficPolicy, value: $policy}"
    [ -z "$nodeport" ] || echo "    - {op: replace, path: /spec/ports/0/nodePort, value: $nodeport}"
  } > "$tmp/kustomization.yaml"

  # The pod only runs on nodes with the label (nodeSelector); without one it stays
  # Pending and rollout status would only time out after 15 minutes
  if [ -n "$label_key" ]; then
    local labeled
    labeled=$(kubectl get nodes -l "$node_label" -o name)
    [ -n "$labeled" ] \
      || die "no node has the label $node_label, so the pod could not be scheduled.
Label the node to run it on, then run this again:
  kubectl get nodes
  kubectl label node <node name> $node_label
or choose another label with --node-label KEY=VALUE, or --node-label none for any node."
  fi

  # The namespace is shared with other workloads, so the manifests leave it out
  kubectl get namespace "$ns" >/dev/null 2>&1 || kubectl create namespace "$ns"
  if [ "$mode" = kiosk ]; then
    say "Applying kiosk mode with kustomize"
  else
    say "Applying workspace mode with kustomize: Firefox${app_list[*]:+ and ${app_list[*]}}"
  fi
  kubectl apply -k "$tmp"
  say "Waiting for the pod (the first image pull is about 1 GB per container)"
  kubectl -n "$ns" rollout status deploy/rdp-firefox --timeout=900s

  # Each account list gets a new hashed Secret name; drop the old ones
  local cur s
  cur=$(kubectl -n "$ns" get deploy rdp-firefox \
    -o jsonpath='{.spec.template.spec.volumes[?(@.name=="users")].secret.secretName}')
  for s in $(kubectl -n "$ns" get secret -o name | grep -E '^secret/(firefox-rdp|workspace)-users-' || true); do
    [ "$s" = "secret/$cur" ] || kubectl -n "$ns" delete "$s"
  done

  local port ip
  port=$(kubectl -n "$ns" get svc rdp-firefox -o jsonpath='{.spec.ports[0].nodePort}')
  echo
  say "rdp-firefox is ready ($mode mode)"
  if [ "$policy" = Local ]; then
    ip=$(kubectl -n "$ns" get pod -l app=rdp-firefox --field-selector=status.phase=Running \
      -o jsonpath='{.items[0].status.hostIP}')
    echo "  Connect with Windows Remote Desktop (mstsc) to the node running the pod:"
    echo "    $ip:$port"
    echo "  Other nodes do not answer on $port (the Service has externalTrafficPolicy: Local)."
  else
    echo "  Connect with Windows Remote Desktop (mstsc) to any node (externalTrafficPolicy: Cluster):"
    for ip in $(kubectl get nodes -o jsonpath='{range .items[*]}{.status.addresses[?(@.type=="InternalIP")].address}{" "}{end}'); do
      echo "    $ip:$port"
    done
  fi
  echo "  On the xrdp login screen keep Session = Xorg and log in as k8suser / k8suser."
  if [ "$mode" = kiosk ]; then
    echo "  More accounts or other passwords: see manifests/multi-user (kustomize) in the repo."
  else
    echo "  Other accounts or tools: see docs/workspace-mode.md in the repo."
  fi
  echo "  Uninstall: kubectl -n $ns delete deploy/rdp-firefox svc/rdp-firefox"
  echo "             kubectl -n $ns delete secret -l app.kubernetes.io/part-of=rdp-firefox"
}

# fetch <repo dir> <dir under $tmp> <file>...
fetch() {
  local from=$1 to=$2 f
  shift 2
  say "Fetching $from ($ref)"
  mkdir -p "$tmp/$to"
  for f in "$@"; do
    curl -fsSL "$raw/$from/$f" -o "$tmp/$to/$f" || die "cannot download $from/$f from $raw"
  done
}

usage() {
  cat <<'EOF'
Usage: install.sh [--mode kiosk|workspace] [--apps LIST]
                  [--node-label KEY=VALUE|none] [--traffic-policy Local|Cluster]

  --mode kiosk      a full-screen Firefox per login (default)
  --mode workspace  a home page with a card per tool and a Dock
  --apps LIST       workspace only: tools besides Firefox, comma-separated from
                    vscode,jupyter, or none for Firefox only (default: vscode,jupyter).
                    A tool left out gets no container; its image is never pulled.
  --node-label KEY=VALUE
                    run the pod only on nodes with this label (default: app=taroko);
                    label one first: kubectl label node <node name> app=taroko
  --node-label none run the pod on any node
  --traffic-policy Local
                    only the pod's node answers on the NodePort, and xrdp sees
                    the client's IP (default)
  --traffic-policy Cluster
                    every node answers; xrdp sees a node's IP instead

Examples:
  install.sh
  install.sh --mode workspace
  install.sh --mode workspace --apps vscode
  install.sh --mode workspace --apps none
  install.sh --node-label role=desktop --traffic-policy Cluster
EOF
}
need() { command -v "$1" >/dev/null 2>&1 || die "$1 is required"; }
say() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

main "$@"
