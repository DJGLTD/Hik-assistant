/* Hik Assistant panel. All device and user text is inserted as text content. */
class HikAssistantPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.initialized = false;
  }
  set hass(value) {
    this._hass = value;
    if (!this.initialized && value) {
      this.initialized = true;
      this.init();
    }
  }
  async api(action, extra = {}) {
    const response = await this._hass.fetchWithAuth("/api/hikvision_next/explorer", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
      action, entry: this.entry?.value, channel: Number(this.channel?.value), purpose: this.purpose?.value || "",
      compatible: this.compatible?.checked ?? true, ...extra
      })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (HTTP ${response.status}).`);
    return data;
  }
  el(tag, text, parent) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (parent) parent.append(node);
    return node;
  }
  button(parent, title, fn) {
    const b = this.el("button", title, parent);
    b.onclick = () => this.run(fn);
    return b;
  }
  async run(fn) {
    try {
      this.status.textContent = "Working…";
      await fn();
      this.status.textContent = "Ready";
    } catch (e) {
      this.status.textContent = e.message || "Request failed. Check device support and permissions.";
    }
  }
  field(parent, name, type = "text") {
    const label = this.el("label", name, parent);
    const input = this.el("input", undefined, label);
    input.type = type;
    return input;
  }
  async init() {
    const root = this.shadowRoot;
    const style = this.el("style", undefined, root);
    style.textContent = `
      :host { display:block; color:var(--primary-text-color); background:var(--primary-background-color); min-height:100vh; font: 16px Roboto, sans-serif }
      main { max-width:1100px; margin:auto; padding:24px }
      section { background:var(--card-background-color); border:1px solid var(--divider-color); border-radius:12px; padding:18px; margin:14px 0 }
      label { display:inline-flex; flex-direction:column; gap:6px; margin:6px 12px 8px 0 }
      input,select,textarea,button { font:inherit; color:inherit; background:var(--card-background-color); border:1px solid var(--divider-color); border-radius:6px; padding:9px }
      button { cursor:pointer; margin:4px; color:var(--primary-color) }
      pre { white-space:pre-wrap; overflow-wrap:anywhere; font-size:13px }
      video,textarea { width:100%; box-sizing:border-box }
      video { background:#111; max-height:65vh }
      .cards { display:grid; grid-template-columns:repeat(auto-fill,minmax(210px,1fr)); gap:12px }
      article { border:1px solid var(--divider-color); border-radius:8px; padding:12px; overflow-wrap:anywhere }
      article img { width:100%; border-radius:6px }
      .muted { color:var(--secondary-text-color) }
      .table-wrap { overflow:auto; max-height:55vh }
      table { border-collapse:collapse; width:100%; text-align:left; font-size:14px }
      th,td { padding:8px; border-bottom:1px solid var(--divider-color); vertical-align:top; overflow-wrap:anywhere }
      th { position:sticky; top:0; background:var(--card-background-color) }
    `;
    const main = this.el("main", undefined, root);
    this.el("h1", "Hik Assistant", main);
    this.el("p", "Camera viewing, recording review and intelligent search", main);
    const controls = this.el("section", undefined, main);
    this.el("h2", "Camera", controls);
    this.entry = this.el("select", undefined, controls);
    this.channel = this.el("select", undefined, controls);
    this.compatible = this.field(controls, "Browser-compatible H.264 (uses CPU)", "checkbox");
    this.purpose = this.field(controls, "Purpose of access");
    this.purpose.placeholder = "e.g. incident review";
    this.purpose.maxLength = 128;
    const media = window.MediaSource || window.ManagedMediaSource;
    this.compatible.checked = !media?.isTypeSupported('video/mp4; codecs="hvc1.1.6.L93.B0"');
    this.status = this.el("p", "", controls);
    this.entry.onchange = () => this.channels();
    this.searchArea = this.el("section", undefined, main);
    this.el("h2", "Search and review", this.searchArea);
    const now = new Date();
    const local = d => new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0,19);
    this.start = this.field(this.searchArea, "From", "datetime-local");
    this.end = this.field(this.searchArea, "Until", "datetime-local");
    this.start.step = this.end.step = "1";
    this.start.value = local(new Date(now - 3600000));
    this.end.value = local(now);
    this.text = this.field(this.searchArea, "AcuSeek description");
    const typeLabel = this.el("label", "AcuSeek target", this.searchArea);
    this.targetType = this.el("select", undefined, typeLabel);
    for (const type of ["all", "human", "vehicle", "nonmotorVehicle", "item", "animal"]) {
      this.el("option", type, this.targetType).value = type;
    }
    const channelLabel = this.el("label", "Intelligent search cameras", this.searchArea);
    this.searchChannels = this.el("select", undefined, channelLabel);
    this.searchChannels.multiple = true;
    this.searchChannels.size = 4;
    this.channel.onchange = () => this.searchCameraOptions();
    this.imageSelection = this.el("p", "Select Search similar on a result to use AcuSearch.", this.searchArea);
    this.plateFilter = this.field(this.searchArea, "ANPR plate filter");
    const actions = this.el("div", undefined, this.searchArea);
    for (const [label, action] of [["AcuSeek","seek"],["AcuSearch","search"],["Event frames","events"],["ANPR","plates"],["Recordings","recordings"]]) {
      this.button(actions, label, () => this.search(action));
    }
    this.button(actions, "AcuSeek status", async () => {
      const status = await this.api("seek_status");
      this.seekStatus.textContent = "Consent: " + status.consent +
        " · Languages: " + status.languages.join(", ") +
        " · Maximum cameras: " + status.maxChannels +
        " · Maximum text length: " + status.maxText +
        " · Camera engines: " + (status.engines === null ? "unavailable" :
          status.engines.map(e => e.mode + " (" + e.state + ")").join(", ") || "none assigned");
      this.text.maxLength = status.maxText;
    });
    this.seekStatus = this.el("p", "", this.searchArea);
    this.button(actions, "Live view", async () => this.watch(await this.api("live")));
    if (this._hass.user?.is_admin) {
      const list = this.el("details", undefined, this.searchArea);
      this.el("summary", "Recorder plate list", list);
      const plate = this.field(list, "Plate number");
      const group = this.el("select", undefined, list);
      this.el("option", "NVR allowlist", group).value = "1";
      this.el("option", "NVR blocklist", group).value = "0";
      this.button(list, "Update NVR list", () => this.updateNvrList(plate.value, Number(group.value)));
    }
    this.video = this.el("video", undefined, main);
    this.video.controls = true;
    this.video.playsInline = true;
    this.stopViewing = this.button(main, "Stop viewing", () => this.endWatch());
    this.stopViewing.hidden = true;
    this.framePanel = this.el("section", undefined, main);
    this.framePanel.hidden = true;
    this.el("h2", "Select target in recorded frame", this.framePanel);
    this.el("p", "Drag a rectangle around the target, then search the selected cameras.", this.framePanel);
    this.frameCanvas = this.el("canvas", undefined, this.framePanel);
    this.frameCanvas.style.cssText = "width:100%;max-width:800px;touch-action:none;display:block";
    this.setupFrameSelection();
    this.button(this.framePanel, "Search selected target", async () => {
      this.imageRect = this.frameRect;
      this.imageSelection.textContent = "Recorded frame selected for AcuSearch.";
      await this.search("search");
    });
    this.liveAfterPlayback = this.button(main, "View camera live", async () =>
      this.watch(await this.api("live", this.viewCamera)));
    this.liveAfterPlayback.hidden = true;
    this.results = this.el("section", undefined, main);
    if (this._hass.user?.is_admin) this.settings(main);
    this.unsubscribe = await this._hass.connection.subscribeEvents(event => {
      const mark = event.data;
      if (mark.entry_id === this.entry.value && Number(mark.channel) === Number(this.channel.value)) {
        this.status.textContent = "Review marks updated";
        if (this.showingMarks) this.search("marks").catch(() => {});
        else if (this.showingPlates) this.search("plates").catch(() => {});
      }
    }, "hikvision_next_plate_mark").catch(() => null);
    this.unsubscribePlates = await this._hass.connection.subscribeEvents(event => {
      const plate = event.data;
      if (plate.entry_id === this.entry.value && Number(plate.channel_id) === Number(this.channel.value)) {
        this.status.textContent = "New plate detected";
        if (this.showingPlates) {
          const end = new Date(this.end.value).getTime();
          if (Math.abs(Date.now() - end) < 120000) {
            const now = new Date(Date.now() + 60000);
            this.end.value = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,16);
          }
          this.search("plates").catch(() => {});
        }
      }
    }, "hikvision_next_plate_detected").catch(() => null);
    await this.run(async () => {
      const info = await this.api("devices");
      this.devices = info.devices;
      this.el("p", "User ID: " + info.user_id, controls);
      for (const d of this.devices) this.el("option", d.name, this.entry).value = d.id;
      this.channels();
      const panelPath = location.pathname;
      this.handleNotificationLink = async () => {
        if (location.pathname !== panelPath || !location.search) { this.lastNotificationLink = null; return; }
        if (this.lastNotificationLink === location.href) return;
        const params = new URLSearchParams(location.search);
        if (!params.has("view") && !params.has("time")) return;
        this.lastNotificationLink = location.href;
        if (params.has("entry")) {
          const device = this.devices.find(d => d.id === params.get("entry"));
          if (!device?.cameras.some(c => String(c.id) === params.get("channel")))
            throw new Error("This camera is unavailable or you do not have access.");
          this.entry.value = device.id;
          this.channels();
          this.channel.value = params.get("channel");
          this.searchCameraOptions();
        }
        if (params.has("view")) this.purpose.value = "CCTV alert review";
        if (params.has("view")) this.video.muted = true;
        if (params.get("view") === "live") {
          await this.watch(await this.api("live"));
          return;
        }
        if (params.has("time")) {
          const t = new Date(params.get("time"));
          if (isNaN(t)) throw new Error("Invalid event timestamp.");
          this.start.value = local(new Date(t - 15000));
          this.end.value = local(new Date(t.getTime() + 45000));
          await this.search("recordings");
          if (params.get("view") === "playback") await this.playFirstRecording(t);
        }
      };
      this.onLocationChanged = () => this.run(() => this.handleNotificationLink());
      window.addEventListener("location-changed", this.onLocationChanged);
      window.addEventListener("popstate", this.onLocationChanged);
      await this.handleNotificationLink();
    });
  }
  channels() {
    this.channel.replaceChildren();
    const d = this.devices?.find(x => x.id === this.entry.value);
    for (const c of d?.cameras || []) this.el("option", c.name, this.channel).value = c.id;
    this.searchCameraOptions();
  }
  searchCameraOptions() {
    if (!this.searchChannels) return;
    this.searchChannels.replaceChildren();
    const d = this.devices?.find(x => x.id === this.entry.value);
    for (const c of d?.cameras || []) {
      if (!c.permissions?.some(p => p === "acuseek" || p === "acusearch")) continue;
      const option = this.el("option", c.name, this.searchChannels);
      option.value = c.id;
      option.selected = String(c.id) === this.channel.value;
    }
  }
  range() {
    return {start: new Date(this.start.value).toISOString(), end: new Date(this.end.value).toISOString(),
      text: this.text.value, type: this.targetType.value, imageToken: this.imageToken,
      rect: this.imageRect, plate: this.plateFilter.value};
  }
  setupFrameSelection() {
    const canvas = this.frameCanvas;
    const point = event => {
      const bounds = canvas.getBoundingClientRect();
      const clamp = n => Math.max(0, Math.min(1000, Math.round(n)));
      return {x:clamp((event.clientX - bounds.left) / bounds.width * 1000),
        y:clamp((event.clientY - bounds.top) / bounds.height * 1000)};
    };
    canvas.onpointerdown = event => {
      this.frameAnchor = point(event);
      canvas.setPointerCapture(event.pointerId);
    };
    canvas.onpointermove = event => {
      if (!this.frameAnchor) return;
      const end = point(event), start = this.frameAnchor;
      const x = Math.min(start.x, end.x, 999), y = Math.min(start.y, end.y, 999);
      this.frameRect = {x, y, width:Math.max(1, Math.abs(end.x-start.x)),
        height:Math.max(1, Math.abs(end.y-start.y))};
      this.drawFrame();
    };
    canvas.onpointerup = canvas.onpointercancel = () => { this.frameAnchor = null; };
  }
  drawFrame() {
    if (!this.frameImage) return;
    const canvas = this.frameCanvas, ctx = canvas.getContext("2d"), rect = this.frameRect;
    ctx.drawImage(this.frameImage, 0, 0, canvas.width, canvas.height);
    ctx.strokeStyle = "#00ff66"; ctx.lineWidth = 3;
    ctx.strokeRect(rect.x * canvas.width / 1000, rect.y * canvas.height / 1000,
      rect.width * canvas.width / 1000, rect.height * canvas.height / 1000);
  }
  async captureEvent(event, kind, entry, channel) {
    if (entry !== this.entry.value) throw new Error("Select events from the current recorder first.");
    const {token} = await this.api("capture", {eventTime:event.time, kind, entry, channel});
    const response = await this._hass.fetchWithAuth("/api/hikvision_next/explorer/image/" + token);
    if (!response.ok) throw new Error("Recorded frame unavailable.");
    this.frameImage?.close?.();
    this.frameImage = await createImageBitmap(await response.blob());
    this.frameCanvas.width = this.frameImage.width;
    this.frameCanvas.height = this.frameImage.height;
    this.frameRect = {x:0, y:0, width:1000, height:1000};
    this.imageToken = token;
    this.imageRect = this.frameRect;
    this.drawFrame();
    this.framePanel.hidden = false;
    this.framePanel.scrollIntoView({behavior:"smooth", block:"start"});
  }
  async playFirstRecording(eventTime) {
    if (!this.recordingItems?.length) throw new Error("No recording found for this event.");
    const moment = eventTime.getTime();
    const item = this.recordingItems.find(record => Date.parse(record.startTime) <= moment &&
      Date.parse(record.endTime) >= moment);
    if (!item) throw new Error("No recording contains the event time.");
    await this.watch(await this.api("play", {...this.recordingRange(item, this.range()),
      eventTime: eventTime.toISOString()}), "playback");
  }
  selectCamera(entry, channel) {
    const device = this.devices?.find(d => d.id === entry);
    const camera = device?.cameras.find(c => String(c.id) === String(channel));
    if (!camera) throw new Error("This camera is unavailable or you do not have access.");
    this.entry.value = entry;
    this.channels();
    this.channel.value = String(channel);
    this.searchCameraOptions();
    return camera;
  }
  async reviewPlate(time, entry, channel) {
    const moment = new Date(time);
    if (isNaN(moment)) throw new Error("The detection has no valid timestamp.");
    this.selectCamera(entry, channel);
    const range = {start:new Date(moment.getTime() - 15000).toISOString(),
      end:new Date(moment.getTime() + 45000).toISOString()};
    const data = await this.api("recordings", {...range, entry, channel});
    const recording = data.result.find(r => Date.parse(r.startTime) <= moment.getTime() &&
      Date.parse(r.endTime) >= moment.getTime());
    if (!recording) throw new Error("No recording contains this plate detection.");
    const stream = await this.api("play", {...this.recordingRange(recording, range),
      entry, channel, eventTime:moment.toISOString()});
    await this.watch(stream, "playback");
  }
  recordingRange(item, range) {
    const start = Math.max(Date.parse(range.start), Date.parse(item.startTime || range.start));
    const end = Math.min(Date.parse(range.end), Date.parse(item.endTime || range.end));
    return {start:new Date(start).toISOString(), end:new Date(end).toISOString()};
  }
  async search(action) {
    const selectedEntry = this.entry.value, selectedChannel = Number(this.channel.value);
    this.showingMarks = action === "marks";
    this.showingPlates = action === "plates";
    const range = this.range();
    const extra = {...range};
    if (action === "seek" || action === "search") {
      const channels = [...this.searchChannels.selectedOptions].map(o => Number(o.value));
      if (!channels.length) throw new Error("Select at least one intelligent search camera.");
      extra.channel = channels[0];
      extra.channels = channels;
    }
    const data = await this.api(action, extra);
    this.results.replaceChildren();
    this.el("h2", "Results", this.results);
    const items = action === "marks" ? data.marks : data.result;
    if (action === "events") {
      for (const event of items) {
        const row = this.el("div", undefined, this.results);
        this.el("span", event.time + " · " + event.type, row);
        const kind = this.el("select", undefined, row);
        for (const type of ["human", "vehicle", "face"]) this.el("option", type, kind).value = type;
        if (event.type.toLowerCase().includes("vehicle")) kind.value = "vehicle";
        if (event.image?.previewToken) {
          const img = this.el("img", undefined, row);
          img.alt = "Indexed event image";
          img.width = 160;
          this.button(row, "Show image", async () => {
            await this.loadImage(img, event.image.previewToken);
          });
          if (event.targetType) {
            this.button(row, "Search similar", async () => {
              this.selectCamera(selectedEntry, selectedChannel);
              this.imageToken = event.image.previewToken;
              this.imageRect = undefined;
              this.framePanel.hidden = true;
              this.imageSelection.textContent = "Indexed event image selected for AcuSearch.";
              await this.search("search");
            });
          }
        }
        this.button(row, "Select frame", () => this.captureEvent(event, kind.value, selectedEntry, selectedChannel));
      }
      if (!items.length) this.el("p", "No indexed events found.", this.results);
    } else if (action === "recordings") {
      this.recordingItems = items;
      for (const item of items) {
        const row = this.el("div", undefined, this.results);
        this.el("pre", JSON.stringify(item, null, 2), row);
        this.button(row, "Play recording", async () => {
          const r = await this.api("play", this.recordingRange(item, range));
          await this.watch(r, "playback");
        });
      }
    } else if (action === "plates") {
      const cards = this.el("div", undefined, this.results);
      cards.className = "cards";
      for (const item of items) {
        const card = this.el("article", undefined, cards);
        const plate = item.licensePlate || item.plateNo || "Unknown plate";
        const stamp = item.picTime || item.captureTime;
        this.el("h3", plate, card);
        this.el("p", stamp || "", card);
        const permissions = this.devices.find(d => d.id === selectedEntry)?.cameras
          .find(c => Number(c.id) === selectedChannel)?.permissions || [];
        if (stamp && !isNaN(Date.parse(stamp)) && permissions.includes("playback")) {
          this.button(card, "Play detection", () => this.reviewPlate(stamp, selectedEntry, selectedChannel));
        }
        if (permissions.includes("live")) {
          this.button(card, "View camera live", async () => {
            this.selectCamera(selectedEntry, selectedChannel);
            await this.watch(await this.api("live", {entry:selectedEntry, channel:selectedChannel}));
          });
        }
        if (item.snapshotToken) {
          const img = this.el("img", undefined, card);
          img.alt = "ANPR event";
          this.loadImage(img, item.snapshotToken, "snapshot");
        } else if (item.previewToken) {
          const img = this.el("img", undefined, card);
          img.alt = "ANPR event";
          this.loadImage(img, item.previewToken);
        }
        if (permissions.includes("mark")) {
          const label = this.field(card, "Review label");
          label.value = item.label || "";
          this.button(card, "Save mark", async () => {
            this.selectCamera(selectedEntry, selectedChannel);
            await this.api("mark", {plate, label:label.value});
            await this.search("plates");
          });
        } else if (item.label) this.el("p", "Review label: " + item.label, card);
        if (this._hass.user?.is_admin && permissions.includes("mark")) {
          const group = this.el("select", undefined, card);
          this.el("option", "NVR allowlist", group).value = "1";
          this.el("option", "NVR blocklist", group).value = "0";
          this.button(card, "Update NVR list", async () => {
            this.selectCamera(selectedEntry, selectedChannel);
            if (await this.updateNvrList(plate, Number(group.value))) await this.search("plates");
          });
        }
      }
      if (!items.length) this.el("p", "No plates found in this period.", this.results);
      this.button(this.results, "Show review marks", () => this.search("marks"));
    } else {
      if (action === "seek" || action === "search") {
        const cards = this.el("div", undefined, this.results);
        cards.className = "cards";
        const collect = value => {
          if (!value || typeof value !== "object") return;
          const token = value.image?.previewToken || value.previewToken;
          if (token && (value.imageUUID || value.picUrl === undefined && value.previewToken)) {
            const card = this.el("article", undefined, cards);
            this.el("p", [value.time, value.targetType, value.channelID].filter(Boolean).join(" · "), card);
            if (token) {
              const img = this.el("img", undefined, card);
              img.alt = "Search result";
              this.loadImage(img, token);
            }
            this.button(card, "Search similar", async () => {
              this.imageToken = token;
              this.imageRect = undefined;
              this.framePanel.hidden = true;
              this.imageSelection.textContent = "Image selected for AcuSearch.";
              await this.search("search");
            });
            return;
          }
          Object.values(value).forEach(collect);
        };
        collect(items);
      }
      const details = this.el("details", undefined, this.results);
      this.el("summary", "Device results", details);
      this.el("pre", JSON.stringify(items, null, 2), details);
    }
  }
  async loadImage(img, token, kind = "image") {
    try {
      const response = await this._hass.fetchWithAuth("/api/hikvision_next/explorer/" + kind + "/" + token);
      if (!response.ok) { img.remove(); return; }
      const url = URL.createObjectURL(await response.blob());
      img.onload = () => URL.revokeObjectURL(url);
      img.src = url;
    } catch (_) {}
  }
  async updateNvrList(plate, group) {
    if (!plate.trim()) throw new Error("Enter a plate number.");
    if (!window.confirm("Update the recorder-wide plate list? This can affect connected access-control rules.")) return false;
    await this.api("nvr_mark", {plate, group});
    return true;
  }
  async endWatch() {
    clearInterval(this.heartbeat);
    if (this.video) {
      this.video.onplaying = this.video.onpause = this.video.onended = null;
      this.video.pause();
    }
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    if (this.stopViewing) this.stopViewing.hidden = true;
    if (this.liveAfterPlayback) this.liveAfterPlayback.hidden = true;
    if (this.token) {
      const token = this.token;
      this.token = null;
      await this.playbackReports?.catch(() => {});
      await this.api("watch_end", {token}).catch(() => {});
    }
  }
  reportPlayback(token, playing) {
    this.playbackReports = (this.playbackReports || Promise.resolve()).catch(() => {}).then(() => {
      if (this.token !== token) return;
      return this.api("heartbeat", {token, playing});
    }).catch(() => {
      if (this.token === token) this.endWatch();
    });
  }
  async watch({url, token}, kind = "live") {
    await this.endWatch();
    this.viewCamera = {entry: this.entry.value, channel: Number(this.channel.value)};
    this.liveAfterPlayback.hidden = kind !== "playback";
    this.token = token;
    this.stopViewing.hidden = false;
    this.video.onplaying = () => this.reportPlayback(token, true);
    this.video.onpause = () => this.reportPlayback(token, false);
    this.heartbeat = setInterval(() => this.reportPlayback(token, !this.video.paused), 10000);
    this.video.onended = () => this.endWatch();
    if (this.hls) this.hls.destroy();
    if (!window.Hls) {
      try {
        await new Promise((resolve, reject) => {
          const script = document.createElement("script");
          script.src = "/hik-assistant-static/hls.light.min.js";
          script.onload = resolve; script.onerror = reject; document.head.append(script);
        });
      } catch (error) { await this.endWatch(); throw error; }
    }
    if (!window.Hls.isSupported()) {
      await this.endWatch();
      throw new Error("This browser does not support authenticated HLS playback.");
    }
    this.hls = new window.Hls({xhrSetup: async (xhr, target) => {
      const dest = new URL(target, location.href);
      if (dest.origin !== location.origin || !dest.pathname.startsWith("/api/hikvision_next/stream/")) {
        throw new Error("Unexpected stream URL");
      }
      const auth = this._hass.auth;
      if (auth.expired) await auth.refreshAccessToken();
      if (!xhr.readyState) xhr.open("GET", target, true);
      xhr.setRequestHeader("Authorization", "Bearer " + auth.accessToken);
    }});
    this.hls.on(window.Hls.Events.ERROR, (_, data) => {
      if (data.fatal) {
        this.status.textContent = "Stream unavailable or access revoked.";
        this.endWatch();
      }
    });
    this.hls.loadSource(url);
    this.hls.attachMedia(this.video);
    this.video.play().catch(() => {});
  }
  settings(main) {
    const section = this.el("section", undefined, main);
    this.el("h2", "Access and activity", section);
    const form = this.el("div", undefined, section);
    this.el("p", "Assigning any permission creates a user policy. Unlisted cameras are then denied for that user.", section);
    const editor = this.el("textarea", undefined, section);
    editor.rows = 10;
    this.button(section, "Load settings and activity", async () => {
      const data = await this.api("settings");
      editor.value = JSON.stringify(data.policy, null, 2);
      const users = await this._hass.callWS({type:"config/auth/list"});
      form.replaceChildren();
      const networks = this.field(form, "Local networks (CIDR, comma separated)");
      networks.value = (data.policy.local_networks || []).join(", ");
      const enforce = this.field(form, "Restrict native camera entities to the Hik Assistant panel", "checkbox");
      const retention = this.field(form, "Retained activity records", "number");
      retention.min = 1000; retention.max = 100000;
      retention.value = data.policy.audit_limit || 10000;
      retention.onchange = () => {
        const p = JSON.parse(editor.value);
        p.audit_limit = Number(retention.value);
        editor.value = JSON.stringify(p, null, 2);
      };
      enforce.checked = data.policy.enforce_panel_only ?? true;
      const setEnforcement = () => {
        const p = JSON.parse(editor.value);
        p.enforce_panel_only = enforce.checked;
        editor.value = JSON.stringify(p, null, 2);
      };
      enforce.onchange = setEnforcement;
      setEnforcement();
      this.el("p", "When enabled, native camera entities cannot stream or return snapshots. Use this panel for controlled access.", form);
      const user = this.el("select", undefined, form);
      const camera = this.el("select", undefined, form);
      for (const u of users) this.el("option", u.name || u.id, user).value = u.id;
      for (const c of data.cameras) this.el("option", c.name, camera).value = c.key;
      const checks = this.el("div", undefined, form);
      const render = () => {
        checks.replaceChildren();
        const policy = JSON.parse(editor.value);
        for (const scope of ["local", "remote"]) {
          this.el("h3", scope === "local" ? "Onsite" : "Remote", checks);
          for (const permission of ["live","playback","anpr","mark","acusearch","acuseek"]) {
            const label = this.el("label", permission, checks);
            const box = this.el("input", undefined, label);
            box.type = "checkbox";
            box.checked = (policy.users?.[user.value]?.[camera.value]?.[scope] || []).includes(permission);
            box.onchange = () => {
              const p = JSON.parse(editor.value);
              p.users ||= {};
              p.users[user.value] ||= {};
              p.users[user.value][camera.value] ||= {};
              const scopes = p.users[user.value][camera.value];
              const values = new Set(scopes[scope] || []);
              box.checked ? values.add(permission) : values.delete(permission);
              scopes[scope] = [...values];
              editor.value = JSON.stringify(p, null, 2);
            };
          }
        }
      };
      user.onchange = camera.onchange = render;
      networks.onchange = () => {
        const p = JSON.parse(editor.value);
        p.local_networks = networks.value.split(",").map(s => s.trim()).filter(Boolean);
        editor.value = JSON.stringify(p, null, 2);
      };
      render();
      this.activityCameras = data.cameras;
      this.renderActive(data.active);
      this.auditOffset = 0;
      await this.loadActivity();
      clearInterval(this.activityTimer);
      this.activityTimer = setInterval(async () => {
        if (!this.isConnected) return clearInterval(this.activityTimer);
        const update = await this.api("settings").catch(() => null);
        if (update) {
          this.activityCameras = update.cameras;
          this.renderActive(update.active);
          if (!this.auditOffset) await this.loadActivity().catch(() => {});
        }
      }, 10000);
    });
    this.button(section, "Save access policy", () => this.api("save_policy", {policy:JSON.parse(editor.value)}));
    this.el("h3", "Current viewers", section);
    this.activeViewers = this.el("div", "Load settings to view activity.", section);
    this.el("h3", "Activity history", section);
    this.auditQuery = this.field(section, "Filter activity");
    this.auditQuery.onchange = () => this.run(async () => { this.auditOffset = 0; await this.loadActivity(); });
    this.auditOffset = 0;
    this.button(section, "Previous page", async () => {
      this.auditOffset = Math.max(0, this.auditOffset - 100); await this.loadActivity();
    });
    this.button(section, "Next page", async () => {
      if (this.auditOffset + 100 < (this.auditTotal || 0)) this.auditOffset += 100;
      await this.loadActivity();
    });
    this.button(section, "Export retained activity", async () => {
      const data = await this.api("audit_export");
      const url = URL.createObjectURL(new Blob([JSON.stringify(data.audit, null, 2)], {type:"application/json"}));
      const link = this.el("a"); link.href = url; link.download = "hik-assistant-activity.json";
      link.click(); URL.revokeObjectURL(url);
    });
    this.auditSummary = this.el("p", "", section);
    const wrap = this.el("div", undefined, section); wrap.className = "table-wrap";
    this.auditTable = this.el("table", undefined, wrap);
  }
  cameraName(entry, channel) {
    return this.activityCameras?.find(c => c.key === `${entry}:${channel}`)?.name || `${entry} / ${channel}`;
  }
  renderActive(active) {
    this.activeViewers.replaceChildren();
    if (!active.length) this.el("p", "No active viewing sessions.", this.activeViewers);
    for (const s of active) this.el("p", [s.user, this.cameraName(s.entry, s.channel),
      s.playing ? "Playing" : "Paused or loading", s.started, s.viewing].join(" · "), this.activeViewers);
  }
  async loadActivity() {
    const data = await this.api("audit_page", {offset:this.auditOffset, limit:100, query:this.auditQuery.value});
    this.auditTotal = data.total;
    this.auditSummary.textContent = data.total ? `${this.auditOffset + 1}–${this.auditOffset + data.records.length} of ${data.total}` : "No matching activity.";
    this.auditTable.replaceChildren();
    const head = this.el("tr", undefined, this.el("thead", undefined, this.auditTable));
    for (const title of ["Time", "User", "Camera", "Action", "Details"]) this.el("th", title, head);
    const body = this.el("tbody", undefined, this.auditTable);
    for (const r of data.records) {
      const row = this.el("tr", undefined, body);
      for (const value of [r.time, r.name || r.user, this.cameraName(r.entry, r.channel), r.action, r.detail])
        this.el("td", value || "", row);
    }
  }
  disconnectedCallback() {
    if (this.onLocationChanged) {
      window.removeEventListener("location-changed", this.onLocationChanged);
      window.removeEventListener("popstate", this.onLocationChanged);
    }
    if (this.unsubscribe) this.unsubscribe();
    if (this.unsubscribePlates) this.unsubscribePlates();
    clearInterval(this.activityTimer);
    this.endWatch();
    if (this.hls) this.hls.destroy();
    if (this.video) this.video.pause();
  }
}
customElements.define("hik-assistant-panel", HikAssistantPanel);
