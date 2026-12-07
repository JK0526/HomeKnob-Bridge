# HomeKnob Bridge 1.1.1-beta.1

Home Assistant 自訂整合，透過區網加密連線管理 HomeKnob 設備。可逐台設定控制頁、實體綁定及進階能力。支援燈光亮度與色溫、冷氣模式與風量、窗簾、媒體播放與切歌、場景及螢幕設定。

## 安裝及升級

需要 Home Assistant 2025.11.0 或更新版本。於 HACS 新增自訂儲存庫 `JK0526/HomeKnob-Bridge`，類型選「整合」，下載後重啟 HA。手動安裝時，將 ZIP 內的 `custom_components/homeknob` 放入 HA 設定目錄。升級原有 HomeKnob Bridge 時，沿用原 Config Entry、配對及設定。

## 配對及控制

旋鈕完成 Wi-Fi 配網後，先在旋鈕開啟「HA 配對」，再於 HA 使用自動發現或新增 HomeKnob Bridge 並輸入旋鈕 IPv4。比對六位數碼，於兩端確認。連線成功後，在 HA 側邊欄的 HomeKnob 設定控制頁與實體。場景頁可選擇 Scene 或 Script。留空的頁面名稱會依綁定的實體自動顯示，可在管理面板預覽。設備設定頁提供亮度、休眠與使用偏好，並顯示設備、記憶體及儲存診斷。

整合網域為 `homeknob`，使用 `_homeknob._tcp.local.` 與 TCP 8240–8247。請讓 HA 與旋鈕的區網互通。通訊不需 HA Token 或 MQTT broker，亦未提供 OTA。

版本歷史見 [CHANGELOG](CHANGELOG.md)。本整合採 [MIT 授權](LICENSE)，內附字型資料保留 [OFL 聲明](custom_components/homeknob/OFL-NotoSansTC.txt)。
