#!/bin/bash
# End-to-end test on a throwaway kind cluster:
#   1. quick start: install.sh from this checkout, log in as k8suser / k8suser
#      Pod on the node labeled app=taroko, Service Local: only that node answers
#   2. multi-user:  kubectl apply -k manifests/multi-user, log in as alice and bob,
#                   and check that k8suser is no longer accepted
#   3. install.sh --node-label none --traffic-policy Cluster, with no node labeled:
#      the Pod still starts, every node answers on the NodePort, k8suser logs in
# Logins go through the xrdp login screen with FreeRDP (see client/).
#
# Needs podman, kind and kubectl. Settings (environment variables):
#   E2E_IMAGE  image to test; default builds images/rdp-firefox (SESSION_SHARE=1) and loads it into kind
#              (then applies the manifests with imagePullPolicy: IfNotPresent so the loaded image is used;
#              with E2E_IMAGE set they keep the shipped Always and the image is pulled)
#   E2E_KEEP   1 keeps the cluster afterwards (default: delete it)
# Screenshots and client logs go to test/e2e/out/.
set -u

root=$(cd "$(dirname "$0")/../.." && pwd)
here=$root/test/e2e
out=$here/out
cluster=rdp-e2e
port=33389
client=localhost/rdp-firefox-e2e-client:latest
export KUBECONFIG=$here/out/kubeconfig
command -v docker >/dev/null || export KIND_EXPERIMENTAL_PROVIDER=podman

fail=0
pass() { printf 'PASS  %s\n' "$*"; }
bad() { printf 'FAIL  %s\n' "$*"; fail=1; }
say() { printf '\n==> %s\n' "$*"; }

cleanup() {
  podman rm -f -t 0 e2e-k8suser e2e-alice e2e-bob e2e-old >/dev/null 2>&1
  [ -z "${pf:-}" ] || kill "$pf" 2>/dev/null
  if [ "${E2E_KEEP:-0}" = 1 ]; then
    echo "cluster kept: KUBECONFIG=$KUBECONFIG kind delete cluster --name $cluster"
  else
    # kind's podman provider leaves the nodes' anonymous volumes (GBs each) behind
    local vols="" n
    for n in $(kind get nodes --name "$cluster" 2>/dev/null); do
      vols="$vols $(podman inspect "$n" --format '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}' 2>/dev/null)"
    done
    kind delete cluster --name "$cluster" >/dev/null 2>&1
    [ -z "${vols// /}" ] || podman volume rm -f $vols >/dev/null 2>&1
  fi
}
trap cleanup EXIT

forward() {   # (re)start a port-forward to the Service on 127.0.0.1:$port
  [ -z "${pf:-}" ] || kill "$pf" 2>/dev/null
  kubectl -n taroko port-forward svc/rdp-firefox $port:3389 >/dev/null 2>&1 &
  pf=$!
  sleep 3
}

display=90
login() {     # login <name> <user> <password>
  display=$((display + 1))
  podman rm -f -t 0 "e2e-$1" >/dev/null 2>&1
  podman run -d --name "e2e-$1" --network host -v "$out:/out:Z" "$client" \
    127.0.0.1:$port "$2" "$3" "$1" ":$display" >/dev/null
}

xorg_users() {
  kubectl -n taroko exec deploy/rdp-firefox -- ps -o user,args \
    | awk '$2 ~ /Xorg$/ {print $1}' | sort | paste -sd ' '
}

# kind nodes are containers of this runtime
runtime=podman
command -v docker >/dev/null && runtime=docker

node_ip() { kubectl get node "$1" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}'; }

# answers <from node> <to node>: a client on <from> reaches 30389 on <to>
answers() { $runtime exec "$1" timeout 3 bash -c "exec 3<>/dev/tcp/$(node_ip "$2")/30389" 2>/dev/null; }

check_service() {   # check_service <nodeSelector JSON or empty> <Local|Cluster>
  local sel policy pod_node other
  sel=$(kubectl -n taroko get deploy rdp-firefox -o jsonpath='{.spec.template.spec.nodeSelector}')
  policy=$(kubectl -n taroko get svc rdp-firefox -o jsonpath='{.spec.externalTrafficPolicy}')
  [ "$sel $policy" = "$1 $2" ] && pass "nodeSelector '${sel}', externalTrafficPolicy $policy" \
    || bad "nodeSelector '${sel}' and $policy, want '$1' and $2"
  pod_node=$(kubectl -n taroko get pod -l app=rdp-firefox --field-selector=status.phase=Running \
    -o jsonpath='{.items[0].spec.nodeName}')
  other=$cluster-control-plane
  [ "$pod_node" != "$other" ] || other=$cluster-worker
  answers "$other" "$pod_node" && pass "the Pod's node $pod_node answers on 30389" \
    || bad "the Pod's node $pod_node does not answer on 30389"
  if answers "$pod_node" "$other"; then
    [ "$2" = Cluster ] && pass "$2: $other, which has no Pod, answers on 30389 too" \
      || bad "$2: $other, which has no Pod, answers on 30389"
  else
    [ "$2" = Local ] && pass "$2: $other, which has no Pod, does not answer on 30389" \
      || bad "$2: $other, which has no Pod, does not answer on 30389"
  fi
}

