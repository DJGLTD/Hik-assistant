const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

test("slow HD stops PTZ and restores SD only for an active, advancing session", () => {
  let tick, now = 0;
  const {panel} = setup({setInterval:fn=>{tick=fn;return 1;}, performance:{now:()=>now}});
  const actions = [];
  panel.token = "hd";
  panel.stopPtz = () => actions.push("stop");
  panel.restoreSubstream = async () => actions.push("SD");
  panel.monitorHdProgress("hd");
  const sample = (t,pos,paused=false) => {
    now=t;
    Object.assign(panel.video,{currentTime:pos,paused});
    tick();
  };
  sample(0,0);
  sample(2600,2.5);
  sample(3000,2.5,true);
  sample(8000,2.5);
  sample(10600,5);
  assert.deepEqual(actions,[]);
  sample(13200,6);
  assert.deepEqual(actions,["stop","SD"]);
});

test("preview retries respect backoff and denied access", () => {
  const {panel} = setup();
  assert.equal(panel.tileRefreshDue({}), true);
  assert.equal(panel.tileRefreshDue({retryAt:Date.now() + 60000}), false);
  assert.equal(panel.tileRefreshDue({retryAt:Date.now() - 1}), true);
  assert.equal(panel.tileRefreshDue({denied:true}), false);
  assert.equal(panel.tileRefreshDue({loadedAt:Date.now()}), false);
  assert.equal(panel.tileRefreshDue({loadedAt:Date.now() - 60001}), true);
});

test("activity requests discard superseded results", async () => {
  const {panel} = setup();
  let first, firstSignal;
  Object.assign(panel, {
    auditPrevious:{}, auditNext:{},
    auditOffset:0, auditQuery:{value:"old"}, auditSummary:{}, auditTable:{replaceChildren() {}},
    el:() => ({dataset:{}})
  });
  panel.api = async (_, params, signal) => {
    if (params.query === "old") {
      firstSignal = signal;
      return new Promise(resolve => { first = resolve; });
    }
    return {total:0, records:[]};
  };
  const old = panel.loadActivity();
  panel.auditQuery.value = "new";
  await panel.loadActivity();
  assert.equal(firstSignal.aborted, true);
  first({total:99, records:[]});
  await old;
  assert.equal(panel.auditTotal, 0);
  assert.equal(panel.auditPrevious.disabled, true);
  assert.equal(panel.auditNext.disabled, true);
  assert.equal(panel.auditSummary.textContent, "No matching activity.");
});

test("unchanged event refreshes leave the history untouched", async () => {
  const {panel} = setup();
  panel.viewer = {hidden:false};
  panel.viewerHistory = {entry:"nvr", channel:1, floor:0, rows:new Map(), events:new Map()};
  const event = {time:"2026-01-01T12:00:00Z", type:"VMD", image:{previewToken:"old"}};
  panel.viewerHistory.events.set(panel.viewerEventKey(event), event);
  let renders = 0;
  panel.renderHistory = () => renders++;
  panel.api = async () => ({result:[{...event, image:{previewToken:"new"}}], accessSignature:"new"});
  await panel.fetchViewerEvents("nvr", 1, true, new AbortController().signal);
  assert.equal(renders, 0);
  assert.equal(panel.accessSignature, "new");
  panel.api = async () => ({result:[{...event, type:"peopleDetection"}]});
  await panel.fetchViewerEvents("nvr", 1, true, new AbortController().signal);
  assert.equal(renders, 1);
});

test("thumbnail requests are bounded and detached images are skipped", async () => {
  const {panel} = setup();
  panel.isConnected = true;
  let active = 0, peak = 0;
  const releases = [];
  panel.fetchImage = async () => {
    active++; peak = Math.max(peak, active);
    await new Promise(resolve => releases.push(resolve));
    active--;
  };
  const requests = Array.from({length:8}, () => panel.loadImage({isConnected:true}, "token"));
  requests.push(panel.loadImage({isConnected:false}, "unused"));
  assert.equal(peak, 4);
  releases.splice(0).forEach(resolve => resolve());
  await new Promise(resolve => setImmediate(resolve));
  releases.splice(0).forEach(resolve => resolve());
  await Promise.all(requests);
  assert.equal(peak, 4);
});

