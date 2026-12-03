# HomeKnob Bridge

HomeKnob Bridge `0.4.0-dev.2` 搭配 HomeKnob 韌體 `0.4.0-dev.2`。整合網域為 `homeknob`，安裝目錄為 `custom_components/homeknob`，使用 `_homeknob._tcp.local.` 發現設備，直連 TCP 埠為 8240–8247。可與原版 HomeTiles Bridge 同時運行。

## 安裝

1. 在測試 HA 的 HACS 新增 [JK0526/HomeKnob-Bridge](https://github.com/JK0526/HomeKnob-Bridge) 自訂儲存庫，類型選「整合」，下載最新測試版本後重啟。手動安裝可將發布 ZIP 中的 `custom_components/homeknob` 放入 HA 設定目錄。
2. 在旋鈕長按開啟「系統設定 → HA 配對」，於 HA 的發現卡片加入，或透過新增 HomeKnob Bridge 輸入裝置 IPv4。比對兩端六位數並確認。
3. 從 HA 側邊欄開啟 HomeKnob 管理面板，新增、編輯、排序、啟停或刪除最多 12 頁，每頁可分別選擇實體。變更即時同步。

## 從 Stage 2 升級

現有 Wi-Fi 設定可沿用。獨立版請重新配對。新舊整合在同一個 HA 時，首次配對會依設備 ID 從舊 `tab5_lvgl` 的 HomeKnob 設定項目匯入六頁綁定，請保留該舊設定項目直到遷移完成。原版 HomeTiles 設備及其設定不受遷移影響。

本整合使用原始 HomeTiles Bridge 的 X25519 數字比對及加密 Link v1。保留原始 MIT 授權，見 [LICENSE](LICENSE)。

## 管理面板

管理員登入後可從側邊欄開啟 HomeKnob，選擇設備、調整頁面並批次儲存。韌體回報已套用後會顯示同步成功。管理面板是唯一的頁面設定入口，舊頁面設定自動沿用。圓形預覽數值為模板示意。

場景頁可排序 1 至 8 個 Scene 或 Script 動作。舊槽位的綁定及名稱會自動轉換。顯示名稱留空時採用 HA 實體的友善名稱。請搭配新版韌體使用動作 ID 與執行結果回報。

HA 2026.3 以上從整合的 `brand/` 載入品牌圖示。舊版 HACS 清單可能仍顯示預設圖示。HACS 維護者確認此問題已在 HA 2026.11 的 Marketplace 修正，見 [HACS #5171](https://github.com/hacs/integration/issues/5171)。

管理面板在 HomeKnob 標題旁顯示 Bridge 版本。升級後若仍看到舊三槽畫面，請重新載入 HA 網頁。新版 Bridge 會拒絕舊面板的配置請求，保留已儲存資料。

## Stage 4 設備設定與版本切換

側邊欄提供「控制頁面」與「設備設定」。配對並連線後可讀取亮度、閒置時間、記憶頁面與診斷資訊。時間填 0 可停用對應動作。面板會等待旋鈕回報已套用的新版本；離線時可在旋鈕本機調整正常亮度。

HACS 依 SemVer 會把 `0.4.0-dev.1` 判為低於舊 `0.9.8-homeknob.9`。請在 HACS 啟用測試版本，使用「重新下載」手動指定 `v0.4.0-dev.2`。若前端沒有提供該版本，使用 Release ZIP 替換 `custom_components/homeknob` 後重新啟動 HA。保留原 Config Entry、設備與頁面設定，不需解除配對。

音量頁會依播放器能力顯示播放／暫停及靜音狀態。搭配韌體 0.4.0-dev.2 時，旋轉調音量、短按切換播放／暫停、雙擊切換靜音。缺少播放或暫停能力時，短按仍切換靜音。
