/* Authenticated Lovelace preview for Hik Assistant cameras. */
// Share only in-flight requests. Permissions are checked again on every refresh.
const hikAssistantDeviceRequests = new WeakMap();
const hikAssistantCameraRequests = new WeakMap();
function resolveHikAssistantCamera(hass, entity) {
  const connection = hass.connection || hass;
  let requests = hikAssistantCameraRequests.get(connection);
  if (!requests) {
    requests = new Map();
    hikAssistantCameraRequests.set(connection, requests);
  }
  const key = JSON.stringify([hass.user?.id || "", entity]);
  if (!requests.has(key)) {
    const request = hass.fetchWithAuth("/api/hik_assistant/explorer", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({action:"resolve_camera", entity_id:entity})
    }).then(async response => {
      if (!response.ok) throw new Error("Camera request failed");
      return response.json();
    }).finally(() => requests.delete(key));
    requests.set(key, request);
  }
  return requests.get(key);
}
function requestHikAssistantDevices(hass) {
  const connection = hass.connection || hass;
  const user = hass.user?.id || "";
  let requests = hikAssistantDeviceRequests.get(connection);
  if (!requests) {
    requests = new Map();
    hikAssistantDeviceRequests.set(connection, requests);
  }
  if (!requests.has(user)) {
    const request = hass.fetchWithAuth("/api/hik_assistant/explorer", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({action:"devices"})
    }).then(async response => {
      if (!response.ok) throw new Error("Camera request failed");
      return response.json();
    }).finally(() => requests.delete(user));
    requests.set(user, request);
  }
  return requests.get(user);
}
class HikAssistantCameraCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.shadowRoot.innerHTML = `
      <style>
        :host { display:block; min-width:0 }
        ha-card { overflow:hidden; display:block; border-radius:var(--ha-card-border-radius,14px) }
        button { display:block; width:100%; padding:0; border:0; background:#171717;
          color:white; cursor:pointer; text-align:left; font:inherit }
        button:focus-visible { outline:2px solid var(--primary-color); outline-offset:-2px }
        .frame { touch-action:pan-y; overflow:hidden; position:relative; aspect-ratio:16/9; display:grid; place-items:center; background:#18212a }
        img,video { width:100%; height:100%; position:absolute; inset:0; object-fit:cover }
        ha-camera-stream, hik-assistant-realtime { position:absolute; inset:0; width:100%; height:100%; pointer-events:none }
        .frame.zoomed { touch-action:none; cursor:grab; user-select:none; -webkit-user-select:none }
        .frame.zoomed:active { cursor:grabbing }
        .frame.zoomed > :is(img,video) { pointer-events:none }
        .frame.zoomed > :is(img,video,ha-camera-stream,hik-assistant-realtime) {
          transform-origin:0 0; transform:translate(var(--zx),var(--zy)) scale(var(--zoom)) }
        .transport { position:absolute; top:8px; left:8px; z-index:2; background:#111c;
          color:white; border-radius:12px; padding:3px 8px; font-size:11px; pointer-events:none }
        [hidden] { display:none !important }
        .caption { padding:12px 16px; font-weight:500 }
        :host([compact]) button { position:relative }
        :host([compact]) .caption { position:absolute; bottom:0; left:0; right:0; padding:12px 6px 4px;
          background:linear-gradient(transparent,#000b); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
          font-size:clamp(10px, 2vw, 14px); pointer-events:none }
        :host([compact]) .transport { top:3px; left:3px; font-size:9px; padding:2px 4px }
        .message { padding:12px; text-align:center }
      </style>
      <ha-card>
        <button type="button" disabled>
          <div class="frame"><img alt="" hidden><video playsinline muted hidden></video><span class="transport" hidden></span><span class="message">Loading camera…</span></div>
          <div class="caption"></div>
        </button>
      </ha-card>`;
    this.button = this.shadowRoot.querySelector("button");
    this.image = this.shadowRoot.querySelector("img");
    this.video = this.shadowRoot.querySelector("video");
    this.video.muted = true;
    this.message = this.shadowRoot.querySelector(".message");
    this.transport = this.shadowRoot.querySelector(".transport");
    this.caption = this.shadowRoot.querySelector(".caption");
    const frame = this.shadowRoot.querySelector(".frame");
    let scale = 1, x = 0, y = 0;
    this.resetCardZoom = () => {
      scale = 1;
      x = y = 0;
      frame.classList.remove("zoomed");
      this.cancelVideoGesture?.();
    };
    import("/hik-assistant-static/video-touch.js?v=334").then(({bindVideoTouch}) => {
      this.cancelVideoGesture = bindVideoTouch(frame, () => scale > 1, (factor, cx, cy, dx, dy) => {
        const next = Math.min(8, Math.max(1, scale * factor));
        x = Math.min(0, Math.max(frame.clientWidth*(1-next), cx+(x-cx)*next/scale+dx));
        y = Math.min(0, Math.max(frame.clientHeight*(1-next), cy+(y-cy)*next/scale+dy));
        scale = next;
        frame.style.setProperty("--zoom", scale);
        frame.style.setProperty("--zx", x+"px");
        frame.style.setProperty("--zy", y+"px");
        frame.classList.toggle("zoomed", scale > 1);
      }, () => { if (scale <= 1.01) this.resetCardZoom(); });
    }).catch(() => {});
    this.button.onclick = () => {
      if (scale > 1) { this.resetCardZoom(); return; }
      if (!this.camera) return;
      if (this.onOpen) { this.onOpen(this.camera); return; }
      const query = new URLSearchParams({view:"live", entry:this.camera.entry, channel:this.camera.channel});
      history.pushState(null, "", "/hik-assistant?" + query);
      window.dispatchEvent(new CustomEvent("location-changed", {detail:{replace:false}}));
    };
  }
  static getStubConfig() { return {entity: ""}; }
  static getConfigElement() { return document.createElement("hik-assistant-camera-editor"); }
  setConfig(config) {
    if (config.entity && !config.entity.startsWith("camera."))
      throw new Error("Select a Hik Assistant camera entity.");
    const previous = this.config;
    this.config = config;
    this.caption.hidden = config.show_title === false;
    if (previous && this.camera && ["entry","channel","entity","quality","mode"].every(key => previous[key] === config[key])) {
      this.caption.textContent = config.name || this.camera.name;
      this.button.setAttribute("aria-label", "Open live view for " + this.caption.textContent);
      this.transport.hidden = !this.hasPlayed || config.show_status === false;
      if (this.hls) this.showHlsStatus(this.hls.latency);
      return;
    }
    this.clearPreview();
    this.caption.textContent = config.name || "Hik Assistant camera";
    if (!config.entity && !config.entry) this.message.textContent = "Select a camera in card settings";
    this.scheduleRefresh();
  }
  set hass(hass) {
    const changed = this.userId !== hass.user?.id;
    this._hass = hass;
    this.userId = hass.user?.id;
    const state = hass.states[this.nativeEntity];
    if (this.nativePlayer && this.nativePlayer.stateObj !== state) this.nativePlayer.stateObj = state;
    if (changed) { this.clearPreview(); this.scheduleRefresh(); }
  }
  connectedCallback() {
    this.visible = !window.IntersectionObserver;
    if (window.IntersectionObserver) {
      this.observer = new IntersectionObserver(entries => {
        this.visible = entries.some(entry => entry.isIntersecting);
        if (this.visible) this.scheduleRefresh(); else this.stopLive();
      });
      this.observer.observe(this);
    }
    this.scheduleRefresh();
    clearInterval(this.timer);
    this.timer = setInterval(() => {
      if (this.visible && (!this.token || this.config?.mode === "preview")) this.scheduleRefresh();
    }, 60000);
  }
  scheduleRefresh() {
    if (this.refreshScheduled) return;
    this.refreshScheduled = true;
    queueMicrotask(() => {
      this.refreshScheduled = false;
      if (this.isConnected && this.visible) this.refresh();
    });
  }
  disconnectedCallback() {
    this.observer?.disconnect();
    this.stopLive();
    clearInterval(this.timer);
    this.generation = (this.generation || 0) + 1;
    this.clearPreview();
  }
  clearPreview() {
    this.resetCardZoom?.();
    this.stopLive();
    this.camera = null;
    this.button.disabled = true;
    this.image.hidden = true;
    this.image.removeAttribute("src");
    if (this.imageUrl) URL.revokeObjectURL(this.imageUrl);
    this.imageUrl = null;
    this.message.hidden = false;
    this.message.textContent = "Loading camera…";
    this.generation = (this.generation || 0) + 1;
  }
  async refresh() {
    if (!this.isConnected || !this._hass || (!this.config?.entity && !this.config?.entry)) return;
    const generation = ++this.generation;
    const config = this.config;
    try {
      let camera = {entry:config.entry, channel:Number(config.channel), name:config.name || "Camera"};
      if (config.entity) {
        camera = await resolveHikAssistantCamera(this._hass, config.entity);
      } else {
        const available = await requestHikAssistantDevices(this._hass);
        const device = available.devices.find(item => item.id === camera.entry);
        const selected = device?.cameras.find(item => item.id === camera.channel);
        if (!selected?.permissions.includes("live")) throw new Error();
        camera.name = selected.name;
      }
      if (generation !== this.generation || !this.isConnected) return;
      this.camera = camera;
      this.caption.textContent = this.config.name || camera.name;
      this.button.disabled = false;
      this.button.setAttribute("aria-label", "Open live view for " + this.caption.textContent);
      if (config.mode !== "preview") {
        if (this.visible) await this.startLive(camera);
        return;
      }
      const response = await this._hass.fetchWithAuth(
        `/api/hik_assistant/explorer/preview/${encodeURIComponent(camera.entry)}/${camera.channel}`);
      if (!response.ok) throw new Error();
      const blob = await response.blob();
      if (generation !== this.generation || !this.isConnected) return;
      if (this.imageUrl) URL.revokeObjectURL(this.imageUrl);
      this.imageUrl = URL.createObjectURL(blob);
      this.image.src = this.imageUrl;
      this.image.hidden = false;
      this.message.hidden = true;
      this.camera = camera;
      this.button.disabled = false;
      this.caption.textContent = this.config.name || camera.name;
      this.button.setAttribute("aria-label", "Open live view for " + this.caption.textContent);
    } catch (_) {
      if (generation !== this.generation) return;
      this.clearPreview();
      this.caption.textContent = config.name || "Hik Assistant camera";
      this.message.textContent = "Preview unavailable or access denied";
    }
  }
  async request(action, extra = {}) {
    const response = await this._hass.fetchWithAuth("/api/hik_assistant/explorer", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({action, ...extra})
    });
    if (!response.ok) throw new Error("Camera request failed");
    return response.json();
  }
  stopLive() {
    this.liveRequest = null;
    clearInterval(this.liveHeartbeat);
    clearInterval(this.progressTimer);
    clearTimeout(this.liveRetry);
    this.progress = null;
    this.lastCatchUp = 0;
    this.hasPlayed = false;
    if (this.transport) this.transport.hidden = true;
    clearTimeout(this.nativeTimeout);
    if (this.nativePlayer) {
      this.nativePlayer.remove();
      this.nativePlayer = null;
      this.nativeEntity = null;
    }
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    if (this.video) {
      this.video.onplaying = this.video.onpause = this.video.onwaiting = null;
      this.video.pause();
      this.video.removeAttribute("src");
      this.video.load();
      this.video.hidden = true;
    }
    if (this.token) {
      const token = this.token;
      this.token = null;
      this.request("watch_end", {token}).catch(() => {});
    }
  }
  showHlsStatus(latency) {
    if (!this.transport) return;
    this.transport.textContent = "● HLS" + (this.config?.show_delay !== false && Number.isFinite(latency)
      ? " · ~" + Math.max(0, latency.toFixed(2)) + "s behind stream edge" : "");
  }
  checkLiveProgress(token, camera) {
    if (this.token !== token || !this.visible || !this.isConnected) return;
    const video = this.nativePlayer ? this.nativePlayer.videoElement : this.video;
    if (!video || !this.hasPlayed || video.seeking || document.hidden) {
      this.progress = null;
      return;
    }
    if (this.hls && !video.paused) {
      const latency = this.hls.latency;
      const target = this.hls.targetLatency;
      const sync = this.hls.liveSyncPosition;
      if (Number.isFinite(latency) && Number.isFinite(target) && Number.isFinite(sync) &&
          latency > Math.max(6, target + 3) && sync > video.currentTime + 2 &&
          Date.now() - (this.lastCatchUp || 0) >= 10000) {
        for (let i = 0; i < (video.seekable?.length || 0); i++) {
          if (sync >= video.seekable.start(i) && sync < video.seekable.end(i)) {
            video.currentTime = sync;
            this.lastCatchUp = Date.now();
            break;
          }
        }
      }
      this.showHlsStatus(this.liveMedia?.liveDelay(this.hls, video) ?? latency);
    }
    const time = video.currentTime;
    const quality = video.getVideoPlaybackQuality?.();
    const frames = quality?.totalVideoFrames > 0
      ? quality.totalVideoFrames - (quality.droppedVideoFrames || 0) : undefined;
    const previous = this.progress;
    if (!previous || !video.paused && time > previous.time + 0.05 &&
        (frames === undefined || previous.frames === undefined || frames > previous.frames)) {
      this.progress = {time, frames, stalled:0};
      return;
    }
    this.progress = {time, frames, stalled:previous.stalled + 1};
    if (this.progress.stalled < 3) return;
    this.stopLive();
    this.message.hidden = false;
    this.message.textContent = "Live video stalled. Reconnecting…";
    this.liveRetry = setTimeout(() => this.startLive(camera), 15000);
  }
  async startNative(camera, request) {
    if ((!customElements.get("hik-assistant-realtime") && !window.loadCardHelpers) ||
        !this._hass?.connection || !window.RTCPeerConnection) return false;
    let token;
    try {
      const preparePlayer = async () => {
        if (customElements.get("hik-assistant-realtime") || customElements.get("ha-camera-stream")) return;
        const helpers = await window.loadCardHelpers();
        helpers.createCardElement({type:"picture-entity", entity:"camera.placeholder", camera_view:"live"});
        let timer;
        try {
          await Promise.race([customElements.whenDefined("ha-camera-stream"),
            new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("Player unavailable")), 5000); })]);
        } finally { clearTimeout(timer); }
      };
      // Start the authenticated session while Home Assistant loads its player.
      const opening = this.request("native_live", {entry:camera.entry, channel:camera.channel,
        quality:this.config?.quality || "auto", purpose:"Dashboard live view"});
      // The built-in player negotiates directly and recovers on signalling errors.
      const capabilities = opening.then(session => customElements.get("hik-assistant-realtime")
        ? {frontend_stream_types:["web_rtc"]} : this._hass.connection.sendMessagePromise({
          type:"camera/capabilities", entity_id:session.entity_id}));
      const [playerReady, opened, capabilityResult] = await Promise.allSettled([preparePlayer(), opening, capabilities]);
      if (opened.status === "rejected") throw opened.reason;
      const session = opened.value;
      token = session.token;
      if (playerReady.status === "rejected") throw playerReady.reason;
      if (this.liveRequest !== request || !this.visible) {
        await this.request("watch_end", {token}).catch(() => {});
        return false;
      }
      if (capabilityResult.status === "rejected") throw capabilityResult.reason;
      const caps = capabilityResult.value;
      if (this.liveRequest !== request || !this.visible || !this._hass.states[session.entity_id]
          || !caps.frontend_stream_types?.includes("web_rtc")) {
        await this.request("watch_end", {token}).catch(() => {});
        return false;
      }
      this.token = token;
      this.streamQuality = session.quality;
      this.nativeEntity = session.entity_id;
      const realtime = customElements.get("hik-assistant-realtime");
      const player = document.createElement(realtime ? "hik-assistant-realtime" : "ha-camera-stream");
      this.nativePlayer = player;
      player.stateObj = this._hass.states[session.entity_id];
      player.muted = true;
      player.fitMode = "cover";
      player.aspectRatio = 16 / 9;
      const fallback = () => {
        if (this.token !== token || this.hasPlayed) return;
        this.stopLive();
        if (this.visible && this.isConnected) this.startLive(camera, true);
      };
      player.addEventListener("camera-stream-status-changed", event => {
        if (this.token !== token) return;
        const status = event.detail;
        if (status.type === "web_rtc" && !status.connecting && !status.disconnected) {
          if (this.hasPlayed) return;
          this.hasPlayed = true;
          if (this.transport) {
            this.transport.textContent = "● WebRTC" + (this.streamQuality ? " · " + (this.streamQuality === "sub" ? "SD" : "HD") : "");
            this.transport.hidden = this.config?.show_status === false;
          }
          clearTimeout(this.nativeTimeout);
          this.message.hidden = true;
          this.progressTimer = setInterval(() => this.checkLiveProgress(token, camera), 5000);
          this.liveHeartbeat = setInterval(() => {
            this.request("heartbeat", {token, playing:true}).catch(() => {
              if (this.token !== token) return;
              this.stopLive();
              this.message.hidden = false;
              this.message.textContent = "Live access unavailable";
            });
          }, 10000);
          this.request("heartbeat", {token, playing:true}).catch(() => {});
        } else if (status.disconnected || status.unavailable) {
          this.hasPlayed = false;
          fallback();
        }
      });
      this.nativeTimeout = setTimeout(fallback, 2500);
      this.shadowRoot.querySelector(".frame").append(player);
      if (realtime) player.start(this._hass, session.entity_id);
      return true;
    } catch (_) {
      if (token && this.token !== token) await this.request("watch_end", {token}).catch(() => {});
      if (this.token === token && token) this.stopLive();
      return false;
    }
  }
  async startLive(camera, forceHls = false) {
    if (this.token || this.liveRequest || !this.visible) return;
    const request = Symbol();
    this.liveRequest = request;
    this.message.hidden = false;
    this.message.textContent = "Connecting to live video…";
    let token;
    try {
      if (!forceHls && await this.startNative(camera, request)) return;
      if (this.liveRequest !== request || !this.visible) return;
      const stream = await this.request("live", {entry:camera.entry, channel:camera.channel,
        compatible:"auto", quality:this.config?.quality || "auto", lowLatency:true, earlyParts:true, purpose:"Dashboard live view"});
      token = stream.token;
      this.streamQuality = stream.quality;
      if (this.liveRequest !== request || !this.isConnected || !this.visible) {
        await this.request("watch_end", {token}).catch(() => {});
        return;
      }
      this.token = token;
      this.liveMedia ??= await import("/hik-assistant-static/media-loader.js");
      await this.liveMedia.loadHls();
      if (this.liveRequest !== request || !this.visible) return;
      if (!window.Hls?.isSupported()) throw new Error("HLS unavailable");
      const fail = () => {
        if (this.token !== token) return;
        this.stopLive();
        this.message.hidden = false;
        this.message.textContent = "Live video unavailable. Retrying…";
        this.showFallbackPreview(camera);
        if (this.isConnected && this.visible) this.liveRetry = setTimeout(() => this.startLive(camera), 15000);
      };
      this.video.onplaying = () => {
        this.hasPlayed = true;
        if (this.transport) { this.transport.textContent = "● HLS"; this.transport.hidden = this.config?.show_status === false; }
        clearTimeout(this.liveRetry);
        this.message.hidden = true;
        this.video.hidden = false;
      };
      this.progressTimer = setInterval(() => this.checkLiveProgress(token, camera), 5000);
      this.video.onpause = () => this.request("heartbeat", {token, playing:false}).catch(() => {});
      this.liveHeartbeat = setInterval(() => {
        this.request("heartbeat", {token, playing:!this.video.paused}).catch(fail);
      }, 10000);
      this.video.hidden = false;
      const playlist = () => {
        if (this.token !== token) return;
        this.hls?.destroy();
        this.hls = new window.Hls({
          lowLatencyMode: true,
          maxLiveSyncPlaybackRate: 1.1,
          // A segment count can mean very different delays on two recorders.
          liveSyncDuration: 2,
          maxBufferLength: 12,
          maxMaxBufferLength: 20,
          backBufferLength: 10,
          manifestLoadPolicy: {default: {...window.Hls.DefaultConfig.manifestLoadPolicy.default,
            maxTimeToFirstByteMs:120000, maxLoadTimeMs:120000}},
          playlistLoadPolicy: {default: {...window.Hls.DefaultConfig.playlistLoadPolicy.default,
            maxTimeToFirstByteMs:120000, maxLoadTimeMs:120000}},
          xhrSetup: async (xhr, target) => {
          const dest = new URL(target, location.href);
          if (dest.origin !== location.origin || !dest.pathname.startsWith("/api/hik_assistant/stream/"))
            throw new Error("Unexpected stream URL");
          const auth = this._hass.auth;
          if (auth.expired) await auth.refreshAccessToken();
          if (!xhr.readyState) xhr.open("GET", target, true);
          xhr.setRequestHeader("Authorization", "Bearer " + auth.accessToken);
        }});
        this.liveMedia.followLiveEdge(this.hls, this.video);
        this.hls.on(window.Hls.Events.ERROR, (_, data) => { if (data.fatal) fail(); });
        this.hls.on(window.Hls.Events.MANIFEST_PARSED, () => this.video.play().catch(() => {}));
        this.hls.loadSource(stream.url);
        this.hls.attachMedia(this.video);
        this.video.play().catch(() => {});
      };
      if (stream.earlyParts && (window.MediaSource || window.ManagedMediaSource) && this.liveMedia.playParts) {
        this.hls = this.liveMedia.playParts(this._hass, this.video, stream.url, 0, playlist, true);
      } else playlist();
      this.liveRetry = setTimeout(() => { if (this.video.paused || !this.video.videoWidth) fail(); }, 12000);
    } catch (_) {
      if (this.liveRequest !== request) return;
      this.stopLive();
      this.message.hidden = false;
      this.message.textContent = "Live video unavailable. Retrying…";
      this.showFallbackPreview(camera);
      if (this.isConnected && this.visible) this.liveRetry = setTimeout(() => this.startLive(camera), 15000);
    } finally {
      if (this.liveRequest === request) this.liveRequest = null;
    }
  }
  async showFallbackPreview(camera) {
    try {
      const response = await this._hass.fetchWithAuth(
        `/api/hik_assistant/explorer/preview/${encodeURIComponent(camera.entry)}/${camera.channel}`);
      if (!response.ok) return;
      const blob = await response.blob();
      if (!this.isConnected || !this.visible || this.camera !== camera || this.hasPlayed) return;
      if (this.imageUrl) URL.revokeObjectURL(this.imageUrl);
      this.imageUrl = URL.createObjectURL(blob);
      this.image.src = this.imageUrl; this.image.hidden = false;
      this.message.hidden = false; this.message.textContent = "Preview · Live video reconnecting…";
    } catch (_) { /* Keep the retry message visible. */ }
  }
  getCardSize() { return 3; }
}
class HikAssistantCameraEditor extends HTMLElement {
  update(changes) {
    this.config = {...this.config, ...changes};
    this.dispatchEvent(new CustomEvent("config-changed", {
      detail:{config:this.config}, bubbles:true, composed:true
    }));
    this.render();
  }
  setConfig(config) { this.config = config; this.render(); }
  set hass(hass) {
    this._hass = hass;
    if (this.userId !== hass.user?.id) {
      this.userId = hass.user?.id;
      this.devices = undefined;
      this.select?.replaceChildren();
      this.load();
    }
  }
  async load() {
    try {
      const response = await this._hass.fetchWithAuth("/api/hik_assistant/explorer", {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({action:"devices"})
      });
      if (!response.ok) throw new Error();
      this.devices = (await response.json()).devices;
    } catch (_) { this.devices = []; }
    this.render();
  }
  render() {
    if (!this.config) return;
    if (!this.select) {
      this.select = document.createElement("select");
      this.select.setAttribute("aria-label", "Hik Assistant camera");
      this.select.style.cssText = "box-sizing:border-box;width:100%;min-height:44px;padding:10px 12px;margin:4px 0;" +
        "font:inherit;color:var(--primary-text-color);background:var(--card-background-color);" +
        "border:1px solid var(--divider-color,#8886);border-radius:8px";
      this.select.addEventListener("change", () => {
        const selected = this.options?.find(o => o.key === this.select.value);
        if (!selected) return;
        this.update({entity:undefined, entry:selected.entry, channel:selected.channel, name:""});
      });
      this.append(this.select);
      this.mode = document.createElement("select");
      this.mode.setAttribute("aria-label", "Camera display mode");
      this.mode.style.cssText = this.select.style.cssText;
      this.mode.add(new Option("Live video", "live"));
      this.mode.add(new Option("Hourly preview", "preview"));
      this.mode.addEventListener("change", () => {
        this.update({mode:this.mode.value});
      });
      this.append(this.mode);
      this.quality = document.createElement("select");
      this.quality.setAttribute("aria-label", "Live video quality");
      this.quality.style.cssText = this.select.style.cssText;
      this.quality.add(new Option("SD · Sub stream", "sub"));
      this.quality.add(new Option("HD · Main stream", "main"));
      this.quality.addEventListener("change", () => {
        this.update({quality:this.quality.value});
      });
      this.append(this.quality);
      const heading = document.createElement("strong");
      heading.textContent = "Appearance";
      heading.style.cssText = "display:block;margin:16px 0 4px;color:var(--primary-text-color)";
      this.append(heading);
      const field = (title, type) => {
        const label = document.createElement("label");
        label.style.cssText = "display:flex;align-items:center;gap:10px;min-height:44px;color:var(--primary-text-color)";
        const input = document.createElement("input");
        input.type = type;
        input.style.cssText = "width:20px;height:20px;accent-color:var(--primary-color)";
        label.append(input, title);
        this.append(label);
        return input;
      };
      this.showTitle = field("Show title", "checkbox");
      this.showTitle.onchange = () => this.update({show_title:this.showTitle.checked});
      this.customName = field("Card title", "text");
      this.customName.parentElement.style.flexDirection = "row-reverse";
      this.customName.style.cssText = this.select.style.cssText + ";flex:1;min-width:0";
      this.customName.placeholder = "Use camera name";
      this.customName.onchange = () => this.update({name:this.customName.value.trim()});
      this.showStatus = field("Show stream badge", "checkbox");
      this.showStatus.onchange = () => this.update({show_status:this.showStatus.checked});
      this.showDelay = field("Show HLS delay estimate", "checkbox");
      this.showDelay.onchange = () => this.update({show_delay:this.showDelay.checked});
    }
    this.showTitle.checked = this.config.show_title !== false;
    this.customName.disabled = !this.showTitle.checked;
    if (document.activeElement !== this.customName) this.customName.value = this.config.name || "";
    this.showStatus.checked = this.config.show_status !== false;
    this.showStatus.disabled = this.config.mode === "preview";
    this.showDelay.checked = this.config.show_delay !== false;
    this.showDelay.disabled = !this.showStatus.checked || this.showStatus.disabled;
    for (const input of [this.customName,this.showStatus,this.showDelay])
      input.parentElement.style.opacity = input.disabled ? "0.55" : "1";
    this.quality.disabled = this.showStatus.disabled;
    this.mode.value = this.config.mode === "preview" ? "preview" : "live";
    this.quality.value = this.config.quality === "main" ? "main" : "sub";
    if (!this.devices) return;
    this.options = this.devices.flatMap(d => d.cameras.filter(c => c.permissions.includes("live"))
      .map(c => ({key:d.id + ":" + c.id, entry:d.id, channel:c.id, name:d.name + " · " + c.name})));
    this.select.replaceChildren(new Option("Select a camera", ""));
    for (const option of this.options) this.select.add(new Option(option.name, option.key));
    this.select.value = this.config.entry ? this.config.entry + ":" + this.config.channel : "";
  }
}
if (!customElements.get("hik-assistant-camera"))
  customElements.define("hik-assistant-camera", HikAssistantCameraCard);
if (!customElements.get("hik-assistant-camera-editor"))
  customElements.define("hik-assistant-camera-editor", HikAssistantCameraEditor);
window.customCards = window.customCards || [];
window.customCards.push({type:"hik-assistant-camera", name:"Hik Assistant Camera",
  description:"Permission-checked live camera video or an hourly preview."});