test("quality controls reflect the selected stream and audio metadata", () => {
  const {panel} = setup();
  const labels = [];
  panel.qualityButton = {setAttribute() {}};
  panel.audioButton = {};
  panel.setButtonIcon = (_, label) => labels.push(label);
  panel.video.muted = true;
  panel.applyStreamQuality({quality:"main", hasSub:false, audio:false});
  assert.equal(panel.liveQuality, "main");
  assert.equal(panel.qualityButton.disabled, true);
  assert.deepEqual(labels, ["HD", "No audio"]);
  panel.applyStreamQuality({quality:"sub", hasSub:true, audio:true});
  assert.deepEqual(labels.slice(-2), ["SD", "Unmute"]);
});

test("older event pages retain their window until the recorder cursor is exhausted", async () => {
  const {panel} = setup();
  const history = {entry:"nvr", channel:1, floor:0, cursor:3600000, windowEnd:7200000,
    nextPage:{id:"search", offset:100}, events:new Map()};
  panel.viewerHistory = history;
  panel.token = "session";
  const calls = [];
  panel.api = async (action, body) => {
    calls.push({action, body});
    return {result:[], nextPage:null};
  };
  panel.renderViewerEvents = panel.renderHistory = () => {};
  const more = {remove() {}}, button = {};
  await panel.loadOlderEvents(history, more, button);
  assert.equal(calls[0].action, "viewer_events");
  assert.equal(calls[0].body.page.offset, 100);
  assert.equal(Date.parse(calls[0].body.start), 3600000);
  await panel.loadOlderEvents(history, more, button);
  assert.equal(Date.parse(calls[1].body.start), 0);
  assert.equal(history.cursor, 0);
});

function setup(timers = {}) {
  let Panel;
  const context = {
    HTMLElement:class {}, AbortController, document:{hidden:false, addEventListener() {}, removeEventListener() {}}, screen:{orientation:{unlock() {}}}, window:{loadCardHelpers:async () => ({}), RTCPeerConnection:class {}},
    customElements:{define:(_, cls) => { Panel = cls; }, get:name => name === "ha-camera-stream" ? class {} : undefined},
    setTimeout:() => 1, clearTimeout() {}, setInterval:() => 2, clearInterval() {}, ...timers
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/panel.js"), "utf8"), context);
  const panel = Object.create(Panel.prototype);
  const listeners = {};
  const player = {addEventListener:(name, fn) => { listeners[name] = fn; }, remove() {}};
  Object.assign(panel, {entry:{value:"nvr"}, channel:{value:"1"}, video:{muted:true, pause() {}},
    badge:{}, stopViewing:{}, status:{}, devices:[],
    el:() => player, showViewer() {},
    _hass:{states:{"camera.test":{}}, connection:{sendMessagePromise:async () => ({
      frontend_stream_types:["web_rtc","hls"]
    })}}});
  return {panel, player, listeners};
}

test("background searches consume completed results and cancel stale starts", async () => {
  const {panel} = setup();
  panel.isConnected = true;
  panel.searchGeneration = 1;
  panel.button = () => {};
  const calls = [];
  panel.api = async (action, data) => {
    calls.push([action, data]);
    if (action === "seek") return {token:"job"};
    if (action === "search_poll") return {status:"complete", result:[]};
    return {ok:true};
  };
  const result = await panel.backgroundSearch("seek", {}, 1);
  assert.equal(result.status, "complete");
  assert.equal(panel.pendingSearch, null);
  assert.deepEqual(calls.map(c => c[0]), ["seek", "search_poll"]);
  await panel.backgroundSearch("seek", {}, 0);
  assert.deepEqual(calls.slice(-2).map(c => c[0]), ["seek", "search_cancel"]);
});

test("automatic immersive mode works without requesting native fullscreen", () => {
  const {panel} = setup();
  const classes = new Set();
  const target = {hidden:false, classList:{
    add: name => classes.add(name), remove: (...names) => names.forEach(name => classes.delete(name))
  }, requestFullscreen: () => assert.fail("automatic orientation must not request native fullscreen")};
  panel.shadowRoot = {};
  panel.enterImmersive(target, false);
  assert.equal(panel.immersiveTarget, target);
  assert.equal(classes.has("immersive"), true);
  panel.exitImmersive();
  assert.equal(panel.immersiveTarget, null);
  assert.equal(classes.has("immersive"), false);
});

test("all live players correct buffered drift and relinquish stall headroom", () => {
  let now = 0, stopped = 0, edge = 10.2;
  const follow = vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/media-loader.js"), "utf8").replaceAll("export ", "") + ";followLiveEdge",
    {window:{Hls:{Events:{LEVEL_LOADED:"level",BUFFER_APPENDED:"append"}}},document:{hidden:false},performance:{now:()=>now}});
  const hls = {config:{},latency:1.1,on(name, fn){ this[name] = fn; }};
  const video = {currentTime:10, readyState:4, buffered:{length:1,start:()=>0,end:()=>edge}};
  follow(hls,video,()=>stopped++);
  const refresh = () => hls.level(null,{details:{live:true,partTarget:.2}});
  refresh();
  assert.equal(hls.targetLatency,.33);
  hls.append();
  assert.equal(video.currentTime,10);
  edge = 11;
  hls.append();
  assert.equal(video.currentTime,10.76);
  edge = 12;
  hls.append();
  assert.equal(video.currentTime,10.76);
  video.onwaiting();
  assert.equal(stopped,1);
  assert.equal(+hls.targetLatency.toFixed(2),.58);
  now = 10001;
  video.paused = true;
  refresh();
  hls.append();
  assert.equal(video.currentTime,10.76);
  assert.equal(+hls.targetLatency.toFixed(2),.58);
  video.paused = false;
  refresh();
  now += 5001;
  refresh();
  assert.equal(hls.targetLatency,.33);
});

