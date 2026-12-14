const schemaVersion = 3;
const frontendVersion = new URL(import.meta.url).pathname.match(/panel-([a-f0-9]{16})\.js$/)?.[1];
const dialFont = `HomeKnobDial-${frontendVersion}`;
const reloadMessage = "面板與 Bridge 的配置版本不相容，請重新載入 Home Assistant 頁面。";
const templates = ["燈光亮度", "冷氣控制", "窗簾控制", "燈光色溫", "音量控制", "場景控制"];
const domains = ["light", "climate", "cover", "light", "media_player", "scene"];
const colors = ["#facc15", "#38bdf8", "#4ade80", "#ff923d", "#c084fc", "#28d5c1"];
class HomeKnobManager extends HTMLElement {
  beforeUnload = event => {
    if (this.dirty || this.deviceDraft) {
      event.preventDefault();
      event.returnValue = "";
    }
  };

  connectedCallback() { window.addEventListener("beforeunload", this.beforeUnload); }
  disconnectedCallback() { window.removeEventListener("beforeunload", this.beforeUnload); }

  set hass(value) {
    this.client = value;
    this.updateMediaPreview();
    if (!this.shadowRoot) {
      this.attachShadow({mode: "open"});
      this.load();
    }
  }

  updateMediaPreview() {
    for (const icon of this.shadowRoot?.querySelectorAll(".media-icons") || []) {
      const state = this.client.states?.[icon.dataset.entity];
      const features = state?.attributes.supported_features || 0;
      const playing = ["playing", "buffering"].includes(state?.state);
      const playable = (features & (playing ? 1 : 16384)) !== 0;
      const hidden = icon.dataset.hidden.split(",");
      icon.replaceChildren(...[
        [features & 16, "previous", "⏮"], [playable, "playback", playing ? "Ⅱ" : "▶"],
        [features & 32, "next", "⏭"],
      ].filter(([supported, key]) => supported && !hidden.includes(key)).map(([, key, glyph], index, buttons) => {
        const button = document.createElement("i");
        button.className = key;
        button.textContent = glyph;
        const x = 233 + (2 * index - buttons.length + 1) * (buttons.length === 3 ? 50 : 60);
        button.style.setProperty("--button-x", x / 466 * 100 + "%");
        return button;
      }));
    }
  }

