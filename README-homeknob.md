# HomeKnob Stage 2B 測試版

支援 HomeKnob `0.2.0-dev.3`。Bridge `0.9.8-homeknob.2` 以 HomeTiles Bridge v0.9.8 為基礎，整合網域為 `tab5_lvgl`。

1. 在獨立測試 HA 的 HACS 新增自訂儲存庫 `JK0526/HomeKnob-Bridge`，類型選「整合」，下載 `v0.9.8-homeknob.2` 並重啟。也可將 ZIP 的 `custom_components/tab5_lvgl` 放進測試 HA 設定目錄。
2. 旋鈕使用 Captive Portal 入網，在 HA 透過發現卡片或手動 IP 加入，核對兩端的六位數。
3. 開啟個別 HomeKnob 的設定，綁定亮度、冷氣、窗簾、色溫、音量及三個場景。儲存後立即生效。

Bridge 依 HA 實體能力提供數值範圍、步階及支援操作。旋鈕使用既有加密 Link v1，僅控制該台的已綁定實體。重連會取得完整快照，舊命令與場景不補送。原有 HomeTiles 裝置沿用既有協定，Stage 2A 韌體仍可使用原亮度功能。

完整操作與驗收順序寫在 HomeKnob 韌體的繁中 README。
