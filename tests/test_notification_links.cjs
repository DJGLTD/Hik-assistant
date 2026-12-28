const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function setup(search) {
  let Panel;
  const location = {pathname:"/hik-assistant", search, href:"http://ha/hik-assistant" + search};
  const context = {HTMLElement:class {}, location, URLSearchParams, Date,
    clearTimeout, setTimeout:fn => { fn(); }, customElements:{define:(_, cls) => { Panel = cls; }}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    "../custom_components/hik_assistant/frontend/panel.js"), "utf8"), context);
  const panel = Object.create(Panel.prototype);
  Object.assign(panel, {panelPath:"/hik-assistant", notificationRetry:{hidden:true},
    entry:{value:""}, channel:{value:""}, purpose:{}, video:{}, isConnected:true, timelinePanel:{hidden:true},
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
    if (calls.length < 3) throw Object.assign(new Error("No recording"), {status:400});
    return {token:"play"};
  };
  let played;
  panel.watch = async (stream, kind) => { played = [stream.token, kind]; };
  await panel.handleNotificationLink();
  assert.equal(calls.filter(([action]) => action === "play").length, 3);
  assert.equal(calls.at(-1)[1].eventTime, time);
  assert.equal(calls.at(-1)[1].channel, 3);
  assert.deepEqual(played, ["play", "playback"]);
  await panel.handleNotificationLink();
  assert.equal(calls.length, 3);
});

test("failed notification links remain retryable", async () => {
  const time = "2020-01-01T12:00:00Z";
  const {panel} = setup("?entry=rec&channel=1&view=playback&time=" + encodeURIComponent(time));
  let available = false;
  panel.api = async () => {
    if (!available) throw Object.assign(new Error("No recording"), {status:400});
    return {token:"play"};
  };
  panel.watch = async () => {};
  await assert.rejects(panel.handleNotificationLink(), /No recording/);
  assert.equal(panel.notificationRetry.hidden, false);
  assert.equal(panel.lastNotificationLink, undefined);
  available = true;
  await panel.handleNotificationLink();
  assert.equal(panel.notificationRetry.hidden, true);
  assert.ok(panel.lastNotificationLink);
});

test("rapid event changes release the obsolete session without replacing the new recording", async () => {
  const {panel} = setup("");
  const played = [], closed = [];
  let resolveFirst;
  const first = new Promise(resolve => { resolveFirst = resolve; });
  panel.api = async (action, body) => {
    if (action === "watch_end") return closed.push(body.token);
    assert.equal(action, "play");
    return body.eventTime.endsWith("00.000Z") ? first : {token:"second"};
  };
  panel.watch = async stream => played.push(stream.token);
  const slow = panel.reviewPlate("2020-01-01T12:00:00Z", "rec", 1);
  await panel.reviewPlate("2020-01-01T12:00:15Z", "rec", 1);
  resolveFirst({token:"first"});
  await slow;
  assert.deepEqual(played, ["second"]);
  assert.deepEqual(closed, ["first"]);
});

test("recent event access denials are never retried", async () => {
  const {panel} = setup("");
  let attempts = 0;
  panel.api = async () => {
    attempts++;
    throw Object.assign(new Error("Forbidden"), {status:403});
  };
  await assert.rejects(panel.reviewPlate(new Date(), "rec", 1, {retryRecent:true}), /Forbidden/);
  assert.equal(attempts, 1);
});

test("a playback session returned after navigation is closed", async () => {
  const {panel, location} = setup("?entry=rec&channel=1&view=playback&time=2020-01-01T12%3A00%3A00Z");
  const calls = [];
  panel.api = async (action, args) => {
    calls.push([action, args]);
    if (action === "play") { location.href = "http://ha/elsewhere"; return {token:"late"}; }
  };
  panel.watch = async () => assert.fail("unexpected playback");
  await panel.handleNotificationLink();
  assert.equal(calls.at(-1)[0], "watch_end");
  assert.equal(calls.at(-1)[1].token, "late");
});
