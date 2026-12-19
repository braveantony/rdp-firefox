# 安裝 rdp-firefox

本文件說明如何把 rdp-firefox 部署到 Kubernetes 叢集。登入後的使用方式見[使用手冊](user-guide.md)。

## 先決條件

### Kubernetes 叢集

- kubectl（內建 Kustomize，一種組合 YAML 設定的工具，`kubectl apply -k` 就是用它）、curl、bash
- kubeconfig（kubectl 連線叢集用的設定檔，通常在 `~/.kube/config`），且有權限在 namespace `taroko` 建立 Deployment、Service、Secret（`taroko` 不存在時，快速開始會建立它，需要建立 Namespace 的權限）
- 節點能連到 `ghcr.io` 下載映像檔（約 1 GB）。每次 Pod 啟動都會連一次，不只第一次，見[每次啟動都會檢查映像檔](#每次啟動都會檢查映像檔)；無法上網的叢集請改用私有 registry（存放映像檔的伺服器，需先把映像檔推進去，見[更換映像檔](#更換映像檔)）
- 資源：Pod 需求 1 CPU／2 GiB，上限 4 CPU／4 GiB
- 要跑 Pod 的節點貼上標籤 `app=taroko`：`kubectl label node <節點名稱> app=taroko`。Pod 只會排到有這個標籤的節點，沒有就停在 `Pending`，見[指定節點與連線位址](#指定節點與連線位址)
- NodePort `30389` 未被占用，且用戶端連得到 Pod 所在節點的 TCP 30389 埠（防火牆要放行）
- SSH 終端機連到叢集管理 Pod `tkadm.taroko:22100`（`localhost:2211`，裡面已備好 kubectl 與 kubeconfig）和 `lkhadm.lkh:22101`（`localhost:2212`）；設定 `TKCDC_TERMINAL=1` 時另有 `tkcdc.taroko:22`（`localhost:2210`）。這些主機需另外部署，本 repo 不提供；沒有時對應的終端機無法連線

### 遠端桌面用戶端

- **Windows**：內建的「遠端桌面連線」（`mstsc`）
- **macOS**：Mac App Store 的 Windows App；新增 PC 時 Credentials 選 **Ask when required**，才會出現 xrdp 登入畫面

## 快速開始（一個帳號）

在已安裝 kubectl、curl、bash，且連得到目標叢集的電腦上執行（可先用 `kubectl config current-context` 確認目前選用的是哪個叢集）。先替要跑 Pod 的節點貼上標籤，再執行安裝腳本：

```bash
kubectl get nodes                             # 找出節點名稱
kubectl label node <節點名稱> app=taroko
curl -fsSL https://raw.githubusercontent.com/braveantony/rdp-firefox/v3.10.2-share/install.sh | bash
```

腳本用目前的 kubeconfig 部署到 namespace `taroko`（Kubernetes 裡用來分組資源的名稱空間，沒有就建立），等 Pod 啟動完成（第一次要下載約 1 GB），最後印出 Pod 所在節點的連線位址，例如 `192.168.61.12:30389`。用遠端桌面連線到這個位址，帳號 `k8suser`、密碼 `k8suser`。

沒有任何節點貼上 `app=taroko` 時，腳本不會部署，會直接結束並提示上面的 `kubectl label` 指令。要改用其他標籤、不限節點，或讓任一節點都接受連線，加上 `--node-label` 和 `--traffic-policy`，見[用 install.sh 改設定](#用-installsh-改設定)。只有 Pod 所在的節點接受連線，連其他節點的 30389 會連不上，原因與查法見[指定節點與連線位址](#指定節點與連線位址)。雲端叢集要用用戶端連得到的 IP。

- 需要多個帳號或修改密碼：改用下方的[多個帳號（Kustomize）](#多個帳號kustomize)
- 要讓區網的 Windows 直接用主機 IP 連線（不用記 NodePort）：見 [build-image-v3.4.md](build-image-v3.4.md) 附錄 A-4

## 多個帳號（Kustomize）

帳號清單寫在 `users.txt`，由 Kustomize 的 `secretGenerator` 產生 Secret（Kubernetes 存放密碼等敏感資料的物件），掛載到 container 的 `/etc/firefox-rdp/users`。

```bash
git clone https://github.com/braveantony/rdp-firefox.git
cd rdp-firefox
vi manifests/multi-user/users.txt   # 用你熟悉的文字編輯器修改帳號清單，這裡以 vi 為例
kubectl create namespace taroko     # 已經有就跳過
kubectl label node <節點名稱> app=taroko   # 已經貼過就跳過
kubectl apply -k manifests/multi-user
kubectl -n taroko rollout status deploy/rdp-firefox   # 等待 Pod 啟動完成（第一次要下載約 1 GB）
```

`users.txt` 一行一個 `帳號:密碼`，`#` 開頭為註解：

```text
alice:Alice-pw
bob:Bob-pw
```

- 帳號規則：小寫英文字母或 `_` 開頭，可用小寫英數字、`_`、`-`，最長 32 字元，不可為 `root`、`xrdp`、`webterm`；密碼不可空白，可以包含冒號。不符規則時 Pod 會啟動失敗，原因可用 `kubectl -n taroko logs deploy/rdp-firefox` 查看。
- 修改 `users.txt` 後再 `kubectl apply -k manifests/multi-user` 即可：Secret 名稱帶內容雜湊（`firefox-rdp-users-<雜湊>`），名單有變就會自動重建 Pod。所有桌面都在同一個 Pod 裡，重建時所有使用中的連線都會中斷。
- 每個帳號各有自己的桌面與家目錄；設定多個帳號時，`localhost:2222` 會先要求登入。SSH 終端機（`localhost:2211`、`2212`）不論幾個帳號，都會先詢問 SSH 目標上的帳號。
- 已用快速開始安裝過也沒關係，直接 apply 即會改用新的名單；之後不要再執行 `install.sh`，否則帳號會還原成只有 k8suser/k8suser 一組。
- `users.txt` 含明文密碼，請勿提交到公開的 repo；可改用 SOPS、Sealed Secrets 等工具管理。

## 指定節點與連線位址

manifest 預設有兩個設定，兩種模式（kiosk、工作區）都一樣：

- **Deployment 的 `nodeSelector: {app: taroko}`**：Pod 只會排到貼了標籤 `app=taroko` 的節點。
- **Service 的 `externalTrafficPolicy: Local`**：只有 Pod 所在的節點接受 30389 的連線，xrdp 看得到用戶端的真實 IP。設成 `Cluster` 時，任一節點都會接受連線再轉送到 Pod，但 xrdp 看到的來源會換成節點的 IP。

### 貼標籤

部署前先替要跑 Pod 的節點貼上標籤：

```bash
kubectl get nodes                              # 找出節點名稱
kubectl label node <節點名稱> app=taroko
kubectl get nodes -l app=taroko                # 確認：列出剛貼上標籤的節點
```

沒有節點貼上這個標籤時，Pod 會一直停在 `Pending`：

```console
$ kubectl -n taroko get pod
NAME                           READY   STATUS    RESTARTS   AGE
rdp-firefox-6d9c7b8f5d-x2k4q   0/1     Pending   0          2m
$ kubectl -n taroko describe pod -l app=rdp-firefox | tail -3
Events:
  Type     Reason            Age   From               Message
  Warning  FailedScheduling  2m    default-scheduler  0/3 nodes are available: 3 node(s) didn't match Pod's node affinity/selector. ...
```

看到 `didn't match Pod's node affinity/selector` 就是沒有節點符合 `app=taroko`。貼上標籤後，Pod 會自動排上去，不用重新部署。

### 連到 Pod 所在的節點

用 `-o wide` 查 Pod 在哪個節點，再到 `kubectl get nodes -o wide` 的 `INTERNAL-IP` 欄查這個節點的 IP：

```console
$ kubectl -n taroko get pod -o wide
NAME                           READY   STATUS    RESTARTS   AGE   IP           NODE   ...
rdp-firefox-6d9c7b8f5d-x2k4q   1/1     Running   0          5m    10.244.1.7   w1     ...
$ kubectl get nodes -o wide
NAME   STATUS   ROLES           ...   INTERNAL-IP     ...
cp1    Ready    control-plane   ...   192.168.61.11   ...
w1     Ready    <none>          ...   192.168.61.12   ...
```

這個例子要連 `192.168.61.12:30389`。連 `192.168.61.11:30389` 會連不上，因為 Pod 不在那個節點上。

Pod 重建後可能換到另一個有 `app=taroko` 標籤的節點，連線位址也跟著換。只替一個節點貼標籤，Pod 就固定在那個節點上，連線位址不會變。

### 改用其他設定

不要直接改 repo 裡的 manifest。另外建一個目錄，放一個 `kustomization.yaml` 引用原本的設定，再用 patch 蓋掉預設值。下面以 `manifests/multi-user` 為例，工作區模式把 `resources` 換成 `manifests/workspace` 即可。三個 patch 可以只留需要的：

```yaml
# my-rdp/kustomization.yaml
resources:
- ../manifests/multi-user
patches:
# 1. 改用其他標籤，例如 node-pool=desktop（節點要先貼上這個標籤）
- target: {kind: Deployment, name: rdp-firefox}
  patch: |-
    - {op: replace, path: /spec/template/spec/nodeSelector, value: {node-pool: desktop}}
# 2. 或者拿掉 nodeSelector，讓 Pod 排到任一節點（和 1 擇一）
# - target: {kind: Deployment, name: rdp-firefox}
#   patch: |-
#     - {op: remove, path: /spec/template/spec/nodeSelector}
# 3. 改回 Cluster：任一節點都接受 30389 的連線，但 xrdp 看不到用戶端的真實 IP
- target: {kind: Service, name: rdp-firefox}
  patch: |-
    - {op: replace, path: /spec/externalTrafficPolicy, value: Cluster}
```

```bash
kubectl apply -k my-rdp
```

### 用 install.sh 改設定

用快速開始安裝時，加上兩個選項就能改，不用寫 patch：

| 選項 | 可以填 | 預設 | 作用 |
| --- | --- | --- | --- |
| `--node-label` | `KEY=VALUE` 或 `none` | `app=taroko` | `KEY=VALUE`：Pod 只排到有這個標籤的節點，腳本也改成檢查有沒有節點貼了這個標籤。`none`：拿掉 nodeSelector，Pod 可以排到任一節點，不檢查標籤 |
| `--traffic-policy` | `Local` 或 `Cluster`（大小寫要一樣） | `Local` | `Local`：只有 Pod 所在的節點接受連線，腳本最後只印這個節點的位址。`Cluster`：任一節點都接受連線，腳本最後列出每個節點的位址，但 xrdp 看到的來源是節點的 IP |

例如 Pod 只排到貼了 `role=desktop` 的節點，並讓任一節點都能連：

```bash
kubectl label node <節點名稱> role=desktop
curl -fsSL https://raw.githubusercontent.com/braveantony/rdp-firefox/v3.10.2-share/install.sh | bash -s -- --node-label role=desktop --traffic-policy Cluster
```

填錯時腳本會直接結束，不會部署。例如 `--node-label taroko`（少了 `=`）、`--node-label app=`（值是空的）、`--traffic-policy local`（大小寫不對）都會報錯。之後再執行 `install.sh` 時要帶同樣的選項，不帶就會改回預設的 `app=taroko` 和 `Local`。

## 更換映像檔

要換映像檔（例如無法上網的叢集改用私有 registry，或改用不含分享功能的 `:3.2`），在 `manifests/multi-user/kustomization.yaml` 取消 `images:` 區塊的註解，並設定 `newName`／`newTag`，再 `kubectl apply -k manifests/multi-user`。各版本的差異見 [versions.md](versions.md)。

### 每次啟動都會檢查映像檔

每個 container 都設了 `imagePullPolicy: Always`：Pod 每次啟動（安裝、升級、Pod 被刪掉或換節點重建）都會先問 `ghcr.io` 映像檔有沒有更新。沒更新就直接用節點上已有的，不會重新下載 1 GB；但這時節點連不到 `ghcr.io`，Pod 就會停在 `ErrImagePull`／`ImagePullBackOff`，即使節點上已經有映像檔。

離線或隔離網路的叢集，先把映像檔放到每個可能跑 Pod 的節點上，再用 patch 改回 `IfNotPresent`（節點上有映像檔就不連 registry）：

```yaml
# my-rdp/kustomization.yaml
resources:
- ../manifests/multi-user
patches:
- patch: |-
    apiVersion: apps/v1
    kind: Deployment
    metadata:
      name: rdp-firefox
    spec:
      template:
        spec:
          containers:
          - name: desktop
            imagePullPolicy: IfNotPresent
```

工作區模式把 `resources` 換成 `manifests/workspace`，並在 `containers` 底下替有部署的工具各加一項，例如 `- {name: vscode, imagePullPolicy: IfNotPresent}`、`- {name: jupyter, imagePullPolicy: IfNotPresent}`。沒有部署的工具不要寫，否則會多出一個沒有映像檔的 container，Deployment 會被拒絕。install.sh 沒有對應的選項，離線叢集請用 Kustomize 部署。

## 升級

- 用快速開始安裝的：再執行一次上面的 `curl … | bash`。
- 用 Kustomize 部署的：`git pull` 取得新版後，再 `kubectl apply -k manifests/multi-user`。

升級會重建 Pod（Deployment 的更新策略是 `Recreate`，舊 Pod 停掉後才會建立新 Pod），所有使用中的連線都會中斷。新 Pod 啟動時節點要連得到 `ghcr.io`，見[每次啟動都會檢查映像檔](#每次啟動都會檢查映像檔)。

從 3.10-share 或更早的版本升級時，**先替要跑 Pod 的節點貼上標籤 `app=taroko`**（`kubectl label node <節點名稱> app=taroko`），再升級。舊 Pod 會先停掉，沒有節點符合時新 Pod 會停在 `Pending`，桌面就無法使用。升級後連線位址也只剩 Pod 所在節點的 IP，見[指定節點與連線位址](#指定節點與連線位址)。

## 移除

用 Kustomize 部署的，在 repo 目錄執行：

```bash
kubectl delete -k manifests/multi-user
```

用快速開始安裝的：

```bash
kubectl -n taroko delete deploy/rdp-firefox svc/rdp-firefox
kubectl -n taroko delete secret -l app.kubernetes.io/part-of=rdp-firefox
```

兩種都只刪除 rdp-firefox 自己的 Deployment、Service 和帳號 Secret。namespace `taroko` 還放著其他服務（例如 tkadm），**不要刪除 namespace**。

從 namespace `web-workspace` 的舊版升級時，先用舊版的方式移除（`kubectl delete namespace web-workspace`），否則舊的 Service 占著 NodePort `30389`，新版的 Service 建不起來。
