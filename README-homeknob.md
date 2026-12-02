# HomeKnob Stage 2A 測試版

本分支以 HomeTiles Bridge v0.9.8 為基準，整合網域仍為 `tab5_lvgl`。旨在搭配 HomeKnob `0.2.0-dev.1` 測試燈光亮度，不需 MQTT broker。

1. 在隔離的 HA 測試實例中，將此分支的 `custom_components/tab5_lvgl` 複製到 HA 的 `custom_components` 後重啟測試 HA。
2. 將旋鈕連至測試 HA 可到達的 2.4 GHz 網路。長按旋鈕開啟配對，在整合發現卡片新增裝置，或以直連 IP 新增。對照六位數並在兩端確認。
3. 從該台 HomeKnob 的設定頁選擇支援亮度調整的光源。更換綁定後立即套用。五個其他 UI 頁面仍使用模擬資料。

此分支使用既有加密 Link v1，僅在驗證成功的工作階段接收該台旋鈕的亮度控制。Bridge 依設定項目決定服務的目標，旋鈕不傳送 HA 實體 ID。改綁或重新連線會產生新的設定版本，舊命令不會換目標執行。

完整燒錄、網路需求與驗收步驟請參見 HomeKnob 韌體的繁中 README。
