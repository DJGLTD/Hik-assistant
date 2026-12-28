/* Hik Assistant panel. All device and user text is inserted as text content. */
class HikAssistantPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.initialized = false;
  }
  set hass(value) {
    const previousUser = this._hass?.user?.id;
    if (previousUser && previousUser !== value?.user?.id) {
      this.mediaDialog?.close();
      this.clearEventWarmup();
      this.dropFastHd();
      if (this.fastHd) this.fastHd.checked = false;
    }
    this._hass = value;
    const state = value?.states[this.nativeEntity];
    if (this.nativePlayer && this.nativePlayer.stateObj !== state) this.nativePlayer.stateObj = state;
    if (this.multiCards?.length) {
      if (previousUser !== value?.user?.id) {
        cancelAnimationFrame(this.cardUpdateFrame);
        this.cardUpdateFrame = 0;
        for (const card of this.multiCards) card.hass = value;
      } else if (!this.cardUpdateFrame) {
        // Home Assistant can deliver several state changes in one frame.
        this.cardUpdateFrame = requestAnimationFrame(() => {
          this.cardUpdateFrame = 0;
          for (const card of this.multiCards || []) card.hass = this._hass;
        });
      }
    }
    if (!this.initialized && value) {
      this.initialized = true;
      this.init();
    }
  }
  async api(action, extra = {}, signal) {
    // Fetch the player library while the recorder is preparing the stream.
    if (action === "live" || action === "play") this.warmHls().catch(() => {});
    const prefetch = signal && signal === this.warmController?.signal;
    const response = await this._hass.fetchWithAuth("/api/hik_assistant/explorer", {
      method: "POST", signal, priority:prefetch ? "low" : "auto",
      headers: {"Content-Type": "application/json", ...(prefetch ? {"X-Hik-Prefetch":"1"} : {})},
      body: JSON.stringify({
      ...(action === "play" && extra.eventTime && (window.MediaSource || window.ManagedMediaSource)
        ? {continuous:true} : {}),
      action, entry: this.entry?.value, channel: Number(this.channel?.value), purpose: this.purpose?.value || "",
      compatible: action === "live" ? (this.compatible?.checked ? true : "auto") :
        (this.compatible?.checked || this.playbackNeedsCompatibility || false),
      ...(action === "live" || action === "play" ? {lowLatency:true} : {}), ...extra
      })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Object.assign(new Error(data.error || `Request failed (HTTP ${response.status}).`), {status:response.status});
    return data;
  }
  warmHls() {
    if (window.Hls && this.liveMedia) return Promise.resolve(window.Hls);
    if (!this.hlsReady) {
      this.hlsReady = import("/hik-assistant-static/media-loader.js")
        .then(media => { this.liveMedia = media; return media.loadHls(); })
        .catch(error => { this.hlsReady = null; throw error; });
    }
    return this.hlsReady;
  }
  el(tag, text, parent) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (parent) parent.append(node);
    return node;
  }
  button(parent, title, fn) {
    const b = this.el("button", title, parent);
    b.onclick = async () => {
      if (b.getAttribute("aria-busy") === "true") return;
      b.setAttribute("aria-busy", "true");
      try { await this.run(fn); } finally { b.removeAttribute("aria-busy"); }
    };
    if (parent === this.toolbar || parent?.className === "split-actions") this.setButtonIcon(b, title);
    return b;
  }
  setButtonIcon(button, title) {
    button.replaceChildren();
    button.title = title;
    button.setAttribute("aria-label", title);
    this.icon(title, button);
    this.el("span", title, button);
  }
  icon(title, parent) {
    const paths = {
      Links:"M10 13a5 5 0 0 0 7 0l3-3a5 5 0 1 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 1 0 7 7l2-2",
      Shield:"M12 3 4 6v6c0 5 5 8 8 10 3-2 8-5 8-10V6z M9 12l2 2 4-4",
      Gallery:"M3 4h18v16H3z M3 16l6-6 5 5 3-3 4 4 M16 8h.01",
      Talk:"M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0z M5 10v1a7 7 0 0 0 14 0v-1 M12 18v4",
      "Home":"M3 10.5 12 3l9 7.5 M5 9v12h5v-7h4v7h5V9",
      Play:"M8 5l11 7-11 7z", Pause:"M8 5v14M16 5v14",
      "Back 10 seconds":"M4 9a9 9 0 1 1 1 9 M4 3v6h6",
      "Forward 10 seconds":"M20 9a9 9 0 1 0-1 9 M20 3v6h-6",
      "Stop viewing":"M6 6h12v12H6z",
      List:"M3 5h2m4 0h12M3 12h2m4 0h12M3 19h2m4 0h12",
      Expand:"M6 9l6 6 6-6",
      Alert:"M5 17h14l-2-3V9a5 5 0 0 0-10 0v5z M10 20q2 2 4 0 M12 2v2",
      "Digital zoom":"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6M7 10h6M10 7v6",
      "Record video":"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0",
      "Stop recording":"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M8 8h8v8H8z",
      Unmute:"M3 9h4l5-4v14l-5-4H3z M16 8a6 6 0 0 1 0 8 M19 5a10 10 0 0 1 0 14",
      Mute:"M3 9h4l5-4v14l-5-4H3z M16 9l5 6 M21 9l-5 6",
      "No audio":"M3 9h4l5-4v14l-5-4H3z M16 9l5 6 M21 9l-5 6",
      SD:"M3 6h18v12H3z M7 14l3-4 3 4 M8 13h4 M15 10h2v4h-2z",
      HD:"M3 6h18v12H3z M7 10v4 M11 10v4 M7 12h4 M15 10h2v4h-2z",
      Rotate:"M7 3h8v14H7z M17 7a6 6 0 0 1 4 6 M18 10l3 3 2-3 M3 17a6 6 0 0 0 4 4",
      Fullscreen:"M4 9V4h5 M15 4h5v5 M20 15v5h-5 M9 20H4v-5",
      Snapshot:"M3 7h4l2-3h6l2 3h4v13H3z M16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0",
      Playback:"M3 12a9 9 0 1 1 3 7 M3 6v6h6 M12 7v5l4 3",
      "Live view":"M4 9a12 12 0 0 1 16 0 M7 12a7 7 0 0 1 10 0 M10 15a3 3 0 0 1 4 0 M12 19h.01",
      PTZ:"M12 3v18 M3 12h18 M9 6l3-3 3 3 M9 18l3 3 3-3 M6 9l-3 3 3 3 M18 9l3 3-3 3",
      Grid:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
      Cameras:"M3 8h13v10H3z M16 11l5-3v10l-5-3z",
      Settings:"M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M19 5l-2 2 M7 17l-2 2",
      "Smart Search":"M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0 M14 14l7 7",
      "Single view":"M4 9V4h5 M15 4h5v5 M20 15v5h-5 M9 20H4v-5",
      "Rotate / fullscreen":"M7 3h8v14H7z M17 7a6 6 0 0 1 4 6 M18 10l3 3 2-3"
    };
    if (!paths[title]) return;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "hik-icon");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", paths[title]);
    svg.append(path); parent.append(svg);
  }
  async run(fn) {
    try {
      await fn();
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
    // Overlap the device request with construction of the panel.
    const devicesRequest = this.api("devices").then(data => ({data}), error => ({error}));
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
      article img { width:100%; aspect-ratio:16/9; object-fit:contain; border-radius:6px }
      .plate-group { margin:16px 0; padding:14px; border:1px solid var(--hik-line); border-radius:12px }
      .plate-result { display:flex; flex-direction:column; gap:6px; min-width:0 }
      .plate-result p { margin:0; color:var(--hik-muted) }
      .plate-result .plate-actions { display:flex; flex-wrap:wrap; gap:4px }
      .plate-result details { border-top:1px solid var(--hik-line); padding-top:8px }
      .plate-result details summary { cursor:pointer; color:var(--hik-accent) }
      .muted { color:var(--secondary-text-color) }
      .table-wrap { overflow:auto; max-height:55vh }
      table { border-collapse:collapse; width:100%; text-align:left; font-size:14px }
      th,td { padding:8px; border-bottom:1px solid var(--divider-color); vertical-align:top; overflow-wrap:anywhere }
      th { position:sticky; top:0; background:var(--card-background-color) }
      .activity-table th:not(:last-child),.activity-table td:not(:last-child) { white-space:nowrap; overflow-wrap:normal }
      .activity-table td:last-child { width:100% }
      [hidden] { display:none !important }
      main { max-width:1400px; padding:clamp(12px,3vw,28px) }
      .camera-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; max-width:900px }
      .live-grid { display:grid; gap:8px; grid-template-columns:repeat(var(--columns,2),minmax(0,1fr)) }
      .live-grid hik-assistant-camera { min-width:0 }
      .live-grid hik-assistant-camera.selected { outline:2px solid #ef6262; outline-offset:-2px }
      @media(max-width:600px) { .live-grid.eight { --columns:2 !important } }
      .grid-controls { display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin:12px 0 }
      .split-actions { display:flex; align-items:center; flex-wrap:wrap; gap:8px; padding:10px 0 }
      .split-actions button { display:inline-flex; align-items:center; gap:5px; padding:7px 10px }
      .split-actions ha-icon { --mdc-icon-size:20px }
      .immersive { position:fixed !important; inset:0 !important; width:100vw !important; height:100dvh !important;
        max-width:none !important; max-height:none !important; margin:0 !important; padding:0 !important;
        background:#000 !important; z-index:9999; overflow:hidden; box-sizing:border-box }
      .multi-view.immersive .live-grid { position:absolute; top:50%; left:50%; transform:translate(-50%,-50%);
        width:min(100vw,calc((100dvh - 8px) * var(--grid-ratio,1.7778))); gap:2px }
      .multi-view.immersive .live-grid.eight { --columns:4 !important }
      .multi-view.immersive > h2 { display:none }
      .multi-view.immersive .grid-controls,.multi-view.immersive .split-actions,.viewer.immersive .toolbar {
        position:absolute; left:0; right:0; z-index:5; margin:0; padding:8px 12px;
        background:rgba(18,22,26,.78); color:white; transition:opacity .2s }
      .multi-view.immersive .grid-controls { top:0 }
      .multi-view.immersive .split-actions,.viewer.immersive .toolbar { bottom:0 }
      .immersive.controls-hidden .grid-controls,.immersive.controls-hidden .split-actions,
      .viewer.immersive.controls-hidden .toolbar { opacity:0; pointer-events:none }
      .viewer.immersive > :not(.stage):not(.toolbar) { display:none !important }
      .viewer.immersive > .ptz-panel:not([hidden]),.viewer.immersive > .timeline-panel:not([hidden]) {
        display:block !important; position:absolute; bottom:76px; left:12px; right:12px; z-index:6;
        max-height:55dvh; overflow:auto; padding:12px; background:var(--card-background-color,#222);
        border-radius:12px }
      .viewer.immersive.controls-hidden > .ptz-panel,.viewer.immersive.controls-hidden > .timeline-panel {
        display:none !important }
      .viewer.immersive .stage { position:absolute; inset:0; width:100%; height:100%; max-height:none;
        aspect-ratio:auto; margin:0; border-radius:0 }
      .camera-tile { position:relative; display:block; width:100%; aspect-ratio:16/9; overflow:hidden;
        border:0; border-radius:12px; margin:0; padding:0; background:#222; color:white; text-align:left }
      .camera-tile img { width:100%; height:100%; object-fit:cover; display:block }
      @media (max-width:600px) {
        .camera-grid { grid-template-columns:repeat(2,minmax(0,1fr)); gap:7px }
        .camera-tile .tile-label { font-size:13px; padding:18px 6px 5px }
        .tile-time { font-size:9px; top:4px; right:4px }
      }
      .camera-tile .tile-label { position:absolute; inset:auto 0 0; padding:25px 12px 10px;
        background:linear-gradient(transparent,rgba(0,0,0,.8)); color:white; font-weight:600 }
      .tile-time { position:absolute; top:8px; right:8px; font-size:11px; background:#0009; color:white;
        padding:3px 6px; border-radius:6px }
      .device-group { margin:18px 0 26px }
      .device-group h2 { font-size:1.15rem; margin:0 0 12px }
      .viewer { padding:12px }
      .viewer-head,.toolbar { display:flex; align-items:center; flex-wrap:wrap; gap:5px }
      .viewer-head h2 { margin:0; flex:1; font-size:1.25rem }
      .stage { position:relative; width:min(100%,97.78vh); margin:auto; aspect-ratio:16/9; overflow:hidden; background:#111; border-radius:10px }
      .stage video { position:absolute; width:100%; height:100%; max-height:none; object-fit:contain; top:50%; left:50%;
        transform:translate(-50%,-50%); background:#111 }
      .stage .stage-preview { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; z-index:1; background:#111 }
      .stage ha-camera-stream, .stage hik-assistant-realtime { position:absolute; width:100%; height:100%; top:50%; left:50%;
        transform:translate(-50%,-50%); background:#111 }
      .stage.rotated { aspect-ratio:9/16; width:min(100%,40vh); margin:auto }
      .stage.rotated video { width:177.778%; height:56.25%; transform:translate(-50%,-50%) rotate(90deg) }
      .stage.rotated ha-camera-stream, .stage.rotated hik-assistant-realtime { width:177.778%; height:56.25%; transform:translate(-50%,-50%) rotate(90deg) }
      .stage:fullscreen { width:100vw; height:100vh; aspect-ratio:auto; border-radius:0 }
      .stage.rotated:fullscreen { width:100vw; height:100vh }
      .stage.rotated:fullscreen video { width:100vh; height:100vw }
      .viewer:fullscreen { overflow:auto; background:var(--primary-background-color); padding:12px }
      .viewer:fullscreen .stage { max-height:75vh }
      .viewer:fullscreen .stage:not(.rotated) { aspect-ratio:16/9 }
      .timeline-panel { border:1px solid var(--divider-color); border-radius:14px; padding:14px; margin:10px 0 }
      .timeline-tools,.timeline-legend { display:flex; align-items:center; flex-wrap:wrap; gap:8px }
      .timeline-tools { justify-content:space-between }
      .timeline { position:relative; height:92px; background:var(--secondary-background-color); border:1px solid var(--divider-color);
        border-radius:9px; overflow:hidden; touch-action:none; cursor:crosshair; user-select:none; margin:12px 0 8px }
      .timeline i { position:absolute; top:35px; height:30px; background:#2196f3 }
      .timeline .tick { position:absolute; top:0; height:25px; border-left:1px solid var(--secondary-text-color); font-size:10px;
        padding:3px; white-space:nowrap; color:var(--secondary-text-color); pointer-events:none }
      .timeline button { position:absolute; top:66px; width:24px; height:26px; min-height:0; padding:0; margin:0;
        border:0; transform:translateX(-50%); background:transparent; display:grid; place-items:center }
      .timeline button::after { content:''; width:9px; height:9px; border-radius:2px;
        transform:rotate(45deg); background:var(--event-color) }
      .timeline-content { position:absolute; inset:0; overflow:hidden }
      .timeline-layer { position:absolute; inset:0; pointer-events:none }
      .timeline-layer button { pointer-events:auto }
      .timeline .playhead { position:absolute; top:0; bottom:0; left:50%; width:2px; transform:translateX(-50%);
        background:#ff5252; pointer-events:none; z-index:2 }
      .timeline .playhead::before { content:''; position:absolute; top:0; left:50%; transform:translateX(-50%);
        width:9px; height:8px; background:#ff5252; clip-path:polygon(0 0,100% 0,50% 100%) }
      .timeline-legend { font-size:12px; color:var(--secondary-text-color); gap:8px 14px }
      .timeline-legend span::before { content:''; display:inline-block; width:9px; height:9px; margin-right:6px; background:var(--event-color); border-radius:2px }
      .time-slider { width:100%; padding:0; box-sizing:border-box }
      .badge { position:absolute; z-index:2; pointer-events:none; top:10px; left:10px; color:white; background:#0009; padding:5px 9px;
        border-radius:16px; font-size:12px; pointer-events:none }
      .toolbar { padding:12px 0; justify-content:center; gap:8px }
      .toolbar button { border-radius:12px; padding:8px 5px; margin:0; min-width:58px; min-height:56px;
        display:flex; flex-direction:column; align-items:center; justify-content:center; gap:3px;
        background:var(--secondary-background-color); color:var(--primary-text-color); font-size:11px }
      .toolbar ha-icon { --mdc-icon-size:24px }
      .toolbar button:hover,.toolbar button:focus-visible { border-color:var(--primary-color); color:var(--primary-color) }
      button[aria-busy="true"] { opacity:.65; cursor:progress }
      @media (prefers-reduced-motion: no-preference) {
        button,.camera-tile { transition:background-color 140ms ease, border-color 140ms ease, opacity 140ms ease }
      }
      .panel-status:empty { display:none }
      .event-icon { color:var(--error-color,#e65a5a); font-size:18px; margin-right:8px }
      .ptz-panel { container-type:inline-size; scroll-margin-bottom:calc(90px + env(safe-area-inset-bottom)) }
      .viewer:not(.immersive):has(.ptz-panel:not([hidden])) .stage { max-height:max(145px,calc(100dvh - 610px)) }
      .ptz-panel h3 { margin:0 0 10px }
      .ptz-controls { display:flex; align-items:center; justify-content:center; flex-wrap:wrap; gap:16px }
      .ptz-pad { width:clamp(144px,42cqw,192px); aspect-ratio:1; position:relative; touch-action:none;
        user-select:none; -webkit-touch-callout:none; cursor:grab; border-radius:50%;
        background:radial-gradient(circle,var(--hik-soft) 0 30%,transparent 31% 51%,var(--hik-soft) 52%);
        border:1px solid var(--divider-color,#8885); box-shadow:inset 0 2px 8px #0002 }
      .ptz-pad:focus-visible { outline:2px solid var(--hik-accent); outline-offset:3px }
      .ptz-pad.dragging { cursor:grabbing }
      .ptz-pad i { position:absolute; left:50%; top:50%; width:100%; height:100%; pointer-events:none;
        transform:translate(-50%,-50%) rotate(var(--angle)) }
      .ptz-pad i::before { content:""; position:absolute; top:9%; left:50%; width:8px; height:8px;
        border:solid currentColor; border-width:2px 2px 0 0; transform:translateX(-50%) rotate(-45deg); opacity:.65 }
      .ptz-pad i.active::before { color:var(--hik-accent); opacity:1 }
      .ptz-ball { position:absolute; top:50%; left:50%; width:33%; aspect-ratio:1; pointer-events:none;
        border-radius:50%; transform:translate(-50%,-50%) translate(var(--px,0px),var(--py,0px));
        background:linear-gradient(150deg,#ffffff30,#0001),var(--card-background-color,#333);
        border:1px solid var(--divider-color,#8886); box-shadow:0 4px 10px #0004; transition:transform .14s ease-out }
      .ptz-ball::after { content:""; position:absolute; inset:40%; border-radius:50%; background:var(--hik-accent) }
      .dragging .ptz-ball { transition:none; border-color:var(--hik-accent) }
      .ptz-tools { display:grid; grid-template-columns:1fr 1fr; gap:8px; flex:1 1 118px; max-width:230px }
      .ptz-tools :is(button,select) { min-width:0; width:100%; margin:0; padding:8px 4px; min-height:44px; box-sizing:border-box }
      .ptz-tools :is(select,.ptz-go) { grid-column:1/-1 }
      .ptz-tools button { font-size:14px }
      .ptz-feedback { display:block; text-align:center; margin-top:10px; color:var(--secondary-text-color) }
      .viewer.immersive > .ptz-panel:not([hidden]) { left:auto; width:min(360px,calc(100% - 48px)) }
      @media (prefers-reduced-motion:reduce) { .ptz-ball { transition:none } }
      .viewer-events { display:grid; gap:6px }
      .viewer-event { content-visibility:auto; contain-intrinsic-size:auto 64px }
      .viewer-event { display:flex; align-items:center; justify-content:space-between; gap:10px;
        border-bottom:1px solid var(--divider-color); padding:6px 0 }
      .viewer-event img { width:100px; aspect-ratio:16/9; object-fit:cover; border-radius:6px }
      .access-frame { position:relative; display:grid; place-items:center; width:100px; aspect-ratio:16/9;
        flex:0 0 100px; border-radius:6px; overflow:hidden; background:var(--secondary-background-color) }
      .access-frame img { width:100%; height:100%; object-fit:cover }
      .access-frame small { font-size:10px; text-align:center; color:var(--secondary-text-color) }
      details > summary { cursor:pointer; font-weight:600; padding:10px 0 }
      .tool-container { display:contents }
      .bottom-nav { position:sticky; bottom:0; z-index:4; display:flex; gap:6px; padding:8px;
        background:var(--card-background-color); border:1px solid var(--divider-color); border-radius:12px }
      .bottom-nav button { flex:1; display:flex; flex-direction:column; align-items:center; gap:3px;
        margin:0; border:0; font-size:12px; background:transparent }
      .bottom-nav button[aria-pressed="true"] { background:var(--secondary-background-color); color:var(--primary-color) }
      .search-modes { display:flex; flex-wrap:wrap; gap:4px }
      .search-modes button[aria-pressed="true"] { border-color:var(--primary-color) }
      .history-more { text-align:center; padding:8px }
      /* Workspace design tokens inherit the active Home Assistant theme. */
      :host {
        --hik-bg:var(--primary-background-color,#16191d);
        --hik-surface:var(--card-background-color,#22272d);
        --hik-text:var(--primary-text-color,#e9edf1);
        --hik-muted:var(--secondary-text-color,#9ca6b1);
        --hik-line:var(--divider-color,#39414a);
        --hik-accent:var(--primary-color,#008c89);
        --hik-soft:color-mix(in srgb,var(--hik-accent) 12%,var(--hik-surface));
        --hik-raised:color-mix(in srgb,var(--hik-text) 5%,var(--hik-surface));
        --hik-radius:16px;
        display:block; min-height:100%; background:var(--hik-bg); color:var(--hik-text);
        font-family:Roboto,"Segoe UI",Arial,sans-serif; line-height:1.45;
      }
      *,*::before,*::after { box-sizing:border-box }
      main { max-width:1480px; margin:0 auto; padding:clamp(16px,3vw,40px); padding-bottom:max(28px,env(safe-area-inset-bottom)) }
      .workspace-header { display:flex; align-items:center; justify-content:space-between; gap:16px; margin:0 0 24px }
      .workspace-brand { display:flex; align-items:center; gap:14px; min-width:0 }
      .workspace-mark { display:grid; place-items:center; width:48px; height:48px; flex:none; border-radius:14px; background:#126a70; color:#fff }
      .workspace-mark .hik-icon { width:26px; height:26px }
      .workspace-eyebrow { margin:0 0 3px; font-size:10px; font-weight:700; letter-spacing:.16em; color:var(--hik-muted) }
      .workspace-header h1 { margin:0; font-size:clamp(25px,3vw,36px); font-weight:650; line-height:1.15; letter-spacing:-.035em }
      .workspace-count,.group-count { margin:0; color:var(--hik-muted); font-size:13px }
      .workspace-count { white-space:nowrap; border:1px solid var(--hik-line); border-radius:20px; padding:6px 12px; background:var(--hik-surface) }
      .hik-icon { width:20px; height:20px; flex:none; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round }
      button,input,select,textarea { font:inherit; color:var(--hik-text); background:var(--hik-surface); border:1px solid var(--hik-line); border-radius:10px }
      button { min-height:40px; margin:3px; padding:8px 13px; cursor:pointer; font-weight:550; color:var(--hik-text) }
      button:hover { background:var(--hik-raised); border-color:var(--hik-muted) }
      button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,summary:focus-visible {
        outline:2px solid var(--hik-accent); outline-offset:3px }
      input,select,textarea { padding:9px 11px; max-width:100%; min-height:40px }
      input[type=checkbox] { min-height:auto; accent-color:var(--hik-accent) }
      label { margin:6px 12px 10px 0; color:var(--hik-muted); font-size:14px }
      h2,h3 { letter-spacing:-.025em; line-height:1.25 }
      section { background:var(--hik-surface); border:1px solid var(--hik-line); border-radius:var(--hik-radius); padding:clamp(14px,2vw,24px); margin:16px 0 }
      .bottom-nav { position:static; display:flex; align-items:stretch; gap:4px; padding:4px; width:max-content; max-width:100%;
        border:1px solid var(--hik-line); border-radius:14px; background:var(--hik-surface); margin:0 0 26px }
      .bottom-nav button { display:flex; flex:initial; flex-direction:row; align-items:center; justify-content:center; gap:8px;
        min-height:42px; padding:8px 16px; margin:0; border:1px solid transparent; border-radius:10px; font-size:14px; color:var(--hik-muted) }
      .bottom-nav button[aria-pressed=true] { background:var(--hik-soft); color:var(--hik-text);
        border-color:color-mix(in srgb,var(--hik-accent) 45%,var(--hik-line)) }
      .bottom-nav button[aria-pressed=true] .hik-icon { color:var(--hik-accent) }
      .device-group { margin:0 0 30px }
      .group-heading { display:flex; align-items:center; justify-content:space-between; gap:12px; margin:0 0 14px }
      .group-heading h2 { font-size:clamp(19px,2vw,24px); font-weight:650; margin:0 0 3px }
      .grid-launch { display:flex; align-items:center; gap:8px; margin:0; padding:9px 13px; white-space:nowrap }
      .camera-grid { max-width:none; grid-template-columns:repeat(auto-fill,minmax(min(100%,420px),1fr)); gap:18px }
      .camera-tile { min-height:0; margin:0; border:1px solid var(--hik-line); border-radius:14px; background:#18212a;
        box-shadow:0 2px 7px #0002; isolation:isolate }
      .camera-tile:hover { border-color:var(--hik-accent); background:#18212a }
      .camera-tile img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover }
      .camera-tile .tile-label { padding:28px 14px 12px; font-size:16px; font-weight:650; line-height:1.2;
        background:linear-gradient(transparent,rgba(0,0,0,.82)); overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
      .tile-time { top:9px; right:9px; border:1px solid #ffffff30; border-radius:20px; padding:3px 8px;
        font-size:11px; background:#101820b8; font-weight:500 }
      .viewer,.multi-view { margin-top:0 }
      .viewer-head { margin-bottom:14px; gap:12px }
      .viewer-head h2 { font-size:clamp(20px,2.5vw,28px); font-weight:650 }
      .stage { width:100%; max-width:none; border:1px solid #ffffff18; border-radius:14px }
      .toolbar { justify-content:flex-start; gap:8px; padding:12px 0 2px }
      .toolbar button { min-width:64px; min-height:54px; padding:7px 10px; gap:4px; font-size:12px;
        border-radius:11px; background:var(--hik-raised); color:var(--hik-text) }
      .toolbar button:hover { border-color:var(--hik-accent) }
      .viewer > h3 { margin:22px 0 10px; font-size:18px }
      .viewer-event { gap:12px; padding:9px 0 }
      .viewer-event > span:first-child { display:flex; align-items:center; min-width:0; gap:4px }
      .viewer-event .event-icon { margin:0; flex:none }
      .viewer-event button { text-align:left; overflow-wrap:anywhere; min-width:0; margin:0 }
      .viewer-event img { border-radius:8px }
      .badge { border:1px solid #ffffff30; background:#111b24c9; padding:5px 10px; font-weight:600 }
      .grid-controls,.split-actions { gap:8px }
      .grid-controls { padding:10px 0; border-bottom:1px solid var(--hik-line) }
      .grid-controls button,.grid-controls select { margin:0 }
      .grid-controls button { display:inline-flex; align-items:center; gap:6px }
      .grid-controls > span { font-size:13px; color:var(--hik-muted) }
      .live-grid { gap:10px }
      .live-grid hik-assistant-camera.selected { outline-color:var(--hik-accent) }
      .split-actions button { display:inline-flex; align-items:center; gap:6px; font-size:14px }
      .timeline-panel { background:var(--hik-raised); padding:16px; border-radius:13px }
      .timeline { background:var(--hik-bg); border-radius:10px; height:96px }
      .timeline-actions { display:grid; align-items:stretch; grid-template-columns:repeat(4,minmax(0,1fr)); gap:6px;
        width:min(100%,360px); margin:12px auto 0; box-sizing:border-box }
      .timeline-actions button { display:flex; flex-direction:column; align-items:center; justify-content:center; gap:2px;
        min-height:52px; min-width:0; margin:0; padding:5px 3px; white-space:nowrap }
      .timeline-actions button:focus-visible { outline:2px solid var(--hik-accent); outline-offset:2px }
      .timeline-actions .hik-icon { width:19px; height:19px }
      .timeline-actions button span { font-size:12px; line-height:1.1 }
      .timeline-actions .timeline-play { background:var(--hik-accent); color:var(--text-primary-color,#fff); border-color:transparent }
      .timeline-actions .timeline-play .hik-icon { width:22px; height:22px }
      .timeline-actions .timeline-speed { font-weight:650; font-variant-numeric:tabular-nums }
      .timeline-speed .speed-value { font-size:18px; line-height:22px }
      .seek-attributes details { margin:10px 0; border:1px solid var(--hik-line); border-radius:10px; padding:10px }
      .seek-attributes summary { cursor:pointer; color:var(--hik-accent); font-weight:600 }
      .seek-attributes small { display:block; color:var(--hik-muted); margin:5px 0 }
      .seek-options > small:not(:empty) { display:block; color:var(--hik-muted); margin:4px 0 10px }
      .seek-attributes select[multiple] { min-height:84px }
      .timeline-panel > p { text-align:center; font-weight:650; font-variant-numeric:tabular-nums; margin:12px 0 4px }
      .plate-list { margin:0 }
      .plate-list label { display:flex; flex-direction:column; gap:5px; margin:8px 0; max-width:360px }
      .plate-list > select { display:block; margin:8px 0; width:min(100%,360px) }
      .plate-list-results { display:grid; gap:5px; margin-top:12px; max-width:540px }
      .live-options > label:has(input[type=checkbox]) {
        display:flex; align-items:center; flex-direction:row-reverse; justify-content:flex-end;
        min-height:44px; gap:12px; margin:0; color:var(--primary-text-color); cursor:pointer;
      }
      .live-options > label input[type=checkbox] { width:20px; height:20px; margin:0; flex:none }
      .live-options > select { margin:0 6px 8px 0; max-width:100% }
      .camera-access > label { display:flex; flex-direction:row; align-items:center; justify-content:flex-start; gap:10px }
      .camera-access > label input[type=checkbox] { width:20px; height:20px; margin:0; flex:none }
      .plate-list-results p { margin:4px 0; color:var(--hik-muted); font-size:14px }
      .plate-list-results button { margin:0; text-align:left; overflow-wrap:anywhere }
      .timeline-hint { display:block; font-size:12px; color:var(--hik-muted); text-align:center; margin:6px 0 }
      .camera-access-row { display:flex; flex-wrap:wrap; align-items:center; gap:6px 10px;
        padding:10px 0; border-bottom:1px solid var(--hik-line) }
      .camera-access-row span { color:var(--hik-muted); flex:1 1 140px }
      .camera-access-row button { min-height:44px; margin:0 }
      .proxy-policy-field { display:block; margin:4px 0 12px }
      .proxy-policy-field label { display:flex; max-width:480px; margin:0 0 4px }
      .proxy-policy-field small { color:var(--hik-muted) }
      .timeline-legend { color:var(--hik-muted) }
      .timeline-tools input { width:auto }
      .panel-status:not(:empty) { padding:10px 13px; border:1px solid var(--hik-line); border-radius:10px; background:var(--hik-surface) }
      .smart-search { container-type:inline-size }
      .recorder-scope { display:grid; gap:8px 16px; grid-template-columns:repeat(2,minmax(0,1fr));
        background:var(--hik-raised); border:1px solid var(--hik-line); padding:14px; margin:14px 0; border-radius:12px }
      .recorder-scope label { display:flex; margin:0; gap:6px; min-width:0 }
      .recorder-scope > label:last-child { grid-column:2; grid-row:1 }
      .recorder-scope details { grid-column:1/-1 }
      .recorder-scope select,.recorder-scope input,.search-camera-tools select { width:100%; min-height:44px; min-width:0; font-size:16px }
      .recorder-scope select[multiple] { padding:6px; margin-bottom:8px }
      .recorder-scope option { padding:6px }
      .search-camera-tools label:has(input[type=checkbox]) { flex-direction:row; gap:6px; align-items:center }
      @container (max-width:580px) {
        .recorder-scope { grid-template-columns:minmax(0,1fr) }
        .recorder-scope > label:last-child { grid-column:1; grid-row:auto }
        .search-camera-tools label { display:flex; margin-right:0 }
      }
      .recorder-scope small { display:block; margin:6px 0 0; color:var(--hik-text); font-weight:600 }
      .recorder-scope summary { cursor:pointer; padding:10px 0 }
      .search-camera-tools { border-top:1px solid var(--hik-line); margin-top:16px; padding-top:12px }
      .search-modes { gap:7px; margin-bottom:12px }
      .search-modes button[aria-pressed=true] { background:var(--hik-soft) }
      .tool-container > section,.tool-container > div > section { margin-top:0 }
      @media(max-width:700px) {
        .activity-table thead { display:none }
        .activity-table,.activity-table tbody { display:block }
        .activity-table tr { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr);
          gap:5px 12px; padding:12px 0; border-bottom:1px solid var(--hik-line) }
        .activity-table td { display:block; padding:0; border:0; overflow-wrap:anywhere; font-size:13px }
        .activity-table td:not(:last-child) { white-space:normal; overflow-wrap:anywhere }
        .activity-table td::before { content:attr(data-label); display:block; color:var(--hik-muted);
          font-size:11px; font-weight:600; margin-bottom:2px }
        .activity-table td:last-child { grid-column:1 / -1 }
        main { padding:16px 12px max(24px,env(safe-area-inset-bottom)) }
        .workspace-header { margin-bottom:16px; align-items:flex-start }
        .workspace-mark { width:40px; height:40px; border-radius:11px }
        .workspace-brand { gap:10px }
        .workspace-count { font-size:11px; padding:5px 8px }
        .bottom-nav { width:100%; margin-bottom:20px; gap:2px }
        .bottom-nav button { flex:1; flex-direction:column; gap:3px; padding:6px 3px; font-size:11px; min-width:0 }
        .bottom-nav .hik-icon { width:19px; height:19px }
        .camera-grid { grid-template-columns:repeat(2,minmax(0,1fr)); gap:9px }
        .camera-tile { border-radius:10px }
        .camera-tile .tile-label { font-size:13px; padding:16px 7px 6px }
        .tile-time { top:4px; right:4px; font-size:9px; padding:2px 5px }
        .group-heading { margin-bottom:10px }
        .grid-launch { font-size:12px; padding:7px 9px; min-height:38px }
        .viewer,.multi-view { padding:10px; border-radius:12px }
        .viewer-head { gap:6px }
        .toolbar { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:6px }
        .toolbar button { min-width:0; width:100%; padding:6px 2px; font-size:11px; min-height:48px }
        .toolbar .hik-icon { width:19px; height:19px }
        .timeline-panel { padding:10px }
        .viewer-event img,.access-frame { width:76px; flex-basis:76px }
        .live-grid { gap:5px }
        .grid-controls button,.split-actions button { min-height:42px }
      }
      @media(max-width:390px) {
        .workspace-count { display:none }
        .workspace-header h1 { font-size:25px }
      }
      @media(prefers-reduced-motion:reduce) {
        *,*::before,*::after { scroll-behavior:auto !important; transition:none !important; animation:none !important }
      }
      main { padding-bottom:calc(100px + env(safe-area-inset-bottom,0px)) }
      .bottom-nav { position:fixed; left:var(--hik-nav-left,0px); bottom:0; width:var(--hik-nav-width,100%);
        z-index:4; display:flex; align-items:stretch; justify-content:center; gap:6px;
        padding:8px 12px calc(8px + env(safe-area-inset-bottom,0px)); border:0; border-top:1px solid var(--hik-line);
        border-radius:0; background:var(--hik-surface); margin:0; box-shadow:0 -3px 12px #0002 }
      .bottom-nav button { flex:0 1 150px; flex-direction:column; gap:3px; min-height:48px; padding:6px 12px }
      main:has(.immersive) .bottom-nav { display:none }
      @media(max-width:700px) {
        .bottom-nav { gap:2px; padding-left:6px; padding-right:6px }
        .bottom-nav button { flex:1; padding:6px 3px; justify-content:flex-start }
      }
      main:has(> .viewer:not([hidden]), > .multi-view:not([hidden])) .workspace-header { display:none }
      .workspace-eyebrow { display:none }
      .workspace-header { margin-bottom:16px }
      .workspace-count { margin-left:auto }
      .compact-icon { display:grid; place-items:center; width:44px; height:44px; padding:0; margin:0; background:transparent; border:none; flex:none }
      .group-heading { gap:6px; margin-bottom:8px }
      .group-heading > div { flex:1; min-width:0; overflow-wrap:anywhere }
      .group-heading .compact-icon[aria-expanded=false] svg { transform:rotate(-90deg) }
      .camera-grid { gap:9px; grid-template-columns:repeat(auto-fill,minmax(min(100%,310px),1fr)) }
      .workspace-grid.list-mode .camera-grid { grid-template-columns:1fr }
      .list-mode .camera-tile { aspect-ratio:auto; display:flex; align-items:center; gap:14px; padding:0; background:var(--hik-surface); color:var(--hik-text) }
      .list-mode .camera-tile img { position:static; width:30%; max-width:180px; aspect-ratio:16/9; height:auto; flex:none }
      .list-mode .tile-label { position:static; background:none; padding:0; color:inherit; text-shadow:none; white-space:normal; overflow-wrap:anywhere }
      .list-mode .tile-time { top:4px; left:4px; right:auto; max-width:29%; overflow:hidden; white-space:nowrap; text-overflow:ellipsis }
      .viewer:not(.immersive) { max-width:1040px; margin:0 auto; padding:0; border:none; background:transparent }
      .viewer-head { flex-wrap:nowrap; gap:8px; margin:0 0 6px }
      .viewer-head h2 { margin:0; font-size:20px; overflow-wrap:anywhere }
      .viewer-head button { border:none; background:transparent; margin:0; padding:0 6px; min-height:44px }
      .viewer:not(.immersive) .stage { border-radius:12px 12px 0 0; border:none }
      .viewer .toolbar { display:flex; flex-wrap:wrap; gap:0; justify-content:center; padding:0 0 6px }
      .viewer .toolbar button { margin:0; min-width:44px; width:auto; min-height:46px; border:0; background:transparent; border-radius:0; padding:0 8px }
      .viewer .toolbar button:hover { color:var(--hik-accent) }
      .toolbar .hik-icon { width:22px; height:22px }
      .toolbar button span { display:none }
      .toolbar .quality svg { display:none }
      .toolbar .quality span { display:block; font-size:13px; font-weight:700; border:1.6px solid; border-radius:4px; padding:0 3px }
      .viewer .toolbar .transport-key { flex:1 0 16%; order:-2; background:var(--hik-raised) }
      .toolbar::before { content:""; flex-basis:100%; order:-1; height:12px }
      .viewer .toolbar button:not(.transport-key) { background:var(--hik-surface); border-radius:24px; margin:0 3px; min-height:44px; box-shadow:0 1px 4px #0001 }
      .viewer .toolbar .review-key { flex-direction:row; gap:6px; padding:0 13px; order:0; font-size:14px }
      .toolbar .review-key span { display:inline }
      .toolbar .review-key svg,.viewer-event .event-icon { color:#ed545a }
      .viewer .toolbar .capture-key,.viewer .toolbar .secondary-key { order:1 }
      .viewer .toolbar .secondary-key { order:2 }
      .viewer.immersive .toolbar button { color:white; background:#222b }
      .viewer.immersive .toolbar button:not(.transport-key) { background:#222b }
      .viewer.immersive .toolbar::before { height:3px }
      .viewer > .viewer-events { gap:0 }
      .viewer-event { border:none; padding:6px 0; min-height:66px }
      .viewer-event > span:first-child { flex:1; gap:10px }
      .viewer-event button { padding:4px 0; background:transparent; border:none; font-weight:500; font-size:15px; line-height:1.35 }
      .viewer-event time { display:block; color:var(--hik-muted); font-size:12px; font-weight:400; margin-top:4px; font-variant-numeric:tabular-nums }
      .viewer-event .event-icon { display:flex; align-items:center; gap:6px; font-size:9px }
      .viewer-event .event-icon svg { width:17px }
      .viewer-event.read .event-icon { color:var(--hik-muted) }
      .viewer-event.day-start { position:relative; padding-top:38px }
      .viewer-event.day-start::before { content:attr(data-day); position:absolute; top:6px; left:0; font-size:14px; font-weight:650 }
      .viewer .stage { touch-action:pan-y }
      .viewer.immersive .stage { touch-action:none }
      .viewer .stage.zooming { touch-action:none; cursor:grab; user-select:none; -webkit-user-select:none }
      .viewer .stage.zooming:active { cursor:grabbing }
      .stage.zooming > :is(video,ha-camera-stream,hik-assistant-realtime,.stage-preview) {
        transform-origin:0 0; transform:translate(-50%,-50%) translate(var(--zx),var(--zy)) scale(var(--zoom)) }
      .stage.zooming.rotated > :is(video,ha-camera-stream,hik-assistant-realtime) {
        transform-origin:center; transform:translate(-50%,-50%) translate(var(--zrx),var(--zry)) scale(var(--zoom)) rotate(90deg) }
      .stage.zooming > .stage-preview { transform:translate(var(--zx),var(--zy)) scale(var(--zoom)) }
      .viewer .toolbar button[aria-pressed=true] { background:var(--hik-soft); color:var(--hik-accent) }
      .viewer .toolbar button.recording { color:#fff; background:#b3192a }
      .stage.capturing::after { content:"● REC"; position:absolute; bottom:10px; left:10px; z-index:3;
        color:#fff; background:#b3192a; border-radius:6px; font-size:12px; font-weight:700; padding:4px 8px; pointer-events:none }
      .viewer:not(.immersive) { position:relative }
      .viewer:not(.immersive) .viewer-head { padding-right:52px }
      .viewer:not(.immersive) .toolbar button[aria-label="Rotate"] { position:absolute; right:4px; top:0; background:transparent; box-shadow:none }
      .stage .media-state { position:absolute; z-index:3; top:10px; right:10px; display:flex; gap:6px; align-items:center; color:white; background:#101317dc; border-radius:20px; font-size:13px; padding:3px 8px }
      .stage .media-state:empty { display:none }
      .stage .media-state button { color:white; background:transparent; border:0; min-width:40px; padding:0; margin:0 }
      .notifications { max-width:820px; margin:0 auto }
      .notifications header { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap }
      .media-dialog { color:var(--hik-text); background:var(--hik-surface); border:1px solid var(--hik-line);
        border-radius:18px; width:min(600px,94vw); box-sizing:border-box; max-height:86dvh; padding:18px }
      .media-dialog::backdrop { background:#0009 }
      .media-dialog header,.media-dialog article { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px }
      .media-dialog article { border-top:1px solid var(--hik-line); padding:14px 0 }
      .media-dialog article :is(video,img) { width:100%; max-height:35dvh; object-fit:contain; background:black }
      .media-dialog h2 { margin:0; font-size:20px }
      .media-dialog label { display:flex; margin:12px 0 }
      .media-dialog label:has(input[type=checkbox]) { flex-direction:row-reverse; align-items:center; justify-content:start; min-height:44px }
      .media-dialog input[type=checkbox] { margin:0; width:20px; height:20px }
      .media-dialog > button { width:100%; background:var(--hik-accent); color:var(--text-primary-color,#fff); border-radius:12px }
      .media-dialog > button:disabled { opacity:.6 }
      .media-dialog button { margin:0; min-height:44px }
      .media-dialog [role=status] { font-size:14px; color:var(--hik-muted) }
      .media-dialog .on-air { color:white; background:#b3192a }
      .viewer .toolbar:has(.talk-key:not([hidden])) .review-key span { display:none }
      .notifications h2 { margin:0 }
      .activity-summary { margin:14px 0; padding:12px; border:1px solid var(--hik-line); border-radius:14px }
      .activity-summary strong { margin-bottom:8px }
      .activity-summary .hours { display:flex; height:64px; gap:2px; align-items:end }
      .activity-summary .hours i { flex:1; border-radius:3px 3px 0 0; background:var(--hik-accent); min-height:2px }
      .activity-summary .hours i[data-empty=true] { background:var(--hik-line) }
      .activity-summary .scale { display:flex; justify-content:space-between; font-size:12px; color:var(--hik-muted); margin:5px 0 10px }
      .activity-summary select { width:100%; min-height:44px }
      .notification-filters { display:flex; align-items:end; flex-wrap:wrap; gap:10px; margin-top:10px }
      .notification-filters label { flex:1 1 150px; min-width:0; margin:0 }
      .notification-filters label:first-child { flex-basis:200px }
      .notification-filters :is(select,input) { width:100%; min-width:0; box-sizing:border-box }
      .notification-filters button { margin:0 }
      .notifications p { color:var(--hik-muted); font-size:14px }
      .notifications button { text-align:left }
      .notifications strong { display:block; font-size:13px; color:var(--hik-muted) }
      main:not(:has(.workspace-grid:not([hidden]))) .workspace-header .compact-icon { display:none }
      .viewer-event img { cursor:pointer }
      .live-grid { gap:2px; background:#111 }
      .camera-views { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:0 0 16px }
      .camera-views :is(button,select) { margin:0; min-height:44px; font-size:14px; padding:6px 10px }
      .camera-views select { flex:1; min-width:90px; max-width:300px; text-overflow:ellipsis }
      .camera-views button[aria-pressed=true],.camera-views .grid-launch { background:var(--hik-soft); color:var(--hik-accent) }
      .workspace-grid.large-tiles:not(.list-mode) .camera-grid { grid-template-columns:repeat(auto-fill,minmax(min(100%,490px),1fr)) }
      .media-dialog .group-editor { display:grid; gap:10px }
      .group-editor h3 { margin:8px 0 0; font-size:15px }
      .media-dialog .group-editor label { margin:0; overflow-wrap:anywhere }
      .group-editor button { min-height:44px }
      .group-editor .save-group { background:var(--hik-accent); color:var(--text-primary-color,#fff) }
      .group-editor .delete-group { color:var(--error-color,#ba3232) }
      @media(max-width:600px) and (orientation:portrait) {
        .live-grid.pair { --columns:1 !important; --grid-ratio:.88889 !important }
        .camera-views select { max-width:none }
      }
      @media(max-width:700px) {
        main:has(> .viewer:not([hidden]), > .multi-view:not([hidden])) { padding:4px 0 105px }
        .workspace-header { gap:4px }
        .workspace-count { display:none }
        .group-heading h2 { font-size:16px }
        .camera-grid { grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px }
        .camera-tile { border-radius:10px }
        .viewer:not(.immersive) .stage { border-radius:0 }
        .viewer-head { padding:0 10px }
        .viewer-head h2 { font-size:17px }
        .viewer > h3,.viewer > .viewer-events,.viewer > .ptz-panel { margin-inline:14px }
        .viewer > h3 { font-size:16px; margin-top:14px }
        .viewer-event img,.viewer-event .access-frame { width:28%; flex-basis:28% }
        .viewer-event .access-frame img { width:100% }
        .viewer > .timeline-panel { padding:10px; margin:6px 0; border-radius:0 }
        .viewer:has(.timeline-panel:not([hidden])) .toolbar::before { height:4px }
        .viewer:has(.timeline-panel:not([hidden])) .timeline-panel { margin-top:0; padding:4px 10px 10px }
        .viewer .timeline { height:80px; margin:4px 0 }
        .viewer .timeline i { top:27px; height:25px }
        .viewer .timeline button { top:52px }
        .viewer .timeline-panel > p,.viewer .timeline-actions { margin:4px auto }
        .viewer .timeline-legend { margin:3px 0; gap:3px 9px }
        .multi-view:not(.immersive) { padding:0; border:none; background:transparent }
        .multi-view > h2,.grid-controls,.split-actions { padding-inline:10px }
        .viewer .toolbar .review-key { padding:0 9px; font-size:13px }
        .viewer .toolbar:has(.review-key:not([hidden]) ~ .review-key:not([hidden])) .review-key span { display:none }
      }
      @media(max-width:700px) and (max-height:760px) and (orientation:portrait) {
        main:has(.viewer:not([hidden]) .timeline-panel:not([hidden])) .bottom-nav { padding-block:2px calc(2px + env(safe-area-inset-bottom)) }
        main:has(.viewer:not([hidden]) .timeline-panel:not([hidden])) .bottom-nav button { justify-content:center; min-height:44px }
        main:has(.viewer:not([hidden]) .timeline-panel:not([hidden])) .bottom-nav span { display:none }
        .viewer:not(.immersive):has(.timeline-panel:not([hidden])) .stage { max-height:clamp(128px,calc(100dvh - 514px),32vh) }
      }

      /* Settings uses the shared camera fields without changing playback or search. */
      .settings-sections { display:contents }
      .tool-container:not(.settings-open) .camera-heading svg { display:none }
      .settings-open { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; container-type:inline-size }
      .settings-open section { min-width:0; margin:0; padding:clamp(16px,2vw,24px); grid-column:1/-1; overflow-wrap:anywhere }
      .settings-open h2 { display:flex; gap:12px; align-items:center; margin:0 0 14px; font-size:20px; line-height:1.2; letter-spacing:-.02em }
      .settings-open h2 svg { order:-1; color:var(--hik-accent); background:var(--hik-soft); border-radius:10px;
        width:36px; height:36px; padding:7px }
      .settings-open h3 { margin:0; font-size:16px }
      .settings-open p { color:var(--hik-muted); font-size:14px; line-height:1.55; margin:8px 0 16px }
      .settings-open p:empty,.settings-open div:empty { display:none }
      .settings-open button { margin:0; min-height:44px; color:var(--hik-text); background:var(--hik-raised); max-width:100%; font-size:14px }
      .settings-open button:disabled { opacity:.55; cursor:default }
      .settings-open button:hover { border-color:var(--hik-accent) }
      .settings-open button[aria-busy=true] { opacity:.7; cursor:progress }
      .settings-open label { min-width:0; display:flex; margin:0; gap:6px }
      .settings-open :is(select,input,textarea) { min-width:0; width:100%; min-height:44px; background:var(--hik-bg); font-size:16px }
      .settings-open label:has(input[type=checkbox]) { flex-direction:row; align-items:center; gap:12px; min-height:44px; color:var(--hik-text); cursor:pointer }
      .settings-open input[type=checkbox] { order:-1; width:20px; height:20px; min-height:20px; flex:none; margin:0 }
      .settings-open .live-options,.camera-preferences,.session-columns,.policy-fields,.permission-scopes,.pairings > div {
        grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 20px }
      .settings-open .live-options,.settings-open .camera-preferences,.session-columns,.policy-fields,.permission-scopes,.pairings > div { display:grid }
      .settings-open .live-options > :is(h2,p),.policy-fields > h3,.permission-scopes,.permission-scopes > p,
      .settings-open .camera-preferences > label:last-child,.settings-open .policy-fields > label:has(input[type=number]) { grid-column:1/-1 }
      .settings-open .live-options h2 { margin:0 }
      .settings-open .live-options > p { margin:0; font-size:12px }
      .settings-open .camera-switches { display:flex; flex-direction:column; justify-content:center; gap:8px }
      .settings-open .camera-switches label:has(input[type=checkbox]) { padding:12px; border:1px solid var(--hik-line); border-radius:12px; min-height:64px }
      .settings-open .camera-switches label:has(input:checked) { background:var(--hik-soft); border-color:var(--hik-accent) }
      .settings-open .stream-check,.settings-open .access-links:not(.expanded) { grid-column:auto }
      .settings-open :has(+ .access-links.expanded).stream-check { grid-column:1/-1 }
      .settings-open .stream-check > label { margin:0 0 12px }
      .settings-open .access-links:not(.expanded) { display:flex; flex-direction:column; align-items:start }
      .settings-open .access-links:not(.expanded) > button { margin:auto 0 0 }
      .settings-open .access-links:not(.expanded) p { margin-top:0 }
      .settings-open h2 select { margin-left:auto; width:auto; max-width:50%; font-size:14px; font-weight:500 }
      .settings-open section { scroll-margin-block:20px 100px }
      .settings-open :is(input,select,button,textarea,summary) { scroll-margin-bottom:106px }
      .settings-open .session-columns p { color:var(--hik-text) }
      .settings-open .diagnostic-results:not(:empty),.pairings > div,.policy-fields > h3,.camera-access:not(:empty),
      .settings-open details { border-top:1px solid var(--hik-line); padding-top:16px; margin-top:16px }
      .settings-open .diagnostic-results button,.settings-open .access-links button { margin:4px 8px 4px 0 }
      .pairings > div { margin-bottom:16px }
      .pairings > div > div { grid-column:1/-1 }
      .settings-open .proxy-policy-field { margin:0 }
      .settings-open summary { min-height:44px; cursor:pointer }
      .settings-open textarea { font:14px/1.5 monospace; resize:vertical }
      .settings-open .policy-save { background:var(--hik-accent); color:var(--text-primary-color,#fff); margin-top:12px }
      .permission-scopes fieldset { margin:0; padding:8px 16px; border-radius:12px; border:1px solid var(--hik-line); min-width:0 }
      .permission-scopes legend { font-weight:600; padding:0 6px }
      .session-columns > div { min-width:0; background:var(--hik-raised); padding:14px; border-radius:12px }
      .session-columns p:last-child { margin-bottom:0 }
      .settings-open .viewer-monitor-status { display:block; margin-top:12px; color:var(--hik-muted) }
      .audit-actions { display:flex; align-items:end; gap:8px; flex-wrap:wrap }
      .audit-actions label { flex:1 1 240px }
      @container (max-width:760px) {
        .settings-open section { grid-column:1/-1 !important }
        .settings-open .live-options,.policy-fields,.session-columns,.permission-scopes,.pairings > div { grid-template-columns:minmax(0,1fr) }
        .settings-open h2 { font-size:18px }
        .settings-open button { flex:auto }
        .settings-open .access-links > button,.settings-open .stream-check > button,.settings-open .access-policy > button { width:100% }
      }
      @container (max-width:460px) {
        .settings-open .camera-preferences { grid-template-columns:minmax(0,1fr) }
        .audit-actions label { flex-basis:100% }
      }
    `;
    const main = this.el("main", undefined, root);
    const masthead = this.el("header", undefined, main); masthead.className = "workspace-header";
    const brand = this.el("div", undefined, masthead); brand.className = "workspace-brand";
    const mark = this.el("div", undefined, brand); mark.className = "workspace-mark";
    this.icon("Cameras", mark);
    const identity = this.el("div", undefined, brand);
    this.el("p", "CCTV WORKSPACE", identity).className = "workspace-eyebrow";
    this.workspaceTitle = this.el("h1", "Hik Assistant", identity);
    this.workspaceCount = this.el("p", "Loading cameras…", masthead);
    this.workspaceCount.className = "workspace-count";
    this.grid = this.el("div", undefined, main);
    this.grid.className = "workspace-grid";
    this.notifications = this.el("section", undefined, main);
    this.notifications.className = "notifications";
    this.notifications.hidden = true;
    const alerts = this.button(masthead, "", () => this.openTool("Notifications", true));
    alerts.className = "compact-icon";
    alerts.setAttribute("aria-label", "Notifications");
    alerts.title = "Notifications";
    this.icon("Alert", alerts);
    const gallery = this.button(masthead, "", () => this.openGallery());
    gallery.className = "compact-icon";
    gallery.setAttribute("aria-label", "Local gallery");
    gallery.title = "Local gallery";
    this.icon("Gallery", gallery);
    const layoutToggle = this.button(masthead, "", () => {
      this.grid.classList.toggle("list-mode");
      this.updateLayoutIcon();
    });
    this.updateLayoutIcon = () => {
      const list = this.grid.classList.contains("list-mode");
      layoutToggle.replaceChildren();
      this.icon(list ? "Grid" : "List", layoutToggle);
      layoutToggle.title = list ? "Show camera grid" : "Show camera list";
      layoutToggle.setAttribute("aria-label", layoutToggle.title);
    };
    layoutToggle.className = "compact-icon";
    layoutToggle.title = "Show camera list";
    layoutToggle.setAttribute("aria-label", layoutToggle.title);
    this.icon("List", layoutToggle);
    this.multiView = this.el("section", undefined, main);
    this.multiView.className = "multi-view";
    this.multiView.hidden = true;
    this.viewer = this.el("section", undefined, main);
    this.viewer.className = "viewer";
    this.viewer.hidden = true;
    const head = this.el("div", undefined, this.viewer); head.className = "viewer-head";
    this.button(head, "‹ Cameras", () => this.closeViewer());
    this.viewerTitle = this.el("h2", "Camera", head);
    this.stage = this.el("div", undefined, this.viewer); this.stage.className = "stage";
    this.video = this.el("video", undefined, this.stage); this.video.playsInline = true; this.video.muted = true;
    this.bindViewerVideo(this.video);
    this.stagePreview = this.el("img", undefined, this.stage); this.stagePreview.className = "stage-preview";
    this.stagePreview.alt = "Camera preview"; this.stagePreview.hidden = true;
    this.badge = this.el("span", "Connecting", this.stage); this.badge.className = "badge";
    this.toolbar = this.el("div", undefined, this.viewer); this.toolbar.className = "toolbar";
    this.pauseButton = this.button(this.toolbar, "Pause", async () => {
      const video = this.activeVideo();
      if (!video) return;
      if (video.paused) await video.play(); else { this.stopPtz?.(); video.pause(); }
      this.setButtonIcon(this.pauseButton, video.paused ? "Play" : "Pause");
    });
    this.audioButton = this.button(this.toolbar, "Unmute", () => {
      const video = this.activeVideo();
      if (!video) return;
      const muted = !video.muted;
      video.muted = muted;
      this.video.muted = muted;
      if (this.nativePlayer) this.nativePlayer.muted = muted;
      this.setButtonIcon(this.audioButton, muted ? "Unmute" : "Mute");
      if (!muted && this.nativePlayer?.videoElement?.srcObject &&
          !this.nativePlayer.videoElement.srcObject.getAudioTracks().length && this.viewerKind === "live") {
        this.status.textContent = "WebRTC has no audio track. Trying the compatibility stream…";
        return this.liveView({}, true);
      }
      if (!muted && this.streamAudio === false) {
        this.status.textContent = "The recorder reports no audio on this stream. Try the HD stream.";
        this.setButtonIcon(this.audioButton, "No audio");
      }
      if (!muted) video.play()?.catch(() => {
        this.status.textContent = "The browser blocked audio. Try unmuting again.";
      });
    });
    const rotate = this.button(this.toolbar, "Rotate", () => this.toggleImmersive(this.viewer));
    const gridKey = this.button(this.toolbar, "Grid", () => this.openMultiView(this.entry.value));
    const fullscreen = this.button(this.toolbar, "Fullscreen", () => this.toggleImmersive(this.viewer));
    this.onFullscreenChange = () => {
      if (this.shadowRoot.fullscreenElement) this.nativeImmersive = true;
      else if (this.nativeImmersive) {
        this.nativeImmersive = false;
        this.exitImmersive();
      }
    };
    document.addEventListener("fullscreenchange", this.onFullscreenChange);
    this.orientationMedia = window.matchMedia("(orientation: landscape) and (max-height: 600px)");
    this.onOrientationChange = () => {
      if (this.orientationMedia.matches) {
        const target = !this.multiView.hidden ? this.multiView : !this.viewer.hidden ? this.viewer : null;
        if (target && !this.immersiveTarget) {
          this.autoImmersive = true;
          this.enterImmersive(target, false);
        }
      } else if (this.autoImmersive) this.exitImmersive();
    };
    this.orientationMedia.addEventListener("change", this.onOrientationChange);
    this.stage.addEventListener("pointerdown", () => this.revealImmersive(this.viewer));
    let swipe;
    this.stage.addEventListener("touchstart", event => {
      swipe = !this.zoomActive && event.touches.length === 1 && this.viewerKind === "live" && this.timelinePanel.hidden &&
        !this.immersiveTarget ? event.touches[0] : null;
    }, {passive:true});
    this.stage.addEventListener("touchcancel", () => { swipe = null; }, {passive:true});
    this.stage.addEventListener("touchend", event => {
      const start = swipe;
      swipe = null;
      if (!start || event.touches.length || this.viewerKind !== "live" || !this.timelinePanel.hidden) return;
      const end = event.changedTouches[0], dx = end.clientX - start.clientX;
      if (Math.abs(dx) < 65 || Math.abs(dx) < 2 * Math.abs(end.clientY - start.clientY)) return;
      const entry = this.entry.value;
      const cameras = this.devices.find(d => d.id === entry)?.cameras.filter(c => c.permissions.includes("live")) || [];
      const index = cameras.findIndex(c => String(c.id) === this.channel.value);
      const next = cameras[index + (dx < 0 ? 1 : -1)];
      if (index >= 0 && next) this.run(() => this.openCamera(entry, next.id));
    }, {passive:true});
    this.multiView.addEventListener("pointerdown", () => this.revealImmersive(this.multiView));
    this.liveQuality = "sub";
    this.qualityButton = this.button(this.toolbar, "SD", async () => {
      this.liveQuality = this.liveQuality === "sub" ? "main" : "sub";
      this.updateQualityButton();
      if (this.viewerKind !== "live") return;
      const prepared = this.liveQuality === "main" && this.takeFastHd();
      if (prepared) {
        this.liveTiming = this.beginFrameCheck("liveHD");
        this.applyStreamQuality(prepared.stream);
        await this.watch(prepared.stream,"live",{prepared});
      } else await this.liveView();
    });
    this.updateQualityButton();
    this.qualityButton.className = "quality";
    this.toolbar.insertBefore(this.qualityButton, gridKey);
    for (const key of [this.pauseButton, this.audioButton, this.qualityButton, gridKey, fullscreen])
      key.classList.add("transport-key");
    rotate.className = "secondary-key";
    this.button(this.toolbar, "Snapshot", () => this.saveFrame()).className = "capture-key";
    this.setupMediaTools();
    this.talkButton = this.button(this.toolbar, "Talk", () => this.openTalk());
    this.talkButton.className = "talk-key";
    this.talkButton.hidden = true;
    this.playbackButton = this.button(this.toolbar, "Playback", async () => {
      this.timelinePanel.hidden = !this.timelinePanel.hidden;
      this.stopPtz?.();
      this.ptzPanel.hidden = true;
      this.ptzButton.setAttribute("aria-expanded","false");
      this.ptzButton.hidden = !this.ptzSupported || this.viewerKind !== "live" || !this.timelinePanel.hidden;
      if (!this.timelinePanel.hidden) await this.loadTimeline();
    });
    this.liveButton = this.button(this.toolbar, "Live view", async () => {
      this.timelinePanel.hidden = true;
      await this.liveView();
    });
    this.timelinePanel = this.el("section", undefined, this.viewer); this.timelinePanel.hidden = true;
    this.timelinePanel.className = "timeline-panel";
    const timelineTools = this.el("div", undefined, this.timelinePanel); timelineTools.className = "timeline-tools";
    this.timelineDate = this.el("input", undefined, timelineTools); this.timelineDate.type = "date";
    this.timelineDate.setAttribute("aria-label", "Recording date");
    const zoom = this.el("div", undefined, timelineTools);
    this.button(zoom, "−", () => this.zoomTimeline(2)).setAttribute("aria-label", "Zoom out timeline");
    this.button(zoom, "+", () => this.zoomTimeline(0.5)).setAttribute("aria-label", "Zoom in timeline");
    const today = new Date();
    this.timelineDate.value = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,"0")}-${String(today.getDate()).padStart(2,"0")}`;
    this.timelineDate.onchange = () => this.run(() => this.loadTimeline());
    this.timelineBar = this.el("div", undefined, this.timelinePanel); this.timelineBar.className = "timeline";
    this.timelineBar.tabIndex = 0;
    this.timelineBar.setAttribute("role", "group");
    this.timelineBar.setAttribute("aria-label", "Recording timeline. Use arrow keys to seek and plus or minus to zoom.");
    this.timelineContent = this.el("div", undefined, this.timelineBar); this.timelineContent.className = "timeline-content";
    this.timelineHead = this.el("span", undefined, this.timelineBar); this.timelineHead.className = "playhead";
    this.timelineHead.setAttribute("aria-hidden", "true");
    this.timelineResizeObserver = new ResizeObserver(() => {
      const width = this.timelineBar.clientWidth;
      if (width && width !== this.timelineWidth) { this.timelineWidth = width; this.renderTimeline(); }
    });
    this.timelineResizeObserver.observe(this.timelineBar);
    this.timelineSlider = this.el("input", undefined, this.timelinePanel); this.timelineSlider.type = "range";
    this.timelineSlider.min = 0; this.timelineSlider.max = 86399; this.timelineSlider.step = "any"; this.timelineSlider.value = 0;
    this.timelineSlider.className = "time-slider"; this.timelineSlider.hidden = true;
    this.timelineWindow = 3600;
    this.bindTimelineGestures();
    const legend = this.el("div", undefined, this.timelinePanel); legend.className = "timeline-legend";
    for (const [name, color] of [["Recording","#2196f3"],["Access event","#50d7be"],["Intrusion event","#ff6464"],
      ["Person detected","#c59cff"],["Vehicle detected","#ffc45c"]]) {
      const label = this.el("span", name, legend); label.style.setProperty("--event-color", color);
    }
    this.timelineEventStatus = this.el("div", undefined, this.timelinePanel);
    this.timelineEventStatus.setAttribute("role", "status");
    this.timelineEventStatus.hidden = true;
    this.timelineRecordingStatus = this.el("div", undefined, this.timelinePanel);
    this.timelineRecordingStatus.setAttribute("role", "status");
    this.timelineRecordingStatus.hidden = true;
    this.timelineLabel = this.el("p", "", this.timelinePanel);
    this.timelineSlider.oninput = () => this.updateTimelineLabel();
    const timelineActions = this.el("div", undefined, this.timelinePanel); timelineActions.className = "timeline-actions";
    timelineActions.setAttribute("role", "group"); timelineActions.setAttribute("aria-label", "Playback controls");
    const back = this.button(timelineActions, "Back 10 seconds", () => this.shiftTimeline(-10));
    this.setButtonIcon(back, "Back 10 seconds"); back.querySelector("span").textContent = "−10s";
    this.timelinePlayButton = this.button(timelineActions, "Play", () => this.toggleTimelinePlayback());
    this.timelinePlayButton.className = "timeline-play";
    this.setButtonIcon(this.timelinePlayButton, "Play");
    const forward = this.button(timelineActions, "Forward 10 seconds", () => this.shiftTimeline(10));
    this.setButtonIcon(forward, "Forward 10 seconds"); forward.querySelector("span").textContent = "+10s";
    this.speedButton = this.button(timelineActions, "1×", () => {
      const rates = [1, 2, 4, 0.5];
      this.speedIndex = ((this.speedIndex || 0) + 1) % rates.length;
      if (this.viewerKind === "playback") {
        this.video.defaultPlaybackRate = this.video.playbackRate = rates[this.speedIndex];
      }
      this.updatePlaybackSpeedButton(rates[this.speedIndex]);
    });
    this.speedButton.className = "timeline-speed";
    this.updatePlaybackSpeedButton(1);
    this.el("small", "Drag to seek · Pinch to zoom", this.timelinePanel).className = "timeline-hint";
    this.button(this.timelinePanel, "Download recording", () => this.openExport());
    this.timelineAccess = this.el("div", undefined, this.timelinePanel);
    this.timelineAccess.className = "viewer-events";
    this.ptzButton = this.button(this.toolbar, "PTZ", () => { this.ptzPanel.hidden = !this.ptzPanel.hidden;
      if (this.ptzPanel.hidden) this.stopPtz?.();
      else if (!this.immersiveTarget) {
        this.ptzPanel.scrollIntoView({block:"nearest",behavior:"instant"});
      }
      this.ptzButton.setAttribute("aria-expanded", String(!this.ptzPanel.hidden));
      this.revealImmersive(this.viewer);
    });
    this.ptzPanel = this.el("section", undefined, this.viewer); this.ptzPanel.hidden = true;
    this.ptzPanel.className = "ptz-panel";
    this.el("h3", "PTZ control", this.ptzPanel);
    this.ptzControls = this.el("div", undefined, this.ptzPanel);
    this.ptzControls.className = "ptz-controls";
    this.ptzFeedback = this.el("small", "", this.ptzPanel);
    this.ptzFeedback.className = "ptz-feedback";
    this.ptzFeedback.setAttribute("role", "status");
    this.el("h3", "Event messages", this.viewer);
    this.eventList = this.el("div", undefined, this.viewer); this.eventList.className = "viewer-events";
    this.tools = this.el("div", undefined, main); this.tools.className = "tool-container";
    const nav = this.el("nav", undefined, this.tools); nav.className = "bottom-nav";
    nav.setAttribute("aria-label", "Hik Assistant navigation");
    main.insertBefore(nav, this.grid);
    this.toolTabs = new Map();
    for (const title of ["Cameras", "Smart Search", "Settings"]) {
      if (title === "Settings" && !this._hass.user?.is_admin) continue;
      const b = this.button(nav, title, () => this.openTool(title === "Cameras" ? null : title, true));
      this.setButtonIcon(b, title);
      this.toolTabs.set(title === "Cameras" ? null : title, b);
    }
    const home = this.button(nav, "Home", () => this.openOverview());
    this.setButtonIcon(home, "Home");
    this.updateNavBounds = () => {
      const bounds = this.getBoundingClientRect();
      this.style.setProperty("--hik-nav-left", `${Math.max(0, bounds.left)}px`);
      this.style.setProperty("--hik-nav-width", `${Math.min(bounds.width, window.innerWidth)}px`);
    };
    this.navResizeObserver = new ResizeObserver(this.updateNavBounds);
    this.navResizeObserver.observe(this);
    window.addEventListener("resize", this.updateNavBounds);
    // Let the browser finish constructing the initial view before measuring it.
    this.navBoundsFrame = requestAnimationFrame(this.updateNavBounds);
    const controls = this.el("section", undefined, this.tools);
    this.toolControls = controls;
    controls.hidden = true;
    const cameraHeading = this.el("h2", "Camera", controls);
    cameraHeading.className = "camera-heading";
    this.entry = this.el("select", undefined, controls);
    this.channel = this.el("select", undefined, controls);
    this.entry.setAttribute("aria-label", "Recorder");
    this.channel.setAttribute("aria-label", "Camera");
    this.compatible = this.field(controls, "Force H.264 conversion (uses CPU)", "checkbox");
    this.fastHd = this.field(controls, "Fast HD on this device (uses extra bandwidth and battery)", "checkbox");
    this.fastHd.parentElement.hidden = true;
    try { this.fastHd.checked = localStorage.getItem("hik-fast-hd-" + this._hass.user.id) === "on"; } catch {}
    this.fastHd.onchange = () => {
      if (!this.fastHd.checked) this.dropFastHd();
      try { localStorage.setItem("hik-fast-hd-" + this._hass.user.id, this.fastHd.checked ? "on" : "off"); }
      catch { this.status.textContent = "Fast HD preference applies to this session only."; }
    };
    this.purpose = this.field(controls, "Purpose of access");
    this.icon("Cameras", cameraHeading);
    this.purpose.placeholder = "e.g. incident review";
    this.purpose.maxLength = 128;
    const media = window.MediaSource || window.ManagedMediaSource;
    this.playbackNeedsCompatibility = !media?.isTypeSupported('video/mp4; codecs="hvc1.1.6.L93.B0"');
    this.compatible.checked = false;
    this.status = this.el("p", "", main);
    this.status.className = "panel-status"; this.status.setAttribute("role", "status");
    main.insertBefore(this.status, this.grid);
    this.notificationRetry = this.button(main, "Retry alert", () => this.handleNotificationLink());
    this.notificationRetry.hidden = true;
    main.insertBefore(this.notificationRetry, this.grid);
    this.entry.onchange = () => {
      if (this.activeTool === "Smart Search") {
        this.searchGeneration = (this.searchGeneration || 0) + 1;
        this.cancelPendingSearch();
        this.stopPlateLive();
        this.multiPlateGroups = null;
        this.results.replaceChildren();
        this.imageToken = this.imageRect = undefined;
        this.framePanel.hidden = true;
        this.imageSelection.textContent = "Select Search similar on a result to use AcuSearch.";
      }
      this.channels();
    };
    this.searchArea = this.el("section", undefined, this.tools);
    this.searchArea.className = "smart-search";
    this.searchArea.hidden = true;

    this.playbackArea = this.el("section", undefined, this.tools); this.playbackArea.hidden = true;
    this.el("h2", "Playback", this.playbackArea);
    this.el("p", "Select a camera above to open its recording timeline.", this.playbackArea);
    this.button(this.playbackArea, "Open recording timeline", async () => {
      const entry = this.entry.value, channel = Number(this.channel.value);
      const camera = this.devices?.find(d => d.id === entry)?.cameras.find(c => Number(c.id) === channel);
      if (!camera?.permissions.includes("playback")) throw new Error("Playback access is required.");
      this.showViewer();
      this.timelinePanel.hidden = false;
      await this.loadTimeline();
    });
    this.stopViewing = this.button(this.toolbar, "Stop viewing", () => {
      this.cancelTimelineSeek();
      return this.endWatch();
    });
    this.stopViewing.hidden = true;
    this.playbackButton.className = this.liveButton.className = "review-key";
    this.stopViewing.className = this.ptzButton.className = "secondary-key";
    this.framePanel = this.el("section", undefined, this.tools);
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
    this.liveAfterPlayback = this.button(this.tools, "View camera live", async () =>
      this.liveView(this.viewCamera));
    this.liveAfterPlayback.hidden = true;
    this.results = this.el("section", undefined, this.tools);
    this.settingsArea = this.el("div", undefined, this.tools); this.settingsArea.className = "settings-sections"; this.settingsArea.hidden = true;
    this.openTool(null);
    this._hass.connection.subscribeEvents(event => {
      const mark = event.data;
      const multiGroup = this.showingPlates && this.multiPlateGroups?.has(`${mark.entry_id}:${Number(mark.channel)}`);
      const liveGroup = this.plateLive?.channels.has(`${mark.entry_id}:${Number(mark.channel)}`);
      if (multiGroup || liveGroup)
        this.queuePlateLabelRefresh(mark.entry_id, Number(mark.channel));
      if (mark.entry_id === this.entry.value) this.refreshRecorderPlateList?.(mark).catch(() => {});
      if (mark.entry_id === this.entry.value && Number(mark.channel) === Number(this.channel.value)) {
        this.status.textContent = "Review marks updated";
        if (this.showingMarks) this.search("marks").catch(() => {});
        if (this.showingPlates && !multiGroup && !liveGroup)
          this.queuePlateLabelRefresh(mark.entry_id, Number(mark.channel));
      }
    }, "hik_assistant_plate_mark").then(unsubscribe => {
      if (this.isConnected) this.unsubscribe = unsubscribe; else unsubscribe();
    }).catch(() => {});
    this._hass.connection.subscribeEvents(event => {
      const plate = event.data;
      if (this.plateLive?.channels.has(`${plate.entry_id}:${Number(plate.channel_id)}`)) {
        this.schedulePlateRefresh(plate.entry_id, Number(plate.channel_id));
        return;
      }
      const group = this.showingPlates && this.multiPlateGroups?.get(`${plate.entry_id}:${Number(plate.channel_id)}`);
      if (group) {
        if (!group.notice?.isConnected) group.notice = this.button(this.status, `Refresh detections · ${plate.channel_id}`, async () => {
          group.notice.remove(); await group.refresh();
        });
        return;
      }
      if (plate.entry_id === this.entry.value && Number(plate.channel_id) === Number(this.channel.value)) {
        this.status.textContent = "New plate detected";
        if (this.showingPlates) {
          if (this.platePageLoaded) {
            this.button(this.status, "Refresh detections", () => this.search("plates"));
            return;
          }
          const end = new Date(this.end.value).getTime();
          if (Math.abs(Date.now() - end) < 120000) {
            const now = new Date(Date.now() + 60000);
            this.end.value = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,16);
          }
          this.search("plates").catch(() => {});
        }
      }
    }, "hik_assistant_plate_detected").then(unsubscribe => {
      if (this.isConnected) this.unsubscribePlates = unsubscribe; else unsubscribe();
    }).catch(() => {});
    this._hass.connection.subscribeEvents(event => this.queueViewerEventRefresh(event.data),
      "hik_assistant_event").then(unsubscribe => {
      if (this.isConnected) this.unsubscribeCameraEvents = unsubscribe; else unsubscribe();
    }).catch(() => {});
    this._hass.connection.subscribeEvents(event => this.queueViewerEventRefresh(event.data),
      "hik_assistant_event_image_ready").then(unsubscribe => {
      if (this.isConnected) this.unsubscribeImageReady = unsubscribe; else unsubscribe();
    }).catch(() => {});
    await this.run(async () => {
      const {data:info, error} = await devicesRequest;
      if (error) throw error;
      this.devices = info.devices;
      this.el("p", "User ID: " + info.user_id, controls);
      for (const d of this.devices) this.el("option", d.name, this.entry).value = d.id;
      this.channels();
      this.renderGrid();
      this.onPreviewVisibility = () => {
        if (document.hidden) this.clearEventWarmup();
        else this.refreshTiles();
      };
      document.addEventListener("visibilitychange", this.onPreviewVisibility);
      this.panelPath = location.pathname;
      this.onLocationChanged = () => this.run(() => this.handleNotificationLink());
      window.addEventListener("location-changed", this.onLocationChanged);
      window.addEventListener("popstate", this.onLocationChanged);
      await this.handleNotificationLink();
    });
  }
  buildSearch() {
    if (this.searchInitialized) return;
    this.searchInitialized = true;
    this.el("h2", "Smart Search", this.searchArea);
    const modes = this.el("div", undefined, this.searchArea); modes.className = "search-modes";
    this.searchModeButtons = new Map();
    for (const mode of ["ANPR", "AcuSeek", "AcuSearch"]) {
      this.searchModeButtons.set(mode, this.button(modes, mode, () => this.setSearchMode(mode)));
    }
    this.searchFields = this.el("div", undefined, this.searchArea);
    const searchArea = this.searchArea;
    this.searchArea = this.searchFields;
    const now = new Date();
    const local = d => new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0,19);
    this.start = this.field(this.searchArea, "From", "datetime-local");
    this.end = this.field(this.searchArea, "Until", "datetime-local");
    this.start.step = this.end.step = "1";
    this.start.value = local(new Date(now - 3600000));
    this.end.value = local(now);
    const ranges = this.el("div", undefined, this.searchArea);
    for (const [label, days] of [["Today", 0], ["3 Days", 3], ["7 Days", 7]]) {
      this.button(ranges, label, () => {
        const until = new Date(), from = new Date(until);
        if (days === 0) from.setHours(0, 0, 0, 0);
        else from.setTime(until.getTime() - days * 86400000);
        this.start.value = local(from); this.end.value = local(until);
      });
    }
    this.el("p", "Intelligent, event and ANPR searches support up to 7 days. Recording playback searches support 24 hours.", this.searchArea);
    this.seekOptions = this.el("div", undefined, this.searchArea);
    this.seekOptions.className = "seek-options";
    this.text = this.field(this.seekOptions, "AcuSeek description");
    const languageLabel = this.el("label", "AcuSeek language", this.seekOptions);
    this.seekLanguage = this.el("select", undefined, languageLabel);
    this.el("option", "English", this.seekLanguage).value = "English";
    this.text.oninput = () => { this.seekExample = null; this.seekExamples.value = ""; };
    const examplesLabel = this.el("label", "Recorder search examples", this.seekOptions);
    this.seekExamples = this.el("select", undefined, examplesLabel);
    this.el("option", "Choose an example", this.seekExamples).value = "";
    this.seekExamples.onchange = () => {
      const example = this.exampleTerms?.find(item => String(item.key) === this.seekExamples.value);
      this.seekExample = example || null;
      if (example) this.text.value = example.text;
    };
    this.seekLanguage.onchange = () => { this.clearSeekAttributes(); this.loadSeekExamples(); };
    this.seekExamplesStatus = this.el("small", "", this.seekOptions);
    this.seekExamplesStatus.setAttribute("role", "status");
    this.retrySeekExamples = this.button(this.seekOptions, "Retry examples", () => this.loadSeekExamples());
    this.retrySeekExamples.hidden = true;
    const typeLabel = this.el("label", "AcuSeek target", this.seekOptions);
    this.targetType = this.el("select", undefined, typeLabel);
    for (const type of ["all", "human", "vehicle", "nonmotorVehicle", "item", "animal"]) {
      this.el("option", type, this.targetType).value = type;
    }
    this.seekAttributes = this.el("div", undefined, this.seekOptions);
    this.seekAttributes.className = "seek-attributes";
    const attributeDetails = this.el("details", undefined, this.seekAttributes);
    this.el("summary", "Search by attributes", attributeDetails);
    this.targetType.onchange = () => this.clearSeekAttributes();
    this.button(attributeDetails, "Load target attributes", () => this.loadSeekAttributes());
    this.seekAttributeStatus = this.el("small", "", attributeDetails);
    this.seekAttributeStatus.setAttribute("role", "status");
    this.seekAttributeFields = this.el("div", undefined, attributeDetails);
    this.seekGenerate = this.button(attributeDetails, "Build description", () => this.buildSeekDescription());
    this.seekGenerate.hidden = true;
    this.similarity = this.field(this.seekOptions, "Minimum similarity (%)", "number");
    this.similarity.min = 0; this.similarity.max = 100; this.similarity.step = 1; this.similarity.value = 60;
    this.indexedEventFilter = this.field(this.seekOptions, "Indexed event type contains");
    this.indexedEventFilter.placeholder = "For example, motion";
    this.indexedEventFilter.maxLength = 64;
    this.el("small", "Browse uses the first selected camera and requires playback access.", this.seekOptions);
    this.searchCameraPicker = this.el("div");
    this.searchCameraPicker.className = "recorder-scope";
    modes.after(this.searchCameraPicker);
    this.searchRecorder = this.el("label", "Recorder", this.searchCameraPicker);
    this.searchCameraCount = this.el("small", "", this.searchCameraPicker);
    this.searchCameraCount.setAttribute("role", "status");
    const filters = this.el("details", undefined, this.searchCameraPicker);
    this.el("summary", "Filter cameras", filters);
    const channelLabel = this.el("label", "Intelligent search cameras", filters);
    this.searchCameraLabel = channelLabel;
    this.searchChannels = this.el("select", undefined, channelLabel);
    this.searchChannels.multiple = true;
    this.searchChannels.size = 4;
    this.searchChannels.onchange = () => {
      this.searchStatusGeneration = (this.searchStatusGeneration || 0) + 1;
      this.seekStatus.textContent = "";
      this.updateSearchCameraCount();
    };
    const cameraActions = this.el("div", undefined, filters);
    cameraActions.className = "search-modes";
    this.button(cameraActions, "Select all cameras", () => this.selectSearchCameras(true));
    this.button(cameraActions, "Clear selection", () => this.selectSearchCameras(false));
    this.channel.onchange = () => this.updatePlateListAccess();
    this.imageSelection = this.el("p", "Select Search similar on a result to use AcuSearch.", this.searchArea);
    this.plateFilter = this.field(this.searchArea, "ANPR plate filter");
    const actions = this.el("div", undefined, this.searchArea);
    this.searchAction = this.button(actions, "Search", () => this.search(
      {ANPR:"plates", AcuSeek:"seek", AcuSearch:"search"}[this.searchMode]));
    this.searchActionArea = actions;
    this.findFrames = this.button(actions, "Find event images", () => this.search("events"));
    this.seekStatusButton = this.button(actions, "AcuSeek status", () => this.searchStatus("seek_status", "acuseek"));
    this.searchStatusButton = this.button(actions, "AcuSearch status", () => this.searchStatus("search_status", "acusearch"));
    this.seekStatus = this.el("p", "", this.searchArea);
    this.seekStatus.style.whiteSpace = "pre-line";
    this.seekStatus.setAttribute("role", "status");
    const tools = this.el("div", undefined, this.searchArea);
    tools.className = "search-camera-tools";
    this.searchSingle = this.el("label", "Camera for live view and plate list only", tools);
    this.button(tools, "Live view", async () => this.liveView());
    {
      const list = this.el("details", undefined, this.searchArea);
      list.className = "plate-list";
      this.plateListPanel = list;
      list.hidden = !this._hass.user?.is_admin;
      this.el("summary", "Recorder plate list", list);
      const plate = this.field(list, "Plate number");
      const group = this.el("select", undefined, list);
      group.setAttribute("aria-label", "Recorder plate group");
      this.el("option", "NVR allowlist", group).value = "1";
      this.el("option", "NVR blocklist", group).value = "0";
      const writeScope = this.plateScope(list);
      this.button(list, "Update NVR list", () => this.updateNvrList(plate.value, Number(group.value), writeScope.value));
      const results = this.el("div", undefined, list);
      results.className = "plate-list-results";
      results.setAttribute("aria-live", "polite");
      let generation = 0, reviewed = null, revision = null, resolvedScope = null, loading = 0;
      const load = async (scope, offset, current, quiet = false) => {
        loading++;
        if (!offset && !quiet) results.textContent = "Loading recorder plate list…";
        try {
          const data = await this.api("nvr_plate_list", {...scope, offset,
            ...(quiet && revision ? {sync:true, revision} : {})});
          if (current !== generation || scope.entry !== this.entry.value || scope.channel !== Number(this.channel.value)) return;
          if (quiet && (data.unchanged || data.revision && data.revision === revision)) return;
          if (!offset) {
            results.replaceChildren();
            reviewed = scope; revision = data.revision || null; resolvedScope = data.scope;
            this.el("p", `${data.total} matching ${data.scope === "channel" ? "camera" : "recorder-wide"} plates`, results);
          }
          for (const row of data.rows) {
            this.button(results, `${row.plate} · ${row.group === 1 ? "Allowlist" : "Blocklist"}`, () => {
              plate.value = row.plate;
              group.value = String(row.group);
            });
          }
          if (data.nextOffset != null) {
            const more = this.button(results, "Load more plates", async () => {
              more.remove();
              await load(scope, data.nextOffset, current);
            });
          }
        } catch (error) {
          if (current === generation && !quiet) this.el("p", `Plate list unavailable: ${error.message}`, results);
          throw error;
        } finally { loading--; }
      };
      this.refreshRecorderPlateList = async (mark = null) => {
        if (!this.isConnected || document.hidden || this.activeTool !== "Smart Search" || !list.open || !reviewed || loading ||
            reviewed.entry !== this.entry.value || reviewed.channel !== Number(this.channel.value)) return;
        if (mark && resolvedScope === "channel" && Number(mark.channel) !== reviewed.channel) return;
        await load(reviewed, 0, ++generation, true);
      };
      const reviewCurrent = () => {
        reviewed = null; revision = null; resolvedScope = null;
        return load({entry:this.entry.value, channel:Number(this.channel.value),
          query:plate.value, scope:writeScope.value}, 0, ++generation);
      };
      list.addEventListener("toggle", () => {
        if (list.open) reviewCurrent().catch(() => {});
        else { generation++; reviewed = null; }
      });
      writeScope.addEventListener("change", () => {
        if (list.open) reviewCurrent().catch(() => {});
      });
      this.channel.addEventListener("change", () => {
        if (list.open) reviewCurrent().catch(() => {});
      });
      this.plateListTimer = setInterval(() => this.refreshRecorderPlateList().catch(() => {}), 60000);
      const review = this.button(list, "Review recorder list", reviewCurrent);
      list.insertBefore(review, results);
    }
    this.searchArea = searchArea;
    this.setSearchMode("ANPR");
  }
  cameraKey(entry, channel) { return JSON.stringify([entry,Number(channel)]); }
  setupGroups() {
    const owner = this._hass.user?.id;
    const key = "hik-views-" + owner;
    let groups = [], large = false;
    try {
      const saved = JSON.parse(localStorage.getItem(key));
      groups = (saved?.groups || []).filter(g => typeof g?.name === "string" && Array.isArray(g.members));
      large = saved?.large === true;
    } catch (_) { /* Browser storage can be unavailable. */ }
    const toolbar = this.el("div", undefined, this.grid);
    toolbar.className = "camera-views";
    const select = this.el("select", undefined, toolbar);
    select.setAttribute("aria-label","Camera group");
    const save = () => {
      if (owner !== this._hass.user?.id) return;
      try { localStorage.setItem(key, JSON.stringify({groups,large})); }
      catch (_) { this.status.textContent = "Browser storage unavailable. Changes apply until reload."; }
    };
    const edit = index => {
      const group = groups[index];
      const {dialog,status} = this.mediaWindow(group ? "Edit camera group" : "New camera group");
      status.textContent = "Saved for your account in this browser.";
      const form = this.el("div",undefined,dialog);
      form.className = "group-editor";
      const name = this.field(form,"Group name");
      name.maxLength = 40;
      name.value = group?.name || "";
      const checks = [];
      for (const device of this.devices) {
        const cameras = device.cameras.filter(c => c.permissions.includes("live"));
        if (!cameras.length) continue;
        this.el("h3",device.name,form);
        for (const camera of cameras) {
          const check = this.field(form,camera.name,"checkbox");
          check.value = this.cameraKey(device.id,camera.id);
          check.checked = !!group?.members.includes(check.value);
          checks.push(check);
        }
      }
      this.button(form,"Save group",() => {
        const members = checks.filter(check => check.checked).map(check => check.value);
        const title = name.value.trim();
        if (!title || !members.length) { status.textContent = "Name your group and select at least one camera."; return; }
        if (groups.some((g,i) => i !== index && g.name.toLowerCase() === title.toLowerCase())) {
          status.textContent = "Choose a unique group name."; return;
        }
        // Keep cameras currently hidden by an offsite policy when editing remotely.
        const available = new Set(checks.map(c => c.value));
        groups[index] = {name:title,members:members.concat((group?.members || []).filter(id => !available.has(id)))};
        save(); dialog.close(); update(index);
      }).className = "save-group";
      if (group) {
        const remove = this.button(form,"Delete group",() => {
          if (remove.textContent === "Delete group") { remove.textContent = "Confirm deletion"; return; }
          groups.splice(index,1);
          save(); dialog.close(); update(-1);
        });
        remove.className = "delete-group";
      }
      name.focus();
    };
    this.button(toolbar,"New group",() => edit(groups.length));
    const change = this.button(toolbar,"Edit group",() => edit(Number(select.value)));
    const size = this.button(toolbar,"Large tiles",() => {
      large = !large;
      this.grid.classList.remove("list-mode");
      this.updateLayoutIcon();
      save(); setSize();
    });
    const setSize = () => {
      this.grid.classList.toggle("large-tiles",large);
      size.setAttribute("aria-pressed",String(large));
    };
    const launch = this.button(toolbar,"Group live grid",() => this.openMultiView(null,groups[Number(select.value)]));
    launch.className = "grid-launch";
    this.icon("Grid",launch);
    const empty = this.el("p","No cameras in this group are currently available.",this.grid);
    const update = index => {
      select.replaceChildren();
      this.el("option","All cameras",select).value = "-1";
      groups.forEach((g,i) => { this.el("option",g.name,select).value = i; });
      select.value = String(index);
      const group = groups[index];
      const members = new Set(group?.members);
      let count = 0;
      for (const tile of this.tiles) {
        tile.tile.hidden = !!group && !members.has(this.cameraKey(tile.entry,tile.channel));
        if (!tile.tile.hidden) count++;
      }
      for (const section of this.grid.querySelectorAll(".device-group")) {
        const n = section.querySelectorAll(".camera-tile:not([hidden])").length;
        section.hidden = !n;
        section.querySelector(".grid-launch").hidden = !!group;
        section.querySelector(".group-count").textContent = n + (n === 1 ? " camera" : " cameras");
      }
      empty.hidden = !group || count > 0;
      launch.hidden = !group || !count;
      change.hidden = !group;
    };
    select.onchange = () => update(Number(select.value));
    setSize();
    return () => { toolbar.hidden = !this.tiles.length; update(-1); };
  }
  renderGrid() {
    this.clearEventWarmup();
    this.cancelTileLoads();
    this.tileObserver?.disconnect();
    for (const tile of this.tiles || []) if (tile.url) URL.revokeObjectURL(tile.url);
    this.grid.replaceChildren();
    this.tiles = [];
    const syncGroups = this.setupGroups();
    const count = (this.devices || []).reduce((n, d) => n + d.cameras.filter(c => c.permissions.includes("live")).length, 0);
    if (this.workspaceCount) this.workspaceCount.textContent = count + (count === 1 ? " camera available" : " cameras available");
    for (const device of this.devices || []) {
      const cameras = device.cameras.filter(c => c.permissions.includes("live"));
      if (!cameras.length) continue;
      const group = this.el("div", undefined, this.grid); group.className = "device-group";
      const groupHead = this.el("div", undefined, group); groupHead.className = "group-heading";
      const groupTitle = this.el("div", undefined, groupHead);
      this.el("h2", device.name, groupTitle);
      this.el("p", cameras.length + (cameras.length === 1 ? " camera" : " cameras"), groupTitle).className = "group-count";
      const gridButton = this.button(groupHead, "Live grid", () => this.openMultiView(device.id));
      this.icon("Grid", gridButton);
      gridButton.className = "grid-launch";
      const tiles = this.el("div", undefined, group); tiles.className = "camera-grid";
      const expand = this.button(groupHead, "", () => {
        tiles.hidden = !tiles.hidden;
        expand.setAttribute("aria-expanded", String(!tiles.hidden));
      });
      expand.className = "compact-icon";
      expand.setAttribute("aria-label", "Cameras on " + device.name);
      expand.setAttribute("aria-expanded", "true");
      this.icon("Expand", expand);
      for (const camera of cameras) {
        const tile = this.el("button", undefined, tiles); tile.className = "camera-tile";
        tile.setAttribute("aria-label", `View ${camera.name} live`);
        const img = this.el("img", undefined, tile); img.alt = ""; img.decoding = "async";
        const time = this.el("span", "Loading…", tile); time.className = "tile-time";
        this.el("span", camera.name, tile).className = "tile-label";
        // Start loading the fallback player while the user approaches a camera.
        // Avoid speculative downloads on data-saving connections.
        const preparePlayer = () => {
          if (navigator.connection?.saveData) return;
          this.prepareFeed(device.id,camera.id,this.liveQuality,true);
          this.warmHls().catch(() => {});
          if (window.loadCardHelpers) this.ensureNativePlayer().catch(() => {});
        };
        tile.addEventListener("pointerenter", preparePlayer, {once:true});
        tile.addEventListener("focus", preparePlayer, {once:true});
        tile.addEventListener("touchstart", preparePlayer, {once:true, passive:true});
        tile.onclick = () => this.run(() => this.openCamera(device.id, camera.id));
        this.tiles.push({entry:device.id, channel:camera.id, img, time, tile,
          shared:device.sharedVideo, ptz:/ptz/i.test(camera.name), linked:camera.linkedEvents,
          canReview:camera.permissions.includes("playback")});
      }
    }
    syncGroups();
    if (!this.tiles.length) this.el("p", "No cameras available for live viewing.", this.grid);
    if (window.IntersectionObserver) {
      const lookup = new WeakMap(this.tiles.map(tile => [tile.tile, tile]));
      this.tileObserver = new IntersectionObserver(entries => {
        for (const entry of entries) {
          const tile = lookup.get(entry.target);
          if (!tile) continue;
          tile.nearViewport = entry.isIntersecting;
          if (!entry.isIntersecting) tile.controller?.abort();
          else if (this.tileRefreshDue(tile)) this.queueTile(tile);
        }
        this.scheduleTileRefresh();
      }, {rootMargin:"150px"});
      for (const tile of this.tiles) this.tileObserver.observe(tile.tile);
    } else this.refreshTiles();
  }
  setGridVisible(visible) {
    if (!this.grid || this.grid.hidden === !visible) return;
    this.grid.hidden = !visible;
    if (!visible) this.cancelTileLoads();
    else requestAnimationFrame(() => this.refreshTiles());
  }
  cancelTileLoads() {
    this.stopEventWarmup();
    clearTimeout(this.previewTimer);
    // Requests may outlive a grid rebuild. Track them independently of the
    // current tile list so hiding the grid cancels every in-flight download.
    for (const controller of this.tileControllers || []) controller.abort();
    for (const tile of this.tileQueue || []) tile.pending = false;
    this.tileQueue = [];
  }
  refreshTiles() {
    if (document.hidden || this.grid.hidden) return;
    for (const tile of this.tiles || []) {
      // Reuse visibility observations to avoid forcing layout on every tile.
      let near = tile.nearViewport;
      if (near === undefined) {
        const rect = tile.tile.getBoundingClientRect();
        near = rect.bottom >= -150 && rect.top <= window.innerHeight + 150;
      }
      if (near && this.tileRefreshDue(tile)) this.queueTile(tile);
    }
    this.scheduleTileRefresh();
  }
  scheduleTileRefresh() {
    clearTimeout(this.previewTimer);
    if (document.hidden || this.grid?.hidden || !this.isConnected) return;
    this.scheduleVideoWarmup();
    this.scheduleEventWarmup();
    const now = Date.now();
    let next = Infinity;
    for (const tile of this.tiles || []) {
      if (tile.pending || tile.denied || tile.nearViewport === false) continue;
      const due = Math.max(tile.retryAt || 0, tile.loadedAt ? tile.loadedAt + 60000 : 0);
      if (due > now) next = Math.min(next, due);
    }
    if (Number.isFinite(next))
      this.previewTimer = setTimeout(() => this.refreshTiles(), Math.max(50, next - now));
  }
  tileRefreshDue(tile) {
    const now = Date.now();
    return !tile.denied && (!tile.retryAt || now >= tile.retryAt) &&
      (!tile.loadedAt || now - tile.loadedAt >= 60000);
  }
  queueTile(tile) {
    if (!tile || tile.pending || !this.isConnected || this.grid.hidden) return;
    tile.pending = true;
    (this.tileQueue ||= []).push(tile);
    const drain = () => {
      while ((this.tileActive || 0) < 4 && this.tileQueue.length && this.isConnected) {
        const next = this.tileQueue.shift();
        if (!next.tile.isConnected || this.grid.hidden || next.nearViewport === false) {
          next.pending = false;
          continue;
        }
        this.tileActive = (this.tileActive || 0) + 1;
        this.loadTile(next).finally(() => {
          next.pending = false; this.tileActive--; drain();
          if (next.cancelled && next.nearViewport && !this.grid.hidden && next.tile.isConnected) {
            next.cancelled = false;
            this.queueTile(next);
          }
          this.scheduleTileRefresh();
        });
      }
    };
    drain();
  }
  async loadTile(tile) {
    if (!tile.tile.isConnected) return;
    tile.cancelled = false;
    const controller = tile.controller = new AbortController();
    (this.tileControllers ||= new Set()).add(controller);
    try {
      const response = await this._hass.fetchWithAuth(`/api/hik_assistant/explorer/preview/${encodeURIComponent(tile.entry)}/${tile.channel}`, {signal:controller.signal});
      if (!response.ok) {
        if (response.status === 401 || response.status === 403) tile.denied = true;
        throw new Error();
      }
      const blob = await response.blob();
      if (!tile.tile.isConnected || controller.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      if (tile.url) URL.revokeObjectURL(tile.url);
      tile.url = url; tile.img.src = url;
      tile.failures = 0; tile.retryAt = 0;
      const stamp = new Date(response.headers.get("X-Preview-Time"));
      tile.loadedAt = isNaN(stamp) ? Date.now() : Math.min(Date.now(), stamp.getTime());
      if (response.headers.get("X-Preview-Refreshing") === "1") {
        // Recheck promptly when the server is replacing a stale preview.
        tile.loadedAt = 0;
        tile.retryAt = Date.now() + 1000;
      } else if (Date.now() - tile.loadedAt >= 60000) tile.retryAt = Date.now() + 15000;
      tile.time.textContent = isNaN(stamp) ? "Preview" : stamp.toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"});
    } catch (_) {
      if (!controller.signal.aborted) {
        tile.time.textContent = "Preview unavailable";
        tile.failures = (tile.failures || 0) + 1;
        tile.retryAt = Date.now() + Math.min(300000, 15000 * 2 ** Math.min(tile.failures - 1, 5));
      }
    } finally {
      this.tileControllers.delete(controller);
      tile.cancelled = controller.signal.aborted;
      if (tile.controller === controller) tile.controller = null;
    }
  }
  revealImmersive(target) {
    if (this.immersiveTarget !== target) return;
    target.classList.remove("controls-hidden");
    clearTimeout(this.immersiveTimer);
    if (target !== this.viewer || this.ptzPanel?.hidden !== false)
      this.immersiveTimer = setTimeout(() => target.classList.add("controls-hidden"), 4000);
  }
  enterImmersive(target, requestNative = true) {
    if (!target || target.hidden) return;
    if (this.immersiveTarget && this.immersiveTarget !== target) this.exitImmersive();
    this.immersiveTarget = target;
    target.classList.add("immersive");
    this.revealImmersive(target);
    if (requestNative && target.requestFullscreen && !this.shadowRoot.fullscreenElement) {
      target.requestFullscreen().then(() => {
        try { screen.orientation?.lock?.("landscape")?.catch(() => {}); } catch (_) {}
      }).catch(() => {});
    }
  }
  exitImmersive() {
    const target = this.immersiveTarget;
    this.immersiveTarget = null;
    this.autoImmersive = false;
    clearTimeout(this.immersiveTimer);
    target?.classList.remove("immersive", "controls-hidden");
    if (target && this.shadowRoot?.fullscreenElement === target && document.exitFullscreen)
      document.exitFullscreen().catch(() => {});
    try { screen.orientation?.unlock?.(); } catch (_) {}
  }
  toggleImmersive(target) {
    if (this.immersiveTarget === target) this.exitImmersive();
    else this.enterImmersive(target);
  }
  closeMultiView() {
    if (this.immersiveTarget === this.multiView) this.exitImmersive();
    this.multiGeneration = (this.multiGeneration || 0) + 1;
    this.multiCards = [];
    if (this.multiView) {
      this.multiView.replaceChildren();
      this.multiView.hidden = true;
    }
    this.setGridVisible(true);
  }
  async openMultiView(entry, group = null) {
    const device = this.devices?.find(d => d.id === entry);
    if (!device && !group) throw new Error("Recorder unavailable.");
    const members = new Set(group?.members);
    const cameras = (group ? this.devices : [device]).flatMap(d => d.cameras
      .filter(c => c.permissions.includes("live") && (!group || members.has(this.cameraKey(d.id,c.id))))
      .map(c => ({...c,entry:d.id,key:this.cameraKey(d.id,c.id)})));
    if (!cameras.length) throw new Error("No cameras available.");
    if (this.activeTool) this.openTool(null, true);
    if (this.immersiveTarget === this.viewer) this.exitImmersive();
    const generation = this.multiGeneration = (this.multiGeneration || 0) + 1;
    clearInterval(this.accessEventTimer);
    await this.endWatch();
    if (generation !== this.multiGeneration) return;
    this.viewer.hidden = true;
    this.setGridVisible(false);
    this.multiView.hidden = false;
    this.multiView.replaceChildren();
    this.multiCards = [];
    this.el("h2", (group || device).name + " · Live grid", this.multiView);
    const controls = this.el("div", undefined, this.multiView);
    controls.className = "grid-controls";
    this.button(controls, "‹ Cameras", () => this.closeMultiView());
    const rotateGrid = this.button(controls, "Rotate / fullscreen", () => this.toggleImmersive(this.multiView));
    this.setButtonIcon(rotateGrid, "Rotate / fullscreen");
    const layout = this.el("select", undefined, controls);
    layout.setAttribute("aria-label", "Cameras per page");
    for (const count of [1, 2, 4, 8, 9, 12, 16]) this.el("option", count + (count === 1 ? " camera" : " cameras"), layout).value = count;
    layout.value = group ? String([1,2,4,8,9,12,16].find(n => n >= cameras.length) || 16) : "4";
    const pageLabel = this.el("span", "", controls);
    const grid = this.el("div", undefined, this.multiView);
    grid.className = "live-grid";
    const actions = this.el("div", undefined, this.multiView);
    actions.className = "split-actions";
    let page = 0;
    let selected = cameras[0];
    const select = camera => {
      const entry = camera.entry;
      selected = camera;
      for (const card of this.multiCards || []) card.classList.toggle("selected", card.cameraKey === camera.key);
      actions.replaceChildren();
      this.el("span", "Selected · " + camera.name, actions);
      this.button(actions, "Single view", () => this.openCamera(entry, camera.id));
      this.button(actions, "Snapshot", () => {
        const card = this.multiCards.find(item => item.cameraKey === camera.key);
        return this.saveFrame(card?.nativePlayer?.videoElement || card?.video || null, camera.name);
      });
      if (camera.permissions.includes("playback")) this.button(actions, "Playback", async () => {
        await this.openCamera(entry, camera.id);
        this.playbackButton.click();
      });
      if (camera.permissions.includes("ptz")) this.button(actions, "PTZ", async () => {
        await this.openCamera(entry, camera.id);
        if (!this.ptzButton.hidden) this.ptzButton.click();
      });
      this.button(actions, "Rotate / fullscreen", () => this.toggleImmersive(this.multiView));
      this.revealImmersive(this.multiView);
    };
    const previous = this.button(controls, "Previous", () => { page--; render(); });
    const next = this.button(controls, "Next", () => { page++; render(); });
    const render = () => {
      if (generation !== this.multiGeneration) return;
      const count = Number(layout.value);
      const pages = Math.max(1, Math.ceil(cameras.length / count));
      page = Math.max(0, Math.min(page, pages - 1));
      // Keep overlapping players mounted when changing the split layout.
      // Removing a live card closes its recorder session.
      const previousCards = new Map((this.multiCards || []).map(card => [card.cameraKey, card]));
      const visibleCameras = cameras.slice(page * count, (page + 1) * count);
      const visibleIds = new Set(visibleCameras.map(camera => camera.key));
      for (const [id, card] of previousCards) if (!visibleIds.has(id)) card.remove();
      this.multiCards = [];
      grid.classList.toggle("eight", count === 8);
      grid.classList.toggle("pair", count === 2);
      const columns = count === 8 || count === 12 ? 4 : Math.ceil(Math.sqrt(count));
      grid.style.setProperty("--columns", String(columns));
      grid.style.setProperty("--grid-ratio", String(16 / 9 * columns ** 2 / count));
      pageLabel.textContent = (page + 1) + " / " + pages;
      previous.disabled = page === 0;
      next.disabled = page >= pages - 1;
      previous.hidden = next.hidden = pageLabel.hidden = pages <= 1;
      if (!selected || !visibleIds.has(selected.key)) selected = visibleCameras[0];
      let cursor = grid.firstElementChild;
      for (const camera of visibleCameras) {
        let card = previousCards.get(camera.key);
        if (!card) {
          card = document.createElement("hik-assistant-camera");
          card.setAttribute("compact", "");
          card.setConfig({entry:camera.entry, channel:camera.id, name:camera.name, mode:"live", quality:"sub"});
          card.cameraKey = camera.key;
          card.hass = this._hass;
          card.cameraChannel = camera.id;
          card.onOpen = () => select(camera);
        }
        this.multiCards.push(card);
        if (card !== cursor) grid.insertBefore(card, cursor);
        cursor = card.nextElementSibling;
      }
      if (selected) select(selected);
    };
    layout.onchange = () => { page = 0; render(); };
    try {
      if (!document.createElement("hik-assistant-camera").setConfig)
        await import("/hik-assistant-static/camera-card.js");
      if (!document.createElement("hik-assistant-camera").setConfig) throw new Error("Camera card unavailable.");
      render();
      if (this.orientationMedia?.matches && !this.immersiveTarget) {
        this.autoImmersive = true;
        this.enterImmersive(this.multiView, false);
      }
    } catch (error) {
      if (generation === this.multiGeneration) {
        this.closeMultiView();
        throw new Error("Live grid could not load. " + (error.message || ""));
      }
    }
  }
  showViewer(kind = "live") {
    if (this.activeTool) this.openTool(null, true);
    const camera = this.devices?.find(d => d.id === this.entry.value)?.cameras
      .find(c => String(c.id) === this.channel.value);
    if (!camera) return;
    if (this.multiView && !this.multiView.hidden) this.closeMultiView();
    this.setGridVisible(false); this.viewer.hidden = false;
    if (this.orientationMedia?.matches && !this.immersiveTarget) {
      this.autoImmersive = true;
      this.enterImmersive(this.viewer, false);
    }
    this.viewerKind = kind;
    this.talkButton.hidden = kind !== "live" || !camera.permissions.includes("talk");
    this.viewerTitle.textContent = camera.name;
    this.badge.textContent = kind === "live" ? "● Live" : "● Playback";
    this.playbackButton.hidden = !camera.permissions.includes("playback");
    this.qualityButton.hidden = kind !== "live";
    this.liveButton.hidden = !camera.permissions.includes("live") || kind === "live";
    this.disposePtz?.();
    this.ptzButton.setAttribute("aria-expanded", "false");
    this.ptzButton.hidden = true;
    this.ptzSupported = false;
    this.ptzPanel.hidden = true;
  }
  async openCamera(entry, channel) {
    clearTimeout(this.viewerHistoryStartTimer);
    this.startViewerHistory = null;
    this.cancelViewerHistoryRequest();
    clearInterval(this.accessEventTimer);
    if (this.onViewerVisibility) document.removeEventListener("visibilitychange", this.onViewerVisibility);
    this.historyObserver?.disconnect();
    this.viewerHistory = null;
    this.thumbnailController?.abort();
    this.thumbnailController = new AbortController();
    this.selectCamera(entry, channel);
    this.showViewer();
    const tile = this.tiles?.find(t => t.entry === entry && t.channel === channel);
    if (this.stagePreview) {
      this.stagePreview.hidden = !tile?.url;
      if (tile?.url) this.stagePreview.src = tile.url;
    }
    this.eventList.replaceChildren();
    const camera = this.devices.find(d => d.id === entry).cameras.find(c => c.id === channel);
    if (camera.permissions.includes("live")) this.liveView().catch(error => {
      if (this.entry.value === entry && Number(this.channel.value) === channel) {
        this.badge.textContent = "Live video unavailable";
        this.status.textContent = error.message;
        this.liveButton.hidden = false;
      }
    });
    else this.badge.textContent = "Live access unavailable";
    if (camera.permissions.includes("playback"))
      this.el("p", "Loading event history…", this.eventList);
    if (camera.permissions.includes("playback")) {
      // Give video the first turn, but never wait for a keyframe to load history.
      let started = false;
      const startHistory = () => {
        if (started || this.startViewerHistory !== startHistory || this.viewer.hidden || this.entry.value !== entry || Number(this.channel.value) !== Number(channel)) return;
        started = true;
        clearTimeout(this.viewerHistoryStartTimer);
        this.loadViewerEvents(entry, channel).catch(error => {
          if (error.name !== "AbortError" && this.entry.value === entry && Number(this.channel.value) === channel)
            this.el("p", "Event history is currently unavailable.", this.eventList);
        });
      };
      this.startViewerHistory = startHistory;
      this.viewerHistoryStartTimer = setTimeout(startHistory, 0);
      if (!camera.permissions.includes("live")) this.startViewerHistory();
    } else this.el("p", "Event history requires playback access.", this.eventList);
    if (camera.permissions.includes("playback")) {
      let ticks = 0, refreshing = false;
      const refresh = async () => {
        if (!this.isConnected || this.viewer.hidden) return clearInterval(this.accessEventTimer);
        if (document.hidden || !this.token || refreshing) return;
        // Cameras without access-control links need no revision request.
        // Keep the minute-based recorder refresh and immediate alert updates.
        if (camera.linkedEvents === false) {
          refreshing = true;
          try { await this.loadViewerEvents(entry, channel, true); }
          catch (_) {} finally { refreshing = false; }
          return;
        }
        refreshing = true;
        try {
          const data = await this.api("access_revision", {entry, channel, token:this.token});
          if (this.entry.value !== entry || Number(this.channel.value) !== Number(channel)) return;
          // Refresh recorder events each minute as well as linked events when they change.
          if (data.signature !== this.accessSignature || ++ticks >= 6) {
            ticks = 0;
            await this.loadViewerEvents(entry, channel, true);
          }
        } catch (_) {
          // The session or permissions may have changed while the viewer was open.
        } finally { refreshing = false; }
      };
      this.accessEventTimer = setInterval(() => refresh(), camera.linkedEvents === false ? 60000 : 10000);
      this.onViewerVisibility = () => { if (!document.hidden) refresh(); };
      document.addEventListener("visibilitychange", this.onViewerVisibility);
    }
  }
  async closeViewer() {
    clearTimeout(this.viewerEventRefreshTimer);
    this.viewerEventRefreshTimer = null;
    clearTimeout(this.viewerHistoryStartTimer);
    this.startViewerHistory = null;
    this.cancelViewerHistoryRequest();
    if (this.onViewerVisibility) document.removeEventListener("visibilitychange", this.onViewerVisibility);
    this.onViewerVisibility = null;
    this.timelineGeneration = (this.timelineGeneration || 0) + 1;
    if (this.immersiveTarget === this.viewer) this.exitImmersive();
    this.cancelTimelineSeek();
    clearInterval(this.accessEventTimer);
    this.historyObserver?.disconnect();
    this.viewerHistory = null;
    this.thumbnailController?.abort();
    const cleanup = this.endWatch();
    this.viewer.hidden = true; this.setGridVisible(true);
    if (this.stagePreview) this.stagePreview.hidden = true;
    this.stage.classList.remove("rotated"); this.ptzPanel.hidden = true;
    this.timelinePanel.hidden = true;
    await cleanup;
  }
  async loadTimeline() {
    const entry = this.entry.value, channel = Number(this.channel.value);
    const start = new Date(this.timelineDate.value + "T00:00:00");
    if (isNaN(start)) throw new Error("Select a valid date.");
    const end = new Date(start.getTime() + 86400000);
    const generation = this.timelineGeneration = (this.timelineGeneration || 0) + 1;
    const current = () => generation === this.timelineGeneration && this.isConnected && !this.timelinePanel.hidden &&
      this.entry.value === entry && Number(this.channel.value) === channel &&
      this.timelineDate.value === `${start.getFullYear()}-${String(start.getMonth()+1).padStart(2,"0")}-${String(start.getDate()).padStart(2,"0")}`;
    this.timelineStart = start.getTime();
    this.timelineItems = [];
    this.timelineRecordingsLoading = true;
    this.timelineEvents = [];
    this.timelineEventStatus.replaceChildren();
    this.timelineEventStatus.hidden = true;
    this.timelineAccess.replaceChildren();
    // Load secondary layers independently so the recording track can appear immediately.
    const accessRequest = this.api("access_events", {entry, channel, start:start.toISOString(), end:end.toISOString()}).catch(() => null);
    const camera = this.devices?.find(d => d.id === entry)?.cameras.find(c => c.id === channel);
    // The standalone timeline can open before a watch session exists.
    const markerPage = page => this.api(this.token ? "viewer_events" : "events", {
      entry, channel, token:this.token, start:start.toISOString(), end:end.toISOString(),
      markersOnly:true, page
    });
    const eventsRequest = camera?.permissions.includes("playback")
      ? markerPage({offset:0}).catch(() => null)
      : Promise.resolve(null);
    this.timelineRecordingStatus.hidden = true;
    const recordingRange = {entry, channel, start:start.toISOString(), end:end.toISOString()};
    const data = await this.api("recordings", {...recordingRange, page:{offset:0}});
    if (!current()) return;
    this.timelineItems = data.result || [];
    const requested = (this.playbackMoment - this.timelineStart) / 1000;
    const latest = this.timelineItems.reduce((value, r) => Math.max(value, Math.min(Date.parse(r.endTime) - 1000, Date.now())), -Infinity);
    this.timelineSlider.value = Number.isFinite(requested) && requested >= 0 && requested < 86400 ? Math.floor(requested) :
      Number.isFinite(latest) ? Math.max(0, Math.min(86399, Math.floor((latest-this.timelineStart)/1000))) : 0;
    this.renderTimeline();
    const loadRecordingPages = async cursor => {
      const seen = new Set([JSON.stringify(data.result || [])]);
      while (cursor && current()) {
        this.timelineRecordingStatus.hidden = false;
        this.timelineRecordingStatus.textContent = "Loading more recordings…";
        try {
          const page = await this.api("recordings", {...recordingRange, page:cursor});
          if (!current()) return;
          const signature = JSON.stringify(page.result || []);
          if (seen.has(signature) || (page.nextPage && page.nextPage.offset <= cursor.offset)) {
            throw new Error("Recorder repeated a recording page");
          }
          seen.add(signature);
          this.timelineItems.push(...(page.result || []));
          this.renderTimeline();
          cursor = page.nextPage;
        } catch (_) {
          if (!current()) return;
          this.timelineRecordingStatus.replaceChildren();
          this.el("span", "Some recordings could not be loaded. ", this.timelineRecordingStatus);
          this.button(this.timelineRecordingStatus, "Retry recordings", () => loadRecordingPages(cursor));
          return;
        }
      }
      if (current()) {
        this.timelineRecordingsLoading = false;
        this.timelineRecordingStatus.hidden = true;
      }
    };
    void loadRecordingPages(data.nextPage);
    let accessMarkers = [], cameraMarkers = [];
    const updateMarkers = () => {
      const seen = new Set();
      this.timelineEvents = [...accessMarkers, ...cameraMarkers].filter(event => {
        const key = this.viewerEventKey(event);
        if (seen.has(key)) return false;
        seen.add(key); return true;
      });
      this.renderTimeline();
    };
    await Promise.all([accessRequest.then(access => {
    if (!current()) return;
    const linked = (access?.result || []).slice().sort((a,b) => Date.parse(b.time)-Date.parse(a.time))
      .filter(event => {
        const seconds = (Date.parse(event.time) - this.timelineStart) / 1000;
        return Number.isFinite(seconds) && seconds >= 0 && seconds < 86400;
      });
    accessMarkers = linked.map(event => ({...event, category:"access"}));
    updateMarkers();
    if (linked.length) {
      this.el("h4", "Linked access events", this.timelineAccess);
      const list = this.el("div", undefined, this.timelineAccess);
      let offset = 0;
      const next = () => {
        for (const event of linked.slice(offset, offset + 50)) {
          const row = this.el("div", undefined, list);
          row.className = "viewer-event";
          const label = this.el("span", undefined, row);
          this.button(label, `${event.deviceName} · ${this.accessLabel(event)} · ${new Date(event.time).toLocaleString()}`,
            () => this.reviewEvent(event, entry, channel, row));
          this.addAccessFrame(row, event, entry, channel);
        }
        offset += 50;
        if (offset >= linked.length) more?.remove();
      };
      const more = linked.length > 50 ? this.button(this.timelineAccess, "More access events", next) : null;
      next();
    }
    }), eventsRequest.then(events => {
      if (!current()) return;
      if (!camera?.permissions.includes("playback")) return;
      const append = page => {
        for (const event of page.result || []) {
          const type = event.type || "";
          const category = event.source === "AK Access Control" ? "access" :
            /intrusion|fieldDetection/i.test(type) ? "intrusion" :
            /vehicle|car|motor/i.test(type) ? "vehicle" : /person|human|people/i.test(type) ? "person" : null;
          if (category) cameraMarkers.push({...event, category});
        }
      };
      const loadMore = async cursor => {
        let lastPaint = performance.now();
        while (cursor && current()) {
          try {
            const page = await markerPage(cursor);
            if (!current()) return;
            if (page.nextPage && page.nextPage.offset <= cursor.offset) throw new Error("Invalid event page");
            append(page);
            cursor = page.nextPage;
            if (!cursor || performance.now() - lastPaint > 250) {
              updateMarkers();
              lastPaint = performance.now();
            }
          } catch (_) {
            if (!current()) return;
            updateMarkers();
            this.timelineEventStatus.hidden = false;
            this.timelineEventStatus.replaceChildren();
            this.el("span", "Some timeline events could not be loaded. ", this.timelineEventStatus);
            this.button(this.timelineEventStatus, "Retry timeline events", () => {
              this.timelineEventStatus.hidden = true;
              return loadMore(cursor);
            });
            return;
          }
        }
        if (current()) this.timelineEventStatus.hidden = true;
      };
      if (!events) {
        this.timelineEventStatus.hidden = false;
        this.el("span", "Timeline events unavailable. ", this.timelineEventStatus);
        this.button(this.timelineEventStatus, "Retry timeline events", () => this.loadTimeline());
        return;
      }
      append(events);
      updateMarkers();
      if (events.nextPage) {
        this.timelineEventStatus.hidden = false;
        this.timelineEventStatus.textContent = "Loading additional timeline events…";
        void loadMore(events.nextPage);
      }
    })]);
  }
  addAccessFrame(row, event, entry, channel) {
    const frameElement = this.el("span", undefined, row); frameElement.className = "access-frame";
    const img = this.el("img", undefined, frameElement);
    img.alt = "Recorded access event";
    img.onclick = () => row.querySelector("button")?.click();
    const cached = this.cachedEventImage(this.eventImageKey(entry,channel,event));
    if (cached) { this.showEventBlob(img,cached); return; }
    img.hidden = true;
    const status = this.el("small", "Preparing image…", frameElement);
    const load = async (attempt = 0) => {
      if (!row.isConnected || !this.isConnected) return;
      try {
        const payload = {entry, channel, eventId:event.accessEventId};
        // The capture endpoint already checks its cache before opening a recording.
        const frame = await this.api("access_frame", {
          ...payload, cachedOnly:Date.now() - Date.parse(event.time) < 15000
        });
        if (frame.image) {
          img.src = "data:image/jpeg;base64," + frame.image;
          img.hidden = false; status.remove(); return;
        }
      } catch (_) { /* Retry while the recorder indexes the event. */ }
      if (attempt < 4) setTimeout(() => this.queueAccessFrame(() => load(attempt + 1)), 30000);
      else status.textContent = "Recorded image unavailable";
    };
    const enqueue = () => this.queueAccessFrame(() => load());
    if (!window.IntersectionObserver) { enqueue(); return; }
    this.accessFrameLoads ||= new WeakMap();
    this.accessFrameLoads.set(frameElement, enqueue);
    this.accessFrameObserver ||= new IntersectionObserver(entries => {
      for (const item of entries) if (item.isIntersecting) {
        this.accessFrameObserver.unobserve(item.target);
        this.accessFrameLoads.get(item.target)?.();
        this.accessFrameLoads.delete(item.target);
      }
    }, {rootMargin:"150px"});
    this.accessFrameObserver.observe(frameElement);
  }
  queueAccessFrame(load) {
    this.accessFrameQueue ||= [];
    this.accessFrameQueue.push(load);
    const drain = () => {
      while ((this.accessFrameActive || 0) < 2 && this.accessFrameQueue.length) {
        const next = this.accessFrameQueue.shift();
        this.accessFrameActive = (this.accessFrameActive || 0) + 1;
        Promise.resolve().then(next).catch(() => {}).finally(() => { this.accessFrameActive--; drain(); });
      }
    };
    drain();
  }
  updateTimelineLabel() {
    const selected = new Date(this.timelineStart + Number(this.timelineSlider.value)*1000);
    const second = Math.floor(selected.getTime() / 1000);
    if (second === this.timelineLabelSecond) return;
    this.timelineLabelSecond = second;
    this.timelineClockFormat ||= new Intl.DateTimeFormat([], {hour:"numeric", minute:"2-digit", second:"2-digit"});
    this.timelineLabel.textContent = this.timelineClockFormat.format(selected);
    this.timelineLabel.setAttribute("aria-label", selected.toLocaleString());
  }
  visibleTimelineEvents(left, right) {
    const events = this.timelineEvents || [];
    if (this.timelineEventIndex?.source !== events) {
      this.timelineEventIndex = {source:events, entries:events.map(event => ({event, time:Date.parse(event.time)}))
        .filter(item => Number.isFinite(item.time)).sort((a,b) => a.time - b.time)};
    }
    const entries = this.timelineEventIndex.entries;
    const lowerBound = time => {
      let lo = 0, hi = entries.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (entries[mid].time < time) lo = mid + 1; else hi = mid;
      }
      return lo;
    };
    return entries.slice(lowerBound(left), lowerBound(right));
  }
  renderTimeline() {
    if (!Number.isFinite(this.timelineStart)) return;
    const span = this.timelineWindow || 3600, value = Number(this.timelineSlider.value);
    const left = this.timelineLeft = value - span / 2;
    const cached = this.timelineLayerCache;
    if (cached && cached.span === span &&
        cached.start === this.timelineStart && cached.events === this.timelineEvents &&
        cached.items === this.timelineItems && cached.width === this.timelineWidth &&
        Math.abs(left - cached.left) <= span * 0.3) {
      cached.layer.style.transform = `translateX(${(cached.left - left) / span * 100}%)`;
      this.updateTimelineLabel();
      return;
    }
    const content = this.timelineContent;
    const bar = this.el("div");
    bar.className = "timeline-layer";
    content.replaceChildren(bar);
    this.timelineLayerCache = {layer:bar, span, left, start:this.timelineStart,
      events:this.timelineEvents, items:this.timelineItems, width:this.timelineWidth};
    // Keep a margin during playback and dragging to reuse the rendered layer.
    const padding = span * 0.35;
    const renderLeft = left - padding, renderRight = left + span + padding;
    const position = seconds => (seconds - left) / span * 100;
    const tickCount = Math.max(2, Math.min(8, Math.floor((this.timelineWidth || 600) / 80)));
    const step = [1, 5, 10, 30, 60, 300, 600, 1800, 3600, 10800, 21600].find(n => span / n <= tickCount) || 21600;
    this.timelineFormats ||= [new Intl.DateTimeFormat([], {hour:"2-digit", minute:"2-digit"}),
      new Intl.DateTimeFormat([], {hour:"2-digit", minute:"2-digit", second:"2-digit"})];
    for (let t = Math.ceil(Math.max(0, renderLeft) / step) * step; t < Math.min(86400, renderRight); t += step) {
      const tick = this.el("span", this.timelineFormats[step < 60 ? 1 : 0].format(this.timelineStart + t * 1000), bar);
      tick.className = "tick"; tick.style.left = position(t) + "%";
    }
    for (const item of this.timelineItems || []) {
      const a = Math.max(renderLeft, (Date.parse(item.startTime) - this.timelineStart) / 1000);
      const b = Math.min(renderRight, (Date.parse(item.endTime) - this.timelineStart) / 1000);
      if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a) continue;
      const segment = this.el("i", undefined, bar); segment.style.left = position(a) + "%";
      segment.style.width = (b-a)/span*100 + "%";
    }
    const colors = {access:"#50d7be", intrusion:"#ff6464", person:"#c59cff", vehicle:"#ffc45c"};
    const visible = this.visibleTimelineEvents(this.timelineStart + renderLeft * 1000,
      this.timelineStart + renderRight * 1000);
    const width = this.timelineWidth || 600;
    const dense = visible.length > Math.max(100, width / 8);
    const buckets = new Map();
    for (const {event, time} of visible) {
      const t = (time - this.timelineStart) / 1000;
      if (!colors[event.category] || !Number.isFinite(t) || t < renderLeft || t >= renderRight) continue;
      if (dense) {
        const key = event.category + ":" + Math.floor((t - renderLeft) / span * width / 12);
        const bucket = buckets.get(key);
        if (bucket) { bucket.count++; continue; }
        buckets.set(key, {event, t, count:1});
      } else buckets.set(String(buckets.size), {event, t, count:1});
    }
    for (const {event, t, count} of buckets.values()) {
      const marker = this.el("button", undefined, bar); marker.style.left = position(t) + "%";
      marker.dataset.time = String(t);
      marker.style.setProperty("--event-color", colors[event.category]);
      marker.title = `${event.type} · ${new Date(event.time).toLocaleString()}${count > 1 ? ` · ${count} events` : ""}`;
      marker.setAttribute("aria-label", marker.title);
      marker.onclick = e => { if (e.detail === 0) this.shiftTimeline(t - Number(this.timelineSlider.value), 0); };
    }
    this.updateTimelineLabel();
  }
  shiftTimeline(delta, delay = 65) {
    this.timelineSlider.value = Math.max(0, Math.min(86399, Number(this.timelineSlider.value) + delta));
    this.renderTimeline();
    this.scheduleTimelineSeek(delay);
  }
  updatePlaybackControls() {
    if (!this.timelinePlayButton) return;
    const playing = this.viewerKind === "playback" && !!this.token && !this.video.paused && !this.video.ended;
    this.setButtonIcon(this.timelinePlayButton, playing ? "Pause" : "Play");
  }
  updatePlaybackSpeedButton(rate) {
    if (!this.speedButton) return;
    const label = `${rate}×`;
    this.speedButton.replaceChildren();
    this.el("span", label, this.speedButton).className = "speed-value";
    this.el("span", "Speed", this.speedButton);
    this.speedButton.setAttribute("aria-label", `Playback speed ${label}`);
    this.speedButton.title = `Playback speed ${label}`;
  }
  async toggleTimelinePlayback() {
    if (this.viewerKind !== "playback" || !this.token) {
      this.cancelTimelineSeek();
      await this.playTimeline(this.timelineSeekGeneration);
    } else if (this.video.paused) {
      await this.video.play();
    } else {
      this.video.pause();
    }
    this.updatePlaybackControls();
  }
  scheduleTimelineSeek(delay = 65) {
    const timing = this.beginFrameCheck("seek");
    clearTimeout(this.timelineSeekTimer);
    const generation = this.timelineSeekGeneration = (this.timelineSeekGeneration || 0) + 1;
    this.timelineSeeking = true;
    this.timelineSeekTimer = setTimeout(() => {
      if (!this.timelinePanel.hidden && this.isConnected)
        this.run(() => this.playTimeline(generation,timing)).finally(() => {
          if (generation === this.timelineSeekGeneration) this.timelineSeeking = false;
        });
      else this.timelineSeeking = false;
    }, delay);
  }
  cancelTimelineSeek() {
    clearTimeout(this.timelineSeekTimer);
    this.timelineSeekGeneration = (this.timelineSeekGeneration || 0) + 1;
    this.timelineSeeking = false;
  }
  zoomTimeline(factor) {
    this.timelineWindow = Math.max(30, Math.min(86400, (this.timelineWindow || 3600) * factor));
    this.renderTimeline();
  }
  bindTimelineGestures() {
    const bar = this.timelineBar, pointers = new Map();
    let distance = 0, originX = 0, originTime = 0, moved = false, pinched = false, markerTime = null;
    let frame = 0;
    const separation = () => {
      const [a, b] = pointers.values();
      return b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;
    };
    const renderNextFrame = () => {
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; this.renderTimeline(); });
    };
    const flush = () => {
      if (frame) { cancelAnimationFrame(frame); frame = 0; this.renderTimeline(); }
    };
    const moveTime = x => {
      const width = bar.getBoundingClientRect().width, dx = x - originX;
      if (!width) return;
      if (Math.abs(dx) > 3) moved = true;
      if (moved) {
        this.timelineSlider.value = Math.max(0, Math.min(86399,
          originTime - dx / width * this.timelineWindow));
        renderNextFrame();
      }
    };
    bar.onpointerdown = e => {
      pointers.set(e.pointerId, {x:e.clientX, y:e.clientY}); bar.setPointerCapture(e.pointerId);
      if (pointers.size === 1) {
        const marker = e.target.closest("button[data-time]");
        markerTime = marker ? Number(marker.dataset.time) : null;
        originX = e.clientX; originTime = Number(this.timelineSlider.value);
        moved = false; pinched = false; this.timelineDragging = true;
        this.timelineLayerCache = null;
        this.renderTimeline();
        this.cancelTimelineSeek();
      } else { pinched = true; distance = separation(); }
    };
    bar.onpointermove = e => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, {x:e.clientX, y:e.clientY});
      if (pointers.size > 1) { const next = separation(); if (next > 0 && distance > 0 && Math.abs(next-distance) > 3) {
        this.timelineWindow = Math.max(30, Math.min(86400, (this.timelineWindow || 3600) * distance / next));
        renderNextFrame(); distance = next;
      }} else if (!pinched) moveTime(e.clientX);
    };
    bar.onpointerup = e => {
      if (!pointers.has(e.pointerId)) return;
      if (pointers.size === 1 && !pinched) moveTime(e.clientX);
      pointers.delete(e.pointerId);
      if (!pointers.size) this.timelineDragging = false;
      if (!pointers.size) {
        flush();
        this.timelineLayerCache = null;
        this.renderTimeline();
        if (moved && !pinched) this.scheduleTimelineSeek(0);
        else if (!pinched && markerTime !== null) this.shiftTimeline(markerTime - Number(this.timelineSlider.value), 0);
      }
      distance = separation();
    };
    const cancelGesture = e => {
      if (!pointers.has(e.pointerId)) return;
      pointers.clear();
      if (!pinched) this.timelineSlider.value = originTime;
      flush();
      this.renderTimeline();
      moved = false; pinched = false; this.timelineDragging = false;
    };
    bar.onpointercancel = cancelGesture;
    bar.onlostpointercapture = cancelGesture;
    bar.onwheel = e => { e.preventDefault(); this.zoomTimeline(e.deltaY > 0 ? 1.4 : 0.7); };
    bar.onkeydown = e => {
      if (e.target !== bar) return;
      if (["ArrowLeft", "ArrowRight", "+", "=", "-"].includes(e.key)) {
        e.preventDefault();
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          this.shiftTimeline((e.key === "ArrowLeft" ? -1 : 1) * Math.max(1, Math.round(this.timelineWindow / 100)));
        } else this.zoomTimeline(e.key === "-" ? 2 : 0.5);
      }
    };
  }
  async playTimeline(generation = this.timelineSeekGeneration, timing = this.beginFrameCheck("playback")) {
    const entry = this.entry.value, channel = Number(this.channel.value);
    const time = this.timelineStart + Number(this.timelineSlider.value)*1000;
    const item = this.timelineItems?.find(r => Date.parse(r.startTime) <= time && Date.parse(r.endTime) > time);
    if (!item && !this.timelineRecordingsLoading) throw new Error("No recording at the selected time.");
    if (await this.seekBuffered(time, entry, channel, generation, timing)) return;
    if (generation !== this.timelineSeekGeneration) return;
    const end = Math.min(item ? Date.parse(item.endTime) : this.timelineStart + 86400000, time + 3600000);
    const stream = await this.api("play", {start:new Date(time).toISOString(), end:new Date(end).toISOString(),
      eventTime:new Date(time).toISOString()});
    if (generation !== this.timelineSeekGeneration || this.timelinePanel.hidden ||
        entry !== this.entry.value || channel !== Number(this.channel.value)) {
      if (stream.token) await this.api("watch_end", {token:stream.token}).catch(() => {});
      return;
    }
    await this.watch(stream, "playback", {timing});
  }
  async seekBuffered(time, entry, channel, generation, timing) {
    const relative = (time - this.playbackOrigin) / 1000;
    if (generation === this.timelineSeekGeneration && this.token && this.playbackBufferToken === this.token &&
        this.viewerKind === "playback" &&
        this.viewCamera?.entry === entry && this.viewCamera?.channel === channel &&
        Number.isFinite(this.playbackOrigin) && relative >= 0 && this.video?.readyState >= 2) {
      for (let i = 0; i < this.video.buffered.length; i++) {
        if (relative >= this.video.buffered.start(i) && relative < this.video.buffered.end(i)) {
          const token = this.token;
          try {
            await this.api("watch_seek", {token, time:new Date(time).toISOString()});
          } catch (error) {
            if (generation !== this.timelineSeekGeneration || this.token !== token) return true;
            await this.endWatch();
            throw error;
          }
          if (generation !== this.timelineSeekGeneration || this.token !== token || this.timelinePanel.hidden) return true;
          this.video.currentTime = relative;
          this.checkPresentedFrame(timing,this.video,token,relative);
          if (this.video.paused) await this.video.play().catch(() => {});
          return true;
        }
      }
    }
    return false;
  }
  async setupPtz(entry, channel) {
    const token = this.token;
    const status = await this.api("ptz_status", {entry, channel}).catch(() => null);
    if (this.token !== token || this.entry.value !== entry || Number(this.channel.value) !== Number(channel)) return;
    this.disposePtz?.();
    this.ptzSupported = !!status?.supported;
    this.ptzButton.hidden = !this.ptzSupported || this.viewerKind !== "live" || !this.timelinePanel.hidden;
    this.ptzControls.replaceChildren();
    if (!status?.supported) return;
    const pad = this.el("div", undefined, this.ptzControls);
    pad.className = "ptz-pad";
    pad.tabIndex = 0;
    pad.setAttribute("role","group");
    pad.setAttribute("aria-label","Pan and tilt. Drag or use arrow keys. Release to stop.");
    const directions = ["up","right","down","left"];
    const arrows = directions.map((_,i) => {
      const mark = this.el("i", undefined, pad);
      mark.style.setProperty("--angle", i*90+"deg");
      return mark;
    });
    const ball = this.el("div", undefined, pad);
    ball.className = "ptz-ball";
    const hint = "Drag further for speed · Release to stop";
    this.ptzFeedback.textContent = hint;
    let pointer = null, key = null, pending = false, disposed = false;
    let velocity, timer, driving = false, previous, lastSent = 0;
    const allowed = () => !disposed && this.isConnected && !document.hidden && !this.viewer.hidden &&
      this.viewerKind === "live" && this.token === token && !this.activeVideo()?.paused && !this.ptzPanel.hidden && this.timelinePanel.hidden &&
      this.entry.value === entry && Number(this.channel.value) === channel;
    const command = (pan, tilt, begin = false) => {
      this.ptzSequence = (this.ptzSequence || 0) + 1;
      return this.api("ptz", {entry,channel,token,direction:"joystick",pan,tilt,begin,sequence:this.ptzSequence});
    };
    const release = () => {
      clearTimeout(timer);
      velocity = previous = null;
      if (!driving) return;
      driving = false;
      // A stop must never wait behind an unacknowledged movement request.
      command(0,0).catch(() => {
        if (!disposed) this.ptzFeedback.textContent = "Stop not confirmed. Check the camera.";
      });
    };
    const stop = this.stopPtz = () => {
      pointer = key = null;
      release();
      pad.classList.remove("dragging");
      ball.style.removeProperty("--px");
      ball.style.removeProperty("--py");
      arrows.forEach(mark => mark.classList.remove("active"));
    };
    const send = async () => {
      if (pending || !velocity) return;
      if (!allowed()) { stop(); return; }
      clearTimeout(timer);
      const begin = !driving;
      pending = driving = true;
      previous = velocity;
      lastSent = performance.now();
      try {
        await command(...velocity, begin);
      } catch (_) {
        stop();
        if (!disposed) this.ptzFeedback.textContent = "PTZ unavailable. Release and try again.";
      } finally {
        pending = false;
      }
      if (velocity && !disposed) timer = setTimeout(send, velocity === previous ? 130 : 0);
    };
    const move = (x,y) => {
      const distance = Math.hypot(x,y);
      const radius = pad.clientWidth*.32;
      const factor = Math.min(1, radius/(distance || 1));
      ball.style.setProperty("--px", x*factor+"px");
      ball.style.setProperty("--py", y*factor+"px");
      const speed = Math.min(40, 5 + 35*(distance-8)/(radius-8));
      const component = v => Math.abs(v) < distance*.18 ? 0 : Math.round(speed*v/distance);
      const pan = distance < 8 ? 0 : component(x);
      const tilt = distance < 8 ? 0 : component(-y);
      arrows.forEach((mark,i) => mark.classList.toggle("active",[tilt,pan,-tilt,-pan][i]>0));
      if (!pan && !tilt) { release(); return; }
      if (velocity?.[0] === pan && velocity?.[1] === tilt) return;
      velocity = [pan,tilt];
      if (pending) return;
      clearTimeout(timer);
      const delay = driving ? 50 - (performance.now()-lastSent) : 0;
      if (delay > 0) timer = setTimeout(send,delay);
      else void send();
    };
    const drag = e => {
      if (pointer !== e.pointerId) return;
      const rect = pad.getBoundingClientRect();
      move(e.clientX-rect.left-rect.width/2,e.clientY-rect.top-rect.height/2);
    };
    pad.onpointerdown = e => {
      if (!allowed() || e.button !== 0 || pointer !== null || key) return;
      e.preventDefault();
      this.ptzFeedback.textContent = hint;
      pointer = e.pointerId;
      pad.setPointerCapture(pointer);
      pad.classList.add("dragging");
      drag(e);
    };
    pad.onpointermove = drag;
    pad.onpointerup = pad.onpointercancel = pad.onlostpointercapture = e => {
      if (pointer === e.pointerId) stop();
    };
    pad.oncontextmenu = e => e.preventDefault();
    pad.onkeydown = e => {
      const vector = {ArrowLeft:[-28,0],ArrowRight:[28,0],ArrowUp:[0,-28],ArrowDown:[0,28]}[e.key];
      if (e.key === "Escape") stop();
      if (!vector || !allowed() || pointer !== null) return;
      e.preventDefault();
      if (key || e.repeat) return;
      key = e.key;
      move(...vector);
    };
    pad.onkeyup = e => { if (key === e.key) stop(); };
    pad.onblur = () => { if (key) stop(); };
    window.addEventListener("blur",stop);
    window.addEventListener("pagehide",stop);
    document.addEventListener("visibilitychange",stop);
    this.disposePtz = () => {
      disposed = true;
      stop();
      window.removeEventListener("blur",stop);
      window.removeEventListener("pagehide",stop);
      document.removeEventListener("visibilitychange",stop);
      this.disposePtz = this.stopPtz = null;
    };
    const tools = this.el("div", undefined, this.ptzControls);
    tools.className = "ptz-tools";
    for (const [label, direction] of [["Zoom +","zoom_in"],["Zoom −","zoom_out"]])
      this.button(tools, label, () => allowed() && !pending && !driving && this.api("ptz", {entry, channel, direction}));
    if (status.presets?.length) {
      const select = this.el("select", undefined, tools);
      select.setAttribute("aria-label","PTZ preset");
      for (const p of status.presets) this.el("option", p.name, select).value = p.id;
      this.button(tools, "Go to preset", () => allowed() && !pending && !driving &&
        this.api("ptz_preset", {entry, channel, preset:Number(select.value)})).className = "ptz-go";
    }
  }
  prepareFeed(entry,channel,quality,priority=false) {
    const source = window.MediaSource || window.ManagedMediaSource;
    if (!source || document.hidden || navigator.connection?.saveData ||
        !this.devices?.some(d=>d.id===entry && d.sharedVideo)) return;
    const nativeHevc = !this.compatible?.checked && !!source.isTypeSupported?.('video/mp4; codecs="hvc1.1.6.L93.B0"');
    this.api("prepare_live",{entry,channel,quality,priority,nativeHevc,compatible:"auto"}).catch(()=>{});
  }
  scheduleVideoWarmup() {
    if (this.feedTimer || !this.tiles?.some(t=>t.shared) || navigator.connection?.saveData) return;
    const renew = () => {
      this.feedTimer = null;
      if (!this.isConnected || document.hidden || this.grid.hidden || navigator.connection?.saveData) return;
      const rank = t => t.ptz ? 2 : t.linked ? 1 : 0;
      const near = this.tiles.filter(t=>t.shared && !t.denied && t.nearViewport!==false &&
        t.tile.isConnected && t.tile.getClientRects().length).sort((a,b)=>rank(b)-rank(a));
      const queue = near.slice(0,7).map(t=>[t,"sub"]);
      if (near.length && near.length < 7) queue.push([near[0],"main"]);
      const prepareNext = () => {
        if (!this.isConnected || document.hidden || this.grid.hidden || navigator.connection?.saveData) {
          this.feedTimer = null;
          return;
        }
        const next = queue.shift();
        if (next) {
          const [tile,quality] = next;
          if (tile.tile.isConnected && !tile.denied && tile.nearViewport !== false)
            this.prepareFeed(tile.entry,tile.channel,quality);
        }
        this.feedTimer = queue.length ? setTimeout(prepareNext,240) : setTimeout(renew,14000);
      };
      prepareNext();
    };
    this.feedTimer = setTimeout(renew,180);
  }
  stopEventWarmup() {
    clearTimeout(this.feedTimer);
    this.feedTimer = null;
    clearTimeout(this.warmTimer);
    this.warmTimer = null;
    this.warmController?.abort();
    this.warmController = null;
  }
  clearEventWarmup() {
    this.stopEventWarmup();
    this.warmImages?.clear();
    for (const tile of this.tiles || []) tile.warmAfter = 0;
    this.warmBytes = 0;
  }
  eventImageKey(entry, channel, event) {
    return JSON.stringify([this._hass?.user?.id,entry,channel,this.viewerEventKey(event),event.image?.revision]);
  }
  cachedEventImage(key) {
    const item = this.warmImages?.get(key);
    if (item && item.until > Date.now()) return item.blob;
    if (item) {
      this.warmBytes -= item.blob.size;
      this.warmImages.delete(key);
    }
  }
  rememberEventImage(key, blob) {
    if (!key || !blob.size || blob.size > 1024*1024 || this.cachedEventImage(key)) return;
    this.warmImages ||= new Map();
    this.warmBytes = (this.warmBytes || 0) + blob.size;
    this.warmImages.set(key,{blob,until:Date.now()+120000});
    while (this.warmImages.size > 96 || this.warmBytes > 12*1024*1024) {
      const oldest = this.warmImages.keys().next().value;
      this.warmBytes -= this.warmImages.get(oldest).blob.size;
      this.warmImages.delete(oldest);
    }
  }
  scheduleEventWarmup() {
    if (this.warmTimer || this.warmController || !this._hass?.user?.id ||
        navigator.connection?.saveData || document.hidden || this.grid.hidden) return;
    this.warmTimer = setTimeout(() => {
      this.warmTimer = null;
      if (!this.isConnected || document.hidden || this.grid.hidden) return;
      const tiles = this.tiles.filter(t => t.canReview && t.url && !t.denied &&
        t.nearViewport !== false && t.tile.isConnected && !(t.warmAfter > Date.now())).slice(0,8);
      if (!tiles.length) return;
      const controller = this.warmController = new AbortController();
      this.prepareEventImages(tiles, controller.signal).catch(() => {}).finally(() => {
        if (this.warmController === controller) this.warmController = null;
      });
    }, 250);
  }
  async prepareEventImages(tiles, signal) {
    // Round-robin recent images so one busy camera cannot monopolise extraction.
    const jobs = [];
    const end = Math.ceil(Date.now()/60000)*60000;
    const load = async tile => {
      const {entry,channel} = tile;
      try {
        const data = await this.api("events",{entry,channel,page:{offset:0},
          start:new Date(end-3600000).toISOString(),end:new Date(end).toISOString()},signal);
        if (signal.aborted) return;
        const recent = (data.result || []).filter(e=>e.image?.previewToken || e.accessEventId)
          .sort((a,b)=>Date.parse(b.time)-Date.parse(a.time)).slice(0,12);
        recent.forEach((event,index)=>jobs.push({tile,event,index}));
        // Prime only the recording index. Opening a viewer still authorises playback.
        if (tile.shared && recent.length) jobs.push({tile,index:3,recordings:true});
        jobs.sort((a,b)=>a.index-b.index);
        tile.warmAfter = Date.now()+45000;
      } catch (_) { /* Foreground history always retries with fresh permissions. */ }
    };
    const worker = async () => {
      while (!signal.aborted) {
        if (tiles.length) { await load(tiles.shift()); continue; }
        if (!jobs.length) return;
        const {tile,event,recordings} = jobs.shift();
        if (tile.nearViewport === false || !tile.tile.isConnected) continue;
        const {entry,channel} = tile;
        if (recordings) {
          await this.api("recordings",{entry,channel,start:new Date(end-3600000).toISOString(),
            end:new Date(end).toISOString()},signal).catch(()=>{});
          continue;
        }
        const key = this.eventImageKey(entry,channel,event);
        if (this.cachedEventImage(key)) continue;
        try {
          let blob;
          if (event.accessEventId) {
            const frame = await this.api("access_frame",{entry,channel,eventId:event.accessEventId,cachedOnly:true},signal);
            if (!frame.image) continue;
            blob = new Blob([Uint8Array.from(atob(frame.image),c=>c.charCodeAt(0))],{type:"image/jpeg"});
          } else {
            const res = await this._hass.fetchWithAuth("/api/hik_assistant/explorer/image/"+event.image.previewToken,
              {signal,priority:"low"});
            if (!res.ok) continue;
            blob = await res.blob();
          }
          if (!signal.aborted) this.rememberEventImage(key,blob);
        } catch (_) { /* Missing previews retain normal on-demand recovery. */ }
      }
    };
    await Promise.all([worker(),worker()]);
  }
  cancelViewerHistoryRequest() {
    this.viewerHistoryRequest?.controller.abort();
    this.viewerHistoryRequest = null;
  }
  queueViewerEventRefresh(event) {
    // Coalesce bursts of motion alerts into one history request. The periodic
    // refresh remains a fallback for missed alerts and linked access events.
    if (!event || !this.isConnected || document.hidden || this.viewer?.hidden || !this.token ||
        !this.viewerHistory || event.entry_id !== this.entry.value ||
        Number(event.channel_id) !== Number(this.channel.value) || this.viewerEventRefreshTimer) return;
    const wait = Math.max(500, 3000 - (Date.now() - (this.lastViewerEventRefresh || 0)));
    this.viewerEventRefreshTimer = setTimeout(() => {
      this.viewerEventRefreshTimer = null;
      if (!this.isConnected || document.hidden || this.viewer.hidden || !this.token ||
          !this.viewerHistory || event.entry_id !== this.entry.value ||
          Number(event.channel_id) !== Number(this.channel.value)) return;
      if (this.viewerHistoryRequest) { this.queueViewerEventRefresh(event); return; }
      this.lastViewerEventRefresh = Date.now();
      this.loadViewerEvents(this.entry.value, Number(this.channel.value), true).catch(() => {});
    }, wait);
  }
  loadViewerEvents(entry, channel, automatic = false) {
    const pending = this.viewerHistoryRequest;
    if (pending?.entry === entry && pending.channel === channel) return pending.promise;
    this.cancelViewerHistoryRequest();
    const request = {entry, channel, controller:new AbortController()};
    this.viewerHistoryRequest = request;
    request.promise = this.fetchViewerEvents(entry, channel, automatic, request.controller.signal)
      .finally(() => { if (this.viewerHistoryRequest === request) this.viewerHistoryRequest = null; });
    return request.promise;
  }
  async fetchViewerEvents(entry, channel, automatic, signal) {
    const end = Math.ceil(Date.now() / 60000) * 60000;
    const hour = 3600000, start = end - hour;
    const data = await this.api(automatic ? "viewer_events" : "events", {
      entry, channel, token:this.token, start:new Date(start).toISOString(), end:new Date(end).toISOString(),
      page:{offset:0}
    }, signal);
    if (signal.aborted || this.viewer.hidden || this.entry.value !== entry || Number(this.channel.value) !== Number(channel)) return;
    if (!automatic || !this.viewerHistory) {
      this.viewerHistory = {entry, channel, floor:end - 48 * hour, cursor:start, windowEnd:end,
        nextPage:data.nextPage, events:new Map()};
    }
    const history = this.viewerHistory;
    if (history.entry !== entry || history.channel !== channel) return;
    let changed = !history.rows;
    let prependOnly = automatic && !!history.rows && history.newestTime !== undefined;
    const additions = [];
    // Keep previously loaded pages when refreshing the newest page.
    if ((history.oldestTime ?? -Infinity) < history.floor) {
      let oldest = Infinity;
      for (const [key, event] of history.events) {
        const time = Date.parse(event.time);
        if (time < history.floor) {
          history.events.delete(key); changed = true; prependOnly = false;
        } else if (Number.isFinite(time)) oldest = Math.min(oldest, time);
      }
      history.oldestTime = oldest;
    }
    for (const event of data.result || []) {
      const key = this.viewerEventKey(event);
      const previous = history.events.get(key);
      if (!previous) {
        changed = true;
        const time = Date.parse(event.time);
        if (Number.isFinite(time)) history.oldestTime = Math.min(history.oldestTime ?? Infinity, time);
        if (!Number.isFinite(time) || time < (history.newestTime ?? -Infinity)) prependOnly = false;
        additions.push({key, event, time});
      } else if (this.viewerEventShape(previous) !== this.viewerEventShape(event)) {
        changed = true; prependOnly = false;
      }
      history.events.set(key, event);
      // Refresh expiring tokens for thumbnails that have not entered view yet.
      const image = history.rows?.get(key)?.row.querySelector("img[data-token]");
      if (image && event.image?.previewToken) image.dataset.token = event.image.previewToken;
    }
    this.accessSignature = data.accessSignature;
    // Polls normally return the same events. Avoid sorting the entire retained
    // history, rebuilding observers and touching the DOM in that case.
    if (changed && prependOnly && additions.length) {
      // New events normally arrive at the top. Keep the existing rows and their
      // decoded thumbnails untouched even when a long history is loaded.
      additions.sort((a, b) => b.time - a.time);
      this.eventList.querySelector?.(".history-empty")?.remove();
      const fragment = document.createDocumentFragment();
      for (const {key, event} of additions) {
        const row = this.renderViewerEvents({result:[event]}, entry, channel, true);
        history.rows.set(key, {row, shape:this.viewerEventShape(event)});
        fragment.append(row);
      }
      this.eventList.insertBefore(fragment, this.eventList.firstChild);
      let first = this.eventList.firstElementChild;
      for (let i = 0; first && i <= additions.length; i++, first = first.nextElementSibling)
        this.updateEventDay(first);
      history.newestTime = Math.max(history.newestTime ?? -Infinity, additions[0].time);
      history.renderSignature = null;
    } else if (changed) this.renderHistory(history, data.accessSignature);
  }
  viewerEventShape(event) {
    return JSON.stringify([event.time, event.type, event.deviceName, event.actor, !!event.image?.previewToken,
      event.image?.revision || ""]);
  }
  viewerEventKey(event) {
    return event.accessEventId || JSON.stringify([event.time, event.type, event.source || ""]);
  }
  renderHistory(history, accessSignature) {
    this.historyObserver?.disconnect();
    const events = [...history.events.values()].sort((a,b) => Date.parse(b.time)-Date.parse(a.time));
    history.newestTime = events.length ? Date.parse(events[0].time) : -Infinity;
    history.oldestTime = events.length ? Date.parse(events[events.length - 1].time) : Infinity;
    this.reconcileViewerHistory(history, events);
    this.accessSignature = accessSignature;
    this.eventList.querySelector?.(".history-more")?.remove();
    if (!history.nextPage && history.cursor <= history.floor) return;
    const more = this.el("div", undefined, this.eventList); more.className = "history-more";
    const button = this.button(more, "Load older events", () => this.loadOlderEvents(history, more, button));
    if (window.IntersectionObserver) {
      this.historyObserver = new IntersectionObserver(entries => {
        if (entries.some(item => item.isIntersecting)) {
          this.historyObserver.disconnect();
          this.run(() => this.loadOlderEvents(history, more, button));
        }
      }, {rootMargin:"150px"});
      this.historyObserver.observe(more);
    }
  }
  reconcileViewerHistory(history, events) {
    // Keep existing rows and their loaded images when new events arrive.
    // Rebuilding the list also interrupts scrolling and repeats image requests.
    if (!history.rows) {
      history.rows = new Map();
      this.eventList.replaceChildren();
    }
    const signature = JSON.stringify(events.map(event => [this.viewerEventKey(event), this.viewerEventShape(event)]));
    if (history.renderSignature === signature) return;
    history.renderSignature = signature;
    this.eventList.querySelector?.(".history-empty")?.remove();
    const wanted = new Set(events.map(event => this.viewerEventKey(event)));
    for (const [key, item] of history.rows) {
      if (wanted.has(key)) continue;
      const img = item.row.querySelector("img");
      if (img) this.eventImageObserver?.unobserve(img);
      item.row.remove();
      history.rows.delete(key);
    }
    let cursor = this.eventList.firstElementChild;
    for (const event of events) {
      const key = this.viewerEventKey(event);
      const shape = this.viewerEventShape(event);
      let item = history.rows.get(key);
      if (item && item.shape !== shape) {
        const img = item.row.querySelector("img");
        if (img) this.eventImageObserver?.unobserve(img);
        if (cursor === item.row) cursor = cursor.nextElementSibling;
        item.row.remove();
        history.rows.delete(key);
        item = null;
      }
      if (!item) {
        const row = this.renderViewerEvents({result:[event]}, history.entry, history.channel, true);
        item = {row, shape};
        history.rows.set(key, item);
      }
      if (item.row !== cursor) this.eventList.insertBefore(item.row, cursor);
      this.updateEventDay(item.row);
      cursor = item.row.nextElementSibling;
    }
    if (!events.length) this.el("p", "No events in this time range.", this.eventList).className = "history-empty";
  }
  async loadOlderEvents(history, more, button) {
    if (history.loading || history !== this.viewerHistory) return;
    history.loading = true;
    button.textContent = "Loading older events…";
    try {
      const end = history.nextPage ? history.windowEnd : history.cursor;
      const start = history.nextPage ? history.cursor : Math.max(history.floor, end - 3600000);
      const data = await this.api(this.token ? "viewer_events" : "events", {
        entry:history.entry, channel:history.channel, token:this.token,
        start:new Date(start).toISOString(), end:new Date(end).toISOString(), page:history.nextPage || {offset:0}
      });
      if (history !== this.viewerHistory) return;
      for (const event of data.result || []) {
        const key = this.viewerEventKey(event);
        history.events.set(key, event);
      }
      history.cursor = start;
      history.windowEnd = end;
      history.nextPage = data.nextPage;
      more.remove();
      this.renderHistory(history, this.accessSignature);
    } catch (error) {
      button.textContent = "Retry loading older events";
      throw error;
    } finally { history.loading = false; }
  }
  updateEventDay(row) {
    if (row.dataset?.day) row.classList.toggle("day-start", row.dataset.day !== row.previousElementSibling?.dataset.day);
  }
  accessLabel(event) {
    return event.actor ? event.type + " · " + event.actor : event.type;
  }
  eventTitle(event) {
    if (event.accessEventId) return "AK · " + event.deviceName + " · " + this.accessLabel(event);
    const names = {peopleDetection:"Person detection", vehicleDetection:"Vehicle detection", faceDetection:"Face detection",
      VMD:"Motion detection", lineDetection:"Line crossing detection", fieldDetection:"Intrusion detection",
      linedetection:"Line crossing detection"};
    return names[event.type] || event.type;
  }
  renderViewerEvents(data, entry, channel, append = false) {
    if (!append) {
      this.eventList.replaceChildren();
    }
    const events = (data.result || []).slice().sort((a,b) => Date.parse(b.time)-Date.parse(a.time));
    if (!append) this.accessSignature = data.accessSignature;
    if (!events.length && !append) this.el("p", "No events in this time range.", this.eventList);
    let lastRow;
    for (const event of events) {
      const row = this.el("div", undefined, this.eventList); row.className = "viewer-event";
      lastRow = row;
      const label = this.el("span", undefined, row);
      const indicator = this.el("span", "●", label);
      indicator.className = "event-icon";
      this.icon("Alert", indicator);
      const review = this.button(label, this.eventTitle(event), async () => {
        await this.reviewEvent(event, entry, channel, row);
        row.classList.add("read");
      });
      const date = new Date(event.time);
      row.dataset.day = date.toLocaleDateString();
      this.updateEventDay(row);
      const stamp = this.el("time", date.toLocaleTimeString(), review);
      stamp.dateTime = event.time;
      stamp.setAttribute("aria-label", date.toLocaleString());
      if (event.accessEventId) {
        this.addAccessFrame(row, event, entry, channel);
      }
      if (event.image?.previewToken) {
        const img = this.el("img", undefined, row); img.alt = "Event preview";
        img.onclick = () => review.click();
        img.hikSignal = this.thumbnailController?.signal;
        img.hikKey = this.eventImageKey(entry,channel,event);
        const cached = this.cachedEventImage(img.hikKey);
        if (cached) { this.showEventBlob(img,cached); continue; }
        this.observeEventImage(img, event.image.previewToken);
      }
    }
    return lastRow;
  }
  observeEventImage(img, token, kind = "image") {
    // Reserve the thumbnail slot without exposing a broken image during extraction.
    img.style.visibility = "hidden";
    img.decoding = "async";
    if (!window.IntersectionObserver) { this.loadImage(img, token, kind); return; }
    this.eventImageObserver ||= new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) {
        this.eventImageObserver.unobserve(entry.target);
        this.loadImage(entry.target, entry.target.dataset.token, entry.target.dataset.kind);
      }
    }, {rootMargin:"400px 0px"});
    img.dataset.token = token;
    img.dataset.kind = kind;
    this.eventImageObserver.observe(img);
  }
  mediaWindow(title) {
    this.mediaDialog?.close();
    const dialog = this.mediaDialog = this.el("dialog", undefined, this.shadowRoot);
    dialog.className = "media-dialog";
    dialog.setAttribute("aria-label", title);
    const header = this.el("header", undefined, dialog);
    this.el("h2", title, header);
    this.button(header, "Close", () => dialog.close());
    const status = this.el("p", "", dialog);
    status.setAttribute("role", "status");
    const controller = new AbortController();
    dialog.addEventListener("close", () => {
      controller.abort();
      dialog.remove();
      if (this.mediaDialog === dialog) this.mediaDialog = null;
    }, {once:true});
    dialog.showModal();
    return {dialog, status, signal:controller.signal};
  }
  mediaContext(camera = this.viewerTitle.textContent) {
    return {camera, owner:this._hass.user.id, time:Date.now()};
  }
  downloadFile(blob, time) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "hik-assistant-" + time + (blob.type.includes("mp4") ? ".mp4" : blob.type.includes("webm") ? ".webm" : ".jpg");
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
  async mediaStore(owner, action, value) {
    const db = await new Promise((resolve,reject) => {
      const req = indexedDB.open("hik-assistant-media-" + owner, 1);
      req.onupgradeneeded = () => req.result.createObjectStore("files", {autoIncrement:true});
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    try {
      return await new Promise((resolve,reject) => {
        const tx = db.transaction("files", action === "list" ? "readonly" : "readwrite");
        const files = tx.objectStore("files");
        const rows = [];
        tx.oncomplete = () => resolve(rows);
        tx.onabort = () => reject(tx.error);
        if (action === "remove") files.delete(value);
        else if (action === "add") files.add(value);
        if (action === "remove") return;
        const request = files.openCursor(null,"prev");
        let bytes = 0;
        request.onsuccess = () => {
          const cursor = request.result;
          if (!cursor) return;
          bytes += cursor.value.blob.size;
          if (action === "add" && (bytes > 128*1024*1024 || rows.length >= 50)) cursor.delete();
          else rows.push({...cursor.value, id:cursor.key});
          cursor.continue();
        };
      });
    } finally { db.close(); }
  }
  async saveMedia(blob, context) {
    if (context.owner !== this._hass.user?.id) return;
    this.downloadFile(blob, context.time);
    try {
      if (localStorage.getItem("hik-gallery-" + context.owner) === "on")
        await this.mediaStore(context.owner, "add", {...context, blob});
    } catch (_) { this.status.textContent = "Download started. Unable to save a gallery copy."; }
  }
  async openGallery() {
    const {dialog,status,signal} = this.mediaWindow("Local gallery");
    const owner = this._hass.user.id;
    const key = "hik-gallery-" + owner;
    status.textContent = "Copies stay in this browser after sign-out. Use only on a private device. Oldest copies expire at 50 items or 128 MiB.";
    try {
      const enabled = this.field(dialog,"Keep local copies of new downloads","checkbox");
      enabled.checked = localStorage.getItem(key) === "on";
      enabled.onchange = () => localStorage.setItem(key, enabled.checked ? "on" : "off");
      const rows = await this.mediaStore(owner,"list");
      if (!dialog.open) return;
      const empty = this.el("p","No saved media on this device.",dialog);
      empty.hidden = !!rows.length;
      for (const {id,blob,camera,time} of rows) {
        const item = this.el("article",undefined,dialog);
        this.el("strong",camera,item);
        this.el("time",new Date(time).toLocaleString(),item);
        const photo = blob.type.startsWith("image/");
        const media = this.el(photo ? "img" : "video",undefined,item);
        if (photo) { media.alt = camera; media.loading = "lazy"; }
        else { media.controls = true; media.playsInline = true; media.preload = "none"; }
        const url = media.src = URL.createObjectURL(blob);
        const release = () => { if (!photo) media.pause(); URL.revokeObjectURL(url); };
        signal.addEventListener("abort",release,{once:true});
        this.button(item,"Download",() => this.downloadFile(blob,time));
        const remove = this.button(item,"Delete",async () => {
          if (remove.textContent === "Delete") { remove.textContent = "Confirm deletion"; return; }
          await this.mediaStore(owner,"remove",id);
          release();
          item.remove();
          empty.hidden = !!dialog.querySelector("article");
        });
      }
    } catch (_) { status.textContent = "Local storage unavailable in this browser."; }
  }
  openExport() {
    const {dialog,status,signal} = this.mediaWindow("Download recording");
    const context = this.mediaContext();
    const scope = {entry:this.entry.value, channel:Number(this.channel.value)};
    const cursor = this.timelineStart + Number(this.timelineSlider.value)*1000;
    const endTime = Math.min(Date.now(), (Number.isFinite(cursor) ? cursor : Date.now()) + 15000);
    const field = (label,ms) => {
      const input = this.field(dialog,label,"datetime-local");
      input.step = 1;
      input.value = new Date(ms - new Date(ms).getTimezoneOffset()*60000).toISOString().slice(0,19);
      return input;
    };
    const hint = context.camera + " · Local time · Up to 2 minutes in one recording";
    status.textContent = hint;
    const from = field("Start time",endTime-30000), to = field("End time",endTime);
    from.oninput = to.oninput = () => { status.textContent = hint; };
    this.button(dialog,"Download MP4",async () => {
      const start = new Date(from.value), end = new Date(to.value);
      if (!(end-start >= 1000 && end-start <= 120000 && end <= new Date())) {
        status.textContent = "Select 1–120 seconds of past footage.";
        return;
      }
      status.textContent = "Preparing MP4… Keep this window open.";
      from.disabled = to.disabled = true;
      try {
        const response = await this._hass.fetchWithAuth("/api/hik_assistant/explorer", {
          method:"POST", signal, headers:{"Content-Type":"application/json"},
          body:JSON.stringify({...scope,action:"export",start:start.toISOString(),end:end.toISOString()})
        });
        if (!response.ok) throw new Error((await response.json().catch(() => ({}))).error || "Export failed.");
        const blob = await response.blob();
        if (!blob.type.startsWith("video/mp4") || !blob.size) throw new Error("No MP4 returned.");
        if (dialog.open) {
          await this.saveMedia(blob,{...context,time:start.getTime()});
          status.textContent = "Download started.";
        }
      } catch (error) { status.textContent = error.message; }
      finally { from.disabled = to.disabled = false; }
    });
  }
  async liveTalk(scope,codec,dialog,status,signal,button) {
    let stream, context, session, timer, node, stopped = false, pending = Promise.resolve();
    let sequence = 0, outstanding = 0;
    const finish = async (reason = "") => {
      if (stopped) return;
      stopped = true;
      clearTimeout(timer);
      stream?.getTracks().forEach(track => track.stop());
      node?.disconnect();
      context?.close().catch(() => {});
      button.hidden = true;
      status.textContent = reason || "Microphone off · Closing speaker…";
      if (!session) return;
      try {
        await pending;
        await this.api("talk_close",{...scope,session});
        if (!reason) status.textContent = "Live talk ended.";
      } catch (_) { status.textContent = "Microphone off · Speaker response unconfirmed."; }
    };
    signal.addEventListener("abort",() => finish(),{once:true});
    try {
      status.textContent = "Connecting microphone…";
      context = new AudioContext({sampleRate:8000});
      if (context.sampleRate !== 8000 || !context.audioWorklet) throw new Error("Use voice message on this browser.");
      await context.resume();
      if (stopped) return;
      const module = URL.createObjectURL(new Blob([`
        class VoiceInput extends AudioWorkletProcessor {
          constructor() { super(); this.frame = new Float32Array(1600); this.offset = 0; }
          process(inputs) {
            for (const sample of inputs[0][0] || []) {
              this.frame[this.offset++] = sample;
              if (this.offset === 1600) { this.port.postMessage(this.frame); this.offset = 0; }
            }
            return true;
          }
        }
        registerProcessor("hik-voice-input",VoiceInput);
      `],{type:"text/javascript"}));
      try { await context.audioWorklet.addModule(module); } finally { URL.revokeObjectURL(module); }
      if (stopped) return;
      stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,channelCount:1}});
      if (stopped || !dialog.open) { stream.getTracks().forEach(track => track.stop()); return; }
      timer = setTimeout(() => finish(),60000);
      const opened = await this.api("talk_open",{...scope,codec},signal);
      session = opened.session;
      if (!session) throw new Error("Speaker unavailable.");
      if (stopped) { await this.api("talk_close",{...scope,session}); return; }
      node = new AudioWorkletNode(context,"hik-voice-input");
      node.port.onmessage = ({data}) => {
        if (stopped) return;
        if (outstanding >= 3) { finish("Connection too slow for live talk."); return; }
        outstanding++;
        const packet = {...scope,session,sequence:sequence++,audio:this.encodeVoice(data,codec)};
        pending = pending.then(() => stopped ? null : this.api("talk_data",packet,signal))
          .catch(error => { finish(error.message); }).finally(() => outstanding--);
      };
      context.createMediaStreamSource(stream).connect(node);
      node.connect(context.destination); // Worklet outputs silence, preventing local feedback.
      stream.getAudioTracks()[0].onended = () => finish();
      status.textContent = this.viewerTitle.textContent + " · Microphone live · 60 seconds maximum";
      button.textContent = "Stop live talk";
      button.className = "on-air";
      button.onclick = () => finish();
    } catch (error) { await finish(error.message); }
  }
  async openTalk() {
    const {dialog,status,signal} = this.mediaWindow("Talk");
    const scope = {entry:this.entry.value,channel:Number(this.channel.value)};
    status.textContent = "Checking speaker…";
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder || !window.OfflineAudioContext) {
      status.textContent = "Microphone access requires HTTPS and a supported browser.";
      return;
    }
    try {
      const {codec} = await this.api("talk_status",scope,signal);
      if (!dialog.open) return;
      if (!["g711ulaw","g711alaw"].includes(codec)) throw new Error("Unsupported speaker format.");
      status.textContent = this.viewerTitle.textContent + " · Live talk transmits immediately. Or record a 10-second message and confirm before sending.";
      const live = this.button(dialog,"Start live talk",() => {
        mic.hidden = true;
        return this.liveTalk(scope,codec,dialog,status,signal,live);
      });
      live.hidden = !window.AudioWorkletNode;
      live.style.marginBottom = "10px";
      let recorder, timer, stream, discard = false;
      const chunks = [];
      const release = () => {
        clearTimeout(timer);
        if (recorder?.state === "recording") recorder.stop();
        stream?.getTracks().forEach(track => track.stop());
      };
      const cancel = () => { discard = true; release(); };
      signal.addEventListener("abort",cancel,{once:true});
      document.addEventListener("visibilitychange",() => {
        if (document.hidden && dialog.open) { cancel(); dialog.close(); }
      },{signal});
      const mic = this.button(dialog,"Record voice message",async () => {
        live.hidden = true;
        try {
          if (recorder) {
            mic.disabled = true;
            release();
            return;
          }
          stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,channelCount:1}});
          if (discard || !dialog.open) { release(); return; }
          recorder = new MediaRecorder(stream);
          recorder.ondataavailable = event => chunks.push(event.data);
          recorder.onerror = () => { cancel(); status.textContent = "Microphone interrupted."; };
          recorder.onstop = async () => {
            release();
            mic.hidden = true;
            if (discard || !dialog.open) return;
            try {
              const context = new OfflineAudioContext(1,80000,8000);
              const decoded = await context.decodeAudioData(await new Blob(chunks).arrayBuffer());
              const samples = decoded.getChannelData(0).subarray(0,80000);
              if (samples.length < 800) throw new Error("Message too short.");
              const audio = this.encodeVoice(samples,codec);
              if (!dialog.open) return;
              status.textContent = this.viewerTitle.textContent + " · Microphone off · " + (samples.length/8000).toFixed(1) + " s ready. Close to discard.";
              const send = this.button(dialog,"Send to speaker",async () => {
                send.disabled = true;
                status.textContent = "Sending to speaker…";
                try {
                  const result = await this.api("talk",{...scope,codec,audio},signal);
                  status.textContent = result.sent ? "Camera accepted message." : "Message unconfirmed.";
                } catch (error) { status.textContent = error.message; }
              });
            } catch (error) { status.textContent = error.message; }
          };
          recorder.start();
          mic.className = "on-air";
          mic.textContent = "Stop microphone";
          status.textContent = "Recording voice · Stops after 10 seconds";
          timer = setTimeout(release,10000);
        } catch (_) { cancel(); mic.hidden = true; status.textContent = "Microphone unavailable. Check microphone permissions."; }
      });
    } catch (error) { status.textContent = error.message; }
  }
  encodeVoice(samples,codec) {
    // G.711 companding of mono PCM already resampled at 8 kHz.
    const alaw = codec === "g711alaw";
    let bytes = "";
    for (const sample of samples) {
      const pcm = Math.max(-32768,Math.min(32767,Math.round(sample*32768)));
      const mask = alaw ? (pcm < 0 ? 0x55 : 0xd5) : (pcm < 0 ? 0x7f : 0xff);
      const magnitude = alaw ? (pcm < 0 ? -pcm-1 : pcm) : Math.min(32635,Math.abs(pcm))+132;
      const exponent = Math.max(0,Math.floor(Math.log2(magnitude || 1))-7);
      const shift = alaw ? Math.max(4,exponent+3) : exponent+3;
      bytes += String.fromCharCode(mask ^ ((exponent<<4) | ((magnitude>>shift)&15)));
    }
    return btoa(bytes);
  }
  setupMediaTools() {
    const stage = this.stage;
    const state = this.el("div", undefined, stage);
    state.className = "media-state";
    const record = this.recordButton = this.button(this.toolbar, "Record video", () => this.toggleRecording());
    record.className = "capture-key";
    record.hidden = !window.MediaRecorder || !this.video.captureStream;
    record.title = "Record video without sound · up to 60 seconds";
    const zoom = this.button(this.toolbar, "Digital zoom", () => this.zoomActive ? this.resetZoom() : begin());
    zoom.className = "secondary-key";
    zoom.setAttribute("aria-pressed","false");
    const points = new Map();
    let scale = 1, x = 0, y = 0, previous, value;
    const change = (factor, cx = stage.clientWidth/2, cy = stage.clientHeight/2, dx = 0, dy = 0) => {
      const next = Math.min(8, Math.max(1, scale * factor));
      const bound = (pos, size) => Math.min(0, Math.max(size * (1 - next), pos));
      x = bound(cx + (x - cx) * next / scale + dx, stage.clientWidth);
      y = bound(cy + (y - cy) * next / scale + dy, stage.clientHeight);
      scale = next;
      stage.style.setProperty("--zoom", scale);
      stage.style.setProperty("--zx", x + "px");
      stage.style.setProperty("--zy", y + "px");
      stage.style.setProperty("--zrx", x + (scale-1)*stage.clientWidth/2 + "px");
      stage.style.setProperty("--zry", y + (scale-1)*stage.clientHeight/2 + "px");
      value.textContent = Number(scale.toFixed(1)) + "×";
    };
    this.resetZoom = () => {
      this.cancelVideoGesture?.();
      this.zoomActive = false;
      points.clear();
      previous = null;
      scale = 1; x = y = 0;
      state.replaceChildren();
      zoom.setAttribute("aria-pressed","false");
      stage.classList.remove("zooming");
    };
    const begin = (factor = 2) => {
      this.zoomActive = true;
      stage.classList.add("zooming");
      zoom.setAttribute("aria-pressed","true");
      this.button(state, "−", () => change(0.5)).setAttribute("aria-label","Zoom out video");
      value = this.el("span", "", state);
      this.button(state, "+", () => change(2)).setAttribute("aria-label","Zoom in video");
      this.button(state, "×", this.resetZoom).setAttribute("aria-label","Reset video zoom");
      change(factor);
    };
    import("/hik-assistant-static/video-touch.js?v=334").then(({bindVideoTouch}) => {
      this.cancelVideoGesture = bindVideoTouch(stage, () => this.zoomActive, (factor, ...args) => {
        if (!this.zoomActive) {
          if (factor <= 1) return;
          begin(1);
        }
        change(factor, ...args);
      }, () => { if (this.zoomActive && scale <= 1.01) this.resetZoom(); });
      this.touchZoomReady = true;
    }).catch(() => {}); // The toolbar and pointer controls remain available.
    stage.addEventListener("dblclick", e => {
      if (!state.contains(e.target)) this.zoomActive ? this.resetZoom() : begin();
    });
    const geometry = () => {
      const [a,b = a] = points.values();
      const rect = stage.getBoundingClientRect();
      return {cx:(a.x+b.x)/2-rect.left, cy:(a.y+b.y)/2-rect.top, distance:Math.hypot(a.x-b.x,a.y-b.y)};
    };
    stage.addEventListener("pointerdown", e => {
      if (this.touchZoomReady || !this.zoomActive || state.contains(e.target) || points.size >= 2) return;
      stage.setPointerCapture(e.pointerId);
      points.set(e.pointerId, {x:e.clientX,y:e.clientY});
      previous = geometry();
    });
    stage.addEventListener("pointermove", e => {
      if (!points.has(e.pointerId)) return;
      points.set(e.pointerId, {x:e.clientX,y:e.clientY});
      const next = geometry();
      change(previous.distance ? next.distance / previous.distance : 1, previous.cx, previous.cy,
        next.cx-previous.cx,next.cy-previous.cy);
      previous = next;
    });
    stage.addEventListener("lostpointercapture", e => {
      if (points.delete(e.pointerId)) previous = points.size ? geometry() : null;
    });
    this.zoomResize = new ResizeObserver(() => { if (this.zoomActive) change(1); });
    this.zoomResize.observe(stage);
  }
  toggleRecording() {
    if (this.recorder) return this.stopRecording();
    const video = this.activeVideo();
    if (!video?.videoWidth || video.paused) throw new Error("Start video before recording.");
    const captured = video.captureStream?.();
    const track = captured?.getVideoTracks()[0];
    const release = () => {
      for (const item of captured?.getTracks() || [])
        if (!video.srcObject?.getTracks?.().includes(item)) item.stop();
    };
    if (!track) release();
    if (!track) throw new Error("Recording is unavailable for this player.");
    let recording;
    try { recording = new MediaRecorder(new MediaStream([track])); }
    catch (error) { release(); throw error; }
    const capture = this.mediaContext();
    const chunks = [];
    let bytes = 0;
    recording.ondataavailable = ({data}) => {
      if (data.size) chunks.push(data);
      bytes += data.size;
      if (bytes >= 32 * 1024 * 1024 && this.recorder === recording) this.stopRecording();
    };
    recording.onerror = () => { this.status.textContent = "The browser interrupted recording."; };
    recording.onstop = () => {
      release();
      if (this.recorder === recording) this.stopRecording();
      if (!bytes) { this.status.textContent = "No video was captured."; return; }
      const blob = new Blob(chunks, {type:recording.mimeType.split(";")[0]});
      this.saveMedia(blob, capture);
    };
    try { recording.start(1000); } catch (error) { release(); throw error; }
    this.stage.classList.add("capturing");
    this.recorder = recording;
    this.recordTimer = setTimeout(() => this.stopRecording(), 60000);
    this.recordButton.classList.add("recording");
    this.setButtonIcon(this.recordButton, "Stop recording");
  }
  stopRecording() {
    const recording = this.recorder;
    if (!recording) return;
    this.recorder = null;
    clearTimeout(this.recordTimer);
    this.stage.classList.remove("capturing");
    if (recording.state !== "inactive") recording.stop();
    this.recordButton.classList.remove("recording");
    this.setButtonIcon(this.recordButton, "Record video");
    this.recordButton.title = "Record video without sound · up to 60 seconds";
  }
  async saveFrame(video = this.activeVideo(), camera = this.viewerTitle.textContent) {
    const capture = this.mediaContext(camera);
    if (!video?.videoWidth) throw new Error("Wait for video to load.");
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth; canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.92));
    if (!blob) throw new Error("Snapshot unavailable.");
    this.saveMedia(blob, capture);
  }
  channels() {
    this.clearSeekAttributes();
    this.channel.replaceChildren();
    const d = this.devices?.find(x => x.id === this.entry.value);
    for (const c of d?.cameras || []) this.el("option", c.name, this.channel).value = c.id;
    if (this.activeTool === "Smart Search") this.searchCameraOptions();
    if (this.searchMode === "AcuSeek" && this.seekExamplesStatus) this.loadSeekExamples();
  }
  openOverview() {
    const path = this._hass.panels?.lovelace ? "/lovelace" : "/home";
    window.history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", {detail:{}}));
  }
  clearNotifications() {
    for (const image of this.notifications.querySelectorAll("img")) this.eventImageObserver?.unobserve(image);
    this.notifications.replaceChildren();
  }
  async loadNotifications(selection = "", day = "") {
    this.notificationRequest?.abort();
    const controller = this.notificationRequest = new AbortController();
    const area = this.notifications;
    this.clearNotifications();
    const header = this.el("header", undefined, area);
    this.el("h2", "Notifications", header);
    const filters = this.el("div", undefined, area);
    filters.className = "notification-filters";
    const cameraFilter = this.el("select", undefined, this.el("label", "Camera", filters));
    cameraFilter.setAttribute("aria-label", "Notification camera");
    this.el("option", "All cameras", cameraFilter).value = "";
    const type = this.el("select", undefined, this.el("label", "Event type", filters));
    type.setAttribute("aria-label", "Event type");
    this.el("option", "All events", type).value = "";
    type.disabled = true;
    const date = this.field(filters, "Event date", "date");
    const now = new Date();
    date.max = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,10);
    date.value = day;
    const refresh = () => this.loadNotifications(cameraFilter.value, date.value);
    this.button(header, "Refresh", refresh);
    this.button(filters, "Last hour", () => this.loadNotifications(cameraFilter.value));
    this.button(filters, "Today", () => this.loadNotifications(cameraFilter.value,date.max));
    date.onchange = cameraFilter.onchange = () => this.run(refresh);
    const status = this.el("p", "Loading recent events…", area);
    status.setAttribute("role", "status");
    const summary = this.el("div",undefined,area);
    summary.className = "activity-summary";
    summary.hidden = true;
    const list = this.el("div", undefined, area);
    const available = (this.devices || []).flatMap(device => device.cameras
      .filter(camera => camera.permissions.includes("playback"))
      .map(camera => ({entry:device.id, camera, recorder:device.name})));
    const key = item => JSON.stringify([item.entry, item.camera.id]);
    for (const item of available)
      this.el("option", item.recorder + " · " + item.camera.name, cameraFilter).value = key(item);
    cameraFilter.value = selection;
    const queue = available.filter(item => !selection || key(item) === selection);
    if (!queue.length) { status.textContent = "No cameras with playback access."; return; }
    if (!date.validity.valid) { status.textContent = "Choose today or an earlier date."; return; }
    const end = new Date(Math.ceil(Date.now() / 60000) * 60000);
    const start = day ? new Date(day + "T00:00:00") : new Date(end.getTime() - 3600000);
    if (day) {
      const tomorrow = new Date(start);
      tomorrow.setDate(start.getDate()+1);
      if (tomorrow < end) end.setTime(tomorrow.getTime());
    }
    const range = {start:start.toISOString(), end:end.toISOString()};
    let failed = 0, shown = 100, hour = "";
    const pending = [];
    const rows = [];
    const current = () => !controller.signal.aborted && this.isConnected;
    const worker = async () => {
      while (queue.length && current()) {
        const {entry, camera, recorder, page = {offset:0}} = queue.shift();
        try {
          const data = await this.api("events", {entry, channel:camera.id, ...range, page}, controller.signal);
          if (!current()) return;
          if (data.nextPage && JSON.stringify(page) !== JSON.stringify(data.nextPage))
            pending.push({entry,camera,recorder,page:data.nextPage});
          for (const event of data.result || []) {
            if (!Number.isFinite(Date.parse(event.time))) continue;
            rows.push({entry, camera, recorder, event});
          }
        } catch (_) { failed++; }
      }
    };
    const load = async () => {
      await Promise.all([worker(), worker()]);
      if (!current()) return;
      rows.sort((a,b) => Date.parse(b.event.time) - Date.parse(a.event.time));
      const selected = type.value;
      type.options.length = 1;
      for (const name of new Set(rows.map(item => this.eventTitle(item.event))))
        this.el("option", name, type).value = name;
      type.value = selected;
      type.disabled = !rows.length;
      render();
    };
    const more = this.button(area,"Load more events",async () => {
      shown += 100;
      if (pending.length) {
        status.textContent = "Loading more events…";
        queue.push(...pending.splice(0));
        await load();
      } else render();
    });
    more.hidden = true;
    const render = () => {
      const filtered = rows.filter(item => !type.value || this.eventTitle(item.event) === type.value);
      const counts = Array(24).fill(0);
      for (const item of filtered) counts[new Date(item.event.time).getHours()]++;
      const peak = Math.max(...counts);
      summary.replaceChildren();
      summary.hidden = !day || !peak;
      if (!summary.hidden) {
        const clock = h => String(h).padStart(2,"0") + ":00";
        this.el("strong",filtered.length + " events · Busiest hour " + clock(counts.indexOf(peak)) +
          (pending.length || failed ? " · Partial results" : ""),summary);
        const chart = this.el("div",undefined,summary);
        chart.className = "hours";
        chart.setAttribute("aria-hidden","true");
        const scale = this.el("div",undefined,summary);
        scale.className = "scale";
        for (const h of [0,6,12,18,24]) this.el("span",clock(h),scale);
        const hours = this.el("select",undefined,summary);
        hours.setAttribute("aria-label","Filter by hour");
        this.el("option","All hours",hours).value = "";
        counts.forEach((n,h) => {
          const bar = this.el("i",undefined,chart);
          bar.style.height = (n*100/peak) + "%";
          bar.dataset.empty = String(!n);
          bar.title = clock(h) + " · " + n;
          if (n) this.el("option",bar.title,hours).value = h;
        });
        hours.value = hour;
        hours.onchange = () => {
          hour = hours.value; shown = 100; render();
          summary.querySelector("select")?.focus({preventScroll:true});
        };
      }
      const matches = hour === "" ? filtered : filtered.filter(item => new Date(item.event.time).getHours() === Number(hour));
      status.textContent = (rows.length ? Math.min(shown,matches.length) + " of " + matches.length + " events" :
        failed ? "No events retrieved" : "No events") + " · " + (day ? start.toLocaleDateString() : "Last hour") +
        (failed ? " · " + failed + " camera(s) unavailable" : "") + (pending.length ? " · More available" : "");
      more.hidden = !pending.length && matches.length <= shown;
      for (const image of list.querySelectorAll("img")) this.eventImageObserver?.unobserve(image);
      list.replaceChildren();
      for (const item of matches.slice(0,shown)) append(item);
    };
    type.onchange = () => { hour = ""; shown = 100; render(); };
    const append = ({entry, camera, recorder, event}) => {
      const row = this.el("div", undefined, list); row.className = "viewer-event";
      row.dataset.type = this.eventTitle(event);
      const label = this.el("span", undefined, row);
      this.icon("Alert", label);
      const review = this.button(label, "", async () => {
        if (this.reviewingNotification || !current()) return;
        this.reviewingNotification = true;
        try {
          await this.reviewEvent(event, entry, camera.id, row, {current, retryRecent:true});
          if (!this.viewer.hidden && this.entry.value === entry && Number(this.channel.value) === Number(camera.id)) {
            this.eventList.replaceChildren();
            this.loadViewerEvents(entry, camera.id).catch(() => {});
          }
        } catch (error) {
          if (current()) status.textContent = error.message;
        } finally { this.reviewingNotification = false; }
      });
      this.el("strong", recorder + " · " + camera.name, review);
      this.el("span", this.eventTitle(event), review);
      this.el("time", new Date(event.time).toLocaleTimeString(), review).dateTime = event.time;
      if (event.image?.previewToken) {
        const img = this.el("img", undefined, row); img.alt = "Event preview";
        img.onclick = () => review.click();
        this.observeEventImage(img, event.image.previewToken);
      }
    };
    await load();
  }
  openTool(title, navigate = false) {
    if (navigate && this.status) this.status.textContent = "";
    const previousTool = this.activeTool;
    this.activeTool = navigate ? title : title === this.activeTool ? null : title;
    if (previousTool === "Smart Search" && this.activeTool !== previousTool) {
      this.stopPlateLive();
      this.multiPlateGroups = null;
      this.searchGeneration = (this.searchGeneration || 0) + 1;
      this.cancelPendingSearch();
    }
    if (this.activeTool === "Smart Search") {
      this.buildSearch();
      const context = JSON.stringify([this.entry.value, this.channel.value, this.searchMode]);
      if (previousTool !== "Smart Search" || this.searchOptionsContext !== context) this.searchCameraOptions();
    }
    if (this.activeTool === "Settings" && this._hass.user?.is_admin && !this.settingsInitialized) {
      this.settingsInitialized = true;
      this.settings(this.settingsArea);
    }
    this.setViewerMonitor(this.activeTool === "Settings");
    for (const [name, button] of this.toolTabs) button.setAttribute("aria-pressed", String(name === this.activeTool));
    this.notificationRequest?.abort();
    if (this.notifications) {
      this.notifications.hidden = this.activeTool !== "Notifications";
      if (!this.notifications.hidden) this.run(() => this.loadNotifications());
      else this.clearNotifications();
    }
    this.toolControls.hidden = !this.activeTool || this.activeTool === "Notifications";
    const settingsOpen = this.activeTool === "Settings";
    this.workspaceTitle.textContent = settingsOpen ? "Settings" : "Hik Assistant";
    this.tools.classList.toggle("settings-open", settingsOpen);
    this.toolControls.classList.toggle("live-options", settingsOpen);
    const searching = this.activeTool === "Smart Search";
    if (!searching && this.searchRecorder?.contains(this.entry)) {
      this.fastHd.parentElement.before(this.entry,this.channel,this.compatible.parentElement);
      this.fastHd.parentElement.after(this.purpose.parentElement);
    }
    this.layoutPreferences(settingsOpen);
    if (searching) {
      this.toolControls.hidden = true;
      this.searchRecorder.append(this.entry);
      this.searchSingle.append(this.channel);
      this.searchSingle.after(this.compatible.parentElement);
      this.searchCameraPicker.append(this.purpose.parentElement);
    }
    if (this.settingsJump) this.settingsJump.hidden = !settingsOpen;
    this.fastHd.parentElement.hidden = this.activeTool !== "Settings";
    this.settingsArea.hidden = this.activeTool !== "Settings";
    this.playbackArea.hidden = this.activeTool !== "Playback";
    this.searchArea.hidden = this.activeTool !== "Smart Search";
    if (this.activeTool === "Smart Search") this.refreshRecorderPlateList?.().catch(() => {});
    this.results.hidden = this.activeTool !== "Smart Search" && this.activeTool !== "Playback";
    if (navigate && this.grid) this.setGridVisible(!this.activeTool);
    if (navigate && !title) {
      if (!this.multiView.hidden) this.closeMultiView();
      if (!this.viewer.hidden) return this.closeViewer();
    }
    if (this.activeTool && !this.multiView.hidden) this.closeMultiView();
    if (this.activeTool && !this.viewer.hidden) {
      const closing = this.closeViewer();
      this.setGridVisible(false);
      return closing;
    }
    if (this.activeTool && this.grid) this.setGridVisible(false);
  }
  setSearchMode(mode) {
    if (this.searchMode && this.searchMode !== mode) {
      this.searchGeneration = (this.searchGeneration || 0) + 1;
      this.stopPlateLive();
      this.multiPlateGroups = null;
      this.cancelPendingSearch();
    }
    this.searchMode = mode;
    for (const [name, button] of this.searchModeButtons) button.setAttribute("aria-pressed", String(name === mode));
    this.seekOptions.hidden = mode !== "AcuSeek";
    this.plateFilter.parentElement.hidden = mode !== "ANPR";
    this.searchCameraPicker.hidden = false;
    this.searchCameraLabel.firstChild.textContent = mode === "ANPR" ? "ANPR cameras" : "Intelligent search cameras";
    this.searchCameraOptions();
    this.imageSelection.hidden = mode !== "AcuSearch";
    this.findFrames.hidden = mode !== "AcuSearch" && mode !== "AcuSeek";
    this.findFrames.textContent = mode === "AcuSeek" ? "Browse indexed events" : "Find event images";
    this.seekStatusButton.hidden = mode !== "AcuSeek";
    this.searchStatusButton.hidden = mode !== "AcuSearch";
    this.seekStatus.textContent = "";
    this.searchAction.textContent = mode === "ANPR" ? "Search plates" : mode === "AcuSeek" ? "Search by description" : "Search similar";
    this.results?.replaceChildren();
    if (mode === "AcuSeek") this.loadSeekExamples();
  }
  async loadSeekExamples() {
    const generation = this.seekExamplesGeneration = (this.seekExamplesGeneration || 0) + 1;
    const language = this.seekLanguage.value, entry = this.entry.value;
    this.seekExample = null;
    this.exampleTerms = [];
    this.seekExamples.replaceChildren();
    this.el("option", "Choose an example", this.seekExamples).value = "";
    this.seekExamples.disabled = true;
    this.retrySeekExamples.hidden = true;
    this.seekExamplesStatus.textContent = "Loading recorder examples…";
    const current = () => generation === this.seekExamplesGeneration && language === this.seekLanguage.value && entry === this.entry.value;
    try {
      const {examples} = await this.api("seek_examples", {language});
      if (!current()) return;
      this.exampleTerms = Array.isArray(examples) ? examples : [];
      for (const example of this.exampleTerms) this.el("option", example.text, this.seekExamples).value = String(example.key);
      this.seekExamples.disabled = !this.exampleTerms.length;
      this.seekExamplesStatus.textContent = this.exampleTerms.length ? "" : "No recorder examples available.";
    } catch (error) {
      if (!current()) return;
      this.seekExamplesStatus.textContent = "Recorder examples unavailable.";
      this.retrySeekExamples.hidden = false;
    }
  }
  clearSeekAttributes() {
    this.seekAttributeGeneration = (this.seekAttributeGeneration || 0) + 1;
    this.seekAttributeFields?.replaceChildren();
    if (this.seekAttributeStatus) this.seekAttributeStatus.textContent = "";
    if (this.seekGenerate) this.seekGenerate.hidden = true;
    this.seekAttributeInputs = [];
  }
  async loadSeekAttributes() {
    this.clearSeekAttributes();
    const target = this.targetType.value, language = this.seekLanguage.value, entry = this.entry.value;
    if (target === "all") {
      this.seekAttributeStatus.textContent = "Choose a specific target to load attributes.";
      return;
    }
    const generation = this.seekAttributeGeneration;
    const current = () => generation === this.seekAttributeGeneration && entry === this.entry.value &&
      target === this.targetType.value && language === this.seekLanguage.value;
    this.seekAttributeStatus.textContent = "Loading recorder attributes…";
    try {
      const {attributes} = await this.api("seek_attributes", {target, language});
      if (!current()) return;
      for (const attr of attributes || []) {
        const label = this.el("label", attr.label, this.seekAttributeFields);
        const input = this.el("select", undefined, label);
        if (attr.max > 1) {
          input.multiple = true;
          input.size = Math.min(4, attr.values.length);
          input.onchange = () => {
            const selected = [...input.selectedOptions];
            for (const option of selected.slice(attr.max)) option.selected = false;
          };
        } else this.el("option", "Any", input).value = "";
        for (const value of attr.values) this.el("option", value.label, input).value = String(value.key);
        this.seekAttributeInputs.push({key:attr.key, input});
      }
      this.seekAttributeStatus.textContent = this.seekAttributeInputs.length ? "Choose attributes to build a description." :
        "No attributes available for this target.";
      this.seekGenerate.hidden = !this.seekAttributeInputs.length;
    } catch (error) {
      if (current()) this.seekAttributeStatus.textContent = error.message;
    }
  }
  async buildSeekDescription() {
    const selections = (this.seekAttributeInputs || []).map(({key, input}) => ({
      key, values:[...input.selectedOptions].filter(o => o.value).map(o => Number(o.value))
    })).filter(item => item.values.length);
    if (!selections.length) {
      this.seekAttributeStatus.textContent = "Choose at least one attribute.";
      return;
    }
    const generation = this.seekAttributeGeneration, entry = this.entry.value;
    this.seekAttributeStatus.textContent = "Building description…";
    try {
      const result = await this.api("seek_description", {
        target:this.targetType.value, language:this.seekLanguage.value, selections
      });
      if (generation !== this.seekAttributeGeneration || entry !== this.entry.value) return;
      this.text.value = result.text;
      this.seekExample = null;
      this.seekExamples.value = "";
      this.seekAttributeStatus.textContent = "Description ready to search.";
    } catch (error) {
      if (generation === this.seekAttributeGeneration) this.seekAttributeStatus.textContent = error.message;
    }
  }
  updatePlateListAccess() {
    const d = this.devices?.find(x => x.id === this.entry.value);
    if (this.plateListPanel && !this._hass.user?.is_admin) {
      const selected = d?.cameras.find(c => String(c.id) === this.channel.value);
      this.plateListPanel.hidden = !selected?.permissions.includes("plate_list");
      if (this.plateListPanel.hidden) this.plateListPanel.open = false;
    }
  }
  searchCameraOptions() {
    if (!this.searchChannels) return;
    this.searchOptionsContext = JSON.stringify([this.entry.value, this.channel.value, this.searchMode]);
    this.searchStatusGeneration = (this.searchStatusGeneration || 0) + 1;
    if (this.seekStatus) this.seekStatus.textContent = "";
    this.searchChannels.replaceChildren();
    const d = this.devices?.find(x => x.id === this.entry.value);
    this.updatePlateListAccess();
    if (this.searchMode === "AcuSeek" && d && this.seekLimitsEntry !== d.id) {
      this.seekLimitsEntry = d.id;
      this.seekLimits = {maxChannels:32, maxText:256};
      const previousLanguage = this.seekLanguage.value;
      this.setSeekLanguages(["English"]);
      if (previousLanguage !== this.seekLanguage.value) {
        this.clearSeekAttributes();
        this.loadSeekExamples();
      }
      this.text.maxLength = 256;
      const camera = d.cameras.find(c => c.permissions?.includes("acuseek"));
      this.seekLimitsReady = camera && this.loadSeekLimits(d.id, Number(camera.id));
    }
    const permission = this.searchMode === "AcuSeek" ? "acuseek" : this.searchMode === "AcuSearch" ? "acusearch" : "anpr";
    for (const c of d?.cameras || []) {
      if (!permission || !c.permissions?.includes(permission)) continue;
      const option = this.el("option", c.name, this.searchChannels);
      option.value = c.id;
      option.selected = true;
    }
    this.updateSearchCameraCount();
  }
  selectSearchCameras(selected) {
    for (const option of this.searchChannels.options) option.selected = selected;
    this.searchChannels.dispatchEvent(new Event("change"));
  }
  updateSearchCameraCount() {
    if (!this.searchCameraCount) return;
    const count = this.searchChannels.selectedOptions.length;
    const total = this.searchChannels.options.length;
    const label = count === total ? "All " + total : count + " of " + total;
    const limit = this.searchMode === "ANPR" ? Infinity : this.searchCameraLimit();
    this.searchCameraCount.textContent = !total ? "No cameras available for this search" :
      label + (total === 1 ? " camera" : " cameras") + " selected" +
      (count > limit ? " · " + Math.ceil(count / limit) + " batches" : "");
  }
  searchCameraLimit() {
    return this.searchMode === "AcuSeek" ? (this.seekLimits?.maxChannels || 32) : 32;
  }
  setSeekLanguages(languages) {
    const valid = Array.isArray(languages) ? [...new Set(languages.slice(0, 64).filter(
      value => typeof value === "string" && /^[A-Za-z][A-Za-z _-]{0,39}$/.test(value)))] : [];
    const previous = this.seekLanguage.value;
    this.seekLanguage.replaceChildren();
    for (const language of valid.length ? valid : ["English"]) {
      this.el("option", language.replace(/([a-z])([A-Z])/g, "$1 $2"), this.seekLanguage).value = language;
    }
    if ([...this.seekLanguage.options].some(option => option.value === previous)) this.seekLanguage.value = previous;
  }
  async loadSeekLimits(entry, channel) {
    try {
      const limits = await this.api("seek_limits", {entry, channel});
      if (this.entry.value !== entry || this.seekLimitsEntry !== entry) return;
      if (Number.isInteger(limits.maxChannels) && limits.maxChannels > 0 && limits.maxChannels <= 32 &&
          Number.isInteger(limits.maxText) && limits.maxText > 0 && limits.maxText <= 256) {
        this.seekLimits = limits;
        this.text.maxLength = limits.maxText;
        if (Array.isArray(limits.languages)) {
          const previousLanguage = this.seekLanguage.value;
          this.setSeekLanguages(limits.languages);
          if (previousLanguage !== this.seekLanguage.value) {
            this.clearSeekAttributes();
            this.loadSeekExamples();
          }
        }
        this.updateSearchCameraCount();
      }
    } catch { /* Keep the standard limits when the recorder cannot report them. */ }
  }
  async searchStatus(action, permission) {
    const entry = this.entry.value;
    const device = this.devices?.find(d => d.id === entry);
    const cameras = [...this.searchChannels.selectedOptions]
      .map(o => device?.cameras.find(c => String(c.id) === o.value))
      .filter(c => c?.permissions?.includes(permission));
    if (!cameras.length) throw new Error("Select a camera with permission for this search.");
    const generation = this.searchStatusGeneration = (this.searchStatusGeneration || 0) + 1;
    this.seekStatus.textContent = "Reading recorder status…";
    const lines = [];
    let first;
    // Limit simultaneous recorder requests on large installations.
    for (let i = 0; i < cameras.length; i += 4) {
      const batch = await Promise.all(cameras.slice(i, i + 4).map(async camera => {
        try {
          const status = await this.api(action, {entry, channel:Number(camera.id)});
          return {camera, status};
        } catch (error) { return {camera, error}; }
      }));
      if (generation !== this.searchStatusGeneration || entry !== this.entry.value) return;
      for (const {camera, status, error} of batch) {
        if (error) { lines.push(camera.name + ": " + error.message); continue; }
        first ||= status;
        const engines = status.engines;
        const detail = engines === null ? "NVR engine status unavailable" :
          engines.length ? engines.map(e => (e.mode || "Unknown mode") + " (" + (e.state || "unknown") + ")").join(", ") :
          "No NVR engine reported; camera-side AI may still be enabled";
        const report = status.textSearchEnabled === false ? " · Recorder reports text search disabled" :
          status.channelReported === false ? " · Camera absent from recorder's text-search channel list" :
          status.channelReported === true ? " · Camera listed for text search" : "";
        lines.push(camera.name + ": " + detail + report);
        if (status.lastSearch) {
          const last = status.lastSearch;
          const when = new Date(last.time).toLocaleString();
          lines.push("  Your last search: " + last.status + " · " + when + (last.message ? " · " + last.message : ""));
        }
      }
    }
    if (action === "seek_status" && first) {
      lines.unshift("AcuSeek version: " + (first.version || "Unavailable") + " · Consent: " + first.consent + " · Maximum cameras: " + first.maxChannels +
        " · Maximum text length: " + first.maxText);
      this.text.maxLength = Number(first.maxText);
      if (first.languages?.length) {
        const selected = this.seekLanguage.value;
        this.seekLanguage.replaceChildren();
        for (const language of first.languages) this.el("option", language, this.seekLanguage).value = language;
        if (first.languages.includes(selected)) this.seekLanguage.value = selected;
        else this.loadSeekExamples();
      }
    }
    if (first?.engineOverview?.length) {
      const summary = first.engineOverview.map(engine => {
        const mode = engine.mode === "openSearch" ? "AcuSeek / open search" : (engine.mode || "Unknown mode");
        return mode + " (" + (engine.state || "unknown") + ", " + engine.linkedChannels + " linked channels)";
      });
      lines.unshift("Recorder engines: " + summary.join(", "));
      if (first.engineOverview.some(engine => engine.mode === "openSearch" && engine.linkedChannels === 0)) {
        lines.push("Check Event Center → Engine Settings → AcuSeek on the recorder. No channels are linked to its open-search engine.");
      }
    }
    this.seekStatus.textContent = lines.join("\n");
  }
  range() {
    return {start: new Date(this.start.value).toISOString(), end: new Date(this.end.value).toISOString(),
      text: this.text.value, type: this.targetType.value, imageToken: this.imageToken,
      eventTypeFilter: this.searchMode === "AcuSeek" ? this.indexedEventFilter.value : "",
      rect: this.imageRect, plate: this.plateFilter.value, similarity: Number(this.similarity.value),
      language: this.seekLanguage.value,
      exampleKey: this.seekExample?.text === this.text.value ? this.seekExample.key : undefined};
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
    const response = await this._hass.fetchWithAuth("/api/hik_assistant/explorer/image/" + token);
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
    if (this.entry.value !== entry) {
      this.entry.value = entry;
      this.channels();
    }
    this.channel.value = String(channel);
    if (this.activeTool === "Smart Search") this.updatePlateListAccess();
    return camera;
  }
  async handleNotificationLink() {
    const href = location.href;
    if (location.pathname !== this.panelPath || !location.search) {
      this.lastNotificationLink = null;
      this.notificationRetry.hidden = true;
      return;
    }
    const params = new URLSearchParams(location.search);
    if ((!params.has("view") && !params.has("time")) ||
        this.lastNotificationLink === href || this.pendingNotificationLink === href) return;
    this.pendingNotificationLink = href;
    this.notificationRetry.hidden = true;
    const current = () => location.href === href;
    try {
      if (params.has("entry")) this.selectCamera(params.get("entry"), params.get("channel"));
      if (params.has("view")) {
        this.purpose.value = "CCTV alert review";
        this.video.muted = true;
      }
      if (params.get("view") === "live") {
        if (!current()) return;
        await this.liveView();
      } else if (params.has("time")) {
        const moment = new Date(params.get("time"));
        if (isNaN(moment)) throw new Error("Invalid event timestamp.");
        if (params.get("view") === "playback") {
          const fallback = () => this.reviewPlate(moment.toISOString(), this.entry.value,
            Number(this.channel.value), {current, retryRecent:true});
          const openedClip = params.has("clip") && await this.openNotificationClip(params.get("clip"), current, fallback);
          if (!openedClip && current()) await fallback();
        } else {
          const local = d => new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0,19);
          this.start.value = local(new Date(moment.getTime() - 15000));
          this.end.value = local(new Date(moment.getTime() + 45000));
          await this.search("recordings");
        }
      }
      if (current()) this.lastNotificationLink = href;
    } catch (error) {
      if (error.name === "AbortError") return;
      if (current()) this.notificationRetry.hidden = false;
      throw error;
    } finally {
      if (this.pendingNotificationLink === href) this.pendingNotificationLink = null;
    }
  }
  async openNotificationClip(token, current, fallback) {
    // Clip URLs are always constructed locally and require the signed-in user's access.
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(token)) return false;
    await this.endWatch();
    const attempt = this.liveAttempt;
    const cancelled = () => !current() || attempt !== this.liveAttempt;
    let session;
    try {
      session = await this.api("clip_watch", {clip:token});
      let source = session.url;
      const clipPath = "/api/hik_assistant/explorer/clip/" + token;
      if (source && !source.startsWith(clipPath + "?")) source = null;
      if (!source) {
        const query = new URLSearchParams({entry:this.entry.value, channel:this.channel.value});
        const response = await this._hass.fetchWithAuth(clipPath + "?" + query);
        if (!response.ok) throw new Error("Clip unavailable");
        source = URL.createObjectURL(await response.blob());
      }
      if (cancelled()) {
        if (source.startsWith("blob:")) URL.revokeObjectURL(source);
        throw new DOMException("Navigation changed", "AbortError");
      }
      this.showViewer("clip");
      this.viewCamera = {entry:this.entry.value, channel:Number(this.channel.value)};
      this.timelinePanel.hidden = true;
      if (this.stagePreview) this.stagePreview.hidden = true;
      this.clipUrl = source.startsWith("blob:") ? source : null;
      this.clipPlaying = true;
      this.token = session.token;
      this.video.hidden = false;
      this.video.controls = true;
      this.video.muted = true;
      this.streamAudio = undefined;
      this.setButtonIcon(this.audioButton, "Unmute");
      this.setButtonIcon(this.pauseButton, "Play");
      this.video.src = source;
      this.badge.textContent = "● Event clip";
      this.stopViewing.hidden = false;
      this.video.onplaying = () => this.reportPlayback(session.token, true);
      this.video.onpause = () => this.reportPlayback(session.token, false);
      this.video.onended = () => this.endWatch();
      this.video.onerror = () => {
        if (!this.clipPlaying || this.token !== session.token || !current()) return;
        this.endWatch().then(() => current() && fallback()).catch(() => {
          if (current()) this.notificationRetry.hidden = false;
        });
      };
      this.heartbeat = setInterval(() => this.reportPlayback(session.token, !this.video.paused), 10000);
      this.video.play()?.catch(() => {});
      return true;
    } catch (_) {
      if (session) this.api("watch_end", {token:session.token}).catch(() => {});
      if (cancelled()) throw new DOMException("Navigation changed", "AbortError");
      return false;
    }
  }
  reviewEvent(event, entry, channel, row, options = {}) {
    return this.reviewPlate(event.time, entry, channel, {
      ...options, preview:row.querySelector("img"), access:!!event.accessEventId
    });
  }
  async reviewPlate(time, entry, channel, {current:active = () => true, retryRecent = false, preview, access = false} = {}) {
    const timing = this.beginFrameCheck("playback");
    const moment = new Date(time);
    if (isNaN(moment)) throw new Error("The detection has no valid timestamp.");
    this.selectCamera(entry, channel);
    this.cancelTimelineSeek();
    const generation = this.timelineSeekGeneration;
    const current = () => active() && this.isConnected && generation === this.timelineSeekGeneration &&
      this.entry.value === entry && Number(this.channel.value) === Number(channel);
    if (!current()) return;
    if (!this.timelinePanel.hidden && await this.seekBuffered(moment.getTime(), entry, Number(channel), generation,timing)) return;
    // Include one second in the search window for recordings straddling the event.
    const range = {start:new Date(moment.getTime() - 1000).toISOString(),
      end:new Date(moment.getTime() + 45000).toISOString()};
    // The play endpoint already searches all pages and clamps to the matching recording.
    const attempts = retryRecent && Date.now() - moment.getTime() < 120000 &&
      moment.getTime() <= Date.now() ? 6 : 1;
    for (let attempt = 0; attempt < attempts && current(); attempt++) {
      let stream;
      try {
        stream = await this.api("play", {...range, entry, channel, eventTime:moment.toISOString()});
      } catch (error) {
        if (!current()) return;
        if (error.status !== 400 || attempt === attempts - 1) throw error;
        await new Promise(resolve => setTimeout(resolve, Math.min(4000, 1000 * (2 ** attempt))));
        continue;
      }
      if (!current()) { await this.api("watch_end", {token:stream.token}).catch(() => {}); return; }
      return this.watch(stream, "playback", {preview, eventTime:moment,timing});
    }
  }
  recordingRange(item, range) {
    const start = Math.max(Date.parse(range.start), Date.parse(item.startTime || range.start));
    const end = Math.min(Date.parse(range.end), Date.parse(item.endTime || range.end));
    return {start:new Date(start).toISOString(), end:new Date(end).toISOString()};
  }
  cancelPendingSearch() {
    this.plateSearchController?.abort();
    this.indexedController?.abort();
    const token = this.pendingSearch;
    this.pendingSearch = null;
    if (token) this.api("search_cancel", {token}).catch(() => {});
  }
  async searchBatches(action, extra, generation) {
    const limit = action === "seek" ? this.searchCameraLimit() : 32;
    if (extra.channels.length <= limit) return this.backgroundSearch(action, extra, generation);
    const result = {batches:[], failedChannels:[]};
    let lastError;
    for (let i = 0; i < extra.channels.length && generation === this.searchGeneration; i += limit) {
      const channels = extra.channels.slice(i, i + limit);
      try {
        const data = await this.backgroundSearch(action, {...extra, channels, channel:channels[0]}, generation);
        if (generation !== this.searchGeneration) return {};
        const batch = data.result || {};
        result.batches.push(batch);
        result.failedChannels.push(...(batch.failedChannels || []));
        result.resultsIncomplete ||= batch.resultsIncomplete || batch.resultLimitReached;
      } catch (error) {
        if (generation !== this.searchGeneration) return {};
        lastError = error;
        for (const channel of channels) result.failedChannels.push({channel,message:error.message});
      }
    }
    if (!result.batches.length && lastError) throw lastError;
    return {result};
  }
  async backgroundSearch(action, extra, generation) {
    const started = await this.api(action, {...extra, background:true});
    const token = started.token;
    if (!token) throw new Error("Recorder search did not start.");
    if (generation !== this.searchGeneration) {
      this.api("search_cancel", {token}).catch(() => {});
      return {};
    }
    this.pendingSearch = token;
    const status = this.el("div", undefined, this.results);
    const message = this.el("p", "Searching the recorder…", status);
    const start = Date.now();
    this.button(status, "Cancel search", async () => {
      this.searchGeneration++;
      this.cancelPendingSearch();
      status.remove();
      this.status.textContent = "Search cancelled.";
    });
    try {
      while (generation === this.searchGeneration && this.isConnected) {
        const data = await this.api("search_poll", {token});
        if (data.status === "complete") {
          if (this.pendingSearch === token) this.pendingSearch = null;
          return data;
        }
        if (data.status === "cancelled") throw new Error("Search cancelled.");
        message.textContent = `Searching the recorder… ${Math.floor((Date.now() - start) / 1000)}s`;
        await new Promise(resolve => setTimeout(resolve, 1000));
      }
      return {};
    } catch (error) {
      if (generation !== this.searchGeneration) return {};
      throw error;
    } finally {
      if (this.pendingSearch === token) this.cancelPendingSearch();
      status.remove();
    }
  }
  indexedCameras(entry) {
    const selected = new Set([...this.searchChannels.selectedOptions].map(o => o.value));
    return this.devices.find(d => d.id === entry)?.cameras.filter(c =>
      selected.has(String(c.id)) && c.permissions.includes("playback")) || [];
  }
  async searchIndexedEvents(entry, range, generation) {
    const cameras = this.indexedCameras(entry);
    if (!cameras.length) throw new Error("Select a camera with playback permission.");
    const controller = this.indexedController = new AbortController();
    const current = () => generation === this.searchGeneration && !controller.signal.aborted;
    this.results.replaceChildren();
    this.el("h2", "Indexed events", this.results);
    const jobs = cameras.map(camera => {
      const group = this.el("section", undefined, this.results);
      this.el("h3", camera.name, group);
      const channel = Number(camera.id);
      const load = async (page = {offset:0}) => {
        if (!current()) return;
        const status = this.el("p", "Loading events…", group);
        try {
          const data = await this.api("events", {...range,entry,channel,page}, controller.signal);
          if (!current()) return;
          status.remove();
          this.renderIndexedEvents(group, data, entry, channel);
          if (data.nextPage) {
            const more = this.button(group, "Load more indexed events", () => {
              more.remove();
              return load(data.nextPage);
            });
          }
        } catch (error) {
          if (!current()) return;
          status.textContent = error.message;
          const retry = this.button(group, "Retry camera search", () => {
            retry.remove();
            status.remove();
            return load(page);
          });
        }
      };
      return load;
    });
    let next = 0;
    await Promise.all(Array.from({length:Math.min(4,jobs.length)}, async () => {
      while (current() && next < jobs.length) await jobs[next++]();
    }));
  }
  renderIndexedEvents(target, data, selectedEntry, selectedChannel) {
    const items = data.result;
    for (const event of items) {
      const row = this.el("div", undefined, target);
      this.el("span", event.time + " · " + (event.accessEventId ? this.eventTitle(event) : event.type), row);
      if (event.accessEventId) {
        this.addAccessFrame(row, event, selectedEntry, selectedChannel);
        this.button(row, "Review event", () => this.reviewEvent(event, selectedEntry, selectedChannel, row));
        continue;
      }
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
    if (!items.length && !data.nextPage) this.el("p", "No matching indexed events found.", target);
  }
  async search(action, continuation = null) {
    if (action === "search" && this.searchMode !== "AcuSearch") this.setSearchMode("AcuSearch");
    const generation = continuation?.generation ?? (this.searchGeneration = (this.searchGeneration || 0) + 1);
    if (!continuation) {
      this.cancelPendingSearch();
      this.stopPlateLive();
      this.multiPlateGroups = null;
    }
    const selectedEntry = continuation?.entry || this.entry.value;
    const selectedChannel = continuation?.channel ?? (action === "plates"
      ? Number(this.searchChannels.selectedOptions[0]?.value ?? this.channel.value) : Number(this.channel.value));
    this.showingMarks = action === "marks";
    this.showingPlates = action === "plates";
    const range = continuation?.range || this.range();
    if (action === "plates" && !continuation) {
      const channels = [...this.searchChannels.selectedOptions].map(o => Number(o.value));
      if (!channels.length) throw new Error("Select at least one ANPR camera.");
      this.startPlateLive(selectedEntry, channels, range, generation);
      if (channels.length > 1) {
        await this.searchMultiplePlates(selectedEntry, channels, range, generation);
        if (this.plateLive?.generation === generation) this.plateLive.ready = true;
        return;
      }
    }
    const extra = {...range};
    if (action === "events") return this.searchIndexedEvents(selectedEntry, range, generation);
    if (action === "plates") Object.assign(extra, {entry:selectedEntry, channel:selectedChannel});
    if (continuation) Object.assign(extra, {entry:selectedEntry, channel:selectedChannel, page:continuation.page});
    if (action === "seek" || action === "search") {
      const channels = [...this.searchChannels.selectedOptions].map(o => Number(o.value));
      if (!channels.length) throw new Error("Select at least one intelligent search camera.");
      if (action === "seek") await this.seekLimitsReady;
      if (generation !== this.searchGeneration) return;
      extra.entry = selectedEntry;
      extra.channel = channels[0];
      extra.channels = channels;
    }
    let data;
    try {
      data = action === "seek" || action === "search"
      ? await this.searchBatches(action, extra, generation) : await this.api(action, extra).catch(error => {
        if (this.plateLive?.generation === generation) this.stopPlateLive();
        throw error;
      });
    } catch (error) {
      if (action !== "seek" || generation !== this.searchGeneration || !/AcuSeek model data/i.test(error.message)) throw error;
      this.results.replaceChildren();
      this.el("h2", "AcuSeek unavailable", this.results);
      this.el("p", error.message, this.results);
      if (this.indexedCameras(selectedEntry).length) {
        this.el("p", "Browse events across the selected cameras with playback access.", this.results);
        this.button(this.results, "Browse indexed events", () => this.search("events"));
      }
      return;
    }
    if (generation !== this.searchGeneration) return;
    if (action === "plates" && this.plateLive?.generation === generation) this.plateLive.ready = true;
    this.platePageLoaded = Boolean(continuation);
    let target = this.results;
    if (continuation) {
      continuation.button.remove();
      target = this.el("section", undefined, this.results);
    } else {
      this.results.replaceChildren();
      this.el("h2", "Results", this.results);
    }
    const seen = continuation?.seen || new Set();
    let items = action === "marks" ? data.marks : data.result;
    if (action === "plates") {
      items = items.filter(item => {
        this.rememberPlate(selectedEntry, selectedChannel, item);
        const stamp = item.picTime || item.captureTime;
        const time = Date.parse(stamp);
        const key = `${String(item.licensePlate || item.plateNo || "").trim().toUpperCase()}|${Number.isFinite(time) ? time : stamp}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
    }
    if (action === "recordings") {
      this.recordingItems = continuation ? [...this.recordingItems, ...items] : items;
      for (const item of items) {
        const row = this.el("div", undefined, this.results);
        this.el("pre", JSON.stringify(item, null, 2), row);
        this.button(row, "Play recording", async () => {
          const r = await this.api("play", {...this.recordingRange(item, range), entry:selectedEntry, channel:selectedChannel});
          await this.watch(r, "playback");
        });
      }
      if (data.nextPage) {
        const button = this.button(target, "Load more recordings", async () => {
          button.disabled = true;
          try { await this.search("recordings", {entry:selectedEntry, channel:selectedChannel, range,
            page:data.nextPage, seen, button, generation}); }
          finally { button.disabled = false; }
        });
      }
    } else if (action === "plates") {
      if (data.warning) {
        const notice = this.el("p", data.warning, target);
        notice.setAttribute("role", "status");
      }
      const cards = this.el("div", undefined, target);
      cards.className = "cards";
      if (!continuation) this.plateLabels = new Map();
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
            await this.liveView({entry:selectedEntry, channel:selectedChannel});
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
        let label;
        if (permissions.includes("mark")) {
          label = this.field(card, "Review label");
          label.value = item.label || "";
          label.oninput = () => { label.dataset.dirty = "true"; };
          const fields = this.plateLabels.get(plate.toUpperCase()) || [];
          fields.push(label);
          this.plateLabels.set(plate.toUpperCase(), fields);
          this.button(card, "Save mark", async () => {
            this.selectCamera(selectedEntry, selectedChannel);
            await this.api("mark", {plate, label:label.value});
            await this.search("plates");
          });
        } else if (item.label) this.el("p", "Review label: " + item.label, card);
        if (permissions.includes("plate_list")) {
          const group = this.el("select", undefined, card);
          this.el("option", "NVR allowlist", group).value = "1";
          this.el("option", "NVR blocklist", group).value = "0";
          const writeScope = this.plateScope(card);
          this.button(card, "Update NVR list", async () => {
            this.selectCamera(selectedEntry, selectedChannel);
            if (await this.updateNvrList(plate, Number(group.value), writeScope.value)) await this.search("plates");
          });
          if (permissions.includes("mark")) this.button(card, "Save mark and update NVR", async () => {
            const selectedGroup = Number(group.value);
            const listName = selectedGroup ? "allowlist" : "blocklist";
            const scopeName = writeScope.value === "channel" ? "selected camera" : "recorder-wide";
            if (!window.confirm(`Save the review mark and add ${plate} to the ${scopeName} ${listName}? This can affect connected access-control rules.`)) return;
            await this.api("mark_and_nvr", {entry:selectedEntry, channel:selectedChannel, plate,
              group:selectedGroup, scope:writeScope.value, label:label?.value || ""});
            await this.search("plates");
          });
        }
      }
      if (!items.length && !continuation && !data.nextPage && !data.warning) this.el("p", "No plates found in this period.", target);
      if (data.nextPage) {
        const button = this.button(target, "Load more detections", async () => {
          button.disabled = true;
          try { await this.search("plates", {entry:selectedEntry, channel:selectedChannel, range, page:data.nextPage, seen, button, generation}); }
          finally { button.disabled = false; }
        });
      }
      if (!continuation) this.button(target, "Show review marks", () => this.search("marks"));
    } else {
      if (action === "seek" || action === "search") {
        if (items?.failedChannels?.length) {
          const notice = this.el("div", undefined, this.results);
          notice.setAttribute("role", "status");
          this.el("p", "Some cameras could not be searched. Results from the other cameras are shown below.", notice);
          for (const failure of items.failedChannels) {
            const camera = this.devices.find(d => d.id === selectedEntry)?.cameras.find(c => Number(c.id) === failure.channel);
            this.el("p", `${camera?.name || `Camera ${failure.channel}`} · ${failure.message}`, notice);
          }
        }
        if (items?.resultLimitReached) {
          const notice = this.el("p", `Showing up to ${items.resultLimit || 500} results. Narrow the time range or camera selection to see more.`, this.results);
          notice.setAttribute("role", "status");
        }
        if (items?.resultsIncomplete) {
          const notice = this.el("p", "The recorder stopped returning results before the search finished. Try a narrower search.", this.results);
          notice.setAttribute("role", "status");
        }
        const cards = this.el("div", undefined, this.results);
        cards.className = "cards";
        const matches = [];
        const collect = value => {
          if (!value || typeof value !== "object") return;
          const token = value.image?.previewToken || value.previewToken;
          const stamp = value.time || value.startTime || value.picTime || value.captureTime;
          if (!Array.isArray(value) && value.channelID != null && (token || stamp)) {
            matches.push(value);
            return;
          }
          Object.values(value).forEach(collect);
        };
        collect(items);
        const renderCard = value => {
            const token = value.image?.previewToken || value.previewToken;
            const stamp = value.time || value.startTime || value.picTime || value.captureTime;
            const card = this.el("article", undefined, cards);
            const channel = Number(value.channelID || value.channel || selectedChannel);
            const camera = this.devices.find(d => d.id === selectedEntry)?.cameras.find(c => Number(c.id) === channel);
            this.el("p", [stamp, value.targetType, camera?.name || `Camera ${channel}`,
              value.similarity != null ? `Similarity ${value.similarity}` : ""].filter(Boolean).join(" · "), card);
            if (token) {
              const img = this.el("img", undefined, card);
              img.alt = "Search result";
              this.loadImage(img, token);
            }
            if (stamp && !isNaN(Date.parse(stamp)) && camera?.permissions.includes("playback")) {
              this.button(card, "Play event", () => this.reviewPlate(stamp, selectedEntry, channel));
            }
            if (camera?.permissions.includes("live")) {
              this.button(card, "Live view", async () => {
                this.selectCamera(selectedEntry, channel);
                await this.liveView({entry:selectedEntry, channel});
              });
            }
            if (token && (value.targetType || value.imageUUID)) {
              this.button(card, "Search similar", async () => {
                this.imageToken = token;
                this.imageRect = undefined;
                this.framePanel.hidden = true;
                this.imageSelection.textContent = "Image selected for AcuSearch.";
                await this.search("search");
              });
            }
        };
        let shown = 0;
        const more = this.button(this.results, "Load more results", () => renderBatch());
        const renderBatch = () => {
          const end = Math.min(shown + 50, matches.length);
          while (shown < end) renderCard(matches[shown++]);
          more.hidden = shown >= matches.length;
          more.textContent = `Load more results (${shown} of ${matches.length})`;
        };
        renderBatch();
      }
      const details = this.el("details", undefined, this.results);
      this.el("summary", "Device results", details);
      details.addEventListener("toggle", () => {
        if (details.open && !details.querySelector("pre")) this.el("pre", JSON.stringify(items, null, 2), details);
      });
    }
  }
  plateKey(item) {
    const stamp = item.picTime || item.captureTime;
    const time = Date.parse(stamp);
    return `${String(item.licensePlate || item.plateNo || "").trim().toUpperCase()}|${Number.isFinite(time) ? Math.floor(time / 1000) : stamp}`;
  }
  stopPlateLive() {
    const live = this.plateLive;
    if (!live) return;
    live.controller.abort();
    for (const state of live.channels.values()) clearTimeout(state.timer);
    this.plateLive = null;
  }
  startPlateLive(entry, channels, range, generation) {
    const end = Date.parse(range.end), start = Date.parse(range.start);
    if (!Number.isFinite(end) || !Number.isFinite(start) || end < Date.now() - 120000 || start > Date.now()) return;
    const live = this.plateLive = {entry, range, generation, controller:new AbortController(),
      channels:new Map(), queue:[], active:0};
    for (const channel of channels) live.channels.set(`${entry}:${channel}`, {
      channel, seen:new Set(), labels:new Map(), attempts:0
    });
  }
  rememberPlate(entry, channel, item) {
    this.plateLive?.channels.get(`${entry}:${channel}`)?.seen.add(this.plateKey(item));
  }
  schedulePlateRefresh(entry, channel) {
    const live = this.plateLive, state = live?.channels.get(`${entry}:${channel}`);
    if (!state) return;
    state.attempts = 0;
    clearTimeout(state.timer);
    state.timer = setTimeout(() => {
      if (this.plateLive !== live || state.queued) return;
      if (!live.ready) { this.schedulePlateRefresh(entry, channel); return; }
      state.queued = true;
      live.queue.push(state);
      this.drainPlateRefresh(live);
    }, 800);
  }
  drainPlateRefresh(live) {
    while (this.plateLive === live && live.active < 4 && live.queue.length) {
      const state = live.queue.shift();
      live.active++;
      this.refreshLivePlates(live, state).catch(() => {
        if (this.plateLive === live) this.retryLivePlates(live, state);
      }).finally(() => {
        state.queued = false; live.active--; this.drainPlateRefresh(live);
      });
    }
  }
  async refreshLivePlates(live, state) {
    const now = Date.now();
    const range = {...live.range, start:new Date(Math.max(Date.parse(live.range.start), now - 120000)).toISOString(),
      end:new Date(Math.max(Date.parse(live.range.end), now + 30000)).toISOString()};
    const query = {...range, entry:live.entry, channel:state.channel};
    // Alerts are retained before the event is broadcast. Show them immediately
    // while the recorder's searchable index catches up.
    const retained = await this.api("plates", {...query, retainedOnly:true}, live.controller.signal)
      .catch(() => ({result:[]}));
    this.applyLivePlates(live, state, retained.result || []);
    if (this.plateLive !== live || live.generation !== this.searchGeneration) return;
    const data = await this.api("plates", query, live.controller.signal);
    this.applyLivePlates(live, state, data.result || []);
    // Recorder search indexing can lag behind the detection notification.
    this.retryLivePlates(live, state);
  }
  applyLivePlates(live, state, items) {
    if (this.plateLive !== live || live.generation !== this.searchGeneration) return;
    const fresh = items.filter(item => {
      const key = this.plateKey(item);
      if (state.seen.has(key)) {
        const card = state.cardsByKey?.get(key);
        const token = item.snapshotToken || item.previewToken;
        if (card?.isConnected && token && !card.querySelector("img")) {
          const img = this.el("img"); img.alt = "ANPR event";
          card.insertBefore(img, card.querySelector(".plate-actions"));
          this.observeEventImage(img, token, item.snapshotToken ? "snapshot" : "image");
        }
        return false;
      }
      state.seen.add(key); return true;
    });
    if (fresh.length) {
      if (!state.section?.isConnected) {
        state.section = this.el("section"); state.section.className = "plate-group";
        const camera = this.devices.find(d => d.id === live.entry)?.cameras.find(c => Number(c.id) === state.channel);
        this.el("h3", `New detections · ${camera?.name || state.channel}`, state.section).setAttribute("aria-live", "polite");
        state.cards = this.el("div", undefined, state.section); state.cards.className = "cards";
        this.results.prepend(state.section);
      }
      for (const item of fresh) {
        const card = this.renderLivePlate(item, state, live.entry);
        (state.cardsByKey ||= new Map()).set(this.plateKey(item), card);
      }
      for (const [key, card] of state.cardsByKey) if (!card.isConnected) state.cardsByKey.delete(key);
    }
  }
  retryLivePlates(live, state) {
    const delays = [2500, 7000, 15000];
    if (state.attempts < delays.length) {
      clearTimeout(state.timer);
      state.timer = setTimeout(() => {
        if (this.plateLive !== live) return;
        if (state.queued) return;
        state.queued = true; live.queue.push(state); this.drainPlateRefresh(live);
      }, delays[state.attempts++]);
    }
  }
  renderLivePlate(item, state, entry) {
    const channel = state.channel, plate = item.licensePlate || item.plateNo || "Unknown plate";
    const stamp = item.picTime || item.captureTime;
    const permissions = this.devices.find(d => d.id === entry)?.cameras.find(c => Number(c.id) === channel)?.permissions || [];
    const card = this.el("article");
    this.el("h3", plate, card);
    this.el("p", Number.isFinite(Date.parse(stamp)) ? new Date(stamp).toLocaleString() : stamp || "", card);
    const token = item.snapshotToken || item.previewToken;
    if (token) {
      const img = this.el("img", undefined, card); img.alt = "ANPR event";
      this.observeEventImage(img, token, item.snapshotToken ? "snapshot" : "image");
    }
    const actions = this.el("div", undefined, card); actions.className = "plate-actions";
    if (permissions.includes("playback") && Number.isFinite(Date.parse(stamp)))
      this.button(actions, "Play detection", () => this.reviewPlate(stamp, entry, channel));
    if (permissions.includes("live")) this.button(actions, "View camera live", async () => {
      this.selectCamera(entry, channel); await this.liveView({entry, channel});
    });
    let label;
    if (permissions.includes("mark")) {
      label = this.field(card, "Review label"); label.value = item.label || "";
      label.oninput = () => { label.dataset.dirty = "true"; };
      const fields = state.labels.get(plate.toUpperCase()) || [];
      fields.push(label); state.labels.set(plate.toUpperCase(), fields);
      this.button(card, "Save mark", async () => {
        await this.api("mark", {entry, channel, plate, label:label.value});
        delete label.dataset.dirty; await this.refreshPlateLabels(entry, channel);
      });
    }
    if (permissions.includes("plate_list")) {
      const options = this.el("details", undefined, card);
      this.el("summary", "NVR plate list", options);
      const group = this.el("select", undefined, options);
      this.el("option", "NVR allowlist", group).value = "1";
      this.el("option", "NVR blocklist", group).value = "0";
      const scope = this.plateScope(options);
      this.button(options, "Update NVR list", () => this.updateNvrList(plate, Number(group.value), scope.value, entry, channel));
      if (permissions.includes("mark")) {
        this.button(options, "Save mark and update NVR", async () => {
          if (!window.confirm(`Save the review mark and update the NVR list for ${plate}? This can affect connected access-control rules.`)) return;
          await this.api("mark_and_nvr", {entry, channel, plate, group:Number(group.value), scope:scope.value, label:label.value});
          delete label.dataset.dirty; await this.refreshPlateLabels(entry, channel);
        });
      }
    }
    if (!permissions.includes("mark") && item.label) this.el("p", "Review label: " + item.label, card);
    state.cards.prepend(card);
    while (state.cards.childElementCount > 100) {
      const removable = [...state.cards.children].reverse().find(node => !node.querySelector('[data-dirty="true"]'));
      if (!removable) break;
      removable.remove();
    }
    for (const [key, fields] of state.labels) {
      const connected = fields.filter(field => field.isConnected);
      if (connected.length) state.labels.set(key, connected); else state.labels.delete(key);
    }
    return card;
  }
  async searchMultiplePlates(entry, channels, range, generation) {
    const controller = this.plateSearchController = new AbortController();
    const current = () => !controller.signal.aborted && generation === this.searchGeneration;
    this.results.replaceChildren();
    this.el("h2", "ANPR results", this.results);
    this.multiPlateGroups = new Map();
    const jobs = channels.map(channel => {
      const camera = this.devices.find(d => d.id === entry)?.cameras.find(c => Number(c.id) === channel);
      const section = this.el("section", undefined, this.results);
      section.className = "plate-group";
      this.el("h3", camera?.name || `Camera ${channel}`, section);
      const body = this.el("div", "Loading detections…", section);
      const group = {entry, channel, labels:new Map()};
      this.multiPlateGroups.set(`${entry}:${channel}`, group);
      const seen = new Set();
      let loadVersion = 0;
      const load = async (page = null) => {
        if (!current()) return;
        const version = ++loadVersion;
        try {
          const data = await this.api("plates", {...range, entry, channel, ...(page ? {page} : {})}, controller.signal);
          if (!current() || version !== loadVersion) return;
          if (!page) { body.replaceChildren(); seen.clear(); group.labels.clear(); }
          if (data.warning) this.el("p", data.warning, body).setAttribute("role", "status");
          const cards = this.el("div", undefined, body); cards.className = "cards";
          let count = 0;
          for (const item of data.result || []) {
            this.rememberPlate(entry, channel, item);
            const plate = item.licensePlate || item.plateNo || "Unknown plate";
            const stamp = item.picTime || item.captureTime;
            const key = `${plate.toUpperCase()}|${stamp}`;
            if (seen.has(key)) continue;
            seen.add(key); count++;
            const card = this.el("article", undefined, cards);
            card.className = "plate-result";
            this.el("h3", plate, card);
            this.el("p", stamp && !isNaN(Date.parse(stamp)) ? new Date(stamp).toLocaleString() : stamp || "", card);
            const actions = this.el("div", undefined, card); actions.className = "plate-actions";
            if (stamp && !isNaN(Date.parse(stamp)) && camera?.permissions.includes("playback"))
              this.button(actions, "Play detection", () => this.reviewPlate(stamp, entry, channel));
            if (camera?.permissions.includes("live")) this.button(actions, "View camera live", async () => {
              this.selectCamera(entry, channel); await this.liveView({entry, channel});
            });
            const token = item.snapshotToken || item.previewToken;
            if (token) {
              const img = this.el("img", undefined, card); img.alt = "ANPR event";
              card.insertBefore(img, actions);
              this.observeEventImage(img, token, item.snapshotToken ? "snapshot" : "image");
            }
            let label;
            if (camera?.permissions.includes("mark")) {
              label = this.field(card, "Review label"); label.value = item.label || "";
              label.oninput = () => { label.dataset.dirty = "true"; };
              const fields = group.labels.get(plate.toUpperCase()) || [];
              fields.push(label); group.labels.set(plate.toUpperCase(), fields);
              this.button(card, "Save mark", async () => {
                await this.api("mark", {entry, channel, plate, label:label.value});
                delete label.dataset.dirty;
                await this.refreshPlateLabels(entry, channel);
              });
            } else if (item.label) this.el("p", "Review label: " + item.label, card);
            if (camera?.permissions.includes("plate_list")) {
              const options = this.el("details", undefined, card);
              this.el("summary", "NVR plate list", options);
              const select = this.el("select", undefined, options);
              this.el("option", "NVR allowlist", select).value = "1";
              this.el("option", "NVR blocklist", select).value = "0";
              const scope = this.plateScope(options);
              this.button(options, "Update NVR list", () => this.updateNvrList(plate, Number(select.value), scope.value, entry, channel));
              if (label) this.button(options, "Save mark and update NVR", async () => {
                if (!window.confirm(`Save the review mark and update the NVR list for ${plate}? This can affect connected access-control rules.`)) return;
                await this.api("mark_and_nvr", {entry, channel, plate, group:Number(select.value), scope:scope.value, label:label.value});
                delete label.dataset.dirty; await this.refreshPlateLabels(entry, channel);
              });
            }
          }
          if (!count && !page && !data.warning) this.el("p", "No plates found in this period.", body);
          if (data.nextPage) {
            const more = this.button(body, "Load more detections", async () => {
              more.remove(); await load(data.nextPage);
            });
          }
          if (!page) this.button(body, "Show review marks", () => { this.selectCamera(entry, channel); return this.search("marks"); });
        } catch (error) {
          if (!current() || version !== loadVersion) return;
          this.el("p", `Camera search unavailable: ${error.message}`, body).setAttribute("role", "status");
          this.button(body, "Retry camera search", () => load(page));
        }
      };
      group.refresh = () => load();
      return () => load();
    });
    // Bound recorder requests while allowing each camera to display as it completes.
    let next = 0;
    await Promise.all(Array.from({length:Math.min(4, jobs.length)}, async () => {
      while (current() && next < jobs.length) await jobs[next++]();
    }));
  }
  loadImage(img, token, kind = "image") {
    // Intersection callbacks can arrive in large batches when scrolling.
    // Limit concurrent thumbnail requests so media and controls stay responsive.
    if (img.hikImageRequest) return img.hikImageRequest;
    this.imageQueue ||= [];
    img.hikImageRequest = new Promise(resolve => {
      this.imageQueue.push({img, token, kind, resolve});
      this.drainImageQueue();
    });
    return img.hikImageRequest;
  }
  drainImageQueue() {
    while ((this.imageActive || 0) < (this.viewer && !this.viewer.hidden ? 2 : 4) && this.imageQueue?.length) {
      const {img, token, kind, resolve} = this.imageQueue.shift();
      if (!this.isConnected || !img.isConnected || img.hikSignal?.aborted) { resolve(); continue; }
      this.imageActive = (this.imageActive || 0) + 1;
      this.fetchImage(img, token, kind).finally(() => {
        this.imageActive--; resolve(); this.drainImageQueue();
      });
    }
  }
  async fetchImage(img, token, kind) {
    try {
      const response = await this._hass.fetchWithAuth("/api/hik_assistant/explorer/" + kind + "/" + (img.dataset?.token || token),
        {signal:img.hikSignal});
      if (!response.ok) { img.remove(); return; }
      const blob = await response.blob();
      if (!img.isConnected || img.hikSignal?.aborted) return;
      this.rememberEventImage(img.hikKey,blob);
      this.showEventBlob(img,blob);
    } catch (_) { img.remove(); }
  }
  showEventBlob(img,blob) {
    const url = URL.createObjectURL(blob);
    img.onload = () => { URL.revokeObjectURL(url); img.style.visibility = ""; };
    img.onerror = () => { URL.revokeObjectURL(url); img.remove(); };
    img.src = url;
  }
  plateScope(parent) {
    const label = this.el("label", "Plate list scope", parent);
    const scope = this.el("select", undefined, label);
    scope.setAttribute("aria-label", "Plate list scope");
    if (this._hass.user?.is_admin) this.el("option", "Recorder-wide list", scope).value = "recorder";
    this.el("option", "Selected camera list", scope).value = "channel";
    return scope;
  }
  async updateNvrList(plate, group, scope = "recorder", entry = this.entry.value, channel = Number(this.channel.value)) {
    if (!plate.trim()) throw new Error("Enter a plate number.");
    const name = scope === "channel" ? "selected camera" : "recorder-wide";
    if (!window.confirm(`Update the ${name} plate list? This can affect connected access-control rules.`)) return false;
    await this.api("nvr_mark", {plate, group, scope, entry, channel});
    return true;
  }
  queuePlateLabelRefresh(entry, channel) {
    const key = `${entry}:${channel}`;
    const timers = this.plateLabelTimers ||= new Map();
    if (timers.has(key)) return;
    timers.set(key, setTimeout(() => {
      timers.delete(key);
      if (this.isConnected && !document.hidden)
        this.refreshPlateLabels(entry, channel).catch(() => {});
    }, 500));
  }
  async refreshPlateLabels(entry = this.entry.value, channel = Number(this.channel.value)) {
    const key = `${entry}:${channel}`;
    const requests = this.plateLabelRequests ||= new Map();
    // A refresh requested during an older read needs a fresh read after it.
    if (requests.has(key)) {
      await requests.get(key).catch(() => {});
      if (requests.has(key)) return requests.get(key);
    }
    const request = this.api("marks", {entry, channel});
    requests.set(key, request);
    let data;
    try { data = await request; }
    finally { if (requests.get(key) === request) requests.delete(key); }
    const group = this.multiPlateGroups?.get(`${entry}:${channel}`);
    const live = this.plateLive?.channels.get(`${entry}:${channel}`);
    if (!this.showingPlates || (!group && !live && (this.entry.value !== entry || Number(this.channel.value) !== channel))) return;
    const marks = new Map(Object.entries(data.marks || {}).map(([plate, label]) => [plate.toUpperCase(), label]));
    for (const labels of [group?.labels || this.plateLabels, live?.labels]) {
      for (const [plate, fields] of labels || []) {
        for (const field of fields) if (!field.dataset.dirty) field.value = marks.get(plate) || "";
      }
    }
  }
  bindViewerVideo(video) {
    for (const event of ["play","pause","ended","volumechange"]) video.addEventListener(event, () => {
      if (this.video !== video) return;
      if (event !== "volumechange") this.updatePlaybackControls();
      if (video.paused) {
        clearTimeout(this.fastHdTimer);
        this.dropFastHd();
      } else if (event === "play" && this.otherFeedTimer && this.viewerKind === "live") {
        const token = this.token;
        clearTimeout(this.fastHdTimer);
        this.fastHdTimer = setTimeout(()=>this.prepareFastHd(token),300);
      }
      if (!this.clipPlaying) return;
      this.setButtonIcon(this.pauseButton, video.paused || video.ended ? "Play" : "Pause");
      this.setButtonIcon(this.audioButton, video.muted ? "Unmute" : "Mute");
    });
  }
  dropFastHd(item = this.standby) {
    if (!item || item !== this.standby) return;
    this.standby = null;
    item.detach();
    item.pipe?.destroy();
    item.video.remove();
    if (item.stream) this.api("watch_end",{token:item.stream.token}).catch(()=>{});
  }
  async prepareFastHd(token) {
    if (!token || !this.fastHd?.checked || this.standby || this.token !== token || this.video.paused ||
        document.hidden || navigator.connection?.saveData || this.compatible.checked ||
        this.liveQuality !== "sub" || this.qualityButton.disabled || !this.video.requestVideoFrameCallback) return;
    const entry = this.entry.value, channel = Number(this.channel.value);
    const video = this.el("video",undefined,this.stage);
    video.muted = video.playsInline = true;
    video.setAttribute("aria-hidden","true");
    video.style.cssText = "opacity:0;pointer-events:none";
    const item = this.standby = {entry,channel,token,video};
    const drop = () => this.dropFastHd(item);
    const hidden = () => { if (document.hidden) drop(); };
    document.addEventListener("visibilitychange",hidden);
    window.addEventListener("pagehide",drop);
    const timeout = setTimeout(drop,8000);
    item.detach = () => {
      clearTimeout(timeout);
      clearInterval(item.heartbeat);
      if (item.callback != null) video.cancelVideoFrameCallback(item.callback);
      document.removeEventListener("visibilitychange",hidden);
      window.removeEventListener("pagehide",drop);
    };
    try {
      const source = window.MediaSource || window.ManagedMediaSource;
      const nativeHevc = !!source?.isTypeSupported?.('video/mp4; codecs="hvc1.1.6.L93.B0"');
      const stream = await this.api("live",{entry,channel,quality:"main",compatible:"auto",
        continuous:true,nativeHevc,purpose:"Fast HD standby"});
      if (this.standby !== item) return void this.api("watch_end",{token:stream.token}).catch(()=>{});
      item.stream = stream;
      if (!stream.continuous || stream.quality !== "main" || this.token !== token) return drop();
      item.pipe = this.liveMedia.playParts(this._hass,video,stream.url,0,
        position => item.fallback ? item.fallback(position) : drop(),true,true);
      const tick = now => {
        if (item !== this.standby) return;
        clearTimeout(timeout);
        item.last = now;
        item.callback = video.requestVideoFrameCallback(tick);
      };
      item.callback = video.requestVideoFrameCallback(tick);
      item.heartbeat = setInterval(()=>{
        if (document.hidden || this.video.paused || this.token !== token ||
            performance.now()-item.last > 2500 || navigator.connection?.saveData) return drop();
        this.api("heartbeat",{token:stream.token,playing:false}).catch(drop);
      },8000);
    } catch { drop(); }
  }
  takeFastHd() {
    const item = this.standby;
    if (!item || !item.last || item.token !== this.token || item.entry !== this.entry.value ||
        item.channel !== Number(this.channel.value) || document.hidden || !this.fastHd.checked ||
        item.video.paused || item.video.seeking || item.video.readyState < 2 ||
        performance.now()-item.last > 250 || !item.video.buffered.length ||
        item.video.buffered.end(item.video.buffered.length-1)-item.video.currentTime > .4) return;
    item.detach();
    this.standby = null;
    return item;
  }
  activeVideo() {
    return this.nativePlayer?.videoElement || this.video;
  }
  updateQualityButton() {
    if (!this.qualityButton) return;
    const label = this.liveQuality === "main" ? "HD" : "SD";
    this.setButtonIcon(this.qualityButton, label);
    const description = label === "HD" ? "Main stream" : "Sub stream";
    this.qualityButton.title = "Stream format · " + description;
    this.qualityButton.setAttribute("aria-label", "Stream format: " + description);
  }
  applyStreamQuality(info) {
    if (!info) return;
    if (info.quality) this.liveQuality = info.quality;
    this.streamAudio = typeof info.audio === "boolean" ? info.audio : undefined;
    if (this.qualityButton) this.qualityButton.disabled = info.hasSub === false;
    this.updateQualityButton();
    if (this.audioButton && this.streamAudio === false) this.setButtonIcon(this.audioButton, "No audio");
    else if (this.audioButton) this.setButtonIcon(this.audioButton, this.video.muted ? "Unmute" : "Mute");
  }
  beginFrameCheck(action) {
    if (!this.video?.requestVideoFrameCallback) return;
    const sample = {action, start:performance.now(), elapsed:null, passed:false};
    this.frameChecks ||= [];
    this.frameChecks.push(sample);
    if (this.frameChecks.length > 100) this.frameChecks.shift();
    return sample;
  }
  checkPresentedFrame(sample, video, token, offset = 0) {
    if (!sample || !video?.requestVideoFrameCallback || sample.elapsed !== null) return;
    const check = (now, frame) => {
      if (this.token !== token || sample !== this.frameChecks.at(-1) || sample.elapsed !== null) return;
      if (sample.action.startsWith("live") && sample.action !== (this.liveQuality === "main" ? "liveHD" : "liveSD")) return;
      if (video.seeking || frame.mediaTime + .1 < offset) {
        if (now - sample.start < 30000) video.requestVideoFrameCallback(check);
        return;
      }
      sample.elapsed = Math.max(now,frame.expectedDisplayTime) - sample.start;
      sample.passed = sample.elapsed <= 500;
    };
    video.requestVideoFrameCallback(check);
  }
  async liveView(extra = {}, forceHls = false, restoringSd = false, playlistOnly = false) {
    if (!forceHls && !restoringSd)
      this.liveTiming = this.beginFrameCheck((extra.quality || this.liveQuality) === "main" ? "liveHD" : "liveSD");
    this.cancelTimelineSeek();
    this.playbackMoment = undefined;
    if (this.timelineDate) {
      const now = new Date();
      this.timelineDate.value = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,"0")}-${String(now.getDate()).padStart(2,"0")}`;
    }
    if (this.timelinePanel) this.timelinePanel.hidden = true;
    if (this.video) this.video.defaultPlaybackRate = this.video.playbackRate = 1;
    this.speedIndex = 0;
    this.updatePlaybackSpeedButton(1);
    await this.endWatch();
    let attempt = this.liveAttempt;
    const selection = {entry:this.entry.value, channel:Number(this.channel.value), quality:this.liveQuality || "sub", ...extra};
    const hd = selection.quality === "main";
    this.warmHls().catch(() => {});
    this.hdDeadline = null;
    this.subUnavailable = false;
    if (this.status.textContent === "HD unavailable. Trying SD." && !restoringSd) this.status.textContent = "";
    this.badge.textContent = hd ? (forceHls ? "Opening HD relay" : "Connecting HD") : "Connecting";
    let token;
    if (!forceHls && !this.devices?.find(d=>d.id===selection.entry)?.panelOnly &&
        (customElements.get("hik-assistant-realtime") || window.loadCardHelpers) &&
        this._hass?.connection && window.RTCPeerConnection) {
      try {
        // Initialize the frontend player while the recorder opens the session.
        // Collect both outcomes so a failed player cannot leak a session.
        const fallback = async () => {
          if (attempt !== this.liveAttempt) return;
          try { await this.liveView(selection, true); }
          catch (_) {
            if (this.entry.value === selection.entry && Number(this.channel.value) === selection.channel && !this.token)
              this.badge.textContent = "Live video unavailable";
          }
        };
        // Include signalling and the session request in the first-frame budget.
        this.liveTimeout = setTimeout(fallback, 1300);
        const opening = this.api("native_live", selection);
        // The built-in player negotiates WebRTC directly and handles signalling
        // failures itself. Only Home Assistant's generic player needs this check.
        const capabilities = opening.then(session => customElements.get("hik-assistant-realtime")
          ? {frontend_stream_types:["web_rtc"]} : this.cameraCapabilities(session.entity_id));
        const [playerReady, opened, capabilityResult] = await Promise.allSettled([
          this.ensureNativePlayer(), opening, capabilities
        ]);
        if (opened.status === "rejected") throw opened.reason;
        const session = opened.value;
        token = session.token;
        if (restoringSd && session.quality === "main")
          throw new Error("Substream entity unavailable");
        if (hd && session.quality === "sub") throw new Error("Main entity unavailable");
        if (playerReady.status === "rejected") throw playerReady.reason;
        if (attempt !== this.liveAttempt) throw new Error("Camera selection changed");
        if (capabilityResult.status === "rejected") throw capabilityResult.reason;
        const caps = capabilityResult.value;
        if (attempt !== this.liveAttempt || !this._hass.states[session.entity_id]
            || !caps.frontend_stream_types?.includes("web_rtc")) throw new Error("WebRTC unavailable");
        this.showViewer("live");
        this.applyStreamQuality(session);
        this.viewCamera = selection;
        this.token = token;
        this.stopViewing.hidden = false;
        this.nativeEntity = session.entity_id;
        const realtime = customElements.get("hik-assistant-realtime");
        const player = this.el(realtime ? "hik-assistant-realtime" : "ha-camera-stream", undefined, this.stage);
        this.nativePlayer = player;
        player.stateObj = this._hass.states[session.entity_id];
        player.muted = this.video.muted;
        player.fitMode = "contain";
        player.aspectRatio = 16 / 9;
        this.video.hidden = true;
        this.badge.textContent = hd ? "Connecting HD" : "Connecting";
        let playing = false;
        player.addEventListener("camera-stream-status-changed", event => {
          if (this.token !== token) return;
          const status = event.detail;
          if (status.connecting && playing) {
            playing = false;
            this.badge.textContent = "Reconnecting";
            this.liveTimeout = setTimeout(fallback, 2500);
          } else if (status.type === "web_rtc" && !status.connecting && !status.disconnected && !status.unavailable) {
            if (playing) return;
            playing = true;
            clearTimeout(this.liveTimeout);
            this.badge.textContent = "● WebRTC";
            if (this.stagePreview) this.stagePreview.hidden = true;
            this.startViewerHistory?.();
            this.reportPlayback(token, true);
          } else if (status.disconnected || status.unavailable) {
            playing = false;
            fallback();
          }
        });
        player.addEventListener("camera-audio-status", event => {
          if (this.token !== token || !event.detail.available) return;
          this.streamAudio = true;
          this.setButtonIcon(this.audioButton, this.video.muted ? "Unmute" : "Mute");
        });
        if (realtime) player.start(this._hass, session.entity_id);
        this.checkPresentedFrame(this.liveTiming,player.videoElement,token);
        this.heartbeat = setInterval(() => this.reportPlayback(token, !!this.activeVideo() && !this.activeVideo().paused), 10000);
        const camera = this.devices?.find(d => d.id === selection.entry)?.cameras
          .find(c => c.id === Number(selection.channel));
        if (camera?.permissions.includes("ptz")) this.setupPtz(selection.entry, Number(selection.channel)).catch(() => {});
        return;
      } catch (_) {
        if (token && this.token !== token) this.api("watch_end", {token}).catch(() => {});
      }
    }
    if (attempt !== this.liveAttempt) return;
    clearTimeout(this.liveTimeout);
    // A direct stream can fail before the player starts (for example when the
    // stream integration cannot initialise). Try the browser-compatible relay.
    let lastError;
    for (const compatible of ["auto", true]) {
      let stream;
      try {
        if (hd) this.armHdFallback(selection, attempt);
        const source = window.MediaSource || window.ManagedMediaSource;
        const nativeHevc = !this.compatible?.checked && !playlistOnly && compatible === "auto" &&
          !!source?.isTypeSupported?.('video/mp4; codecs="hvc1.1.6.L93.B0"');
        stream = await this.api("live", {...selection, compatible, earlyParts:true,
          continuous:!playlistOnly && !!source, nativeHevc});
        if (attempt !== this.liveAttempt) {
          await this.api("watch_end", {token:stream.token}).catch(() => {});
          return;
        }
        this.applyStreamQuality(stream);
        if (stream.continuous && stream.hasSub)
          this.prepareFeed(selection.entry,selection.channel,stream.quality==="main"?"sub":"main",true);
        this.liveCompatible = compatible === true;
        if (hd) clearTimeout(this.liveTimeout);
        this.subUnavailable = !hd && stream.quality === "main";
        await this.watch(stream);
        return;
      } catch (error) {
        lastError = error;
        if (stream) {
          if (this.token === stream.token) await this.endWatch();
          else await this.api("watch_end", {token:stream.token}).catch(() => {});
          attempt = this.liveAttempt;
        }
        if (attempt !== this.liveAttempt && !stream) return;
      }
    }
    if (hd && attempt === this.liveAttempt) {
      clearTimeout(this.liveTimeout);
      return this.restoreSubstream(selection);
    }
    throw new Error("Live video could not start. " + (lastError?.message || "Check the recorder stream configuration."));
  }
  armHdFallback(selection, attempt) {
    this.hdDeadline ??= Date.now() + 9000;
    clearTimeout(this.liveTimeout);
    this.liveTimeout = setTimeout(() => {
      if (attempt !== this.liveAttempt) return;
      this.restoreSubstream(selection).catch(() => {
        if (!this.token) this.badge.textContent = "Live video unavailable";
      });
    }, Math.max(0, this.hdDeadline - Date.now()));
  }
  async restoreSubstream(selection) {
    if (this.qualityButton?.disabled || this.subUnavailable) {
      this.badge.textContent = "HD unavailable";
      return this.endWatch();
    }
    this.status.textContent = "HD unavailable. Trying SD.";
    this.liveQuality = "sub";
    this.updateQualityButton();
    return this.liveView({...selection, quality:"sub"}, false, true);
  }
  ensureNativePlayer() {
    if (customElements.get("hik-assistant-realtime") || customElements.get("ha-camera-stream")) return Promise.resolve();
    if (!this.nativePlayerReady) {
      this.nativePlayerReady = (async () => {
        const helpers = await window.loadCardHelpers();
        helpers.createCardElement({type:"picture-entity", entity:"camera.placeholder", camera_view:"live"});
        let timer;
        try {
          await Promise.race([customElements.whenDefined("ha-camera-stream"),
            new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("Player unavailable")), 5000); })]);
        } finally { clearTimeout(timer); }
      })().catch(error => { this.nativePlayerReady = null; throw error; });
    }
    return this.nativePlayerReady;
  }
  cameraCapabilities(entity) {
    const connection = this._hass.connection;
    if (this.capabilityConnection !== connection) {
      this.capabilityConnection = connection;
      this.capabilityCache = new Map();
    }
    const state = this._hass.states[entity];
    const cached = this.capabilityCache.get(entity);
    if (cached && cached.state === state && Date.now() - cached.time < 60000) return cached.promise;
    const item = {state, time:Date.now()};
    item.promise = connection.sendMessagePromise({type:"camera/capabilities", entity_id:entity})
      .catch(error => {
        if (this.capabilityCache.get(entity) === item) this.capabilityCache.delete(entity);
        throw error;
      });
    this.capabilityCache.set(entity, item);
    return item.promise;
  }
  async endWatch() {
    this.dropFastHd();
    clearTimeout(this.fastHdTimer);
    clearInterval(this.otherFeedTimer);
    this.otherFeedTimer = null;
    clearInterval(this.liveProgressTimer);
    this.disposePtz?.();
    if (this.eventOpening) {
      this.eventStill?.remove();
      this.eventStill = null;
      this.eventOpening = false;
    }
    this.mediaDialog?.close();
    this.stopRecording();
    this.resetZoom?.();
    this.playbackOrigin = null;
    this.playbackBufferToken = null;
    clearTimeout(this.playbackBoundaryTimer);
    this.liveAttempt = (this.liveAttempt || 0) + 1;
    clearInterval(this.liveEdgeTimer);
    clearInterval(this.heartbeat);
    clearTimeout(this.liveTimeout);
    if (this.nativePlayer) {
      this.nativePlayer.remove();
      this.nativePlayer = null;
      this.nativeEntity = null;
    }
    if (this.video) {
      this.video.hidden = false;
      this.video.onplaying = this.video.onpause = this.video.onended = this.video.ontimeupdate = this.video.onwaiting = this.video.onerror = null;
      this.video.pause();
      if (this.clipPlaying || this.clipUrl) {
        this.video.controls = false;
        this.video.removeAttribute("src");
        this.video.load();
        if (this.clipUrl) URL.revokeObjectURL(this.clipUrl);
        this.clipUrl = null;
        this.clipPlaying = false;
      }
    }
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    if (this.stopViewing) this.stopViewing.hidden = true;
    if (this.liveAfterPlayback) this.liveAfterPlayback.hidden = true;
    if (this.token) {
      const token = this.token;
      this.token = null;
      this.updatePlaybackControls();
      // Release the recorder session in the background so navigation and the
      // next stream can start while the previous request finishes.
      const reports = this.playbackReports;
      Promise.resolve(reports).catch(() => {})
        .then(() => this.api("watch_end", {token})).catch(() => {});
    }
  }
  checkLiveEdge(token) {
    if (this.token !== token || !this.hls || this.video.paused || this.video.seeking || document.hidden) return;
    const latency = this.hls.latency, target = this.hls.targetLatency, sync = this.hls.liveSyncPosition;
    if (!Number.isFinite(latency) || !Number.isFinite(target) || !Number.isFinite(sync)) return;
    const estimate = (this.liveMedia?.liveDelay(this.hls, this.video) ?? latency).toFixed(2);
    this.badge.textContent = "● HLS · ~" + Math.max(0, estimate) + "s behind stream edge";
    if (latency <= Math.max(4, target + 3) || sync <= this.video.currentTime + 2 ||
        Date.now() - (this.lastLiveCorrection || 0) < 10000) return;
    for (let i = 0; i < (this.video.seekable?.length || 0); i++) {
      if (sync >= this.video.seekable.start(i) && sync < this.video.seekable.end(i)) {
        this.lastLiveCorrection = Date.now();
        this.video.currentTime = sync;
        break;
      }
    }
  }
  reportPlayback(token, playing) {
    const time = this.playbackBufferToken === token && Number.isFinite(this.playbackOrigin) && this.video
      ? this.playbackOrigin + this.video.currentTime * 1000 : NaN;
    const position = Number.isFinite(time) && Math.abs(time) < 8640000000000000 ? new Date(time).toISOString() : undefined;
    this.playbackReports = (this.playbackReports || Promise.resolve()).catch(() => {}).then(() => {
      if (this.token !== token) return;
      return this.api("heartbeat", {token, playing, position});
    }).catch(() => {
      if (this.token === token) this.endWatch();
    });
  }
  async continuePlayback(token, playbackEnd) {
    if (this.continuingPlayback === token) return;
    const entry = this.entry.value, channel = Number(this.channel.value);
    const generation = this.timelineSeekGeneration;
    const end = Date.parse(playbackEnd);
    const current = () => this.token === token && this.viewerKind === "playback" && !this.timelinePanel.hidden &&
      this.entry.value === entry && Number(this.channel.value) === channel && this.timelineSeekGeneration === generation;
    if (!current()) return;
    this.continuingPlayback = token;
    this.video.onended = null;
    if (!Number.isFinite(end) || end >= Date.now() - 1000) {
      await this.endWatch();
      this.badge.textContent = "End of recording";
      if (this.continuingPlayback === token) this.continuingPlayback = null;
      return;
    }
    this.badge.textContent = "Loading next recording…";
    try {
      const stream = await this.api("play", {entry, channel, start:new Date(end).toISOString(),
        end:new Date(Math.min(Date.now(), end + 3600000)).toISOString(), eventTime:new Date(end).toISOString()});
      if (!current()) {
        if (stream.token) await this.api("watch_end", {token:stream.token}).catch(() => {});
        return;
      }
      await this.watch(stream, "playback");
    } catch (_) {
      if (current()) {
        await this.endWatch();
        this.badge.textContent = "End of recording · seek to another time";
      }
    } finally {
      if (this.continuingPlayback === token) this.continuingPlayback = null;
    }
  }
  async watch({url, token, playbackStart, playbackEnd, offset = 0, earlyParts = false, continuous = false}, kind = "live", {preview, eventTime, timing, prepared} = {}) {
    await this.endWatch();
    if (prepared) {
      const old = this.video;
      this.video = prepared.video;
      this.video.removeAttribute("aria-hidden");
      this.video.removeAttribute("style");
      this.bindViewerVideo(this.video);
      this.video.muted = old.muted;
      old.remove();
    }
    if (kind === "playback" && this.stagePreview) this.stagePreview.hidden = true;
    this.showViewer(kind);
    this.viewCamera = {entry: this.entry.value, channel: Number(this.channel.value)};
    if (kind === "live") this.viewCamera.quality = this.liveQuality;
    this.liveAfterPlayback.hidden = kind !== "playback";
    this.token = token;
    this.updatePlaybackControls();
    if (kind === "playback") {
      this.video.defaultPlaybackRate = this.video.playbackRate = [1, 2, 4, 0.5][this.speedIndex || 0];
    }
    if (kind === "playback" && playbackStart) {
      this.playbackOrigin = Date.parse(playbackStart);
      this.playbackMoment = Date.parse(playbackStart) + offset * 1000;
      const date = new Date(this.playbackMoment);
      this.timelineDate.value = `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;
      this.timelinePanel.hidden = false;
      // Start fetching the video before issuing the day's three index searches.
      this.timelineSlider.value = date.getHours()*3600 + date.getMinutes()*60 + date.getSeconds();
    }
    this.stopViewing.hidden = false;
    this.video.onplaying = () => {
      if (this.token !== token) return;
      if (this.eventOpening) {
        this.eventStill?.remove();
        this.eventStill = null;
        this.eventOpening = false;
        this.badge.textContent = "Playback";
      }
      clearTimeout(this.playbackBoundaryTimer);
      if (kind === "playback") this.playbackBufferToken = token;
      this.reportPlayback(token, true);
    };
    this.video.onwaiting = kind === "playback" && playbackEnd ? () => {
      clearTimeout(this.playbackBoundaryTimer);
      const remaining = Date.parse(playbackEnd) - (this.playbackOrigin + this.video.currentTime * 1000);
      if (remaining >= 0 && remaining <= 2000) {
        this.playbackBoundaryTimer = setTimeout(() => {
          if (this.token === token && !this.video.paused && !this.video.seeking && !this.timelineDragging && !this.timelineSeeking)
            void this.continuePlayback(token, playbackEnd);
        }, 5000);
      }
    } : null;
    this.video.onpause = () => this.reportPlayback(token, false);
    this.video.ontimeupdate = kind === "playback" && playbackStart ? () => {
      if (this.timelineDragging || this.timelineSeeking) return;
      const moment = this.playbackOrigin + this.video.currentTime * 1000;
      // Home Assistant's HLS playlists can remain live after the RTSP file ends.
      // Advance near the requested boundary even if the browser never emits ended.
      if (playbackEnd && !this.video.paused && !this.video.seeking &&
          moment >= Date.parse(playbackEnd) - 250) {
        void this.continuePlayback(token, playbackEnd);
        return;
      }
      const seconds = (moment - this.timelineStart) / 1000;
      if (!Number.isFinite(seconds) || seconds < 0 || seconds >= 86400) return;
      this.timelineSlider.value = Math.floor(seconds);
      if (Math.floor(seconds) !== this.lastTimelineSecond) {
        this.lastTimelineSecond = Math.floor(seconds);
        this.renderTimeline();
      }
    } : null;
    this.badge.textContent = kind === "live" ? "Connecting" : "Playback";
    if (kind === "live" && this.liveQuality === "main") {
      this.badge.textContent = "Opening HD relay";
      this.armHdFallback(this.viewCamera, this.liveAttempt);
    }
    if (eventTime) {
      this.eventOpening = true;
      this.badge.textContent = "Opening recording · " + eventTime.toLocaleTimeString();
      if (preview?.naturalWidth) {
        // Thumbnail blob URLs are revoked on load. Copy only the decoded pixels.
        const still = this.el("canvas", undefined, this.stage);
        still.className = "stage-preview";
        still.width = Math.min(640, preview.naturalWidth);
        still.height = Math.max(1, Math.round(still.width * preview.naturalHeight / preview.naturalWidth));
        still.getContext("2d").drawImage(preview, 0, 0, still.width, still.height);
        this.eventStill = still;
      }
    }
    this.heartbeat = setInterval(() => this.reportPlayback(token, !this.video.paused), 10000);
    this.video.onended = kind === "playback" && playbackEnd
      ? () => this.continuePlayback(token, playbackEnd) : () => this.endWatch();
    if (this.hls) this.hls.destroy();
    if (!window.Hls || ((kind === "live" || earlyParts || continuous) && !this.liveMedia)) {
      try {
        await this.warmHls();
      } catch (error) { if (this.token === token) await this.endWatch(); throw error; }
    }
    if (this.token !== token) return;
    if (!window.Hls.isSupported()) {
      await this.endWatch();
      throw new Error("This browser does not support authenticated HLS playback.");
    }
    // Set up controls once for this session, including continuous video and
    // early parts. A transition to HLS must not replace an active joystick.
    const camera = this.devices?.find(d => d.id === this.entry.value)?.cameras
      .find(c => String(c.id) === this.channel.value);
    if (kind === "live" && camera?.permissions.includes("ptz"))
      this.setupPtz(this.entry.value, Number(this.channel.value)).catch(() => {});
    if ((earlyParts || continuous) && (window.MediaSource || window.ManagedMediaSource) && this.liveMedia?.playParts) {
      if (kind === "live") {
        let monitoring = false;
        this.video.onwaiting = () => { if (!this.video.paused) this.stopPtz?.(); };
        this.video.onplaying = () => {
          if (this.token !== token || !this.video.videoWidth) return;
          if (continuous && !this.otherFeedTimer) {
            const renew = () => {
              if (this.token !== token || this.viewerKind !== "live" || !this.isConnected) return;
              this.prepareFeed(this.entry.value,Number(this.channel.value),this.liveQuality==="main"?"sub":"main",true);
            };
            this.otherFeedTimer = setInterval(renew,16000);
            this.fastHdTimer = setTimeout(()=>this.prepareFastHd(token),300);
          }
          if (!monitoring && continuous && this.liveQuality === "main" && !this.qualityButton.disabled && !this.subUnavailable) {
            monitoring = true;
            this.monitorHdProgress(token);
          }
          clearTimeout(this.liveTimeout);
          if (this.stagePreview) this.stagePreview.hidden = true;
          this.hdDeadline = null;
          this.badge.textContent = this.liveQuality === "main" ? "Live HD" : "Live SD";
          this.startViewerHistory?.();
          this.reportPlayback(token, true);
        };
      }
      const fallback = position => {
        if (this.token !== token) return;
        if (continuous && kind === "live") {
          this.liveView(this.viewCamera, true, false, true).catch(() => {
            if (!this.token) this.badge.textContent = "Live video unavailable";
          });
          return;
        }
        this.hls.destroy();
        this.startHls(url, token, kind, position);
      };
      if (prepared) {
        prepared.fallback = fallback;
        this.hls = prepared.pipe;
        this.video.onplaying();
      } else this.hls = this.liveMedia.playParts(this._hass,this.video,url,offset,fallback,kind==="live",continuous);
    } else this.startHls(url, token, kind, offset);
    this.checkPresentedFrame(kind === "live" ? this.liveTiming : timing,this.video,token,offset);
    if (kind === "playback" && playbackStart) this.loadTimeline().catch(() => {});
  }
  monitorHdProgress(token) {
    // A saturated converter can fall behind even with an empty browser buffer.
    // Measure lost playback time, not camera-to-screen latency.
    clearInterval(this.liveProgressTimer);
    let start, media;
    this.liveProgressTimer = setInterval(() => {
      if (this.token !== token) return;
      const now = performance.now();
      if (document.hidden || this.video.paused || this.video.seeking) {
        start = undefined;
        return;
      }
      if (start === undefined) { start = now; media = this.video.currentTime; return; }
      const elapsed = (now - start) / 1000;
      if (elapsed < 2.5) return;
      const lost = elapsed - (this.video.currentTime - media);
      start = now;
      media = this.video.currentTime;
      if (lost < .8 || elapsed > 4) return;
      clearInterval(this.liveProgressTimer);
      this.stopPtz?.();
      this.restoreSubstream(this.viewCamera).catch(() => {
        if (!this.token) this.badge.textContent = "Live video unavailable";
      });
    }, 250);
  }
  startHls(url, token, kind, offset) {
    this.hls = new window.Hls({
      ...(kind === "live"
        ? {lowLatencyMode: true, maxLiveSyncPlaybackRate: 1.1, backBufferLength: 10,
           liveSyncDuration: 2, maxBufferLength: 12, maxMaxBufferLength: 20}
        : {lowLatencyMode: false, startPosition: Math.max(0, offset), maxBufferLength: 30,
           maxMaxBufferLength: 60, backBufferLength: 30, maxBufferHole: 0.5}),
      manifestLoadPolicy: {default: {...window.Hls.DefaultConfig.manifestLoadPolicy.default,
        maxTimeToFirstByteMs:120000, maxLoadTimeMs:120000}},
      playlistLoadPolicy: {default: {...window.Hls.DefaultConfig.playlistLoadPolicy.default,
        maxTimeToFirstByteMs:120000, maxLoadTimeMs:120000}},
      xhrSetup: async (xhr, target) => {
      const dest = new URL(target, location.href);
      if (dest.origin !== location.origin || !dest.pathname.startsWith("/api/hik_assistant/stream/")) {
        throw new Error("Unexpected stream URL");
      }
      const auth = this._hass.auth;
      if (auth.expired) await auth.refreshAccessToken();
      if (!xhr.readyState) xhr.open("GET", target, true);
      xhr.setRequestHeader("Authorization", "Bearer " + auth.accessToken);
    }});
    if (kind === "live") this.liveMedia.followLiveEdge(this.hls, this.video, () => this.stopPtz?.());
    let playbackRetries = 0;
    this.hls.on(window.Hls.Events.ERROR, (_, data) => {
      if (this.token !== token) return;
      if (data.fatal) {
        if (kind === "live") { this.recoverLive(token); return; }
        if (this.token === token && playbackRetries++ < 2) {
          if (data.type === window.Hls.ErrorTypes?.MEDIA_ERROR) this.hls.recoverMediaError();
          else this.hls.startLoad(this.video.currentTime || 0);
          return;
        }
        this.status.textContent = "Stream unavailable or access revoked.";
        this.endWatch();
      }
    });
    this.hls.on(window.Hls.Events.MANIFEST_PARSED, () => this.video.play().catch(() => {}));
    this.hls.loadSource(url);
    this.hls.attachMedia(this.video);
    this.video.play().catch(() => {});
    if (kind === "live") {
      this.liveEdgeTimer = setInterval(() => this.checkLiveEdge(token), 1000);
      let playing = false;
      this.video.onplaying = () => {
        if (this.token !== token || !this.video.videoWidth) return;
        playing = true;
        this.hdDeadline = null;
        if (this.stagePreview) this.stagePreview.hidden = true;
        this.startViewerHistory?.();
        this.badge.textContent = "● Live";
        clearTimeout(this.liveTimeout);
        this.reportPlayback(token, true);
      };
      if (this.liveQuality === "main") this.armHdFallback(this.viewCamera, this.liveAttempt);
      else this.liveTimeout = setTimeout(() => {
        if (this.token === token && !playing) this.recoverLive(token);
      }, 12000);
    }
  }
  async recoverLive(token) {
    if (this.token !== token || this.fallbackToken === token) return;
    this.fallbackToken = token;
    clearTimeout(this.liveTimeout);
    if (!this.liveCompatible) {
      try {
        this.liveCompatible = true;
        this.status.textContent = "Retrying with browser-compatible video.";
        if (this.liveQuality === "main") this.armHdFallback(this.viewCamera, this.liveAttempt);
        const stream = await this.api("live", {...this.viewCamera, compatible:true, earlyParts:true});
        if (this.token !== token) {
          await this.api("watch_end", {token:stream.token}).catch(() => {});
          return;
        }
        this.applyStreamQuality(stream);
        await this.watch(stream);
        return;
      } catch (error) {
        this.status.textContent = "Compatible stream failed. " + error.message;
      }
    }
    if (this.token !== token) return;
    if (this.liveQuality === "main") return this.restoreSubstream(this.viewCamera);
    this.badge.textContent = "Video unavailable";
    this.status.textContent = "Live video could not start. Select Live view to retry.";
    await this.endWatch();
  }
  accessTypeChoices(events, device, category, selected = "all") {
    const types = new Set((events || []).filter(event =>
      event.device === device && (category === "all" || event.category === category)
    ).map(event => event.type));
    if (selected && selected !== "all") types.add(selected);
    types.delete("all");
    return [...types].sort();
  }
  layoutPreferences(enabled) {
    // Move the original inputs, preserving their handlers and selected values.
    if (enabled === !!this.preferences) return;
    if (!enabled) {
      this.preferences.before(this.entry,this.channel,this.compatible.parentElement,
        this.fastHd.parentElement,this.purpose.parentElement);
      this.preferences.remove();
      this.switches.remove();
      this.preferences = null;
      return;
    }
    const preferences = this.preferences = this.el("div");
    preferences.className = "camera-preferences";
    const switches = this.switches = this.el("div");
    switches.className = "camera-switches";
    this.entry.before(preferences,switches);
    for (const [input, name] of [[this.entry,"Recorder"],[this.channel,"Camera"]])
      this.el("label", name, preferences).append(input);
    preferences.append(this.purpose.parentElement);
    switches.append(this.compatible.parentElement,this.fastHd.parentElement);
  }
  settingsSection(parent, title, icon, name) {
    const section = this.el("section", undefined, parent);
    section.className = name;
    const heading = this.el("h2", title, section);
    heading.id = "settings-" + name;
    section.setAttribute("aria-labelledby", heading.id);
    this.icon(icon, heading);
    return section;
  }
  accessLinkSettings(parent) {
    const section = this.settingsSection(parent, "AK Access Control links", "Links", "access-links");
    this.el("p", "Link intercom and gate events to cameras. Recorded images appear once the NVR indexes the footage.", section);
    const form = this.el("div", undefined, section);
    const load = this.button(section, "Load access links", async () => {
      const data = await this.api("access_links");
      const settings = await this.api("settings");
      form.replaceChildren();
      if (!data.installed) { this.el("p", "AK Access Control is not configured in Home Assistant.", form); return; }
      if (!data.devices.length) { this.el("p", "No access devices found.", form); return; }
      section.classList.add("expanded");
      const rows = this.el("div", undefined, form);
      rows.className = "pairings";
      const add = (link = {}) => {
        const row = this.el("div", undefined, rows);
        const select = (label, options, value) => {
          const wrapper = this.el("label", label, row);
          const field = this.el("select", undefined, wrapper);
          field.setAttribute("aria-label", label);
          for (const [id, name] of options) this.el("option", name, field).value = id;
          if (value !== undefined) field.value = String(value);
          return field;
        };
        const device = select("Access device", data.devices.map(d => [d.id, d.name]), link.device);
        const camera = select("Camera", settings.cameras.map(c => [c.key, c.name]),
          link.entry ? link.entry + ":" + link.channel : undefined);
        const category = select("Category", ["all", "access", "call", "system"].map(v => [v, v]), link.category || "all");
        const type = select("Event type", [["all", "All types"]], "all");
        const outcome = select("Outcome", [["all", "All outcomes"], ["granted", "Access granted"],
          ["denied", "Access denied"], ["dialed", "Call dialed"], ["received", "Call received"],
          ["missed", "Call missed"], ["forwarded", "Call forwarded"]], link.outcome || "all");
        const refreshTypes = (selected = "all") => {
          // Keep saved filters even when their events have aged out of history.
          const types = this.accessTypeChoices(data.event_types, device.value, category.value, selected);
          type.replaceChildren();
          this.el("option", "All types", type).value = "all";
          for (const value of types) this.el("option", value, type).value = value;
          type.value = selected;
        };
        refreshTypes(link.type || "all");
        device.onchange = category.onchange = () => refreshTypes();
        const preview = this.el("div", undefined, row);
        this.button(row, "Test pairing", async () => {
          preview.replaceChildren();
          const result = await this.api("test_access_link", {link:row.readLink()});
          if (!result.event) { this.el("p", "No retained events match this pairing.", preview); return; }
          const event = result.event;
          this.el("p", `${event.device_name} · ${event.type}${event.outcome && event.outcome !== "unknown" ? " · " + event.outcome : ""} · ${new Date(event.time).toLocaleString()}`, preview);
          if (result.image) {
            const image = this.el("img", undefined, preview);
            image.alt = "Recorded frame for the access event";
            image.style.maxWidth = "min(100%, 480px)";
            image.src = "data:image/jpeg;base64," + result.image;
          } else this.el("p", "No recorded frame could be retrieved for this event.", preview);
        });
        this.button(row, "Remove link", () => row.remove());
        row.readLink = () => {
          const split = camera.value.lastIndexOf(":");
          return {device:device.value, entry:camera.value.slice(0, split), channel:Number(camera.value.slice(split + 1)),
            category:category.value, type:type.value, outcome:outcome.value};
        };
      };
      for (const link of data.links) add(link);
      this.button(form, "Add link", () => add());
      this.button(form, "Save links", async () => {
        const links = Array.from(rows.children, row => row.readLink());
        await this.api("save_access_links", {links});
        this.status.textContent = "Access links saved.";
      });
    });
    section.insertBefore(load, form);
  }
  streamDiagnostics(parent) {
    const section = this.settingsSection(parent, "Stream diagnostics", "Live view", "stream-check");
    this.el("p", "Check encryption, video and audio for a camera.", section);
    const camera = this.el("select", undefined, this.el("label", "Camera", section));
    const output = this.el("div", undefined, section);
    output.setAttribute("role", "status");
    const loadCameras = this.api("devices").then(({devices}) => {
      for (const device of devices || []) {
        for (const item of device.cameras || []) {
          this.el("option", device.name + " · " + item.name, camera).value = device.id + ":" + item.id;
        }
      }
      return true;
    }).catch(() => false);
    camera.onchange = () => output.replaceChildren();
    const check = this.button(section, "Check stream configuration", async () => {
      if (!await loadCameras) throw new Error("Could not load cameras.");
      if (!camera.value) throw new Error("Select a camera.");
      const split = camera.value.lastIndexOf(":");
      const selection = camera.value;
      const status = await this.api("stream_status", {entry:camera.value.slice(0, split),
        channel:Number(camera.value.slice(split + 1))});
      if (camera.value !== selection) return;
      output.replaceChildren();
      const enabled = status.encryptionEnabled === null ? "Unknown" :
        status.encryptionEnabled ? "Enabled" : "Disabled";
      this.el("p", "NVR stream encryption: " + enabled, output);
      this.el("p", "Verification code: " + (status.codeConfigured ? "Configured" : "Not configured") +
        " · Source: " + status.codeSource, output);
      for (const stream of status.streams) {
        this.el("p", "Stream " + stream.id + " · " + stream.codec +
          (stream.enabled ? "" : " · Disabled") + (stream.failure ? " · " + stream.failure : ""), output);
        if (stream.audio) {
          const labels = {unobserved:"Open live view to inspect", advertised:"Advertised, no packets observed",
            none:"No audio track advertised", clear:"Clear audio packets received",
            encrypted:"Encrypted audio detected; decoding is unsupported"};
          this.el("small", "Audio: " + (labels[stream.audio.state] || "Unknown") +
            (stream.audio.codec ? " · " + stream.audio.codec : ""), output);
        }
        if (stream.enabled) {
          const result = this.el("p", "", output);
          const button = this.button(output, "Test video · " + stream.id, async () => {
            if (camera.value !== selection) return;
            button.disabled = true;
            result.textContent = "Checking video frames…";
            try {
              const test = await this.api("stream_test", {entry:selection.slice(0, split),
                channel:Number(selection.slice(split + 1)), stream:stream.id});
              const messages = {decoded:"Video decoded", relay_rejected:"Recorder rejected the relay",
                timeout:"Timed out waiting for video", no_frames:"No decodable video frames",
                ffmpeg_unavailable:"FFmpeg unavailable"};
              result.textContent = (messages[test.state] || "Test failed") +
                (test.frames ? " · " + test.frames + " frames" : "");
            } catch (error) {
              result.textContent = "Test unavailable. Try again.";
              throw error;
            } finally { button.disabled = false; }
          });
          const audioResult = this.el("p", "", output);
          this.button(output, "Test audio · " + stream.id, async () => {
            if (camera.value !== selection) return;
            audioResult.textContent = "Checking decoded audio…";
            try {
              const test = await this.api("stream_test", {entry:selection.slice(0, split),
                channel:Number(selection.slice(split + 1)), stream:stream.id, kind:"audio"});
              const messages = {decoded:"Audio decoded", encrypted_audio:"Encrypted audio is unsupported",
                no_audio:"No decodable audio", relay_rejected:"Recorder rejected the relay",
                timeout:"Timed out waiting for audio", ffmpeg_unavailable:"FFmpeg unavailable"};
              audioResult.textContent = (messages[test.state] || "Audio test failed") +
                (test.state === "decoded" ? ` · peak ${test.peak_db} dB · average ${test.mean_db} dB` +
                  (test.peak_db <= -80 ? " · near silent" : "") : "");
            } catch (error) {
              audioResult.textContent = "Audio test unavailable. Try again.";
              throw error;
            }
          });
        }
      }
    });
    section.insertBefore(check, output);
    output.className = "diagnostic-results";
  }
  settings(main) {
    const jump = this.el("select",undefined,this.toolControls.querySelector("h2"));
    jump.setAttribute("aria-label","Jump to settings section");
    this.el("option","Jump to…",jump).value = "";
    jump.onchange = () => {
      const heading = this.shadowRoot.getElementById(jump.value);
      if (!heading) return;
      jump.value = "";
      heading.tabIndex = -1;
      heading.focus({preventScroll:true});
      heading.parentElement.scrollIntoView({block:"start"});
    };
    this.settingsJump = jump;
    this.streamDiagnostics(main);
    this.accessLinkSettings(main);
    const section = this.settingsSection(main, "Access and activity", "Shield", "access-policy");
    this.el("p", "Administrators have full access. Grant other users onsite and remote permissions per camera. Standard camera entities follow Home Assistant permissions and are excluded from this activity log.", section);
    const form = this.el("div", undefined, section);
    form.className = "policy-fields";
    const advanced = this.el("details", undefined, section);
    this.el("summary", "Advanced policy editor", advanced);
    const editor = this.el("textarea", undefined, advanced);
    editor.setAttribute("aria-label", "Access policy JSON");
    editor.spellcheck = false;
    editor.rows = 10;
    const policyWarning = this.el("p","",section);
    policyWarning.setAttribute("role","alert");
    const cameraAccess = this.el("div", undefined, section);
    cameraAccess.className = "camera-access";
    let enforceAccess, accessRecorders = [];
    const load = this.button(section, "Load settings and activity", async () => {
      const [data,users] = await Promise.all([this.api("settings"),this._hass.callWS({type:"config/auth/list"})]);
      editor.value = JSON.stringify(data.policy, null, 2);
      cameraAccess.replaceChildren();
      this.el("h3", "Camera access enforcement", cameraAccess);
      this.el("p", "Restricted mode removes standard Hik Assistant camera and image entities after the recorder integration reloads. Use the Hik Assistant camera card and sidebar for policy-controlled viewing.", cameraAccess);
      const enforcementLabel = this.el("label", "Enforce Hik Assistant access on all recorders", cameraAccess);
      enforceAccess = this.el("input", undefined, enforcementLabel);
      enforceAccess.type = "checkbox";
      enforcementLabel.prepend(enforceAccess);
      enforceAccess.checked = !!data.policy.enforce_panel_only;
      accessRecorders = data.recorders || [];
      for (const recorder of data.recorders || []) {
        const row = this.el("div", undefined, cameraAccess);
        row.className = "camera-access-row";
        row.dataset.recorder = recorder.id;
        this.el("strong", recorder.name, row);
        this.el("span", recorder.panel_only ? " · Hik Assistant only" : " · Standard entities enabled", row);
        this.button(row, recorder.panel_only ? "Restore standard entities" : "Restrict to Hik Assistant", async () => {
          const restricted = !recorder.panel_only;
          const message = restricted
            ? "Reload this recorder integration and remove its standard camera and image entities? Existing standard cards may stop working."
            : "Reload this recorder integration and restore standard entities? Their access follows Home Assistant permissions and is outside Hik Assistant's audit log.";
          if (!window.confirm(message)) return;
          await this.api("set_camera_access", {recorder:recorder.id, panel_only:restricted});
          recorder.panel_only = restricted;
          this.status.textContent = "Recorder access setting saved. The integration is reloading.";
          row.children[1].textContent = restricted ? " · Hik Assistant only" : " · Standard entities enabled";
          row.querySelector("button").textContent = restricted ? "Restore standard entities" : "Restrict to Hik Assistant";
        });
      }
      form.replaceChildren();
      this.el("h3", "Networks and retention", form);
      const networks = this.field(form, "Local networks (CIDR, comma separated)");
      networks.value = (data.policy.local_networks || []).join(", ");
      const proxyField = this.el("div", undefined, form);
      proxyField.className = "proxy-policy-field";
      const proxies = this.field(proxyField, "Proxy networks excluded from onsite access (CIDR)");
      proxies.value = (data.policy.proxy_networks || []).join(", ");
      this.el("small", "Add reverse proxy addresses that may appear as local clients.", proxyField);
      const retention = this.field(form, "Retained activity records", "number");
      retention.min = 1000; retention.max = 100000;
      retention.value = data.policy.audit_limit || 10000;
      retention.onchange = () => {
        const p = JSON.parse(editor.value);
        p.audit_limit = Number(retention.value);
        editor.value = JSON.stringify(p, null, 2);
      };
      this.el("h3", "Camera permissions", form);
      const userLabel = this.el("label", "Home Assistant user", form);
      const user = this.el("select", undefined, userLabel);
      const cameraLabel = this.el("label", "Camera", form);
      const camera = this.el("select", undefined, cameraLabel);
      this.el("option", "Select a user", user).value = "";
      for (const u of users.filter(u => u.is_active && !u.system_generated))
        this.el("option", u.name || u.id, user).value = u.id;
      this.el("option", "Select a camera", camera).value = "";
      for (const c of data.cameras) this.el("option", c.name, camera).value = c.key;
      const checks = this.el("div", undefined, form);
      checks.className = "permission-scopes";
      const render = () => {
        checks.replaceChildren();
        if (!user.value || !camera.value) {
          this.el("p", "Select a user and camera to configure access.", checks);
          return;
        }
        const selected = users.find(u => u.id === user.value);
        if (selected?.is_owner || selected?.group_ids?.includes("system-admin")) {
          this.el("p", "Administrators have full access automatically.", checks);
          return;
        }
        const policy = JSON.parse(editor.value);
        for (const scope of ["local", "remote"]) {
          const group = this.el("fieldset", undefined, checks);
          this.el("legend", scope === "local" ? "Onsite" : "Remote", group);
          for (const permission of ["live","playback","talk","ptz","anpr","mark","plate_list","acusearch","acuseek"]) {
            const names = {live:"Live view", playback:"Playback", ptz:"PTZ control", anpr:"ANPR review",
              talk:"Talk through speaker", mark:"Mark review labels", plate_list:"Update camera plate list", acusearch:"AcuSearch", acuseek:"AcuSeek"};
            const label = this.el("label", names[permission], group);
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
      user.onchange = camera.onchange = () => this.run(render);
      enforceAccess.onchange = () => {
        const policy = JSON.parse(editor.value);
        policy.enforce_panel_only = enforceAccess.checked;
        editor.value = JSON.stringify(policy, null, 2);
      };
      editor.oninput = () => {
        try {
          const policy = JSON.parse(editor.value);
          if (!policy || Array.isArray(policy) || typeof policy !== "object") throw Error();
          networks.value = (policy.local_networks || []).join(", ");
          proxies.value = (policy.proxy_networks || []).join(", ");
          retention.value = policy.audit_limit ?? 10000;
          enforceAccess.checked = policy.enforce_panel_only === true;
          render();
          editor.setCustomValidity("");
          save.disabled = false;
        } catch {
          editor.setCustomValidity("Enter a valid policy object.");
          save.disabled = true;
        }
        form.inert = cameraAccess.inert = save.disabled;
        editor.setAttribute("aria-invalid",String(save.disabled));
        policyWarning.textContent = save.disabled ? "Correct the JSON before editing permissions or saving." : "";
      };
      editor.oninput();
      networks.onchange = () => {
        const p = JSON.parse(editor.value);
        p.local_networks = networks.value.split(",").map(s => s.trim()).filter(Boolean);
        editor.value = JSON.stringify(p, null, 2);
      };
      proxies.onchange = () => {
        const p = JSON.parse(editor.value);
        p.proxy_networks = proxies.value.split(",").map(s => s.trim()).filter(Boolean);
        editor.value = JSON.stringify(p, null, 2);
      };
      advanced.hidden = save.hidden = false;
      this.activityCameras = data.cameras;
      this.auditOffset = 0;
      await this.loadActivity();
    });
    const save = this.button(section, "Save access policy", async () => {
      if (!editor.value) throw new Error("Load settings first.");
      const policy = JSON.parse(editor.value);
      policy.enforce_panel_only = !!enforceAccess?.checked;
      const affected = policy.enforce_panel_only ? accessRecorders.filter(r => !r.panel_only) : [];
      if (affected.length && !window.confirm(`Restrict and reload these recorder integrations: ${affected.map(r => r.name).join(", ")}? Standard camera and image cards may stop working.`)) return;
      await this.api("save_policy", {policy, restrict_recorders:affected.map(r => r.id)});
      for (const recorder of affected) {
        recorder.panel_only = true;
        const row = [...cameraAccess.querySelectorAll(".camera-access-row")].find(el => el.dataset.recorder === recorder.id);
        if (row) {
          row.children[1].textContent = " · Hik Assistant only";
          row.querySelector("button").textContent = "Restore standard entities";
        }
      }
      this.status.textContent = affected.length ? "Access policy saved. Recorder integrations are reloading." : "Access policy saved.";
    });
    section.insertBefore(load, form);
    section.insertBefore(cameraAccess, advanced);
    save.hidden = advanced.hidden = true;
    save.className = "policy-save";
    const monitor = this.settingsSection(main, "Live activity", "Grid", "live-monitor");
    const sessions = this.el("div", undefined, monitor);
    sessions.className = "session-columns";
    const viewers = this.el("div", undefined, sessions);
    const searches = this.el("div", undefined, sessions);
    this.el("h3", "Current viewers", viewers);
    this.viewerMonitorStatus = this.el("small", "Checking sessions…", monitor);
    this.viewerMonitorStatus.className = "viewer-monitor-status";
    this.viewerMonitorStatus.setAttribute("role", "status");
    this.activeViewers = this.el("div", "", viewers);
    this.el("h3", "Current searches", searches);
    this.activeSearches = this.el("div", "", searches);
    const history = this.settingsSection(main, "Activity history", "Playback", "audit-history");
    const actions = this.el("div", undefined, history);
    actions.className = "audit-actions";
    this.auditQuery = this.field(actions, "Filter activity");
    this.auditQuery.placeholder = "User, camera or action";
    this.button(actions, "Load history", async () => { this.auditOffset = 0; await this.loadActivity(); });
    this.auditQuery.onchange = () => this.run(async () => { this.auditOffset = 0; await this.loadActivity(); });
    this.auditOffset = 0;
    this.auditPrevious = this.button(actions, "Previous page", async () => {
      this.auditOffset = Math.max(0, this.auditOffset - 100); await this.loadActivity();
    });
    this.auditNext = this.button(actions, "Next page", async () => {
      if (this.auditOffset + 100 < (this.auditTotal || 0)) this.auditOffset += 100;
      await this.loadActivity();
    });
    this.button(actions, "Export retained activity", async () => {
      const data = await this.api("audit_export");
      const url = URL.createObjectURL(new Blob([JSON.stringify(data.audit, null, 2)], {type:"application/json"}));
      const link = this.el("a"); link.href = url; link.download = "hik-assistant-activity.json";
      link.click(); URL.revokeObjectURL(url);
    });
    this.auditNext.disabled = this.auditPrevious.disabled = true;
    this.auditSummary = this.el("p", "", history);
    this.auditSummary.setAttribute("role","status");
    const wrap = this.el("div", undefined, history); wrap.className = "table-wrap";
    this.auditTable = this.el("table", undefined, wrap); this.auditTable.className = "activity-table";
    for (const heading of main.querySelectorAll("section > h2"))
      this.el("option",heading.textContent,jump).value = heading.id;
  }
  cameraName(entry, channel) {
    return this.activityCameras?.find(c => c.key === `${entry}:${channel}`)?.name || `${entry} / ${channel}`;
  }
  setViewerMonitor(enabled) {
    clearTimeout(this.activityTimer);
    const generation = this.viewerMonitorGeneration = (this.viewerMonitorGeneration || 0) + 1;
    if (!enabled || !this.activeViewers) return;
    const refresh = async () => {
      if (!this.isConnected || generation !== this.viewerMonitorGeneration) return;
      if (!document.hidden) {
        try {
          const data = await this.api("active_viewers");
          if (generation !== this.viewerMonitorGeneration) return;
          this.renderActive(data.active);
          this.renderActiveSearches(data.searches || []);
          this.viewerMonitorStatus.textContent = "Updated " + new Date().toLocaleTimeString();
        } catch {
          if (generation !== this.viewerMonitorGeneration) return;
          this.viewerMonitorStatus.textContent = "Viewer updates unavailable. Retrying…";
          this.activeViewers.replaceChildren();
          this.activeSearches.replaceChildren();
        }
      }
      if (generation === this.viewerMonitorGeneration) this.activityTimer = setTimeout(refresh, 10000);
    };
    refresh();
  }
  renderActive(active) {
    this.activeViewers.replaceChildren();
    if (!active.length) this.el("p", "No active viewing sessions.", this.activeViewers);
    for (const s of active) this.el("p", [s.user, s.camera_name || this.cameraName(s.entry, s.channel),
      s.playing ? "Playing" : "Paused or loading", s.started, s.viewing,
      s.session_id ? `Session ${s.session_id.slice(0, 8)}` : "",
      s.position ? `Last position ${new Date(s.position).toLocaleString()}` : ""].filter(Boolean).join(" · "), this.activeViewers);
  }
  renderActiveSearches(searches) {
    this.activeSearches.replaceChildren();
    if (!searches.length) this.el("p", "No active background searches.", this.activeSearches);
    for (const s of searches) this.el("p", [s.user, s.permission, (s.camera_names || []).join(", "),
      s.started, this.searchAuditSummary(s.search) || s.detail].filter(Boolean).join(" · "), this.activeSearches);
  }
  searchAuditSummary(search) {
    if (!search) return "";
    const rect = search.target_rect;
    return [search.type, search.text, search.plate ? `Plate ${search.plate}` : "",
      search.target_type ? `${search.target_type} ${search.target_id || ""}` : "",
      search.source_entry && search.source_channel != null ? `Source ${this.cameraName(search.source_entry, search.source_channel)}` : "",
      search.source_time ? `Captured ${new Date(search.source_time).toLocaleString()}` : "",
      rect ? `Crop ${rect.x}, ${rect.y}, ${rect.width} × ${rect.height}` : "",
      search.similarity != null ? `Similarity ${search.similarity}%` : "",
      `${new Date(search.start).toLocaleString()} – ${new Date(search.end).toLocaleString()}`,
      search.purpose].filter(Boolean).join(" · ");
  }
  async loadActivity() {
    this.auditController?.abort();
    const controller = this.auditController = new AbortController();
    const offset = this.auditOffset, query = this.auditQuery.value;
    let data;
    try {
      data = await this.api("audit_page", {offset, limit:100, query}, controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      throw error;
    } finally {
      if (this.auditController === controller) this.auditController = null;
    }
    if (controller.signal.aborted) return;
    this.auditTotal = data.total;
    this.auditPrevious.disabled = offset === 0;
    this.auditNext.disabled = offset + 100 >= data.total;
    this.auditSummary.textContent = data.total ? `${offset + 1}–${offset + data.records.length} of ${data.total}` : "No matching activity.";
    this.auditTable.replaceChildren();
    const head = this.el("tr", undefined, this.el("thead", undefined, this.auditTable));
    for (const title of ["Time", "User", "Camera", "Action", "Details"]) this.el("th", title, head);
    const body = this.el("tbody", undefined, this.auditTable);
    for (const r of data.records) {
      const row = this.el("tr", undefined, body);
      const details = [this.searchAuditSummary(r.search) || r.detail, r.session?.id ? `Session ${r.session.id.slice(0, 8)}` : "",
        r.session?.reason ? `Ended: ${r.session.reason.replaceAll("_", " ")}` : ""].filter(Boolean).join(" · ");
      const time = new Date(r.time);
      const action = String(r.action || "").replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
      const values = [Number.isFinite(time.getTime()) ? time.toLocaleString() : r.time,
        r.name || r.user, this.cameraName(r.entry, r.channel), action, details];
      for (const [i, value] of values.entries())
        this.el("td", value || "", row).dataset.label = ["Time", "User", "Camera", "Action", "Details"][i];
    }
  }
  disconnectedCallback() {
    this.clearEventWarmup();
    this.disposePtz?.();
    this.mediaDialog?.close();
    this.zoomResize?.disconnect();
    this.notificationRequest?.abort();
    for (const timer of this.plateLabelTimers?.values() || []) clearTimeout(timer);
    this.plateLabelTimers?.clear();
    clearTimeout(this.viewerEventRefreshTimer);
    this.viewerEventRefreshTimer = null;
    this.stopPlateLive();
    clearTimeout(this.viewerHistoryStartTimer);
    this.startViewerHistory = null;
    this.auditController?.abort();
    if (this.onPreviewVisibility) document.removeEventListener("visibilitychange", this.onPreviewVisibility);
    if (this.onViewerVisibility) document.removeEventListener("visibilitychange", this.onViewerVisibility);
    cancelAnimationFrame(this.cardUpdateFrame);
    this.cardUpdateFrame = 0;
    this.thumbnailController?.abort();
    for (const item of this.imageQueue || []) item.resolve();
    this.imageQueue = [];
    this.cancelViewerHistoryRequest();
    this.cancelTileLoads();
    this.tileObserver?.disconnect();
    this.tileQueue = [];
    this.timelineResizeObserver?.disconnect();
    this.navResizeObserver?.disconnect();
    cancelAnimationFrame(this.navBoundsFrame);
    if (this.updateNavBounds) window.removeEventListener("resize", this.updateNavBounds);
    this.searchGeneration = (this.searchGeneration || 0) + 1;
    this.cancelPendingSearch();
    this.eventImageObserver?.disconnect();
    this.accessFrameObserver?.disconnect();
    this.historyObserver?.disconnect();
    this.viewerHistory = null;
    this.exitImmersive();
    this.orientationMedia?.removeEventListener("change", this.onOrientationChange);
    this.closeMultiView();
    clearInterval(this.accessEventTimer);
    clearInterval(this.plateListTimer);
    if (this.onLocationChanged) {
      window.removeEventListener("location-changed", this.onLocationChanged);
      window.removeEventListener("popstate", this.onLocationChanged);
    }
    if (this.unsubscribe) this.unsubscribe();
    if (this.unsubscribePlates) this.unsubscribePlates();
    if (this.unsubscribeCameraEvents) this.unsubscribeCameraEvents();
    if (this.unsubscribeImageReady) this.unsubscribeImageReady();
    this.setViewerMonitor(false);
    clearTimeout(this.previewTimer);
    if (this.onFullscreenChange) document.removeEventListener("fullscreenchange", this.onFullscreenChange);
    for (const tile of this.tiles || []) if (tile.url) URL.revokeObjectURL(tile.url);
    this.endWatch();
    if (this.hls) this.hls.destroy();
    if (this.video) this.video.pause();
  }
}
customElements.define("hik-assistant-panel", HikAssistantPanel);
