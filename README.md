# HomeKnob Bridge 1.3.0

Home Assistant 自訂整合，透過區網加密連線管理 HomeKnob 設備。可逐台設定控制頁、實體綁定及進階能力。支援燈光亮度與色溫、冷氣模式與風量、窗簾、媒體播放與切歌、場景及螢幕設定。

## 支援機型

| 機型 | 螢幕 | 韌體包 |
| --- | --- | --- |
| VIEWE UEDX46460015-MD50ET | 466 × 466、觸控 | `HomeKnob-Firmware-VIEWE-<版本>.zip` |
| Nextion ONX2424G013 | 240 × 240、無觸控 | `HomeKnob-Firmware-ONX2424G013-<版本>.zip` |

韌體包附在 [Releases](https://github.com/JK0526/HomeKnob-Bridge/releases)，兩個機型不可混用，燒錄工具會核對機型。管理面板的預覽目前一律顯示 VIEWE 的觸控版型，ONX2424G013 實際畫面不同，功能相同。

## 安裝及升級

需要 Home Assistant 2025.11.0 或更新版本。於 HACS 新增自訂儲存庫 `JK0526/HomeKnob-Bridge`，類型選「整合」，下載後重啟 HA。手動安裝時，將 ZIP 內的 `custom_components/homeknob` 放入 HA 設定目錄。升級原有 HomeKnob Bridge 時，沿用原 Config Entry、配對及設定。

## 配對及控制

旋鈕完成 Wi-Fi 配網後，先在旋鈕開啟「HA 配對」，再於 HA 使用自動發現或新增 HomeKnob Bridge 並輸入旋鈕 IPv4。比對六位數碼，於兩端確認。連線成功後，在 HA 側邊欄的 HomeKnob 設定控制頁與實體。場景頁可選擇 Scene 或 Script。留空的頁面名稱會依綁定的實體自動顯示，可在管理面板預覽。設備設定頁提供亮度、休眠與使用偏好，並顯示設備、記憶體及儲存診斷。

整合網域為 `homeknob`，使用 `_homeknob._tcp.local.` 與 TCP 8240–8247。請讓 HA 與旋鈕的區網互通。通訊不需 HA Token 或 MQTT broker，亦未提供 OTA。

## 網路位址與配對

建議為 HA 主機設定固定 IP，或在路由器建立 DHCP Reservation。旋鈕的配對資料會保存 Bridge 的 IP 與 Port；HA 主機的 IP 或 Bridge 使用的 Port 改變後，旋鈕可能連不上，需要重新配對。Bridge 啟動時從 8240 起依序選擇第一個可用的 Port（最多到 8247）；若 8240 被其他程式占用，就會改用下一個，導致 Port 與配對時不同。目前旋鈕不會自動重新探索新位址。

旋鈕連續多次被 Bridge 回覆「設備不存在」（例如在 HA 刪除該設備）時，控制頁會顯示「請重新配對」；旋鈕不會自行清除配對資料。

## 配置容量

旋鈕一次可接收的頁面配置有大小上限。1.2.1 之前的韌體約為 16 KB；新版韌體會在連線時告知可接收到約 65 KB。Bridge 依旋鈕實際回報的容量送出配置，無法確認時採用舊版上限。儲存配置時若超出容量，會顯示原因並保留上一次有效的配置，不會自動刪減頁面。冷氣的模式或風量選項每組最多 24 個；某一組超過時，只有該組選項會從旋鈕隱藏（不會截取前 24 筆，冷氣的其他控制與其他頁面照常同步），HA 日誌及管理面板會顯示設備、頁面、選項組、實際數量及上限，選項恢復到 24 個以內後自動恢復。

版本歷史見 [CHANGELOG](CHANGELOG.md)。本整合採 [MIT 授權](LICENSE)，內附字型資料保留 [OFL 聲明](custom_components/homeknob/OFL-NotoSansTC.txt)。
