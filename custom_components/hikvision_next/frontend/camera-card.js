/* Authenticated Lovelace preview for Hik Assistant cameras. */
class HikAssistantCameraCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.shadowRoot.innerHTML = `
      <style>
        ha-card { overflow:hidden; display:block }
        button { display:block; width:100%; padding:0; border:0; background:#171717;
          color:white; cursor:pointer; text-align:left; font:inherit }
        button:focus-visible { outline:2px solid var(--primary-color); outline-offset:-2px }
        .frame { position:relative; aspect-ratio:16/9; display:grid; place-items:center }
        img { width:100%; height:100%; position:absolute; inset:0; object-fit:cover }
        [hidden] { display:none !important }
        .caption { padding:12px 16px; font-weight:500 }
        .message { padding:12px; text-align:center }
      </style>
      <ha-card>
        <button type="button" disabled>
          <div class="frame"><img alt="" hidden><span class="message">Loading preview…</span></div>
          <div class="caption"></div>
        </button>
      </ha-card>`;
    this.button = this.shadowRoot.querySelector("button");
    this.image = this.shadowRoot.querySelector("img");
    this.message = this.shadowRoot.querySelector(".message");
    this.caption = this.shadowRoot.querySelector(".caption");
    this.button.onclick = () => {
      if (!this.camera) return;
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
    this.config = config;
    this.clearPreview();
    this.caption.textContent = config.name || "Hik Assistant camera";
    if (!config.entity && !config.entry) this.message.textContent = "Select a camera in card settings";
    this.refresh();
  }
  set hass(hass) {
    const changed = this.userId !== hass.user?.id;
    this._hass = hass;
    this.userId = hass.user?.id;
    if (changed) { this.clearPreview(); this.refresh(); }
  }
  connectedCallback() {
    this.refresh();
    clearInterval(this.timer);
    this.timer = setInterval(() => this.refresh(), 60000);
  }
  disconnectedCallback() {
    clearInterval(this.timer);
    this.generation = (this.generation || 0) + 1;
    this.clearPreview();
  }
  clearPreview() {
    this.camera = null;
    this.button.disabled = true;
    this.image.hidden = true;
    this.image.removeAttribute("src");
    if (this.imageUrl) URL.revokeObjectURL(this.imageUrl);
    this.imageUrl = null;
    this.message.hidden = false;
    this.message.textContent = "Loading preview…";
    this.generation = (this.generation || 0) + 1;
  }
  async refresh() {
    if (!this.isConnected || !this._hass || (!this.config?.entity && !this.config?.entry)) return;
    const generation = ++this.generation;
    const config = this.config;
    try {
      let camera = {entry:config.entry, channel:Number(config.channel), name:config.name || "Camera"};
      if (config.entity) {
        const resolved = await this._hass.fetchWithAuth("/api/hikvision_next/explorer", {
          method:"POST", headers:{"Content-Type":"application/json"},
          body:JSON.stringify({action:"resolve_camera", entity_id:config.entity})
        });
        if (!resolved.ok) throw new Error();
        camera = await resolved.json();
      }
      const response = await this._hass.fetchWithAuth(
        `/api/hikvision_next/explorer/preview/${encodeURIComponent(camera.entry)}/${camera.channel}`);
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
      this.caption.textContent = config.name || camera.name;
      this.button.setAttribute("aria-label", "Open live view for " + this.caption.textContent);
    } catch (_) {
      if (generation !== this.generation) return;
      this.clearPreview();
      this.caption.textContent = config.name || "Hik Assistant camera";
      this.message.textContent = "Preview unavailable or access denied";
    }
  }
  getCardSize() { return 3; }
}
class HikAssistantCameraEditor extends HTMLElement {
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
      const response = await this._hass.fetchWithAuth("/api/hikvision_next/explorer", {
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
      this.select.style.cssText = "width:100%;padding:12px;color:var(--primary-text-color);background:var(--card-background-color)";
      this.select.addEventListener("change", () => {
        const selected = this.options?.find(o => o.key === this.select.value);
        if (!selected) return;
        this.dispatchEvent(new CustomEvent("config-changed", {
          detail:{config:{...this.config, entity:undefined, entry:selected.entry,
            channel:selected.channel, name:selected.name}}, bubbles:true, composed:true
        }));
      });
      this.append(this.select);
    }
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
  description:"Permission-checked camera preview with a link to live view."});