test("live edge recovery skips only when the target is seekable", () => {
  const {panel} = setup();
  panel.token = "session";
  panel.hls = {latency:60, targetLatency:4, liveSyncPosition:95};
  panel.video = {currentTime:35, paused:false, seekable:{length:1, start:() => 0, end:() => 100}};
  panel.checkLiveEdge("other");
  assert.equal(panel.video.currentTime, 35);
  panel.checkLiveEdge("session");
  assert.equal(panel.video.currentTime, 95);
  assert.match(panel.badge.textContent, /60s behind stream edge/);
  panel.video.currentTime = 35;
  panel.video.paused = true;
  panel.checkLiveEdge("session");
  assert.equal(panel.video.currentTime, 35);
});

test("timeline zoom and stepping remain within a day", () => {
  const {panel} = setup();
  let renders = 0;
  panel.renderTimeline = () => renders++;
  panel.timelineWindow = 3600;
  panel.timelineSlider = {value:5};
  panel.zoomTimeline(0.5);
  assert.equal(panel.timelineWindow, 1800);
  panel.zoomTimeline(0.001);
  assert.equal(panel.timelineWindow, 30);
  panel.shiftTimeline(-10);
  assert.equal(panel.timelineSlider.value, 0);
  assert.equal(renders, 3);
});

test("opening a camera starts video before deferred event history", async () => {
  const {panel} = setup();
  panel.devices = [{id:"nvr", cameras:[{id:1, permissions:["live", "acusearch", "playback"]}]}];
  panel.eventList = {replaceChildren() {}};
  panel.viewer = {hidden:false};
  panel.selectCamera = panel.showViewer = () => {};
  let video = false, events = false;
  panel.liveView = () => { video = true; return new Promise(() => {}); };
  panel.loadViewerEvents = () => { events = true; return new Promise(() => {}); };
  await panel.openCamera("nvr", 1);
  assert.equal(video, true);
  assert.equal(events, false);
  panel.startViewerHistory();
  assert.equal(events, true);
});

test("a late HD relay cannot replace SD after timeout", async () => {
  let expire, resolveHD;
  const {panel} = setup({setTimeout(fn) { expire = fn; return 1; }});
  const ended = [], played = [];
  panel.liveQuality = "main";
  panel.api = async (action, data) => {
    if (action === "live" && data.quality === "main") return new Promise(resolve => { resolveHD = resolve; });
    if (action === "watch_end") ended.push(data.token);
    return {token:"sd", quality:"sub", entity_id:"camera.test"};
  };
  panel.watch = async stream => played.push(stream.token);
  const opening = panel.liveView({}, true);
  await new Promise(resolve => setImmediate(resolve));
  expire();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(panel.liveQuality, "sub");
  assert.equal(panel.token, "sd");
  resolveHD({token:"late",quality:"main"});
  await opening;
  assert.deepEqual(ended, ["late"]);
  assert.deepEqual(played, []);
});

