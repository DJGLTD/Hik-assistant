const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function setup() {
  let Panel;
  const context = {
    HTMLElement:class {}, window:{loadCardHelpers:async () => ({}), RTCPeerConnection:class {}},
    customElements:{define:(_, cls) => { Panel = cls; }, get:() => class {}},
    setTimeout:() => 1, clearTimeout() {}, setInterval:() => 2, clearInterval() {}
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hikvision_next/frontend/panel.js"), "utf8"), context);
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