  newId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(6)), v => v.toString(16).padStart(2, "0")).join("");
  }

  async getConfig() {
    const config = await this.client.callWS({type: "homeknob/config", schema_version: schemaVersion});
    if (config.schema_version !== schemaVersion || config.frontend_version !== frontendVersion) {
      throw Object.assign(new Error(reloadMessage), {code: "schema_mismatch"});
    }
    return config;
  }

  showError(error) {
    if (!["schema_mismatch", "unknown_command", "invalid_format"].includes(error.code)) {
      this.shadowRoot.textContent = error.message;
      return;
    }
    const root = this.shadowRoot;
    root.textContent = reloadMessage;
    const reload = document.createElement("button");
    reload.textContent = "重新載入";
    reload.onclick = () => location.reload();
    root.append(reload);
  }

  async load() {
    try {
      this.data = await this.getConfig();
      this.device = this.data.devices.find(d => d.id === this.device?.id) ?? this.data.devices[0];
      this.pages = structuredClone(this.device?.pages ?? []);
      this.dirty = false;
      this.render();
    } catch (error) {
      this.showError(error);
    }
  }

  renderDevice(body, add, button) {
    const device = this.device.device;
    const id = this.device.id;
    const refresh = async () => (await this.getConfig()).devices.find(item => item.id === id);
    const grid = add(body, "div");
    grid.className = "device-grid";
    const left = add(grid, "div");
    const right = add(grid, "div");
    const card = (parent, title) => {
      const section = add(parent, "section");
      section.className = "device-card";
      add(section, "h2", title);
      return section;
    };
    const bar = add(body, "footer");
    bar.className = "savebar";
    const status = add(bar, "span", "沒有未儲存修改");
    status.setAttribute("role", "status");
    const report = (state, message) => {
      status.dataset.state = state;
      status.textContent = message;
    };
    const reload = button(bar, "重新讀取", async () => {
      if (this.deviceDraft && !confirm("放棄未儲存的設備設定？")) return;
      reload.disabled = true;
      try {
        const current = await refresh();
        if (!status.isConnected) return;
        if (!current) throw new Error("找不到設備。");
        this.device = current;
        this.deviceDraft = null;
        this.render();
      } catch (error) {
        if (error.code === "schema_mismatch") this.showError(error);
        else report("error", "讀取失敗：" + error.message);
      } finally {
        reload.disabled = false;
      }
    });
    if (!device) {
      report("idle", "等待設備連線及回報設定。");
      return;
    }

    const inputs = {};
    const brightness = card(left, "螢幕亮度");
    add(brightness, "p", "待機亮度不可高於正常亮度。").className = "device-hint";
    const sleep = card(left, "休眠設定");
    add(sleep, "p", "0 表示停用。兩項皆啟用時，先降低亮度再關閉螢幕。").className = "device-hint";
    const preference = card(left, "使用偏好");
    const base = this.deviceDraft?.base ?? device;
    const saved = this.deviceDraft?.values ?? device;
    for (const [key, name, min, max, unit, parent] of [
      ["normal", "正常亮度", 1, 100, "%", brightness],
      ["standby", "待機亮度", 0, 100, "%", brightness],
      ["dim_after", "自動降低亮度", 0, 3600, "秒", sleep],
      ["off_after", "自動關閉螢幕", 0, 3600, "秒", sleep],
    ]) {
      const row = add(parent, "div");
      row.className = "device-setting";
      const label = add(row, "label", name);
      label.htmlFor = "device-" + key;
      const controls = add(row, "div");
      controls.className = "device-inputs";
      const slider = unit === "%" ? add(controls, "input") : null;
      if (slider) {
        slider.type = "range";
        slider.min = min; slider.max = max; slider.step = 1;
        slider.value = saved[key];
        slider.setAttribute("aria-label", name + "百分比");
      }
      const number = add(controls, "input");
      number.id = label.htmlFor;
      number.type = "number";
      number.min = min; number.max = max; number.step = 1;
      number.value = saved[key];
      add(controls, "span", unit).className = "device-unit";
      inputs[key] = number;
      number.oninput = () => {
        if (slider && number.value && number.validity.valid) slider.value = number.value;
        updateDraft();
      };
      if (slider) slider.oninput = () => {
        number.value = slider.value;
        updateDraft();
      };
    }
    const preferenceLabel = add(preference, "label", "記憶上次使用頁面");
    preferenceLabel.className = "device-toggle";
    const remember = add(preferenceLabel, "input");
    remember.type = "checkbox";
    remember.checked = saved.remember;
    remember.onchange = () => updateDraft();

    const bytes = value => {
      if (!Number.isFinite(value) || value < 0) return "—";
      if (value < 1024) return value.toLocaleString("zh-TW") + " B";
      const unit = value >= 1024 ** 2 ? "MiB" : "KiB";
      return (value / (unit === "MiB" ? 1024 ** 2 : 1024)).toLocaleString("zh-TW", {maximumFractionDigits: 2}) + " " + unit;
    };
    const uptime = seconds => {
      if (!Number.isInteger(seconds) || seconds < 0) return "—";
      return [[86400, "天"], [3600, "小時"], [60, "分"], [1, "秒"]]
        .map(([scale, unit], index) => {
          const value = Math.floor(seconds / scale);
          seconds %= scale;
          return value || index === 3 ? value + " " + unit : "";
        }).filter(Boolean).join(" ");
    };
    const details = (title, rows) => {
      const section = card(right, title);
      const list = add(section, "dl");
      for (const [label, value] of rows) {
        add(list, "dt", label);
        add(list, "dd", value ?? "—");
      }
      return section;
    };
    details("設備資訊", [
      ["韌體版本", device.firmware], ["IP 位址", device.ip],
      ["Wi-Fi RSSI", Number.isFinite(device.rssi) ? device.rssi + " dBm" : "—"],
      ["運行時間", uptime(device.uptime)],
    ]);
    details("記憶體資訊", [
      ["可用 Heap", bytes(device.heap)], ["最低內部 Heap", bytes(device.min_heap)],
      ["可用 PSRAM", bytes(device.psram)],
    ]);
    // The supported HomeKnob uses the 9 MiB factory App partition in firmware/partitions.csv.
    const appCapacity = 9 * 1024 ** 2;
    const appKnown = Number.isFinite(device.app) && device.app > 0 && device.app <= appCapacity;
    const used = appKnown ? (100 * device.app / appCapacity).toFixed(1) + "%" : "—";
    const storage = details("儲存空間", [
      ["Flash 容量", bytes(device.flash)], ["韌體占用", bytes(device.app)],
      ["App 分割區使用率", appKnown ? used + " · " + bytes(appCapacity) : "—"],
    ]);
    if (appKnown) {
      const progress = add(storage, "progress");
      progress.max = appCapacity;
      progress.value = device.app;
      progress.setAttribute("aria-label", "App 分割區使用率");
    }

    let busy = false;
    const save = button(bar, "儲存並同步", async () => {
      if (Object.values(inputs).some(input => !input.value || !input.checkValidity())) {
        report("error", "儲存失敗：請輸入有效的亮度與時間。");
        return;
      }
      const values = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.valueAsNumber]));
      values.remember = remember.checked;
      busy = true;
      for (const field of grid.querySelectorAll("input")) field.disabled = true;
      save.disabled = reload.disabled = true;
      report("sync", "同步中，等待旋鈕確認");
      try {
        const reply = await this.client.callWS({type:"homeknob/device_save", device:id,
          schema_version:schemaVersion, revision:base.revision, settings:values});
        for (let attempt = 0; attempt < 12 && status.isConnected; ++attempt) {
          await new Promise(resolve => setTimeout(resolve, 350));
          if (!status.isConnected) return;
          const current = await refresh();
          if (!status.isConnected) return;
          const observed = current?.device;
          if (!observed || observed.revision === base.revision) continue;
          if (observed.revision !== reply.revision ||
              Object.entries(values).some(([key,value]) => observed[key] !== value)) {
            report("error", "同步失敗：設備設定已變更，請重新讀取。");
            return;
          }
          this.device = current;
          this.deviceDraft = null;
          this.render();
          const result = this.shadowRoot.querySelector(".device-grid + .savebar [role=status]");
          result.dataset.state = "success";
          result.textContent = "已同步，旋鈕已保存設定。";
          return;
        }
        report("error", "同步失敗：尚未收到旋鈕確認，請重新讀取。");
      } catch (error) {
        if (error.code === "schema_mismatch") this.showError(error);
        else report("error", "儲存失敗：" + error.message);
      } finally {
        busy = false;
        for (const field of grid.querySelectorAll("input")) field.disabled = false;
        reload.disabled = false;
        save.disabled = !this.deviceDraft || !this.device.online;
      }
    });
    save.className = "primary";
    const updateDraft = () => {
      const values = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]));
      values.remember = remember.checked;
      const modified = Object.entries(values).some(([key, value]) => value !==
        (typeof base[key] === "number" ? String(base[key]) : base[key]));
      this.deviceDraft = modified ? {base, values} : null;
      save.disabled = busy || !modified || !this.device.online;
      report(modified ? "dirty" : "idle", modified ? "有未儲存修改" : "沒有未儲存修改");
    };
    updateDraft();
  }

  features(kind, entity) {
    const a = this.client.states?.[entity]?.attributes || {};
    const flags = a.supported_features || 0;
    if (kind === 0) return [["cct", "色溫", a.supported_color_modes?.includes("color_temp") &&
      Number.isFinite(a.min_color_temp_kelvin) && a.max_color_temp_kelvin > a.min_color_temp_kelvin]];
    if (kind === 1) return [["mode", "運轉模式", new Set(a.hvac_modes?.filter(m => m !== "off")).size > 1],
      ["fan", "風量", (flags & 8) && new Set(a.fan_modes).size > 1]];
    if (kind === 4) return [["previous", "上一首", flags & 16], ["playback", "播放／暫停", flags & 16385],
      ["next", "下一首", flags & 32]];
    return [];
  }

  supports(kind, entity) {
    const a = this.client.states?.[entity]?.attributes || {};
    const flags = a.supported_features || 0;
    if (kind === 0) return entity.startsWith("switch.") || a.supported_color_modes?.length;
    if (kind === 1) return (flags & 393) || a.hvac_modes?.includes("off") ||
      a.hvac_modes?.filter(m => m !== "off").length > 1;
    if (kind === 2) return flags & 15;
    if (kind === 3) return this.features(0, entity)[0][2];
    return flags & 16445;
  }

  get dirty() { return this.hasChanges; }
  set dirty(value) {
    this.hasChanges = value;
    const draft = this.shadowRoot?.querySelector("#draft");
    if (draft) draft.textContent = value ? "有未儲存修改" : "沒有未儲存修改";
    const save = this.shadowRoot?.querySelector("#save-pages");
    if (save) save.disabled = !value;
  }

  pageName(page) {
    if (page.name || page.kind === 5) return page.name || templates[5];
    const entity = page.entities[0];
    return entity ? this.device.entity_names?.[entity] ||
      this.data.entities.find(item => item.id === entity)?.display ||
      Array.from(entity).slice(0, 24).join("") : templates[page.kind];
  }

  render() {
    const root = this.shadowRoot;
    root.innerHTML = `<style>
      :host{container-type:inline-size;display:block;color:var(--primary-text-color);padding:clamp(.75rem,2cqw,1.5rem);
        --hk-accent:var(--primary-color);--hk-card:var(--card-background-color,var(--primary-background-color));
        --hk-surface:var(--secondary-background-color,var(--primary-background-color))}
      main{max-width:1160px;margin:auto} header{display:flex;gap:.85rem;align-items:center;flex-wrap:wrap}
      h1{font-size:1.65rem;margin:.45rem 0}.device-picker{display:flex;align-items:center;gap:.75rem;margin:.65rem 0 1rem}
      .tabs{display:flex;gap:4px;width:fit-content;background:var(--hk-surface);padding:4px;border-radius:12px}
      .tabs button{margin:0;border:0;background:transparent;font-weight:600}
      .tabs button[aria-pressed=true]{color:var(--hk-accent);background:var(--hk-card)}
      .device-picker select{width:min(240px,65%);min-width:0}
      .fields .feature{display:flex;align-items:center;gap:.5rem;flex-direction:row-reverse;justify-content:flex-end}
      .layout h2,.device-card h2{font-size:1.06rem;margin:0 0 1rem;font-weight:650}
      #versions,#status,.device-hint,.device-unit{color:var(--secondary-text-color)}
      #versions{white-space:nowrap;font-size:.85rem}
      .layout{display:grid;grid-template-columns:220px minmax(0,1fr);gap:14px;margin:1rem 0}
      .list,.fields,.preview,.device-card{min-width:0;padding:16px;border-radius:14px;
        background:var(--hk-card);overflow-wrap:anywhere}
      .list button{display:block;width:100%;margin:4px 0;text-align:left}
      .list button[aria-current=true]{background:var(--hk-surface);border-color:var(--hk-accent)}
      .list small,.preview small{display:block;color:var(--secondary-text-color)}
      .fields input:not([type=checkbox]),.fields select{box-sizing:border-box;width:100%;min-width:0}
      .savebar p:empty{display:none}
      .savebar{position:sticky;bottom:0;display:flex;align-items:center;justify-content:flex-end;gap:.5rem;
        flex-wrap:wrap;background:var(--hk-card);padding:.75rem;border-top:1px solid var(--divider-color);border-radius:12px;z-index:2}
      .savebar span{margin-inline-end:auto;color:var(--secondary-text-color);font-size:.9rem}
      .savebar [data-state=success]{color:var(--success-color,var(--hk-accent))}
      .savebar [data-state=error]{color:var(--error-color)}
      .savebar [data-state=dirty],.savebar [data-state=sync]{color:var(--hk-accent)}
      .savebar p{flex-basis:100%;margin:0}
      .mobile-back{display:none}
      article{display:grid;grid-template-columns:minmax(0,1fr) minmax(225px,285px);gap:14px}
      label{display:grid;gap:.35rem;margin-bottom:.65rem}
      button,input:not([type=checkbox],[type=range]),select{box-sizing:border-box;min-height:40px;font:inherit;color:inherit;
        background:var(--hk-card);border:1px solid var(--divider-color);border-radius:9px;padding:.5rem .7rem;max-width:100%}
      button{cursor:pointer;margin:.15rem} button:disabled{opacity:.47;cursor:default}
      button.primary{background:var(--hk-accent);border-color:transparent;color:var(--text-primary-color,#fff);font-weight:650}
      button.danger{color:var(--error-color);border-color:currentColor}
      :is(button,input,select):focus-visible{outline:2px solid var(--hk-accent);outline-offset:2px}
      .device-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin:1rem 0}
      .device-grid>div{display:grid;gap:14px;align-content:start;min-width:0}
      .device-card{padding:clamp(14px,2cqw,22px)}
      .device-hint{margin:-.48rem 0 .9rem;font-size:.86rem}
      .device-setting+.device-setting{margin-top:.9rem}
      .device-inputs{display:flex;gap:.6rem;align-items:center}
      .device-inputs input[type=range]{flex:1;min-width:0;accent-color:var(--hk-accent)}
      .device-inputs input[type=number]{width:6rem;font-variant-numeric:tabular-nums}
      .device-unit{min-width:1.2rem;font-size:.87rem}
      .device-toggle{display:flex;align-items:center;justify-content:space-between;margin:0}
      .device-toggle input{accent-color:var(--hk-accent);width:1.1rem;height:1.1rem}
      .device-card dl{margin:0;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:.7rem .75rem}
      .device-card dt{color:var(--secondary-text-color)}
      .device-card dd{margin:0;text-align:end;font-variant-numeric:tabular-nums}
      .device-card progress{width:100%;height:.48rem;margin-top:.9rem;display:block;border:0;border-radius:99px;
        overflow:hidden;accent-color:var(--hk-accent);background:var(--hk-surface)}
      .device-card progress::-webkit-progress-bar{background:var(--hk-surface)}
      .device-card progress::-webkit-progress-value{background:var(--hk-accent);border-radius:99px}
      .device-card progress::-moz-progress-bar{background:var(--hk-accent)}
      .dial{container-type:inline-size;position:relative;width:100%;max-width:250px;aspect-ratio:1;color:white;text-align:center}
      .dial>svg{position:absolute;inset:0;width:100%;height:100%}
      .dial .arc{stroke:var(--accent)}
      .dial .arc-base{opacity:.22}
      .dial.off .arc-base{stroke:#292929}
      .dial.warm .arc-value{stroke:#ffce90}
      .dial.warm b{color:#ffdfaf}
      .dial.secondary .arc{display:none}
      .dial .secondary-arc{display:none;stroke:#38bdf8;opacity:.25}
      .dial.secondary .secondary-arc{display:block}
      .dial span,.dial b{position:absolute;left:18%;right:18%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;line-height:1.1;
        font-family:${dialFont},"Noto Sans TC",sans-serif}
      .dial span{font-size:7.3cqw;font-weight:700}
      .dial span:first-of-type{top:16.7%;color:#fff;font-size:7.725cqw}
      .dial .caption{top:70%;color:var(--accent)}
      .dial:is(.offline,.off,.secondary) .caption{color:#a3a3a3}
      .dial .media-icons{top:73.82%;left:0;right:0;display:flex;align-items:center;justify-content:center;gap:6.4cqw;
        transform:translateY(-50%);color:var(--accent);font-size:6cqw}
      .media-icons i{position:absolute;top:50%;left:var(--button-x);transform:translate(-50%,-50%);
        font-style:normal;display:grid;place-items:center;width:14.592cqw;aspect-ratio:1;background:#21182c;border-radius:50%}
      .dial .media-icons{height:16.738cqw}
      .media-icons .playback{width:16.738cqw;background:#4a2c64;color:#e9d5ff}
      .dial .sub{top:32.2%;font-size:6cqw;color:#a3a3a3;font-weight:400}
      .dial .entry-pill{top:67.597%;left:23.39%;right:23.39%;height:13.948%;display:block;
        box-sizing:border-box;border-radius:6.867cqw;padding:2.65cqw 5.75cqw 0 1cqw;
        background:color-mix(in srgb,var(--accent) 12.55%,#050505);font-size:6.867cqw}
      .dial .entry-pill::after{content:"";position:absolute;top:42%;left:92%;width:1.8cqw;height:1.8cqw;
        border:solid currentColor;border-width:0 .75cqw .75cqw 0;border-radius:.15cqw;transform:rotate(-45deg)}
      .dial .entry-pill[data-arrow="‹"]::after{transform:rotate(135deg)}
      .dial b.text{font-size:18.45cqw}
      .dial.off b{color:#737373}
      .preview .dial{margin:14px auto;max-width:320px}
      .preview-grid{position:absolute;inset:30.69% 18.88% 30.69%;display:grid;grid-template-columns:1fr 1fr;gap:2.146cqw}
      .preview-grid i{border-radius:4.94cqw;background:#14212a;display:grid;place-items:center;font:700 7.51cqw sans-serif;
        color:#d1d5db;border:.43cqw solid #25343b;overflow:hidden}
      .preview-grid i:last-child:nth-child(odd){grid-column:1/-1;justify-self:center;width:48%}
      .preview-grid.menu{inset:31.55% 16.31% 30.26%;grid-template-columns:1fr}
      .preview-grid.menu i{background:#10232d;border:0}
      .preview-grid.menu i:last-child:nth-child(odd){width:100%;max-height:17.6cqw;align-self:center}
      .dial b{top:51%;left:13%;right:13%;transform:translateY(-50%);font-size:23.605cqw}
      .dial b.kelvin{font-size:20.6cqw}
      .dial b small{display:inline;color:inherit;font-size:.346em}
      .dial b.kelvin small{font-size:.396em}
      .dial.scene .sub{top:33.1%;font-size:5.58cqw}
      .dial.scene b{top:49.1%;left:15.65%;right:15.65%;font-size:12.017cqw}
      .dots{position:absolute;top:86.91%;transform:translateY(-50%);left:0;right:0;display:flex;justify-content:center;gap:2.146cqw}
      .dots i{width:2.146cqw;aspect-ratio:1;background:#333;border-radius:50%}
      .dots i.active{background:var(--accent)}
      @container (max-width:999px){article{grid-template-columns:minmax(0,1fr)}}
      @container (max-width:649px){
        .layout,.device-grid{grid-template-columns:minmax(0,1fr)}
        .layout:not(.editing) article,.layout.editing .list{display:none}
        .mobile-back{display:inline-block}
      }

    </style><main><header><h1>HomeKnob</h1><span id="versions"></span><span id="status"></span></header><section id="body"></section><p role="status" id="result"></p></main>`;
    root.querySelector("#versions").textContent = this.data.bridge_version;
    const body = root.querySelector("#body");
    const add = (parent, tag, text = "") => {
      const el = document.createElement(tag);
      el.textContent = text;
      parent.append(el);
      return el;
    };
    const button = (parent, title, action, disabled = false) => {
      const el = add(parent, "button", title);
      el.disabled = disabled;
      el.onclick = action;
      return el;
    };
    const select = (parent, title, options, value, change) => {
      const el = add(add(parent, "label", title), "select");
      for (const [id, name] of options) add(el, "option", name).value = id;
      el.value = value;
      el.onchange = () => change(el.value);
      return el;
    };
    if (!this.device) {
      add(body, "p", "請先在 HA 新增 HomeKnob Bridge");
      button(body, "重新載入", () => this.load());
      return;
    }
    root.querySelector("#status").textContent = this.device.online ? "● 已連線" : "○ 未連線";
    for (const text of [...(this.device.warnings || []), ...(this.device.error ? [this.device.error] : [])]) {
      add(body, "p", "⚠ " + text).style.color = "var(--error-color)";
    }
    select(body, "設備", this.data.devices.map(d => [d.id, d.name]), this.device.id, id => {
      if (!(this.dirty || this.deviceDraft) || confirm("放棄目前未儲存的修改？")) {
        this.deviceDraft = null;
        this.mobileEdit = false;
        this.selectedPage = null;
        this.device = this.data.devices.find(d => d.id === id);
        this.pages = structuredClone(this.device.pages);
        this.dirty = false;
      }
      this.render();
    }).parentElement.className = "device-picker";
    const redraw = () => { this.dirty = true; this.render(); };
    const tabs = add(body, "nav");
    tabs.className = "tabs";
    for (const [title, deviceTab] of [["控制頁面", false], ["設備設定", true]]) {
      const tab = button(tabs, title, () => {
        if (Boolean(this.deviceTab) !== deviceTab) { this.deviceTab = deviceTab; this.render(); }
      });
      tab.setAttribute("aria-pressed", String(Boolean(this.deviceTab) === deviceTab));
    }
    if (this.deviceTab) {
      this.renderDevice(body, add, button);
      return;
    }
    this.selectedPage = this.pages.some(page => page.id === this.selectedPage) ? this.selectedPage : this.pages[0]?.id;
    const layout = add(body, "div");
    layout.className = "layout" + (this.mobileEdit ? " editing" : "");
    const sidebar = add(layout, "section");
    sidebar.className = "list";
    add(sidebar, "h2", "控制頁面");
    const rows = new Map();
    let dragged;
    this.pages.forEach((page, index) => {
      const item = button(sidebar, "", () => { this.selectedPage = page.id; this.mobileEdit = true; this.render(); });
      item.setAttribute("aria-current", String(page.id === this.selectedPage));
      item.draggable = true;
      item.ondragstart = event => { dragged = page.id; event.dataTransfer.setData("text/plain", page.id); };
      item.ondragover = event => event.preventDefault();
      item.ondrop = event => {
        event.preventDefault();
        const from = this.pages.findIndex(candidate => candidate.id === dragged);
        if (from >= 0 && from !== index) {
          this.pages.splice(index, 0, ...this.pages.splice(from, 1));
          redraw();
        }
      };
      rows.set(page.id, add(item, "strong", (index + 1) + ". " + this.pageName(page)));
      add(item, "small", templates[page.kind] + (page.enabled ? " · 已啟用" : " · 已停用"));
    });
    button(sidebar, "新增頁面", () => {
      const id = this.newId();
      this.pages.push({id, kind: 0, name: "", caption: "", enabled: true, entities: [null]});
      this.selectedPage = id;
      this.mobileEdit = true;
      redraw();
    }, this.pages.length >= 12);
    this.pages.forEach((page, index) => {
      if (page.id !== this.selectedPage) return;
      const row = add(layout, "article");
      const fields = add(row, "section");
      fields.className = "fields";
      button(fields, "返回清單", () => { this.mobileEdit = false; this.render(); }).className = "mobile-back";
      add(fields, "h2", "頁面設定");
      const panel = add(row, "section");
      panel.className = "preview";
      add(panel, "h2", "旋鈕預覽");
      add(panel, "small", "範例畫面");
      const dial = add(panel, "div");
      dial.className = "dial";
      dial.style.setProperty("--accent", colors[page.kind]);
      const title = add(dial, "span");
      const value = add(dial, "b", ["75%", "26°", "50%", "3000K", "35%", "回家"][page.kind]);
      dial.classList.toggle("scene", page.kind === 5);
      const dialPath = "M98.65 367.35 A190 190 0 1 1 367.35 367.35";
      dial.insertAdjacentHTML("afterbegin", '<svg viewBox="0 0 466 466" aria-hidden="true">' +
        '<circle cx="233" cy="233" r="231" fill="#35363a"/><circle cx="233" cy="233" r="218" fill="#050505"/>' +
        '<g fill="none" stroke-width="8" stroke-linecap="round">' +
        '<path class="arc arc-base" d="' + dialPath + '"/>' +
        '<path class="arc arc-value" pathLength="270" d="' + dialPath + '"/></g>' +
        '<circle class="secondary-arc" cx="233" cy="233" r="196" fill="none" stroke-width="7"/></svg>');
      const progressArc = dial.querySelector(".arc-value");
      const setArc = amount => {
        progressArc.style.display = amount ? "" : "none";
        progressArc.setAttribute("stroke-dasharray", amount + " 270");
      };
      let slot = 0;
      const caption = add(dial, "span");
      caption.className = "caption";
      const icons = page.kind === 4 ? add(dial, "span") : null;
      if (icons) {
        icons.className = "media-icons";
        icons.setAttribute("aria-label", "播放及靜音狀態");
      }
      const dots = add(dial, "div");
      dots.className = "dots";
      const sub = add(dial, "span");
      sub.className = "sub";
      const grid = add(dial, "div");
      const variants = add(panel, "div");
      let variant = "main", variantKey;
      const preview = () => {
        title.textContent = this.pageName(page);
        rows.get(page.id).textContent = (index + 1) + ". " + title.textContent;
        const item = page.actions?.[slot];
        const entity = item?.entity || page.entities?.[0];
        if (icons) {
          icons.dataset.entity = entity || "";
          icons.dataset.hidden = (page.hidden || []).join(",");
          this.updateMediaPreview();
        }
        const friendly = this.data.entities.find(e => e.id === entity)?.display;
        const fallback = ["客廳燈光", "冷房模式", "客廳窗簾", "暖白光", "客廳音響"];
        if (page.kind === 5) {
          value.textContent = Array.from(item?.name || friendly || entity || "未綁定").slice(0,24).join("");
          sub.textContent = (slot + 1) + " / " + page.actions.length;
          const online = this.device.online && page.actions.some(action => {
            const state = this.client.states?.[action.entity]?.state;
            return state && state !== "unavailable" && (state !== "unknown" || action.entity.startsWith("scene."));
          });
          dial.classList.toggle("offline", !online);
          setArc(online ? 270 : 0);
          caption.textContent = online ? "按壓執行" : "未連線";
          dots.replaceChildren(...this.pages.filter(item => item.enabled).map(item => {
            const dot = document.createElement("i");
            dot.classList.toggle("active", item.id === page.id);
            return dot;
          }));
        } else {
          const a = this.client.states?.[entity]?.attributes || {};
          const userFeatures = this.features(page.kind, entity).filter(([key,, supported]) =>
            supported && !(page.hidden || []).includes(key));
          const has = key => userFeatures.some(([name]) => name === key);
          const options = [["main", "主畫面"], ["offline", "離線"]];
          if (has("cct")) options.push(["cct", "色溫"]);
          if (has("mode") || has("fan")) options.push(["menu", "進階"]);
          if (has("mode")) options.push(["mode", "運轉模式"]);
          if (has("fan")) options.push(["fan", "風量"]);
          if (page.kind === 0 || page.kind === 1) options.push(["off", "關閉"]);
          const key = JSON.stringify(options);
          if (key !== variantKey) {
            variantKey = key;
            if (!options.some(([id]) => id === variant)) variant = "main";
            variants.replaceChildren();
            select(variants, "預覽畫面", options, variant, id => { variant = id; preview(); });
          }
          const switchOnly = page.kind === 0 && (entity?.startsWith("switch.") ||
            a.supported_color_modes?.every(mode => mode === "onoff" || mode === "unknown"));
          const flags = a.supported_features || 0;
          const coverPosition = page.kind !== 2 || (flags & 4);
          const secondary = ["menu", "mode", "fan"].includes(variant);
          sub.textContent = secondary || switchOnly || !coverPosition || variant === "off" ? "" :
            variant === "cct" ? "色溫" : ["亮度", "設定溫度", "開合比例", "色溫", "音量"][page.kind];
          value.textContent = secondary ? "" : variant === "off" ? "關閉" :
            variant === "offline" ? ["--%", "--°C", "--%", "--K", "--%"][page.kind] :
            switchOnly ? "已開啟" : variant === "cct" ? "3000K" : !coverPosition ? "關　開" :
            page.kind === 4 && !(flags & 4) ? "--%" : ["80%", "26°C", "60%", "3000K", "35%"][page.kind];
          value.classList.toggle("text", switchOnly || !coverPosition || variant === "off");
          value.classList.toggle("kelvin", variant === "cct" || page.kind === 3);
          const parts = value.textContent.match(/^([\d.-]+)(%|°C|K)$/);
          if (parts) {
            value.textContent = parts[1];
            add(value, "small", parts[2]);
          }
          caption.textContent = secondary ? "‹ 返回" : variant === "offline" ? "未連線" :
            variant === "off" ? "按壓開啟" : variant === "cct" ? "返回亮度" :
            page.caption || (has("cct") ? "色溫 3000K" : page.kind === 0 ? "已開啟" :
              page.kind === 1 ? "冷房 · 自動" : page.kind === 2 ? (flags & 8 ? "按壓停止" : "左關 · 右開") :
              page.kind === 4 && userFeatures.length ? "" : fallback[page.kind]);
          const entryPill = variant === "cct" ||
            variant === "main" && (has("cct") || has("mode") || has("fan"));
          caption.classList.toggle("entry-pill", entryPill);
          caption.dataset.arrow = entryPill ? (variant === "cct" ? "‹" : "›") : "";
          grid.className = secondary ? "preview-grid" + (variant === "menu" ? " menu" : "") : "";
          grid.replaceChildren();
          if (secondary) {
            caption.style.top = "78%";
            const labels = {cool:"冷房", heat:"暖房", dry:"除濕", fan_only:"送風", auto:"自動",
              low:"低速", medium:"中速", high:"高速", quiet:"靜音"};
            const items = variant === "menu" ? userFeatures.map(([, label]) => label) :
              (variant === "mode" ? a.hvac_modes?.filter(mode => mode !== "off") : a.fan_modes) || [];
            if (variant !== "menu") title.textContent = variant === "mode" ? "運轉模式" : "風量設定";
            for (const item of items.slice(0, 4)) add(grid, "i", labels[item] || item);
          } else caption.style.top = "";
          dial.classList.toggle("secondary", secondary);
          dial.classList.toggle("offline", variant === "offline");
          dial.classList.toggle("off", variant === "off");
          dial.classList.toggle("warm", variant === "cct" || page.kind === 3);
          setArc(variant === "main" && coverPosition && !switchOnly ?
            [216, 162, 162, 72, 94.5][page.kind] : variant === "cct" ? 67.5 : 0);
          dots.replaceChildren(...this.pages.filter(item => item.enabled && !secondary).map(item => {
            const dot = document.createElement("i");
            dot.classList.toggle("active", item.id === page.id);
            return dot;
          }));
        }
      };
      select(fields, "控制類型", templates.map((s, i) => [i, s]), page.kind, value => {
        page.kind = Number(value);
        delete page.hidden;
        if (page.kind === 5) {
          page.actions = [{id: this.newId(), name: "", entity: null}];
          delete page.entities;
          delete page.caption;
        } else {
          page.entities = [null];
          page.caption = "";
          delete page.actions;
        }
        redraw();
      });
      for (const [key, label] of (page.kind === 5 ? [["name", "頁面名稱（選填）"]] : [["name", "頁面名稱（選填）"], ...(page.caption ? [["caption", "下排名稱"]] : [])])) {
        const input = add(add(fields, "label", label), "input");
        input.value = page[key] || "";
        input.maxLength = 24;
        if (key === "name") input.placeholder = "留空則使用實體名稱";
        input.oninput = () => { page[key] = input.value; this.dirty = true; preview(); };
      }
      const chooseEntity = (label, options, entity, change) => {
        if (entity && !options.some(e => e.id === entity)) options.push({id: entity, name: entity});
        const search = add(add(fields, "label", "搜尋實體名稱或 Entity ID"), "input");
        search.type = "search";
        const picker = add(add(fields, "label", label), "select");
        const refresh = () => {
          const selected = picker.value || entity || "";
          const query = search.value.trim().toLocaleLowerCase();
          const matches = options.filter(item => item.id === selected ||
            (item.name + " " + item.id).toLocaleLowerCase().includes(query));
          picker.replaceChildren();
          add(picker, "option", "未綁定").value = "";
          for (const item of matches) add(picker, "option", item.name + " · " + item.id).value = item.id;
          picker.value = selected;
        };
        picker.onchange = () => { entity = picker.value; change(entity); };
        search.oninput = refresh;
        refresh();
      };
      if (page.kind === 5) {
        select(fields, "預覽動作", page.actions.map((_, i) => [i, "動作 " + (i + 1)]), slot, value => {
          slot = Number(value);
          preview();
        });
        page.actions.forEach((action, index) => {
          const input = add(add(fields, "label", "動作 " + (index + 1) + " 顯示名稱"), "input");
          input.maxLength = 24;
          input.value = action.name;
          input.oninput = () => { action.name = input.value; this.dirty = true; preview(); };
          chooseEntity("Scene 或 Script", this.data.entities.filter(e => /^(scene|script)\./.test(e.id)),
            action.entity, id => { action.entity = id || null; this.dirty = true; preview(); });
          for (const [delta, label] of [[-1, "動作上移"], [1, "動作下移"]]) {
            const next = index + delta;
            button(fields, label, () => {
              [page.actions[index], page.actions[next]] = [page.actions[next], action];
              redraw();
            }, next < 0 || next >= page.actions.length);
          }
          button(fields, "刪除動作", () => { page.actions.splice(index, 1); redraw(); }, page.actions.length === 1).className = "danger";
        });
        button(fields, "新增動作", () => {
          page.actions.push({id: this.newId(), name: "", entity: null});
          redraw();
        }, page.actions.length >= 8);
      } else {
        chooseEntity("HA 實體", this.data.entities.filter(e =>
          (e.id.startsWith(domains[page.kind] + ".") || page.kind === 0 && e.id.startsWith("switch.")) &&
          this.supports(page.kind, e.id)),
          page.entities[0], id => { page.entities[0] = id || null; redraw(); });
        for (const [key, label, supported] of this.features(page.kind, page.entities[0])) {
          const feature = add(fields, "label", label);
          feature.className = "feature";
          const choice = add(feature, "input");
          choice.type = "checkbox";
          choice.checked = supported && !(page.hidden || []).includes(key);
          choice.disabled = !supported;
          choice.onchange = () => {
            const hidden = new Set(page.hidden);
            if (choice.checked) hidden.delete(key);
            else hidden.add(key);
            page.hidden = this.features(page.kind, page.entities[0]).map(([key]) => key).filter(key => hidden.has(key));
            this.dirty = true;
            preview();
          };
        }
      }
      button(fields, page.enabled ? "停用" : "啟用", () => { page.enabled = !page.enabled; redraw(); });
      for (const [delta, text] of [[-1, "上移"], [1, "下移"]]) {
        const next = index + delta;
        button(fields, text, () => {
          [this.pages[next], this.pages[index]] = [page, this.pages[next]];
          redraw();
        }, next < 0 || next >= this.pages.length);
      }
      button(fields, "刪除", () => {
        if (confirm("確定刪除此頁面？")) { this.pages.splice(index, 1); redraw(); }
      }).className = "danger";
      preview();
    });
    const bar = add(body, "footer");
    bar.append(root.querySelector("#result"));
    bar.className = "savebar";
    add(bar, "span", this.dirty ? "有未儲存修改" : "沒有未儲存修改").id = "draft";
    button(bar, "取消修改／重新載入", () => {
      if (!this.dirty || confirm("放棄目前未儲存的修改？")) this.load();
    });
    const savePages = button(bar, "儲存並同步", async event => {
      const result = root.querySelector("#result");
      event.currentTarget.disabled = true;
      try {
        const reply = await this.client.callWS({type: "homeknob/save", device: this.device.id,
          schema_version: schemaVersion, version: this.device.version, pages: this.pages});
        const deviceId = this.device.id;
        await this.load();
        const status = root.querySelector("#result");
        if (!status) return;
        status.textContent = reply.online ? "已儲存，等待旋鈕確認" : "已儲存，設備重新連線後同步";
        for (let attempt = 0; reply.online && attempt < 8; attempt++) {
          await new Promise(resolve => setTimeout(resolve, 500));
          const config = await this.getConfig();
          const device = config.devices.find(item => item.id === deviceId);
          if (!status.isConnected) break;
          if (device?.version === reply.version && device.synced) {
            status.textContent = "旋鈕已套用配置";
            break;
          }
          if (device?.error) {
            status.textContent = "旋鈕未套用：" + device.error;
            break;
          }
        }
      } catch (error) {
        if (error.code === "schema_mismatch" || error.code === "unknown_command") {
          this.showError(error);
          return;
        }
        (root.querySelector("#result") || result).textContent = error.message;
        const save = root.querySelector("#save-pages");
        if (save) save.disabled = !this.dirty;
      }
    }, !this.dirty);
    savePages.id = "save-pages";
    savePages.className = "primary";
  }
}
const elementName = `homeknob-manager-${frontendVersion}`;
if (frontendVersion && !customElements.get(elementName)) {
  document.fonts.add(new FontFace(dialFont, `url("/homeknob-assets/dial-${frontendVersion}.woff")`,
    {weight: "700", display: "swap"}));
  customElements.define(elementName, HomeKnobManager);
}
