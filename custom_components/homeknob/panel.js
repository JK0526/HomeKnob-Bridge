const schemaVersion = 2;
const frontendVersion = new URL(import.meta.url).pathname.match(/panel-([a-f0-9]{16})\.js$/)?.[1];
const dialFont = `HomeKnobDial-${frontendVersion}`;
const reloadMessage = "面板與 Bridge 的配置版本不相容，請重新載入 Home Assistant 頁面。";
const templates = ["燈光亮度", "冷氣控制", "窗簾控制", "燈光色溫", "音量控制", "場景控制"];
const domains = ["light", "climate", "cover", "light", "media_player", "scene"];
const colors = ["#f2b600", "#35bdf2", "#32d399", "#ff923d", "#a98afa", "#28d5c1"];
class HomeKnobManager extends HTMLElement {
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
      const mute = (features & 8) !== 0;
      icon.textContent = [playable ? (playing ? "Ⅱ" : "▶") : "",
        mute ? (state.attributes.is_volume_muted ? "🔇" : "🔊") : ""].filter(Boolean).join("  ");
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
    const refresh = async () => {
      this.data = await this.getConfig();
      this.device = this.data.devices.find(item => item.id === this.device.id) || this.device;
      return this.device.device;
    };
    const result = add(body, "p");
    result.setAttribute("role", "status");
    button(body, "重新讀取", async () => {
      try { await refresh(); this.render(); }
      catch (error) { result.textContent = error.message; }
    });
    if (!device) {
      result.textContent = "等待設備連線及回報設定。";
      return;
    }
    const inputs = {};
    const settings = [
      ["normal", "正常亮度 (%)", 1, 100],
      ["standby", "待機亮度 (%)", 0, 100],
      ["dim_after", "自動降亮度秒數（0 停用）", 0, 3600],
      ["off_after", "自動關閉螢幕秒數（0 停用）", 0, 3600],
    ];
    for (const [key, label, min, max] of settings) {
      const input = add(add(body, "label", label), "input");
      input.type = "number";
      input.min = min; input.max = max; input.step = 1;
      input.value = device[key];
      inputs[key] = input;
    }
    const remember = add(add(body, "label", "記憶上次使用頁面"), "input");
    remember.type = "checkbox";
    remember.checked = device.remember;
    button(body, "儲存設備設定", async event => {
      const trigger = event.currentTarget;
      if (Object.values(inputs).some(input => !input.value || !input.checkValidity())) {
        result.textContent = "請輸入有效的亮度與時間。";
        return;
      }
      const values = Object.fromEntries(Object.entries(inputs).map(([key,input]) => [key, input.valueAsNumber]));
      values.remember = remember.checked;
      trigger.disabled = true;
      try {
        const reply = await this.client.callWS({type:"homeknob/device_save", device:this.device.id,
          schema_version:schemaVersion, revision:device.revision, settings:values});
        result.textContent = "等待旋鈕確認";
        for (let attempt = 0; attempt < 12 && result.isConnected; ++attempt) {
          await new Promise(resolve => setTimeout(resolve, 350));
          const observed = await refresh();
          if (!observed || observed.revision === device.revision) continue;
          if (observed.revision !== reply.revision ||
              Object.entries(values).some(([key,value]) => observed[key] !== value)) {
            result.textContent = "設備設定已變更，請重新讀取。";
            return;
          }
          this.render();
          this.shadowRoot.querySelector("#result").textContent = "旋鈕已套用並保存設備設定";
          return;
        }
        result.textContent = "尚未收到旋鈕確認，請重新讀取。";
      } catch (error) {
        if (error.code === "schema_mismatch") this.showError(error);
        else result.textContent = error.message;
      } finally {
        trigger.disabled = false;
      }
    });
    add(body, "h2", "診斷資訊");
    const list = add(body, "dl");
    for (const [key, label, unit] of [
      ["firmware","韌體版本",""], ["ip","IP 位址",""], ["rssi","Wi-Fi RSSI"," dBm"],
      ["uptime","運行時間"," 秒"], ["heap","可用 Heap"," bytes"], ["psram","可用 PSRAM"," bytes"],
      ["flash","Flash 容量"," bytes"], ["app","韌體占用"," bytes"],
    ]) {
      add(list,"dt",label);
      add(list,"dd",device[key] == null ? "—" : String(device[key]) + unit);
    }
  }

  render() {
    const root = this.shadowRoot;
    root.innerHTML = `<style>
      :host{display:block;color:var(--primary-text-color);padding:1rem}
      main{max-width:850px;margin:auto} header{display:flex;gap:1rem;align-items:center;flex-wrap:wrap}
      #versions{color:var(--secondary-text-color);white-space:nowrap}
      article{display:grid;grid-template-columns:minmax(145px, 24%) minmax(0,1fr);gap:1rem;padding:1rem;margin:1rem 0;border:1px solid var(--divider-color);border-radius:14px;background:var(--card-background-color)}
      label{display:grid;gap:.25rem;margin-bottom:.5rem} button,input,select{font:inherit;color:inherit;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:8px;padding:.55rem;max-width:100%}
      button{cursor:pointer;margin:.2rem} button:disabled{opacity:.5;cursor:default}
      .dial{container-type:inline-size;position:relative;width:100%;max-width:250px;aspect-ratio:1;
        background:black;color:white;border-radius:50%;box-shadow:inset 0 0 0 2px #42464f;text-align:center}
      .dial::before{content:"";position:absolute;inset:7.5%;border-radius:50%;
        background:conic-gradient(from 225deg,var(--accent) 0 var(--progress),#252a33 var(--progress) 270deg,transparent 270deg);
        mask:radial-gradient(farthest-side,transparent 88%,black 89%)}
      .dial span,.dial b{position:absolute;left:18%;right:18%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;line-height:1.1}
      .dial span{font-size:7.73cqw;font-weight:700}
      .dial span:first-child{top:24%;color:var(--accent)}
      .dial .caption{top:66%;color:#a7a8b0}
      .dial .media-icons{top:80.6%;color:var(--accent);font-size:4.2cqw}
      .dial b{top:50%;transform:translateY(-50%);font-size:23cqw}
      .dial.scene{box-shadow:none;background:radial-gradient(circle closest-side,black 0 94.85%,#42464f 94.85% 96.14%,black 96.14%)}
      .dial.scene::before{inset:7.511%;mask:radial-gradient(farthest-side,transparent 88.889%,black 89%)}
      .dial.scene::after{content:"";position:absolute;left:21.625%;top:78.375%;
        width:4.721cqw;aspect-ratio:1;border-radius:50%;background:var(--accent);
        transform:translate(-50%,-50%);box-shadow:56.75cqw 0 0 var(--accent);pointer-events:none}
      .dial.scene span,.dial.scene b{font-family:${dialFont},"Noto Sans TC",sans-serif;font-weight:700;
        left:50%;right:auto;line-height:1.25;transform:translate(-50%,-50%)}
      .dial.scene span{width:51.502%;font-size:7.725cqw}
      .dial.scene span:first-child{top:27.468%}
      .dial.scene .caption{top:70.386%}
      .dial.scene b{top:49.142%;width:68.67%;font-size:12.017cqw}
      .dial.scene .dots{top:81.33%;transform:translateY(-50%);gap:1.502cqw}
      .dial.scene .dots i{width:2.36cqw}
      .dots{position:absolute;top:80%;left:0;right:0;display:flex;justify-content:center;gap:1.6cqw}
      .dots i{width:2.4cqw;aspect-ratio:1;background:#42464f;border-radius:50%}
      .dots i.active{background:var(--accent)}
      @media(max-width:480px){article{grid-template-columns:1fr}.dial{width:min(65%,220px);margin:auto}}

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
    };
    if (!this.device) {
      add(body, "p", "請先在 HA 新增 HomeKnob Bridge");
      button(body, "重新載入", () => this.load());
      return;
    }
    root.querySelector("#status").textContent = this.device.online ? "● 已連線" : "○ 未連線";
    select(body, "設備", this.data.devices.map(d => [d.id, d.name]), this.device.id, id => {
      if (!this.dirty || confirm("放棄目前未儲存的修改？")) {
        this.device = this.data.devices.find(d => d.id === id);
        this.pages = structuredClone(this.device.pages);
        this.dirty = false;
      }
      this.render();
    });
    const redraw = () => { this.dirty = true; this.render(); };
    const tabs = add(body, "nav");
    button(tabs, "控制頁面", () => { this.deviceTab = false; this.render(); }, !this.deviceTab);
    button(tabs, "設備設定", () => { this.deviceTab = true; this.render(); }, this.deviceTab);
    if (this.deviceTab) {
      this.renderDevice(body, add, button);
      return;
    }
    this.pages.forEach((page, index) => {
      const row = add(body, "article");
      const dial = add(row, "div");
      dial.className = "dial";
      dial.style.setProperty("--accent", colors[page.kind]);
      const title = add(dial, "span");
      const value = add(dial, "b", ["75%", "26°", "50%", "3000K", "35%", "回家"][page.kind]);
      dial.style.setProperty("--progress", [202.5, 162, 135, 72, 94.5, 270][page.kind] + "deg");
      dial.classList.toggle("scene", page.kind === 5);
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
      const fields = add(row, "div");
      const preview = () => {
        title.textContent = page.name || templates[page.kind];
        const item = page.actions?.[slot];
        const entity = item?.entity || page.entities?.[0];
        if (icons) {
          icons.dataset.entity = entity || "";
          this.updateMediaPreview();
        }
        const friendly = this.data.entities.find(e => e.id === entity)?.display;
        const fallback = ["客廳燈光", "冷房模式", "客廳窗簾", "暖白光", "客廳音響"];
        if (page.kind === 5) {
          value.textContent = Array.from(item?.name || friendly || entity || "未綁定").slice(0,24).join("");
          caption.textContent = "按壓執行";
          dots.replaceChildren(...page.actions.map((_, index) => {
            const dot = document.createElement("i");
            dot.classList.toggle("active", index === slot);
            return dot;
          }));
        } else {
          caption.textContent = page.caption || friendly || fallback[page.kind];
        }
      };
      select(fields, "控制類型", templates.map((s, i) => [i, s]), page.kind, value => {
        page.kind = Number(value);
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
      for (const [key, label] of (page.kind === 5 ? [["name", "上排標題"]] : [["name", "上排標題"], ["caption", "下排名稱"]])) {
        const input = add(add(fields, "label", label), "input");
        input.value = page[key] || "";
        input.maxLength = 24;
        input.oninput = () => { page[key] = input.value; this.dirty = true; preview(); };
      }
      const chooseEntity = (label, options, entity, change) => {
        if (entity && !options.some(e => e.id === entity)) options.push({id: entity, name: entity});
        select(fields, label, [["", "未綁定"], ...options.map(e => [e.id, e.name])], entity || "", change);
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
          button(fields, "刪除動作", () => { page.actions.splice(index, 1); redraw(); }, page.actions.length === 1);
        });
        button(fields, "新增動作", () => {
          page.actions.push({id: this.newId(), name: "", entity: null});
          redraw();
        }, page.actions.length >= 8);
      } else {
        chooseEntity("HA 實體", this.data.entities.filter(e => e.id.startsWith(domains[page.kind] + ".")),
          page.entities[0], id => { page.entities[0] = id || null; this.dirty = true; preview(); });
      }
      button(fields, page.enabled ? "停用" : "啟用", () => { page.enabled = !page.enabled; redraw(); });
      for (const [delta, text] of [[-1, "上移"], [1, "下移"]]) {
        const next = index + delta;
        button(fields, text, () => {
          [this.pages[next], this.pages[index]] = [page, this.pages[next]];
          redraw();
        }, next < 0 || next >= this.pages.length);
      }
      button(fields, "刪除", () => { this.pages.splice(index, 1); redraw(); });
      preview();
    });
    button(body, "新增頁面", () => {
      const id = this.newId();
      this.pages.push({id, kind: 0, name: "", caption: "", enabled: true, entities: [null]});
      redraw();
    }, this.pages.length >= 12);
    button(body, "取消修改／重新載入", () => this.load());
    button(body, "儲存並同步", async event => {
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
        }
      } catch (error) {
        if (error.code === "schema_mismatch" || error.code === "unknown_command") {
          this.showError(error);
          return;
        }
        (root.querySelector("#result") || result).textContent = error.message;
        root.querySelectorAll("main button").forEach(el => {
          if (el.textContent === "儲存並同步") el.disabled = false;
        });
      }
    });
  }
}
const elementName = `homeknob-manager-${frontendVersion}`;
if (frontendVersion && !customElements.get(elementName)) {
  document.fonts.add(new FontFace(dialFont, `url("/homeknob-assets/dial-${frontendVersion}.woff")`,
    {weight: "700", display: "swap"}));
  customElements.define(elementName, HomeKnobManager);
}
