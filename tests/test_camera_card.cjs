const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

test("simultaneous cards share device discovery without caching permissions", async () => {
  const source = fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/camera-card.js"), "utf8");
  const request = vm.runInNewContext(source + ";requestHikAssistantDevices", {
    HTMLElement:class {}, customElements:{get:() => null, define:() => {}}, window:{}, WeakMap, Map
  });
  let calls = 0, finish;
  const hass = {connection:{}, user:{id:"one"}, fetchWithAuth:() => {
    calls++;
    return new Promise(resolve => { finish = () => resolve({ok:true, json:async () => ({devices:[]})}); });
  }};
  const pending = Array.from({length:16}, () => request({...hass}));
  assert.ok(pending.every(item => item === pending[0]));
  assert.equal(calls, 1);
  finish();
  await Promise.all(pending);
  const next = request(hass);
  assert.equal(calls, 2);
  finish();
  await next;
});

test("camera resolution shares only concurrent requests for the same user and entity", async () => {
  const source = fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/camera-card.js"), "utf8");
  const resolve = vm.runInNewContext(source + ";resolveHikAssistantCamera", {
    HTMLElement:class {}, customElements:{get:() => null, define:() => {}}, window:{}, WeakMap, Map
  });
  let calls = 0;
  const hass = {connection:{}, user:{id:"one"}, fetchWithAuth:async () => {
    calls++;
    return {ok:true, json:async () => ({channel:1})};
  }};
  const first = resolve(hass, "camera.one");
  assert.equal(resolve({...hass}, "camera.one"), first);
  const otherUser = resolve({...hass, user:{id:"two"}}, "camera.one");
  const otherCamera = resolve(hass, "camera.two");
  assert.equal(calls, 3);
  await Promise.all([first, otherUser, otherCamera]);
  await resolve(hass, "camera.one");
  assert.equal(calls, 4);
});

