const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function viewer() {
  let Viewer;
  const context = {HTMLElement:class {}, document:{hidden:false},
    customElements:{get:() => undefined, define:(_, cls) => { Viewer = cls; }}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/realtime.js"), "utf8"), context);
  return Object.create(Viewer.prototype);
}

test("WebRTC recovery requires sustained poor receiver statistics", async () => {
  const player = viewer();
  player.generation = 1;
  player.videoElement = {paused:false};
  let frames = 0, recovered = 0;
  const pc = {getStats:async () => new Map([["video", {type:"inbound-rtp", kind:"video",
    framesDecoded:++frames, jitterBufferEmittedCount:frames * 10, jitterBufferDelay:frames * 20}]])};
  player.recover = () => recovered++;
  await player.checkStats(pc, 1);
  await player.checkStats(pc, 1);
  assert.equal(recovered, 0);
  await player.checkStats(pc, 1);
  assert.equal(recovered, 1);
  await player.checkStats(pc, 0);
  assert.equal(recovered, 1);
});

test("hidden tabs do not trigger receiver recovery", async () => {
  const player = viewer();
  player.generation = 1;
  player.videoElement = {paused:true};
  await player.checkStats({getStats:() => assert.fail("unexpected stats request")}, 1);
});
