# HomeKnob Bridge

HomeKnob Bridge `0.9.8-homeknob.5` 搭配 HomeKnob 韌體 `0.3.0-dev.3`。整合網域為 `homeknob`，安裝目錄為 `custom_components/homeknob`，使用 `_homeknob._tcp.local.` 發現設備，直連 TCP 埠為 8240–8247。可與原版 HomeTiles Bridge 同時運行。

## 安裝

1. 在測試 HA 的 HACS 新增 [JK0526/HomeKnob-Bridge](https://github.com/JK0526/HomeKnob-Bridge) 自訂儲存庫，類型選「整合」，下載最新測試版本後重啟。手動安裝可將發布 ZIP 中的 `custom_components/homeknob` 放入 HA 設定目錄。
2. 在旋鈕長按開啟「系統設定 → HA 配對」，於 HA 的發現卡片加入，或透過新增 HomeKnob Bridge 輸入裝置 IPv4。比對兩端六位數並確認。
3. 於個別 HomeKnob 裝置按「設定」，新增、編輯、排序、啟停或刪除最多 12 頁，每頁可分別選擇實體。變更即時同步。

## 從 Stage 2 升級

現有 Wi-Fi 設定可沿用。獨立版請重新配對。新舊整合在同一個 HA 時，首次配對會依設備 ID 從舊 `tab5_lvgl` 的 HomeKnob 設定項目匯入六頁綁定，請保留該舊設定項目直到遷移完成。原版 HomeTiles 設備及其設定不受遷移影響。

本整合使用原始 HomeTiles Bridge 的 X25519 數字比對及加密 Link v1。保留原始 MIT 授權，見 [LICENSE](LICENSE)。

## 管理面板

管理員登入後可從側邊欄開啟 HomeKnob，選擇設備、調整頁面並批次儲存。韌體回報已套用後會顯示同步成功。原設定選項可繼續使用。圓形預覽數值為模板示意。