function loadCard(window = {}, overrides = {}) {
  const classes = {};
  const context = {
    HTMLElement: class {},
    window,
    customElements: {get: name => classes[name] || ((name === "ha-camera-stream" && overrides.nativeStream ||
      name === "hik-assistant-realtime" && overrides.realtime) ? class {} : undefined),
      define: (name, cls) => { classes[name] = cls; }},
    clearInterval, clearTimeout, setInterval, setTimeout: () => 0, document: {hidden:false},
    URL, Symbol, location: {href:"http://ha/", origin:"http://ha"}, ...overrides
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/camera-card.js"), "utf8"), context);
  return classes["hik-assistant-camera"].prototype;
}

test("stopping a live card closes its stream and ends its session", () => {
  const card = Object.create(loadCard());
  const calls = [];
  card.token = "session";
  card.hls = {destroy: () => calls.push("destroy")};
  card.video = {pause: () => {}, removeAttribute: () => {}, load: () => {}, hidden:false};
  card.request = (action, data) => { calls.push([action, data.token]); return Promise.resolve(); };
  card.stopLive();
  assert.equal(card.token, null);
  assert.equal(card.hls, null);
  assert.equal(card.video.hidden, true);
  assert.equal(calls[0], "destroy");
  assert.deepEqual(calls[1], ["watch_end", "session"]);
});

test("live video reconnects when decoded frames stop despite an advancing clock", () => {
  const card = Object.create(loadCard());
  card.token = "session";
  card.visible = card.isConnected = card.hasPlayed = true;
  card.message = {};
  let frames = 20, stopped = 0;
  card.video = {currentTime:1, paused:false, getVideoPlaybackQuality: () => ({totalVideoFrames:frames})};
  card.stopLive = () => { stopped++; };
  card.checkLiveProgress("session", {});
  for (let i = 0; i < 2; i++) {
    card.video.currentTime++;
    card.checkLiveProgress("session", {});
  }
  assert.equal(stopped, 0);
  frames++;
  card.video.currentTime++;
  card.checkLiveProgress("session", {});
  for (let i = 0; i < 3; i++) {
    card.video.currentTime++;
    card.checkLiveProgress("session", {});
  }
  assert.equal(stopped, 1);
  assert.match(card.message.textContent, /stalled/);
});

test("live watchdog ignores startup and paused browser tabs", () => {
  const card = Object.create(loadCard());
  card.token = "session";
  card.visible = card.isConnected = true;
  card.video = {currentTime:0, paused:true};
  card.stopLive = () => assert.fail("unexpected reconnect");
  for (let i = 0; i < 5; i++) card.checkLiveProgress("session", {});
  assert.equal(card.progress, null);
});

test("live watchdog catches up only to a seekable stream edge", () => {
  const card = Object.create(loadCard());
  Object.assign(card, {token:"session", visible:true, isConnected:true, hasPlayed:true,
    transport:{}, hls:{latency:60, targetLatency:4, liveSyncPosition:95},
    video:{currentTime:35, paused:false, seekable:{length:1, start:() => 0, end:() => 100}}});
  card.checkLiveProgress("session", {});
  assert.equal(card.video.currentTime, 95);
  assert.match(card.transport.textContent, /60s behind stream edge/);
  card.video.currentTime = 35;
  card.video.paused = true;
  card.checkLiveProgress("session", {});
  assert.equal(card.video.currentTime, 35);
  card.video.paused = false;
  card.video.seekable.end = () => 80;
  card.checkLiveProgress("session", {});
  assert.equal(card.video.currentTime, 35);
});

test("eight seconds of HLS lag catches up once while three seconds remains stable", () => {
  const card = Object.create(loadCard());
  Object.assign(card, {token:"s", visible:true, isConnected:true, hasPlayed:true,
    transport:{}, hls:{latency:8, targetLatency:3, liveSyncPosition:97},
    video:{currentTime:92, paused:false, seekable:{length:1,start:()=>0,end:()=>100}}});
  card.checkLiveProgress("s",{});
  assert.equal(card.video.currentTime,97);
  card.hls.liveSyncPosition = 102;
  card.video.seekable.end = () => 105;
  card.checkLiveProgress("s",{});
  assert.equal(card.video.currentTime,97);
  card.lastCatchUp = 0;
  card.hls.latency = 3;
  card.checkLiveProgress("s",{});
  assert.equal(card.video.currentTime,97);
});

test("a stream returned after the card leaves view is closed", async () => {
  const card = Object.create(loadCard());
  const calls = [];
  card.visible = true;
  card.isConnected = true;
  card.message = {};
  let finish;
  card.request = (action, data) => {
    calls.push([action, data]);
    if (action === "live") return new Promise(resolve => { finish = resolve; });
    return Promise.resolve();
  };
  const starting = card.startLive({entry:"nvr", channel:1}, true);
  card.visible = false;
  card.stopLive();
  finish({token:"late"});
  await starting;
  assert.equal(calls[1][0], "watch_end");
  assert.equal(calls[1][1].token, "late");
});

test("live card requests low latency HLS and allows gentle catch-up", async () => {
  let options;
  class Hls {
    static isSupported() { return true; }
    static DefaultConfig = {manifestLoadPolicy:{default:{}}, playlistLoadPolicy:{default:{}}};
    static Events = {ERROR:"error", MANIFEST_PARSED:"parsed", LEVEL_LOADED:"level"};
    constructor(config) { options = this.config = config; }
    on(name, fn) { this[name] = fn; }
    loadSource() {}
    attachMedia() {}
  }
  const card = Object.create(loadCard({Hls}));
  card.liveMedia = vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/media-loader.js"), "utf8").replaceAll("export ", "") + ";({followLiveEdge,loadHls,liveDelay})",
    {window:{Hls}});
  card.visible = card.isConnected = true;
  card.message = {};
  card.video = {play:() => Promise.resolve()};
  let request;
  card.request = async (_, data) => { request = data; return {token:"session", url:"/stream"}; };
  await card.startLive({entry:"nvr", channel:1});
  clearInterval(card.progressTimer);
  clearInterval(card.liveHeartbeat);
  clearTimeout(card.liveRetry);
  assert.equal(options.lowLatencyMode, true);
  assert.equal(options.maxLiveSyncPlaybackRate, 1.1);
  assert.equal(options.liveSyncDuration, 2);
  card.hls.level(null,{details:{live:true,targetduration:6}});
  assert.equal(card.hls.targetLatency,9);
  card.hls.config.liveSyncDuration = 9;
  card.hls.level(null,{details:{live:true,targetduration:6,partTarget:1}});
  assert.equal(card.hls.targetLatency,1.65);
  assert.equal(request.lowLatency, true);
  assert.equal(request.earlyParts, true);
});