expect_sessions() {   # expect_sessions "<sorted users>" <label>
  local got="" i
  for i in $(seq 30); do
    got=$(xorg_users)
    [ "$got" = "$1" ] && break
    sleep 2
  done
  if [ "$got" = "$1" ]; then pass "$2 (sessions: $got)"; else bad "$2 (expected: $1, got: ${got:-none})"; fi
}

mkdir -p "$out"
rm -f "$out"/*.png "$out"/*.log

say "Building the test client"
podman build -q -t "$client" "$here/client" >/dev/null || { bad "client image build"; exit 1; }

image=${E2E_IMAGE:-}
if [ -z "$image" ]; then
  say "Building images/rdp-firefox"
  image=localhost/alpine-firefox-rdp:e2e
  podman build -q --build-arg SESSION_SHARE=1 -t "$image" "$root/images/rdp-firefox" >/dev/null \
    || { bad "image build"; exit 1; }
fi

say "Creating kind cluster $cluster"
kind create cluster --name "$cluster" --kubeconfig "$KUBECONFIG" --config - <<'EOF' || { bad "kind create"; exit 1; }
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
- role: control-plane
- role: worker
EOF
# The manifests schedule the Pod only on nodes labeled app=taroko
kubectl label node "$cluster-worker" app=taroko || { bad "label the worker node app=taroko"; exit 1; }
if [ -z "${E2E_IMAGE:-}" ]; then
  podman save "$image" -o "$out/image.tar" && kind load image-archive "$out/image.tar" --name "$cluster"
  rm -f "$out/image.tar"
  # The manifests ship imagePullPolicy: Always, so kubelet would try to pull the
  # loaded localhost/ image from a registry. Every `kubectl apply -k` here (ours
  # and install.sh's) goes through this wrapper, which applies the rendered YAML
  # with IfNotPresent instead; the shipped manifests stay as they are.
  mkdir -p "$out/bin"
  cat > "$out/bin/kubectl" <<EOF
#!/usr/bin/env bash
set -o pipefail
if [ "\$1" = apply ] && [ "\$2" = -k ] && [ \$# = 3 ]; then
  $(command -v kubectl) kustomize "\$3" \\
    | sed 's/imagePullPolicy: Always\$/imagePullPolicy: IfNotPresent/' \\
    | $(command -v kubectl) apply -f -
else
  exec $(command -v kubectl) "\$@"
fi
EOF
  chmod +x "$out/bin/kubectl"
  export PATH=$out/bin:$PATH
fi

say "1. Quick start (install.sh)"
if RDP_FIREFOX_RAW="file://$root" RDP_FIREFOX_IMAGE="$image" bash "$root/install.sh"; then
  pass "install.sh"
else
  bad "install.sh"; exit 1
fi
check_service '{"app":"taroko"}' Local
forward
login k8suser k8suser k8suser
expect_sessions "k8suser" "quick start: k8suser / k8suser logs in"
podman rm -f -t 0 e2e-k8suser >/dev/null

say "2. Multi-user (manifests/multi-user)"
overlay=$out/overlay   # kustomize only accepts relative paths to a base
mkdir -p "$overlay"
cat > "$overlay/kustomization.yaml" <<EOF
resources:
- ../../../../manifests/multi-user
images:
- name: ghcr.io/braveantony/rdp-firefox
  newName: ${image%:*}
  newTag: ${image##*:}
EOF
kubectl apply -k "$overlay" && kubectl -n taroko rollout status deploy/rdp-firefox --timeout=600s \
  && pass "kubectl apply -k manifests/multi-user" || bad "kubectl apply -k manifests/multi-user"
rm -rf "$overlay"
forward
login alice alice ChangeMe-alice
login bob bob ChangeMe-bob
login old k8suser k8suser
expect_sessions "alice bob" "multi-user: alice and bob log in, k8suser is rejected"
podman rm -f -t 0 e2e-alice e2e-bob e2e-old >/dev/null

say "3. install.sh --node-label none --traffic-policy Cluster"
kubectl label node "$cluster-worker" app-   # with a nodeSelector left over, the Pod would stay Pending
if RDP_FIREFOX_RAW="file://$root" RDP_FIREFOX_IMAGE="$image" bash "$root/install.sh" \
     --node-label none --traffic-policy Cluster; then
  pass "install.sh --node-label none --traffic-policy Cluster"
else
  bad "install.sh --node-label none --traffic-policy Cluster"; exit 1
fi
check_service "" Cluster
forward
login k8suser k8suser k8suser
expect_sessions "k8suser" "--node-label none --traffic-policy Cluster: k8suser logs in"

echo
if [ $fail = 0 ]; then echo "ALL PASSED"; else echo "SOME CHECKS FAILED (see $out)"; fi
exit $fail