test("panel starts and reports native WebRTC playback", async () => {
  const {panel, player, listeners} = setup();
  const calls = [];
  panel.api = async action => { calls.push(action); return {token:"session", entity_id:"camera.test"}; };
  panel.reportPlayback = (token, playing) => calls.push([token, playing]);
  await panel.liveView();
  assert.equal(panel.nativePlayer, player);
  listeners["camera-stream-status-changed"]({detail:{type:"web_rtc", connecting:false}});
  assert.equal(panel.badge.textContent, "● WebRTC");
  assert.deepEqual(calls, ["native_live", ["session", true]]);
});

test("panel closes unsupported native session and falls back to HLS", async () => {
  const {panel} = setup();
  panel._hass.connection.sendMessagePromise = async () => ({frontend_stream_types:["hls"]});
  const calls = [];
  panel.api = async action => {
    calls.push(action);
    return {token:action, entity_id:"camera.test"};
  };
  panel.watch = async stream => calls.push(stream.token);
  await panel.liveView();
  assert.deepEqual(calls, ["native_live", "watch_end", "live", "live"]);
});

test("live startup retries with conversion when the direct request fails", async () => {
  const {panel} = setup();
  const attempts = [];
  panel.api = async (action, body) => {
    if (action === "native_live") throw new Error("Entity disabled");
    if (action === "live") {
      attempts.push(body.compatible);
      if (body.compatible === "auto") throw new Error("Stream unavailable");
      return {token:"converted"};
    }
  };
  let played;
  panel.watch = async stream => { played = stream.token; };
  await panel.liveView();
  assert.deepEqual(attempts, ["auto", true]);
  assert.equal(played, "converted");
});

test("search diagnostics respect individual permissions and distinguish camera-side AI", async () => {
  const {panel} = setup();
  panel.devices = [{id:"nvr", cameras:[
    {id:1, name:"Gate", permissions:["acusearch"]},
    {id:2, name:"Street", permissions:["acuseek"]}
  ]}];
  panel.searchChannels = {selectedOptions:[{value:"1"}, {value:"2"}]};
  panel.seekStatus = {};
  const calls = [];
  panel.api = async (action, data) => { calls.push([action, data.channel]); return {engines:[]}; };
  await panel.searchStatus("search_status", "acusearch");
  assert.deepEqual(calls, [["search_status", 1]]);
  assert.match(panel.seekStatus.textContent, /Gate: No NVR engine reported; camera-side AI may still be enabled/);
});

test("access pairing filters types by device and category and preserves saved types", () => {
  const {panel} = setup();
  const events = [{device:"gate", category:"access", type:"Card"},
    {device:"gate", category:"call", type:"Ring"}, {device:"door", category:"access", type:"PIN"}];
  assert.equal(JSON.stringify(panel.accessTypeChoices(events, "gate", "access", "Older")),
    JSON.stringify(["Card", "Older"]));
  assert.equal(JSON.stringify(panel.accessTypeChoices(events, "gate", "all")), JSON.stringify(["Card", "Ring"]));
});

test("a superseded timeline seek closes its returned session", async () => {
  const {panel} = setup();
  panel.timelineStart = 0;
  panel.timelineSlider = {value:"5"};
  panel.timelineItems = [{startTime:new Date(0).toISOString(), endTime:new Date(60000).toISOString()}];
  panel.timelinePanel = {hidden:false};
  panel.timelineSeekGeneration = 1;
  const calls = [];
  panel.api = async (action, data) => {
    calls.push([action, data]);
    if (action === "play") {
      panel.timelineSeekGeneration = 2;
      return {token:"stale"};
    }
    return {};
  };
  panel.watch = () => assert.fail("A stale seek must not start playback");
  await panel.playTimeline(1);
  assert.equal(calls[0][0], "play");
  assert.equal(calls[1][0], "watch_end");
  assert.equal(calls[1][1].token, "stale");
});