test("native WebRTC playback is tracked and closed with the card", async () => {
  const listeners = {};
  const player = {addEventListener:(name, fn) => { listeners[name] = fn; }, remove() { this.removed = true; }};
  const frame = {append: value => assert.equal(value, player)};
  const card = Object.create(loadCard({loadCardHelpers:async () => ({}), RTCPeerConnection:class {}}, {
    nativeStream:true,
    document:{hidden:false, createElement:() => player, querySelector:() => frame}
  }));
  card.shadowRoot = {querySelector:() => frame};
  card.visible = card.isConnected = true;
  card.liveRequest = "request";
  card.message = {};
  card.video = {pause() {}, removeAttribute() {}, load() {}};
  card._hass = {states:{"camera.test":{entity_id:"camera.test"}},
    connection:{sendMessagePromise:async () => ({frontend_stream_types:["web_rtc","hls"]})}};
  const calls = [];
  card.request = async (action, data) => {
    calls.push([action, data]);
    return {token:"native", entity_id:"camera.test"};
  };
  assert.equal(await card.startNative({entry:"nvr", channel:1}, "request"), true);
  listeners["camera-stream-status-changed"]({detail:{type:"web_rtc", connecting:false}});
  assert.equal(card.hasPlayed, true);
  assert.equal(card.message.hidden, true);
  let fallback;
  card.startLive = (_, forceHls) => { fallback = forceHls; };
  listeners["camera-stream-status-changed"]({detail:{disconnected:"stream_failed"}});
  assert.equal(fallback, true);
  assert.equal(player.removed, true);
  assert.equal(calls.at(-1)[0], "watch_end");
  card.stopLive();
});

test("native sessions without WebRTC are closed before HLS fallback", async () => {
  const card = Object.create(loadCard({loadCardHelpers:async () => ({}), RTCPeerConnection:class {}}, {
    nativeStream:true
  }));
  card.visible = true;
  card.liveRequest = "request";
  card._hass = {states:{"camera.test":{}},
    connection:{sendMessagePromise:async () => ({frontend_stream_types:["hls"]})}};
  const calls = [];
  card.request = async action => { calls.push(action); return {token:"native", entity_id:"camera.test"}; };
  assert.equal(await card.startNative({entry:"nvr", channel:1}, "request"), false);
  assert.deepEqual(calls, ["native_live", "watch_end"]);
});

test("built-in camera cards start without a generic capability request", async () => {
  let started = false;
  const player = {addEventListener() {}, start() { started = true; }, remove() {}};
  const frame = {append() {}};
  const card = Object.create(loadCard({RTCPeerConnection:class {}}, {
    realtime:true,
    document:{hidden:false, createElement:() => player, querySelector:() => frame}
  }));
  card.shadowRoot = {querySelector:() => frame};
  card.visible = card.isConnected = true;
  card.liveRequest = "request";
  card._hass = {states:{"camera.test":{}}, connection:{sendMessagePromise:() => {
    throw new Error("Unexpected capability request");
  }}};
  card.request = async () => ({token:"native", entity_id:"camera.test"});
  assert.equal(await card.startNative({entry:"nvr", channel:1}, "request"), true);
  assert.equal(started, true);
  card.stopLive();
});
