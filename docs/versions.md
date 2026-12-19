# 版本比較

rdp-firefox 各版本映像檔的差異。安裝方式見 [install.md](install.md)。

| | v3.2 | v3.4-share | v3.5-share | v3.6-share | v3.7-share | v3.8-share | v3.9-share | v3.10-share | v3.10.1-share | v3.10.2-share |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 映像檔 | `ghcr.io/braveantony/rdp-firefox:3.2` | `ghcr.io/braveantony/rdp-firefox:3.4-share` | `ghcr.io/braveantony/rdp-firefox:3.5-share` | `ghcr.io/braveantony/rdp-firefox:3.6-share` | `ghcr.io/braveantony/rdp-firefox:3.7-share` | `ghcr.io/braveantony/rdp-firefox:3.8-share` | `ghcr.io/braveantony/rdp-firefox:3.9-share` | `ghcr.io/braveantony/rdp-firefox:3.10-share` | `ghcr.io/braveantony/rdp-firefox:3.10.1-share` | `ghcr.io/braveantony/rdp-firefox:3.10.2-share` |
| 同一帳號多人同時登入、各自獨立桌面 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| localhost:2200／2210 Web 終端機 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | —（改成下一列的四個） | —（改成書籤列的終端機） | —（改成書籤列的終端機） | —（改成書籤列的終端機） |
| 分享自己的桌面（操作 PIN／唯讀 PIN） | — | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 多個帳號（Secret 帳號檔案） | — | — | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `curl \| bash` 安裝、Kustomize 部署 | — | — | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 桌面內直接輸入中文（新酷音） | — | — | — | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 2210 免設定直連 tkadm（22100 埠）、設定多個帳號時詢問 SSH 帳號 | — | — | — | — | ✅ | ✅ | ✅（tkadm 改在 2211） | ✅（2210 預設關閉，tkadm 在 2211） | ✅（2210 預設關閉，tkadm 在 2211） | ✅（2210 預設關閉，tkadm 在 2211） |
| [工作區模式](workspace-mode.md)（`RDP_MODE=workspace`） | — | — | — | — | — | ✅ | ✅ | ✅ | ✅ | ✅ |
| Firefox 書籤列的四個 Web 終端機：tkcdc（2210）、tkadm（2211）、lkhadm（2212）、local-bash（2222） | — | — | — | — | — | — | ✅ | 三個：tkadm、lkhadm、local-bash（tkcdc 和 2210 預設關閉，設 `TKCDC_TERMINAL=1` 才開） | 三個：tkadm、lkhadm、local-bash（同 v3.10-share） | 三個：tkadm、lkhadm、local-bash（同 v3.10-share） |
| 工作區模式的首頁卡片、底部 Dock、`Ctrl+Alt+1`～`3`，可選擇部署哪些 app | — | — | — | — | — | — | ✅ | ✅ | ✅ | ✅ |
| 各帳號的桌面工作目錄互相隔離、`/home` 不能被任意帳號寫入 | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |
| Firefox 擋住外部網頁連到內部位址和本機（localhost） | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |
| 預設只排到貼了 `app=taroko` 標籤的節點（`nodeSelector`）；Service 用 `externalTrafficPolicy: Local`，xrdp 看得到用戶端的真實 IP | — | — | — | — | — | — | — | — | ✅ | ✅ |
| 每個 container 預設 `imagePullPolicy: Always`：Pod 每次啟動都向 `ghcr.io` 確認映像檔，離線叢集可改回 `IfNotPresent`（見 [install.md](install.md#每次啟動都會檢查映像檔)） | — | — | — | — | — | — | — | — | — | ✅ |
| 映像檔大小 | 約 790 MB | 約 1.04 GB | 約 1.04 GB | 約 1.08 GB | 約 1.08 GB | 約 1.12 GB | 約 1.12 GB | 約 1.12 GB | 約 1.12 GB | 約 1.12 GB |
| 原始碼 | branch [`release/3.2`](../../../tree/release/3.2) | branch [`release/3.4-share`](../../../tree/release/3.4-share) | branch [`release/3.5-share`](../../../tree/release/3.5-share) | branch [`release/3.6-share`](../../../tree/release/3.6-share) | branch [`release/3.7-share`](../../../tree/release/3.7-share) | branch [`release/3.8-share`](../../../tree/release/3.8-share) | branch [`release/3.9-share`](../../../tree/release/3.9-share) | branch [`release/3.10-share`](../../../tree/release/3.10-share) | branch [`release/3.10.1-share`](../../../tree/release/3.10.1-share) | branch [`release/3.10.2-share`](../../../tree/release/3.10.2-share) |

名稱帶 `-share` 的映像檔內建分享桌面的功能，一行指令安裝的就是 `3.10.2-share`。`images/rdp-firefox/Dockerfile` 用建置參數 `SESSION_SHARE` 區分：`SESSION_SHARE=1` 建出 `-share` 版；`SESSION_SHARE=0`（預設）建出不含分享功能的版本（此版本未另外發布映像檔）。各版本的差異說明見 [Releases](../../../releases)。