test("timeline seeks buffered playback locally and requests a new session outside the buffer", async () => {
  const {panel} = setup();
  panel.timelineStart = 0;
  panel.timelineSlider = {value:"15"};
  panel.timelineItems = [{startTime:new Date(0).toISOString(), endTime:new Date(60000).toISOString()}];
  panel.timelineSeekGeneration = 3;
  panel.playbackOrigin = 0;
  panel.token = "current";
  panel.playbackBufferToken = "current";
  panel.viewerKind = "playback";
  panel.viewCamera = {entry:"entry", channel:1};
  panel.entry = {value:"entry"};
  panel.channel = {value:"1"};
  panel.video = {readyState:3, currentTime:5, paused:false,
    buffered:{length:1, start:() => 0, end:() => 20}};
  const calls = [];
  panel.api = async action => { calls.push(action); return {token:"new"}; };
  panel.watch = async () => {};
  panel.timelinePanel = {hidden:false};
  await panel.playTimeline(3);
  assert.equal(panel.video.currentTime, 15);
  assert.deepEqual(calls, ["watch_seek"]);
  panel.timelineSlider.value = "30";
  await panel.playTimeline(3);
  assert.deepEqual(calls, ["watch_seek", "play"]);
});

test("a denied buffered seek stops the current playback session", async () => {
  const {panel} = setup();
  Object.assign(panel, {timelineStart:0, timelineSlider:{value:"15"},
    timelineItems:[{startTime:new Date(0).toISOString(), endTime:new Date(60000).toISOString()}],
    timelineSeekGeneration:1, playbackOrigin:0, token:"current", playbackBufferToken:"current",
    viewerKind:"playback", viewCamera:{entry:"rec", channel:1}, entry:{value:"rec"}, channel:{value:"1"},
    video:{readyState:3, currentTime:5, buffered:{length:1, start:() => 0, end:() => 20}}});
  panel.api = async () => { throw new Error("Permission denied"); };
  let stopped = false;
  panel.endWatch = async () => { stopped = true; };
  await assert.rejects(panel.playTimeline(1), /Permission denied/);
  assert.equal(stopped, true);
  assert.equal(panel.video.currentTime, 5);
});

test("first displayed frame must meet the maximum at the requested quality", () => {
  const {panel} = setup({performance:{now:()=>0}});
  let callback;
  panel.video.requestVideoFrameCallback = fn=>{callback=fn;};
  panel.token = "session";
  panel.liveQuality = "sub";
  for (const [action,ms,pass] of [["seek",500,true],["playback",500.1,false],["liveHD",99,false]]) {
    const sample = panel.beginFrameCheck(action);
    panel.checkPresentedFrame(sample,panel.video,panel.token);
    callback(95,{mediaTime:1,expectedDisplayTime:ms});
    assert.equal(sample.passed,pass);
    assert.equal(sample.elapsed,action==="liveHD" ? null : ms);
  }
});

test("warm previews are bounded and scoped to user and camera", () => {
  const {panel} = setup();
  const key = channel=>panel.eventImageKey("entry",channel,{time:"now",type:"motion"});
  panel._hass.user = {id:"one"};
  const image = {size:1024*1024};
  for (let i=0;i<13;i++) panel.rememberEventImage(key(i),image);
  assert.equal(panel.warmImages.size,12);
  assert.equal(panel.cachedEventImage(key(0)),undefined);
  assert.equal(panel.cachedEventImage(key(12)),image);
  panel._hass.user.id = "two";
  assert.equal(panel.cachedEventImage(key(12)),undefined);
  panel.clearEventWarmup();
  assert.equal(panel.warmBytes,0);
  assert.equal(panel.warmImages.size,0);
});

test("one slow camera does not block other preview downloads", async () => {
  const {panel} = setup();
  let release;
  const slow = new Promise(resolve=>{release=resolve;});
  panel.api = async (_,data)=>data.channel===1 ? slow : {result:[
    {time:"now",type:"motion",image:{previewToken:"test"}}
  ]};
  panel._hass.fetchWithAuth = async ()=>({ok:true,blob:async()=>({size:42})});
  const pending = panel.prepareEventImages([1,2].map(channel=>({
    channel,entry:"nvr",tile:{isConnected:true}
  })),new AbortController().signal);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(panel.warmImages?.size,1);
  release({result:[]});
  await pending;
});
