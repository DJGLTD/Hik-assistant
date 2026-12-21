const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function setup(search) {
  let Panel;
  const location = {pathname:"/hik-assistant", search, href:"http://ha/hik-assistant" + search};
  const context = {HTMLElement:class {}, location, URLSearchParams, Date,
    setTimeout:fn => { fn(); }, customElements:{define:(_, cls) => { Panel = cls; }}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hikvision_next/frontend/panel.js"), "utf8"), context);
  const panel = Object.create(Panel.prototype);
  Object.assign(panel, {panelPath:"/hik-assistant", notificationRetry:{hidden:true},
    entry:{value:""}, channel:{value:""}, purpose:{}, video:{},
    selectCamera(entry, channel) { this.entry.value = entry; this.channel.value = channel; },
  });
  return {panel, location};
}

test("live notification links use the preferred live player", async () => {
  const {panel} = setup("?entry=rec&channel=3&view=live");
  let opened = 0;
  panel.liveView = async () => { opened++; };
  await panel.handleNotificationLink();
  assert.equal(opened, 1);
  await panel.handleNotificationLink();
  assert.equal(opened, 1);
});

test("notification playback retries indexing and starts at the event time", async () => {
  const time = new Date().toISOString();
  const {panel} = setup("?entry=rec&channel=3&view=playback&time=" + encodeURIComponent(time));
  const calls = [];
  panel.api = async (action, args) => {
    calls.push([action, args]);
    if (action === "recordings") return {result:calls.length < 3 ? [] : [{
      startTime:new Date(Date.parse(time)-10000).toISOString(),
      endTime:new Date(Date.parse(time)+10000).toISOString()
    }]};
    return {token:"play"};
  };
  let played;
  panel.watch = async (stream, kind) => { played = [stream.token, kind]; };
  await panel.handleNotificationLink();
  assert.equal(calls.filter(([action]) => action === "recordings").length, 3);
  assert.equal(calls.at(-1)[1].eventTime, time);
  assert.equal(calls.at(-1)[1].channel, 3);
  assert.deepEqual(played, ["play", "playback"]);
  await panel.handleNotificationLink();
  assert.equal(calls.length, 4);
});

test("failed notification links remain retryable", async () => {
  const time = "2020-01-01T12:00:00Z";
  const {panel} = setup("?entry=rec&channel=1&view=playback&time=" + encodeURIComponent(time));
  let available = false;
  panel.api = async action => action === "recordings" ? {result:available ? [{
    startTime:"2020-01-01T11:59:00Z", endTime:"2020-01-01T12:01:00Z"
  }] : []} : {token:"play"};
  panel.watch = async () => {};
  await assert.rejects(panel.handleNotificationLink(), /No recording/);
  assert.equal(panel.notificationRetry.hidden, false);
  assert.equal(panel.lastNotificationLink, undefined);
  available = true;
  await panel.handleNotificationLink();
  assert.equal(panel.notificationRetry.hidden, true);
  assert.ok(panel.lastNotificationLink);
});

test("a playback session returned after navigation is closed", async () => {
  const {panel, location} = setup("?entry=rec&channel=1&view=playback&time=2020-01-01T12%3A00%3A00Z");
  const calls = [];
  panel.api = async (action, args) => {
    calls.push([action, args]);
    if (action === "recordings") return {result:[{
      startTime:"2020-01-01T11:59:00Z", endTime:"2020-01-01T12:01:00Z"
    }]};
    if (action === "play") { location.href = "http://ha/elsewhere"; return {token:"late"}; }
  };
  panel.watch = async () => assert.fail("unexpected playback");
  await panel.handleNotificationLink();
  assert.equal(calls.at(-1)[0], "watch_end");
  assert.equal(calls.at(-1)[1].token, "late");
});
