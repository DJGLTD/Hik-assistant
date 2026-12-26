/* Low-latency WebRTC viewer using Home Assistant's camera signalling API. */
class HikAssistantRealtime extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.shadowRoot.innerHTML = `<style>:host{display:block}video{width:100%;height:100%;object-fit:var(--hik-fit,contain)}</style><video autoplay playsinline muted></video>`;
    this.videoElement = this.shadowRoot.querySelector("video");
    this.generation = 0;
  }
  set muted(value) {
    this.videoElement.muted = value;
    if (!value) this.videoElement.play()?.catch(() => {});
  }
  set fitMode(value) { this.style.setProperty("--hik-fit", value); }
  set aspectRatio(value) { this.style.aspectRatio = String(value); }
  status(detail) {
    this.dispatchEvent(new CustomEvent("camera-stream-status-changed", {detail}));
  }
  async start(hass, entity) {
    this.close();
    this.connection = {hass, entity};
    const generation = this.generation;
    this.status({type:"web_rtc", connecting:true});
    const current = () => generation === this.generation && this.isConnected;
    try {
      const config = await hass.connection.sendMessagePromise({type:"camera/webrtc/get_client_config", entity_id:entity});
      if (!current()) return;
      const pc = this.pc = new RTCPeerConnection(config.configuration || {});
      let session, answered = false;
      const local = [], remote = [];
      const sendCandidate = candidate => hass.connection.sendMessagePromise({type:"camera/webrtc/candidate",
        entity_id:entity, session_id:session, candidate}).catch(() => {});
      pc.onicecandidate = event => {
        if (!event.candidate || !current()) return;
        const candidate = event.candidate.toJSON();
        if (session) sendCandidate(candidate); else local.push(candidate);
      };
      pc.ontrack = event => {
        if (!current()) return;
        const receiver = event.receiver;
        // Request the smallest receiver playout buffer where the browser supports it.
        try { if ("jitterBufferTarget" in receiver) receiver.jitterBufferTarget = 0; } catch (_) {}
        try { if ("playoutDelayHint" in receiver) receiver.playoutDelayHint = 0; } catch (_) {}
        if (!this.videoElement.srcObject) this.videoElement.srcObject = new MediaStream();
        if (!this.videoElement.srcObject.getTracks().includes(event.track)) this.videoElement.srcObject.addTrack(event.track);
        if (event.track.kind === "audio") {
          this.dispatchEvent(new CustomEvent("camera-audio-status", {detail:{available:true}}));
        }
        this.videoElement.play().catch(() => {});
      };
      pc.onconnectionstatechange = () => {
        if (current() && ["failed", "closed"].includes(pc.connectionState)) this.fail(generation);
      };
      // Audio can start before the first decodable video frame.
      const ready = () => {
        if (!current() || !this.videoElement.videoWidth || this.videoElement.paused) return;
        this.videoElement.onplaying = this.videoElement.onresize = null;
        this.status({type:"web_rtc", connecting:false});
      };
      if (this.videoElement.requestVideoFrameCallback) {
        this.frame = this.videoElement.requestVideoFrameCallback(ready);
      } else {
        this.videoElement.onplaying = this.videoElement.onresize = ready;
      }
      pc.addTransceiver("video", {direction:"recvonly"});
      pc.addTransceiver("audio", {direction:"recvonly"});
      await pc.setLocalDescription(await pc.createOffer());
      if (!current()) return;
      let signals = Promise.resolve();
      const unsubscribe = await hass.connection.subscribeMessage(message => {
        signals = signals.then(async () => {
          if (!current()) return;
          if (message.type === "session") {
            session = message.session_id;
            // Do not block the remote answer on a round trip per local candidate.
            for (const candidate of local.splice(0)) void sendCandidate(candidate);
          } else if (message.type === "answer") {
            await pc.setRemoteDescription({type:"answer", sdp:message.answer});
            answered = true;
            for (const candidate of remote.splice(0)) await pc.addIceCandidate(candidate);
          } else if (message.type === "candidate") {
            if (answered) await pc.addIceCandidate(message.candidate); else remote.push(message.candidate);
          } else if (message.type === "error") this.fail(generation);
        }).catch(() => this.fail(generation));
      }, {type:"camera/webrtc/offer", entity_id:entity, offer:pc.localDescription.sdp});
      if (!current()) { unsubscribe(); return; }
      this.unsubscribe = unsubscribe;
      this.monitor = setInterval(() => this.checkStats(pc, generation), 2000);
    } catch (_) { this.fail(generation); }
  }
  async checkStats(pc, generation) {
    if (generation !== this.generation || document.hidden || this.videoElement.paused) return;
    try {
      const stats = await pc.getStats();
      if (generation !== this.generation) return;
      stats.forEach(report => {
        if (report.type !== "inbound-rtp" || (report.kind || report.mediaType) !== "video") return;
        const previous = this.lastStats;
        this.lastStats = report;
        if (!previous) return;
        const emitted = report.jitterBufferEmittedCount - previous.jitterBufferEmittedCount;
        const delay = report.jitterBufferDelay - previous.jitterBufferDelay;
        const stalled = report.framesDecoded !== undefined && report.framesDecoded === previous.framesDecoded;
        const slow = emitted > 0 && delay / emitted > .6;
        this.badSamples = stalled || slow ? (this.badSamples || 0) + 1 : 0;
        if (this.badSamples >= 2) this.recover(generation);
      });
    } catch (_) { /* Statistics are optional in some browsers. */ }
  }
  recover(generation) {
    if (generation !== this.generation) return;
    if ((this.recoveries || 0) >= 2) { this.fail(generation); return; }
    this.recoveries = (this.recoveries || 0) + 1;
    const {hass, entity} = this.connection;
    this.close();
    const next = this.generation;
    this.status({type:"web_rtc", connecting:true});
    this.retry = setTimeout(() => {
      if (this.generation === next && this.isConnected) this.start(hass, entity);
    }, 200);
  }
  fail(generation) {
    if (generation !== this.generation) return;
    this.close();
    this.status({type:"web_rtc", disconnected:true});
  }
  close() {
    this.generation++;
    clearTimeout(this.retry);
    clearInterval(this.monitor);
    this.lastStats = null;
    this.badSamples = 0;
    if (this.unsubscribe) { this.unsubscribe(); this.unsubscribe = null; }
    if (this.pc) { this.pc.onconnectionstatechange = null; this.pc.close(); this.pc = null; }
    if (this.frame != null) this.videoElement.cancelVideoFrameCallback?.(this.frame);
    this.frame = null;
    this.videoElement.onplaying = this.videoElement.onresize = null;
    this.videoElement.srcObject = null;
  }
  disconnectedCallback() { this.close(); }
}
if (!customElements.get("hik-assistant-realtime")) customElements.define("hik-assistant-realtime", HikAssistantRealtime);
