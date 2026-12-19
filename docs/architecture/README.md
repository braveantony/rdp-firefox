# rdp-firefox 架構圖

架構的文字說明見 [../architecture.md](../architecture.md)。這個目錄放的是架構圖本身與產圖腳本。

- `rdp-firefox-architecture.png`：1960 × 1740 PNG。
- `rdp-firefox-architecture.svg`：可編輯的 SVG，文字使用繁體中文。
- `render.py`：產生上述兩個檔案的原始碼；只需要 Python 3 標準函式庫、系統的 libfreetype 與中文字型。
- `workspace-architecture.png`、`workspace-architecture.svg`：[工作區模式](../workspace-mode.md)的架構圖，1440 × 960。
- `render-workspace.py`：產生 `workspace-architecture.svg`，只需要 Python 3 標準函式庫，執行 `python3 docs/architecture/render-workspace.py`。PNG 是用瀏覽器開啟 SVG 後截圖得到的，截圖的環境要有中文字型，例如在 rdp-firefox 映像檔裡執行 `firefox --headless --screenshot out.png --window-size=1440,960 file:///<路徑>/workspace-architecture.svg`。

重製方式：

```sh
python3 docs/architecture/render.py /path/to/wqy-zenhei.ttc
```

PNG 使用 WenQuanYi Zen Hei（文泉驛正黑）字型，檢視時不需要另外安裝字型。SVG 在檢視端需要安裝文泉驛正黑或 Noto Sans CJK TC。

核對來源：`README.md`、`manifests/base/{deployment,service,kustomization}.yaml`、`manifests/multi-user/kustomization.yaml`、`images/rdp-firefox/Dockerfile`、`rootfs/opt/desktop/entrypoint.sh`、`rootfs/etc/xrdp/startwm.sh`、`rootfs/etc/ssh/ssh_config.d/tkadm.conf` 與 `rootfs-share/opt/desktop/session-share.sh`（rootfs 路徑相對於 `images/rdp-firefox`）。改了圖或文件後，可以用 `test/architecture/verify.sh` 對已部署的叢集核對，見 [../architecture.md 的「驗證」](../architecture.md#驗證)。

## 圖面說明

- 圖中的 Pod 由 Deployment `rdp-firefox` 管理，實際的 Pod 名稱會加上隨機後綴。
- Service `rdp-firefox` 和 Deployment `rdp-firefox` 都在 namespace `taroko`。圖中的連線表示 NodePort 的轉送關係，Service 並不是一個獨立執行的代理程式。
- 下方的「SSH 主機」是 Web 終端機預設連去的兩台主機：`tkadm.taroko:22100`、`lkhadm.lkh:22101`。設定 `TKCDC_TERMINAL=1` 時還會連到 `tkcdc.taroko:22`，圖中以「選配」文字標示。本 repo 不提供它們的部署清單。
- Secret 名稱由 overlay 加上內容雜湊。
- 粗藍線是從用戶端經 RDP 進入 Firefox 桌面的主路徑。Firefox 方塊畫在 Xorg session 裡，表示 Firefox 在該桌面內全螢幕執行。從 Firefox 出發的綠線，表示在 Firefox 裡按書籤，開啟 `http://localhost:2222`、`2211` 或 `2212` 的 Web 終端機。書籤列預設是 tkadm、lkhadm、local-bash 三個。
- Pod 內只有一個 `desktop` container（虛線框），映像檔為 `ghcr.io/braveantony/rdp-firefox:3.10.1-share`。方塊右上角的標籤標明種類：`process` 是 process；② 標的是 `session`，代表由一組 process 組成的桌面工作階段。兩者都不是額外的 container。
  - ①、④、⑤ 由 tini 與 `/opt/desktop/entrypoint.sh` 在 container 啟動時開啟。
  - ②、③ 在使用者登入時，由 xrdp-sesman 透過 `startwm.sh` 開啟。
- process 以 ①～⑤ 編號，每個方塊的標題下方都有一行職責。
  - ② 的「每次 Xorg 登入一個獨立桌面」不含 join 分享連線。
  - join 分享連線沿紫線，經 ③ 共用既有的桌面。
  - ②、③ 都標有「× N」，表示每個桌面各一組。
- ④ 與 ⑤ 是 ttyd process，都只監聽 loopback。④ 是 :2222 的 local-bash；⑤ 畫成一個方塊，代表 :2211、:2212 兩個 SSH 終端機，分別連到 tkadm、lkhadm；設定 `TKCDC_TERMINAL=1` 時多一個 :2210，連到 tkcdc。
