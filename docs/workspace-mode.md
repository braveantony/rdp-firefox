# 工作區模式

適用映像檔：`ghcr.io/braveantony/rdp-firefox:3.10.1-share`。

## 一句話

登入一個遠端桌面，就能開啟 Firefox、VSCodium、JupyterLab 三個工具；整個 Pod 只有一套 xrdp。VSCodium 和 JupyterLab 可以只部署其中一個，或都不部署。

![登入後是首頁：每個有部署的工具一張卡片，按一下就開啟](images/workspace-00-home.png)

## 什麼時候用

預設的 **kiosk 模式**下，登入後只有一個全螢幕的 Firefox。要用 VSCodium 或 JupyterLab，得另外連到 rdp-vscode、rdp-jupyter 各自的遠端桌面，每一個都有自己的 xrdp。

工作區模式把三個工具放進同一個桌面：

| | kiosk 模式（預設） | 工作區模式 |
| --- | --- | --- |
| 設定 | 不設定，或 `RDP_MODE=kiosk` | `RDP_MODE=workspace` |
| 登入後看到 | 全螢幕的 Firefox | 首頁：Firefox，加上有部署的 VSCodium、JupyterLab，一個工具一張卡片；開了工具之後用底部的 Dock 切換 |
| 桌面 | 每條連線一個，斷線 2 分鐘後關閉 | 每個帳號一個，重新連線會接回原本的桌面 |
| home | 每條連線一個暫時的 home | 帳號自己的 `/home/<帳號>`，斷線、重新連線後檔案都還在；Pod 重建才會清空，見[保留 home 的檔案](#保留-home-的檔案) |
| 分享桌面（`-share` 版） | 可以 | 不啟用，見[限制](#限制) |

## 怎麼用

1. 用遠端桌面連線登入，看到的是首頁：每個有部署的工具一張卡片，依序是 Firefox、VSCodium、JupyterLab。登入後不會自動開任何工具。按一下卡片就開啟那個工具，開啟中卡片下方有進度條，失敗時右上角有驚嘆號。右上角的按鈕切換深色與淺色。
2. 開了工具之後，用畫面底部的 Dock 切換：一條橫跨整個螢幕、高 46 像素的細長工具列，圖示放在正中間，每個有部署的工具一個圖示。按一下圖示：還沒開的會啟動，已經開的會切換過去。首頁上沒有 Dock，卡片就是用來開工具的；所有工具都關掉後會回到首頁。
3. Dock 有兩種顯示方式，用分隔線後面的圖釘按鈕切換，選擇會記在帳號裡，斷線重連後還是一樣：
   - **固定顯示**（預設，圖釘直立、實心）：Dock 一直在，工具視窗的下緣停在 Dock 上方，不會被擋住。例如螢幕是 1280x800 時，工具視窗是 1280x754。
   - **自動隱藏**（圖釘斜放、空心）：工具占滿整個螢幕。滑鼠移到畫面最下緣停一下，同一條工具列會蓋在工具的最下面出現，底色半透明，看得到後面模糊的畫面；最下緣沒有放任何視窗，所以不會擋到工具的點擊。按了圖示，或滑鼠離開 Dock 大約一秒，Dock 就收起來。第一個工具開好時 Dock 會先出現約 3 秒，讓人知道它在哪裡。
   - 滑鼠停在圖釘上，泡泡會寫目前的方式和按下去會變成什麼，例如「固定顯示 · 按一下改成自動隱藏」。
4. 也可以用鍵盤：`Ctrl+Alt+1` 是第一個圖示，`Ctrl+Alt+2` 是第二個，以此類推，Dock 收起來時也能用。號碼跟著有部署的工具排，例如只部署 Firefox 和 JupyterLab 時，JupyterLab 是 `Ctrl+Alt+2`。滑鼠停在圖示上，上方會出現名稱和號碼，例如「VSCodium · Ctrl+Alt+2」。
5. 從圖示看得出工具的狀態：

   | 圖示的樣子 | 意思 |
   | --- | --- |
   | 下方沒有點 | 還沒開啟，按一下就啟動 |
   | 圖示上下跳動 | 正在啟動，JupyterLab 第一次大約要半分鐘 |
   | 下方一個小點 | 開著 |
   | 右上角紅色驚嘆號 | 沒有啟動成功，名稱泡泡寫「啟動失敗，按一下重試」，再按一次會重試 |

6. Dock 預設是淺色，切換工具時顏色不會變。最右邊的按鈕切換深色與淺色：淺色時是 ☾，深色時是 ☀，選擇會記住。它只改變 Dock 和首頁，三個工具各自的主題不會跟著變。

![開了 Firefox：Dock 固定顯示，Firefox 視窗停在 Dock 上方](images/workspace-01-firefox.png)

![自動隱藏時，VSCodium 在前面，滑鼠停在 VSCodium 圖示上：上方是名稱泡泡，開著的工具下方有小點](images/workspace-02-toolbar.png)

Firefox 開啟後只有一個空白分頁，書籤列有三個書籤，對應三個 Web 終端機：tkadm（`localhost:2211`，SSH 到 tkadm）、lkhadm（`2212`，SSH 到 lkhadm）、local-bash（`2222`，本機 bash）。JupyterLab 第一次開啟大約需要半分鐘。

## 怎麼運作

![工作區模式的架構](architecture/workspace-architecture.png)

圖上的編號對應右側的步驟。左下角是部署時選工具的兩種方式，見[選擇要部署的工具](#選擇要部署的工具)。一個 Pod 裡最多三個 container，各用自己的映像檔：

| container | 映像檔 | 模式 | 做什麼 |
| --- | --- | --- | --- |
| `desktop` | rdp-firefox | `RDP_MODE=workspace` | xrdp、桌面、底部的 Dock、Firefox 與 Web 終端機。一定會部署 |
| `vscode` | rdp-vscode | `RDP_MODE=attached` | 執行 VSCodium。可不部署 |
| `jupyter` | rdp-jupyter | `RDP_MODE=attached` | 執行 JupyterLab。可不部署 |

桌面只替有提供 socket 的 container 顯示圖示和快捷鍵，所以沒部署的工具不會出現。

按下 VSCodium 或 JupyterLab 時：

1. 桌面（`/opt/desktop/workspace/workspace.py`）連到 `/run/rdp-workspace/vscode.sock` 或 `jupyter.sock`（unix socket，同一台機器上的程式互相通訊用的檔案），送出自己的畫面編號，例如 `:10`。
2. 另一個 container 裡的啟動服務由 Linux 核心得知是哪個帳號連線，以那個帳號的身分啟動程式。
3. 同一個 Pod 共用網路，程式的視窗直接畫在桌面這邊的畫面上。

啟動服務的細節見 rdp-vscode 與 rdp-jupyter 的 `docs/attached-mode.md`。

## 部署

### 部署前先確認

| 要確認的事 | 怎麼查 | 不符合時 |
| --- | --- | --- |
| 有一個節點放得下整個 Pod：三個 container 合計要求 0.8 核心、2 GiB 記憶體 | `kubectl describe nodes`，看每個節點的 `Allocatable` 和已經被要求走多少（`Allocated resources`） | Pod 停在 `Pending`，見[資源與人數](#資源與人數) |
| 要跑 Pod 的節點貼了標籤 `app=taroko`。Pod 只會排到有這個標籤的節點 | `kubectl get nodes -l app=taroko` 列得出節點 | Pod 停在 `Pending`，`kubectl -n taroko describe pod -l app=rdp-firefox` 的 Events 出現 `didn't match Pod's node affinity/selector`。用 `kubectl label node <節點名稱> app=taroko` 貼上，見 [install.md 的「指定節點與連線位址」](install.md#指定節點與連線位址) |
| 節點連得到 `ghcr.io`。每個 container 都是 `imagePullPolicy: Always`，Pod 每次啟動都會檢查映像檔，不只第一次 | 在節點上 `curl -s -o /dev/null -w '%{http_code}\n' https://ghcr.io/v2/` 印出 `401`（代表連得到，只是沒帶帳號） | Pod 停在 `ErrImagePull`／`ImagePullBackOff`。離線叢集改回 `IfNotPresent` 的方法見 [install.md 的「每次啟動都會檢查映像檔」](install.md#每次啟動都會檢查映像檔) |
| namespace `taroko` 已經存在 | `kubectl get namespace taroko` | 沒有就 `kubectl create namespace taroko`；manifest 不含 Namespace，因為 `taroko` 也放著其他服務 |
| NodePort `30389` 沒有被占用（kiosk 模式用的也是這個埠，同一個叢集只能裝其中一種）。從舊版升級時，舊版在 `web-workspace` 的 Service 也占著這個埠，要先移除舊版 | `kubectl get svc -A \| grep 30389` 沒有輸出 | `kubectl apply` 回報 `provided port is already allocated` |
| SSH 終端機的主機已經部署：`tkadm.taroko:22100`、`lkhadm.lkh:22101`（設定 `TKCDC_TERMINAL=1` 時還有 `tkcdc.taroko:22`） | `kubectl -n taroko get pod,svc` | 桌面照常可用，但對應的終端機連不上，VSCodium 也連不到 tkadm |

這些主機要另外部署，本 repo 不提供。VSCodium 要連到 tkadm，tkadm 的 sshd 還得允許埠轉發，見 rdp-vscode 的 README。

### 部署步驟

只是想試用時，一行指令就能裝，帳號 `k8suser`、密碼 `k8suser`：

```bash
kubectl create namespace taroko   # 已經有就跳過
kubectl label node <節點名稱> app=taroko   # 已經貼過就跳過
kubectl apply -k "https://github.com/braveantony/rdp-firefox//manifests/workspace?ref=v3.10.1-share"
```

這會部署三個工具。只要其中幾個，或要用自己的帳號密碼時，見下一節[選擇要部署的工具](#選擇要部署的工具)：寫一個小的 `kustomization.yaml`，或執行 `install.sh` 加上 `--apps`，都不用 clone。

也可以把 repo 抓下來改：

```bash
git clone https://github.com/braveantony/rdp-firefox.git
cd rdp-firefox
nano manifests/workspace/users.txt      # 一行一個「帳號:密碼」
kubectl apply -k manifests/workspace
```

連線位址是 Pod 所在節點的 IP 加上 NodePort（Kubernetes 在節點上開放的固定埠號）`30389`。Service 設了 `externalTrafficPolicy: Local`，只有 Pod 所在的節點接受連線，xrdp 也因此看得到用戶端的真實 IP。用 `kubectl -n taroko get pod -o wide` 看 `NODE` 欄找出 Pod 在哪個節點，再用 `kubectl get nodes -o wide` 查這個節點的 `INTERNAL-IP`。要改用其他標籤、拿掉 nodeSelector 或改回 `Cluster`，用 kustomize 部署的見 [install.md 的「改用其他設定」](install.md#改用其他設定)，用 install.sh 的見[「用 install.sh 改設定」](install.md#用-installsh-改設定)。Pod 要先變成 `3/3 Running`（只部署一個工具時是 `2/2`），用 `kubectl -n taroko get pod` 查。

移除時在 repo 目錄執行 `kubectl delete -k manifests/workspace`。這只刪除 Deployment、Service `rdp-firefox` 和帳號 Secret，`/home` 的檔案跟著 Pod 消失；namespace `taroko` 和裡面的其他服務不受影響。不要刪除 namespace `taroko`。

### 選擇要部署的工具

Firefox 一定會部署。VSCodium 和 JupyterLab 各是一個 container，以 kustomize 的 component（可以加進部署裡的一組修改）提供：

| 路徑 | 內容 |
| --- | --- |
| `manifests/workspace/firefox` | 只有 Firefox：`desktop` container、Service `rdp-firefox`、預設帳號 `k8suser` |
| `manifests/workspace/apps/vscode` | 加上 VSCodium 的 container |
| `manifests/workspace/apps/jupyter` | 加上 JupyterLab 的 container |
| `manifests/workspace` | 上面三個全部，就是一行指令部署的內容 |

沒列進去的工具，container 不會部署，Kubernetes 也不會下載它的映像檔，首頁和 Dock 裡也不會有它。

#### 不用 clone：自己寫一個 kustomization.yaml

建一個目錄，放兩個檔案。下面的例子只要 Firefox 和 VSCodium，帳號用自己的：

```yaml
# my-workspace/kustomization.yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: taroko
resources:
- https://github.com/braveantony/rdp-firefox//manifests/workspace/firefox?ref=v3.10.1-share
components:
- https://github.com/braveantony/rdp-firefox//manifests/workspace/apps/vscode?ref=v3.10.1-share
# - https://github.com/braveantony/rdp-firefox//manifests/workspace/apps/jupyter?ref=v3.10.1-share
secretGenerator:              # 自己的帳號，取代預設的 k8suser
- name: workspace-users
  behavior: replace
  files:
  - users=users.txt
```

```text
# my-workspace/users.txt：一行一個「帳號:密碼」
alice:換成你的密碼
bob:換成你的密碼
```

```bash
kubectl apply -k my-workspace
```

- `components` 列幾個就部署幾個工具。只要 Firefox 時，整個 `components` 拿掉。
- 要用預設的 `k8suser`／`k8suser` 時，`secretGenerator` 那幾行和 `users.txt` 都可以拿掉。
- `namespace` 決定部署到哪個 namespace。不寫也是 `taroko`；要部署到別的 namespace 時改這一行，那個 namespace 要先存在。
- `?ref=` 指定版本，`resources` 和 `components` 的版本要一樣，例如都是 `v3.10.1-share`。各版本的工具映像檔版本寫在 component 裡，跟著 `ref` 一起換。
- `kubectl apply -k` 會用 git 下載這些網址，執行的電腦要裝 git，也要連得到 GitHub。用 kubectl v1.37（內建 Kustomize v5.8）實測可以；`ref` 要寫 tag 或 branch 名稱，寫 commit 的短雜湊會失敗。
- 移除：`kubectl delete -k my-workspace`。

#### 不用 clone：用 install.sh

`install.sh` 用 `--mode workspace` 部署工作區模式，`--apps` 選工具，用逗號分隔：

```bash
# 三個工具都要（不寫 --apps 就是全部）
curl -fsSL https://raw.githubusercontent.com/braveantony/rdp-firefox/v3.10.1-share/install.sh | bash -s -- --mode workspace

# Firefox 和 VSCodium
curl -fsSL https://raw.githubusercontent.com/braveantony/rdp-firefox/v3.10.1-share/install.sh | bash -s -- --mode workspace --apps vscode

# 只要 Firefox
curl -fsSL https://raw.githubusercontent.com/braveantony/rdp-firefox/v3.10.1-share/install.sh | bash -s -- --mode workspace --apps none
```

- `--apps` 可以寫 `vscode`、`jupyter`、`vscode,jupyter` 或 `none`。
- `--apps` 只能跟 `--mode workspace` 一起用。不寫 `--mode` 時是 kiosk 模式，kiosk 沒有工具 container，所以腳本會直接報錯，不會自動換模式。
- 腳本只下載選到的工具的設定檔，沒選的工具不會部署，也不會下載映像檔。
- 帳號是預設的 `k8suser`／`k8suser`。要用自己的帳號時改用上面的 `kustomization.yaml`；之後不要再執行 `install.sh`，否則帳號會還原成 `k8suser`。
- 執行的電腦要有 kubectl、curl 和 bash，不需要 git。
- 預設只排到貼了 `app=taroko` 的節點，而且只有 Pod 所在的節點接受連線。要換標籤或讓任一節點都能連，加上 `--node-label` 和 `--traffic-policy`，例如 `--mode workspace --node-label role=desktop --traffic-policy Cluster`，說明見 [install.md 的「用 install.sh 改設定」](install.md#用-installsh-改設定)。

#### clone 下來改

`manifests/workspace/kustomization.yaml` 的 `components` 列著兩個工具：

```yaml
components:
- apps/vscode       # VSCodium
- apps/jupyter      # JupyterLab
```

刪掉或註解掉一行，那個工具就不會部署。例如只要 Firefox 和 VSCodium：

```yaml
components:
- apps/vscode       # VSCodium
# - apps/jupyter    # JupyterLab
```

改完執行 `kubectl apply -k manifests/workspace`，Pod 會重建。

另外建目錄蓋掉設定時（例如下面的[資源與人數](#資源與人數)），patch 只能寫有部署的 container。寫了沒部署的 container，kustomize 會產生一個沒有映像檔的 container，`kubectl apply` 會失敗。

### 共用的設定

部署的 container 必須：

- **讀同一份帳號檔案**。帳號的 UID 依檔案裡的順序從 1000 開始編，每個 container 要一致。
- **掛載同一個 `/home`**（預設是 `emptyDir`，跟著 Pod 存在的暫時空間）。
- **掛載同一個 `/run/rdp-workspace`**。

一起測試過的三個映像檔版本：Firefox 的寫在 `manifests/workspace/firefox/kustomization.yaml` 的 `images`，VSCodium 和 JupyterLab 的寫在各自 component 的 `container.yaml`。

## 資源與人數

預設的要求（`requests`）是 `desktop` 0.4 核心、1 GiB，`vscode` 與 `jupyter` 各 0.2 核心、512 MiB，三個都部署時合計 0.8 核心、2 GiB；上限（`limits`）是每個 container 4 核心、4 GiB。

實測一個帳號把 tkadm、Firefox、VSCodium、JupyterLab 四個視窗都開起來（3.8-share，當時 tkadm 是另一個 Firefox）、沒有其他操作時，三個 container 合計用掉大約 2 GiB 記憶體（`desktop` 約 1.1 GiB，`vscode` 與 `jupyter` 各約 0.4 到 0.5 GiB）。每多一個帳號同時使用，就要再留一份。

所以預設值只保證一個帳號夠用。在每個節點 1.5 核心、約 3 GiB 的叢集上實測可以執行，但第二個帳號登入並開啟 VSCodium 後，節點的記憶體就用滿了。

要給多人同時使用時，選一個夠大的節點，並把要求調高，讓 Kubernetes 替這個 Pod 留住資源。不要直接改 `manifests/workspace`，另外建一個目錄，用 kustomize 的 patch 蓋掉數值。下面是預留兩個帳號的例子：

```yaml
# my-workspace/kustomization.yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
- ../manifests/workspace
patches:
- target: {kind: Deployment, name: rdp-firefox}
  patch: |
    apiVersion: apps/v1
    kind: Deployment
    metadata:
      name: rdp-firefox
    spec:
      template:
        spec:
          containers:
          - name: desktop
            resources: {requests: {cpu: "1", memory: 2Gi}}
          - name: vscode
            resources: {requests: {cpu: 500m, memory: 1Gi}}
          - name: jupyter
            resources: {requests: {cpu: 500m, memory: 1Gi}}
```

```bash
kubectl apply -k my-workspace
```

## 保留 home 的檔案

預設的 `/home` 是 `emptyDir`，不需要叢集提供儲存空間，但 **Pod 重建時所有帳號的檔案都會消失**。Pod 會重建的情況有：修改 `users.txt` 後重新套用、更換映像檔版本、刪除 Pod、節點故障或重開機。

要保留檔案時，另外建一個目錄，加上 PVC（PersistentVolumeClaim，向 Kubernetes 申請一塊儲存空間）並把 `/home` 換成它：

```yaml
# my-workspace/home-pvc.yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: workspace-home
spec:
  accessModes: ["ReadWriteOnce"]
  resources:
    requests:
      storage: 10Gi
```

```yaml
# my-workspace/kustomization.yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: taroko
resources:
- ../manifests/workspace
- home-pvc.yaml
patches:
- target: {kind: Deployment, name: rdp-firefox}
  patch: |
    apiVersion: apps/v1
    kind: Deployment
    metadata:
      name: rdp-firefox
    spec:
      template:
        spec:
          volumes:
          - name: home
            emptyDir: null
            persistentVolumeClaim:
              claimName: workspace-home
```

```bash
kubectl apply -k my-workspace
```

叢集沒有預設的 StorageClass（儲存類別，決定儲存空間由誰提供；`kubectl get storageclass` 列出的名稱後面有 `(default)` 才算有）時，在 `home-pvc.yaml` 的 `spec` 加上 `storageClassName: <名稱>`，否則 PVC 和 Pod 都會停在 `Pending`。

## 環境變數

[README 的環境變數](../README.md#configuration)在工作區模式一樣有效。另外多兩個：

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `RDP_MODE` | `kiosk` | `kiosk` 或 `workspace`；其他值會讓 container 停止，Pod log 印出 `invalid RDP_MODE` |
| `DISCONNECTED_TIMEOUT` | `28800` | 只在工作區模式有效：斷線後桌面保留的秒數，逾時會關閉桌面和裡面的工具 |

`MAX_SESSIONS` 在工作區模式代表同時存在的桌面數。一個帳號一個桌面，斷線後還在保留期間（`DISCONNECTED_TIMEOUT`）的桌面也算在內。

## 測試

```bash
bash test/build.sh
bash test/unit/workspace.test.sh
bash test/image/workspace.test.sh
```

`workspace.test.sh` 在一個 podman pod 裡開三個 container（另外先測 kiosk 模式），從 xrdp 登入畫面登入，檢查登入後是首頁卡片、沒有自動開任何工具、首頁上連滑鼠移到最下緣都不出現 Dock，按卡片開 Firefox；Dock 預設固定顯示、Firefox 停在 Dock 上方，按圖釘改成自動隱藏後 Firefox 占滿螢幕、Dock 收起來，這個選擇在重新連線和桌面程式重啟後都還在，另一個帳號仍是固定顯示。接著用滑鼠按 Dock 的圖示、用 `Ctrl+Alt+數字` 切換，檢查滑鼠到最下緣才出現、選了工具或滑鼠離開後收起來、工具視窗一直是全螢幕大小、開著的工具下方有點、滑鼠停在圖示上有名稱泡泡、切換工具時 Dock 維持同一個顏色、只有按右邊的按鈕才變深色或淺色、兩個帳號互不影響、斷線重連後桌面還在且 Firefox 沒有重開；最後在只有 `desktop` 的桌面上檢查首頁只有 Firefox 一張卡片、Dock 只有 Firefox 圖示，以及 JupyterLab 啟動失敗時的樣子。它需要 `localhost/rdp-vscode:dev` 和 `localhost/rdp-jupyter:dev`（或用 `VSCODE_IMAGE`、`JUPYTER_IMAGE` 指定）。截圖在 `test/e2e/out/`。

## 限制

- 一個帳號只有一個桌面：同一個帳號從另一台電腦登入，接到的是同一個桌面。
- 重新連線時用戶端的色彩深度不同（例如 16 位元與 32 位元），xrdp 會開一個新的桌面，而不是接回原本的。
- VSCodium 預設是深色主題，要在 VSCodium 裡自己改。
- 不能分享桌面：登入畫面的 Session 選單仍會列出 `join10`～`join19`，但選了會連線失敗（`Error connecting to user session`），因為工作區模式不啟動分享服務，也沒有 PIN 視窗和 `Ctrl+Alt+S`。一般登入請讓 Session 維持 `Xorg`。
- 其他帳號讀不到你的 home（權限 `700`），但帳號之間沒有進一步的隔離；誰能用哪個工具靠約定，不靠權限。
