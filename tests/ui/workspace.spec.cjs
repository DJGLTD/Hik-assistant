const {test, expect} = require("@playwright/test");
const {configureFixture} = require("./fixture-browser.cjs");
const path = require("node:path");

test("recent event previews load on the grid and reuse authorised images on open", async ({page}, info) => {
  await configureFixture(page);
  const stamp = Date.now();
  const images = [];
  let revision = 0;
  await page.route("**/api/hik_assistant/explorer", route => {
    const data = route.request().postDataJSON();
    if (data.action !== "events" || data.channel !== 1) return route.continue();
    revision++;
    if (revision === 1) expect(route.request().headers()["x-hik-prefetch"]).toBe("1");
    return route.fulfill({json:{result:Array.from({length:12},(_,i)=>({
      time:new Date(stamp-i*10000).toISOString(),type:"peopleDetection",
      image:{previewToken:revision+"-"+i}
    }))}});
  });
  await page.route("**/api/hik_assistant/explorer/image/*", async route => {
    images.push(!!(await route.request().headerValue("authorization")));
    return route.fulfill({path:path.join(__dirname,"generated/scene.jpg"),contentType:"image/jpeg"});
  });
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await expect.poll(()=>panel.evaluate(p=>p.warmImages?.size),{timeout:15000}).toBe(12);
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  const rows = panel.locator(".viewer-event img");
  await expect.poll(()=>rows.evaluateAll(imgs=>imgs.filter(i=>i.naturalWidth).length)).toBe(12);
  expect(revision).toBeGreaterThan(1);
  expect(images).toEqual(Array(12).fill(true));
  if (process.env.CAPTURE_WARM) {
    await rows.first().evaluate(img=>img.scrollIntoView({block:"start"}));
    await page.screenshot({path:"docs/ui/screenshots/warm-"+info.project.name+".png"});
  }
});

test("frame checks measure live, recording and seek through displayed video", async ({page}) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  let plays = 0;
  const check = async (action,count=1) => {
    await expect.poll(()=>panel.evaluate((p,name)=>p.frameChecks?.filter(
      s=>s.action===name && s.elapsed!==null).length,action)).toBe(count);
    const sample = await panel.evaluate(p=>p.frameChecks.at(-1));
    expect(sample.action).toBe(action);
    expect(sample.elapsed).toBeGreaterThan(0);
    expect(sample.passed).toBe(sample.elapsed<=500);
    console.log(action,Math.round(sample.elapsed),"ms",sample.passed?"PASS":"FAIL");
    expect.soft(sample.elapsed).toBeLessThanOrEqual(500);
  };
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body.action === "play") return route.fulfill({json:{
      url:"/api/hik_assistant/stream/play.m3u8",token:"fixture-play-"+(++plays),playbackStart:body.eventTime
    }});
    if (body.action !== "live" || body.quality !== "main") return route.continue();
    return route.fulfill({json:{url:"/api/hik_assistant/stream/hd.m3u8",token:"fixture-hd",quality:"main"}});
  });
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  await check("liveSD");
  await panel.getByRole("button",{name:"Stream format: Sub stream"}).click();
  await check("liveHD");
  expect(await panel.locator(".stage video").evaluate(v=>v.videoWidth)).toBe(1920);
  await panel.locator(".viewer-event button").first().click();
  await check("playback");
  await expect(panel.locator(".timeline")).toBeVisible();
  await panel.getByRole("button",{name:"Forward 10 seconds",exact:true}).click();
  await check("seek");
  const before = plays;
  await panel.evaluate(p=>p.shiftTimeline(120,0));
  await check("seek",2);
  expect(plays).toBe(before+1);
});

test("AcuSeek model failure offers recorded event browsing", async ({page}, info) => {
  await configureFixture(page);
  let browsed;
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body.action === "seek") return route.fulfill({json:{token:"synthetic-search"}});
    if (body.action === "search_poll") return route.fulfill({status:502, json:{error:"Recorder could not load AcuSeek model data."}});
    if (body.action === "events") browsed = body;
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await page.getByRole("button", {name:"Search by description"}).click();
  await expect(page.getByText("AcuSeek unavailable", {exact:true})).toBeVisible();
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.getByRole("heading", {name:"AcuSeek unavailable"}).evaluate(el => el.scrollIntoView({block:"center"}));
    await page.screenshot({path:path.join("docs/ui/screenshots", `acuseek-failure-${info.project.name}.png`)});
  }
  await page.getByRole("button", {name:"Browse indexed events", exact:true}).last().click();
  await expect.poll(() => !!browsed).toBe(true);
  expect(browsed.channel).toBeGreaterThan(0);
});

test("unlinked camera history avoids frequent revision requests", async ({page}) => {
  await configureFixture(page);
  await page.addInitScript(() => {
    const original = window.setInterval;
    window.setInterval = (fn, delay, ...args) => {
      if (delay === 60000) window.testHistoryTick = () => fn(...args);
      return original(fn, delay, ...args);
    };
  });
  const actions = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    actions.push(body.action);
    if (body.action === "devices") {
      const response = await route.fetch();
      const data = await response.json();
      for (const device of data.devices) for (const camera of device.cameras) camera.linkedEvents = false;
      return route.fulfill({json:data});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await expect.poll(() => page.evaluate(() => typeof window.testHistoryTick)).toBe("function");
  await page.evaluate(() => window.testHistoryTick());
  await expect.poll(() => actions.includes("viewer_events")).toBe(true);
  expect(actions).not.toContain("access_revision");
});

test("newly retained event images replace failed thumbnail rows", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await expect(page.getByRole("button", {name:"View North entrance live"})).toBeVisible();
  const result = await page.locator("hik-assistant-panel").evaluate(panel => {
    const container = document.createElement("div");
    panel.eventList = container;
    let renders = 0;
    panel.renderViewerEvents = () => {
      const row = document.createElement("div");
      row.textContent = String(++renders);
      container.append(row);
      return row;
    };
    const history = {entry:"rec", channel:1};
    const event = {time:"2026-01-01T12:00:00Z", type:"motion", image:{previewToken:"first"}};
    panel.reconcileViewerHistory(history, [event]);
    const first = container.firstChild;
    panel.reconcileViewerHistory(history, [{...event, image:{previewToken:"second", revision:"retained"}}]);
    const replaced = first !== container.firstChild;
    panel.reconcileViewerHistory(history, [{...event, image:{previewToken:"third", revision:"retained"}}]);
    return {replaced, renders};
  });
  expect(result).toEqual({replaced:true, renders:2});
});

test("plate review bursts share one refresh per camera", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await expect(page.getByRole("button", {name:"View North entrance live"})).toBeVisible();
  const calls = await panel.evaluate(async element => {
    const calls = [];
    element.refreshPlateLabels = async (entry, channel) => { calls.push([entry, channel]); };
    for (let i = 0; i < 20; i++) element.queuePlateLabelRefresh("recorder", 1);
    element.queuePlateLabelRefresh("recorder", 2);
    await new Promise(resolve => setTimeout(resolve, 650));
    return calls;
  });
  expect(calls).toEqual([["recorder", 1], ["recorder", 2]]);
});

test("indexed event browsing filters labels and continues to the next page", async ({page}, info) => {
  await openPanel(page);
  const requests = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "events") return route.continue();
    if (route.request().headers()["x-hik-prefetch"]) return route.continue();
    requests.push(body);
    await route.fulfill({json:body.page?.offset ? {result:[{time:"2026-01-01T12:00:00Z", type:"motionDetection"}]} :
      {result:[], nextPage:{id:"00000000-0000-0000-0000-000000000001", offset:100}}});
  });
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await page.getByLabel("Indexed event type contains").fill("motion");
  await page.getByRole("button", {name:"Browse indexed events", exact:true}).click();
  await expect(page.getByRole("button", {name:"Load more indexed events"})).toHaveCount(4);
  expect(requests.map(r => r.channel).sort()).toEqual([1,2,3,4]);
  await page.getByRole("button", {name:"Load more indexed events"}).first().click();
  await expect(page.getByText(/motionDetection/)).toBeVisible();
  expect(requests.map(r => r.eventTypeFilter)).toEqual(Array(5).fill("motion"));
  expect(requests.at(-1).channel).toBe(1);
  await capture(page, "indexed-events", info.project.name);
});

test("built-in WebRTC starts without waiting for generic camera capabilities", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await expect(page.getByRole("button", {name:"View North entrance live"})).toBeVisible();
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    await import("/hik-assistant-static/realtime.js");
    const player = customElements.get("hik-assistant-realtime");
    let started = false, checked = false;
    player.prototype.start = () => { started = true; };
    const tile = panel.tiles[0];
    panel._hass = {...panel._hass, states:{...panel._hass.states, "camera.fixture":{state:"idle"}}};
    panel.api = async action => action === "native_live"
      ? {token:"test-session", entity_id:"camera.fixture"} : {};
    panel.cameraCapabilities = () => { checked = true; return new Promise(() => {}); };
    panel.selectCamera(tile.entry, tile.channel);
    await panel.liveView();
    await panel.endWatch();
    return {started, checked};
  });
  expect(result).toEqual({started:true, checked:false});
});

test("stalled HD WebRTC opens authenticated HD parts promptly", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  const bytes = require("node:fs").readFileSync(path.join(__dirname,"generated/parts.mp4"));
  const split = bytes.indexOf("moof") - 4;
  let authenticated = false;
  await page.route("**/api/hik_assistant/stream/hd/**", async route => {
    const name = route.request().url().split("/").pop();
    // Simulate a cold camera whose first keyframe misses the old 2.3 s cutoff.
    if (name === "init.mp4") await new Promise(resolve => setTimeout(resolve, 2700));
    if (name === "init.mp4") return route.fulfill({body:bytes.subarray(0,split),
      headers:{"Content-Type":'video/mp4; codecs="avc1.42c01e"', Link:'<segment/0.0.m4s>; rel="next"'}});
    if (name === "0.0.m4s") {
      authenticated = !!(await route.request().headerValue("authorization"));
      return route.fulfill({body:bytes.subarray(split),headers:{Link:'<0.1.m4s>; rel="next"'}});
    }
    if (name !== "0.1.m4s") return route.abort();
  });
  await panel.evaluate(async p => {
    await import("/hik-assistant-static/realtime.js");
    customElements.get("hik-assistant-realtime").prototype.start = () => {};
    const supports = MediaSource.isTypeSupported.bind(MediaSource);
    MediaSource.isTypeSupported = mime => mime.includes("hvc1") || supports(mime);
    const api = p.api.bind(p);
    p._hass = {...p._hass, states:{...p._hass.states, "camera.fixture":{state:"idle"}}};
    p.api = async (action, data, signal) => {
      if (action === "native_live") return {token:"native",entity_id:"camera.fixture",quality:"main"};
      if (action === "live" && data.quality === "main" && data.earlyParts) {
        p.relayDelay = performance.now() - p.hdStart;
        p.requestedNative = data.nativeHevc;
        return {token:"hd",quality:"main",earlyParts:true,url:"/api/hik_assistant/stream/hd/master_playlist.m3u8"};
      }
      return api(action,data,signal);
    };
    p.selectCamera(p.tiles[0].entry,p.tiles[0].channel);
    p.liveQuality = "main";
    p.hdStart = performance.now();
    await p.liveView();
  });
  await expect.poll(()=>panel.evaluate(p=>p.token==="hd" && p.video.currentTime>.15),{timeout:7000}).toBe(true);
  expect(await panel.evaluate(p=>p.relayDelay)).toBeLessThan(4000);
  expect(await panel.evaluate(p=>p.requestedNative)).toBe(true);
  expect(authenticated).toBe(true);
  if (process.env.CAPTURE_HD) await panel.locator(".stage").screenshot({path:"docs/ui/screenshots/hd-"+info.project.name+".png"});
  await panel.evaluate(p=>p.endWatch());
});

test("SD panel and dashboard card start from fresh authenticated parts", async ({page}, info) => {
  await openPanel(page);
  const bytes = require("node:fs").readFileSync(path.join(__dirname,"generated/parts.mp4"));
  const split = bytes.indexOf("moof") - 4;
  const received = new Set();
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body.action !== "live" || !body.earlyParts || !body.lowLatency) return route.continue();
    const token = body.purpose === "Dashboard live view" ? "sdcard" : "sdpanel";
    return route.fulfill({json:{token,quality:"sub",earlyParts:true,
      url:"/api/hik_assistant/stream/"+token+"/master_playlist.m3u8"}});
  });
  await page.route("**/api/hik_assistant/stream/sd*/**", async route => {
    const url = route.request().url();
    if (url.endsWith("/init.mp4")) return route.fulfill({body:bytes.subarray(0,split),
      headers:{"Content-Type":'video/mp4; codecs="avc1.42c01e"',Link:'<segment/0.0.m4s>; rel="next"'}});
    if (url.endsWith("/0.0.m4s")) {
      if (await route.request().headerValue("authorization")) received.add(url.split("/").at(-3));
      return route.fulfill({body:bytes.subarray(split),headers:{Link:'<0.1.m4s>; rel="next"'}});
    }
    if (!url.endsWith("/0.1.m4s")) return route.abort();
  });
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  await expect.poll(()=>panel.evaluate(p=>p.video.currentTime>.1 && p.liveQuality==="sub")).toBe(true);
  if (process.env.CAPTURE_SD) await panel.locator(".stage").screenshot({path:"docs/ui/screenshots/sd-"+info.project.name+".png"});
  await panel.evaluate(async p => {
    await p.endWatch();
    await import("/hik-assistant-static/camera-card.js");
    const card = document.createElement("hik-assistant-camera");
    card.style.cssText = "position:fixed;inset:0;z-index:999";
    card.hass = p._hass;
    card.setConfig({entry:"recorder",channel:1,quality:"sub"});
    document.body.append(card);
  });
  const card = page.locator("body > hik-assistant-camera");
  await expect.poll(()=>card.evaluate(c=>c.hasPlayed && c.video.currentTime>.1)).toBe(true);
  expect([...received].sort()).toEqual(["sdcard","sdpanel"]);
  await card.evaluate(c=>c.remove());
});

test("stale camera previews recheck promptly after background refresh", async ({page}) => {
  await configureFixture(page);
  let requests = 0;
  await page.route("**/api/hik_assistant/explorer/preview/**", async route => {
    if (!new URL(route.request().url()).pathname.endsWith("/1")) return route.continue();
    const stale = ++requests === 1;
    await route.fulfill({
      contentType:"image/svg+xml",
      headers:{"X-Preview-Time":new Date(stale ? Date.now() - 61000 : Date.now()).toISOString(),
        "X-Preview-Refreshing":stale ? "1" : "0"},
      body:'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="9"/>'
    });
  });
  await page.goto("/hik-assistant");
  await expect.poll(() => requests, {timeout:5000}).toBeGreaterThanOrEqual(2);
});

test("live camera startup prioritizes video and cancels stale history", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await expect(page.getByRole("button", {name:"View North entrance live"})).toBeVisible();
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const camera = panel.tiles.find(tile => tile.tile.getAttribute("aria-label") === "View North entrance live");
    const calls = [];
    panel.liveView = async () => { calls.push("live"); };
    panel.loadViewerEvents = async () => { calls.push("history"); };
    await panel.openCamera(camera.entry, camera.channel);
    const beforeFrame = [...calls];
    const stale = panel.startViewerHistory;
    panel.startViewerHistory?.();
    panel.startViewerHistory?.();
    await panel.closeViewer();
    stale?.();
    await panel.openCamera(camera.entry, camera.channel);
    const cancelled = panel.startViewerHistory;
    await panel.closeViewer();
    cancelled?.();
    return {beforeFrame, calls};
  });
  expect(result).toEqual({beforeFrame:["live"], calls:["live", "history", "live"]});
});

test("stream diagnostics distinguish observed encrypted audio", async ({page}) => {
  await configureFixture(page);
  await page.route("**/api/hik_assistant/explorer", route => {
    if (route.request().postDataJSON()?.action !== "stream_status") return route.continue();
    return route.fulfill({json:{encryptionEnabled:false, codeConfigured:false, codeSource:"clear",
      streams:[{id:"101", codec:"H.264", enabled:true, audio:{state:"encrypted", codec:"PCMU"}}]}});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Check stream configuration"}).click();
  await expect(page.getByText("Audio: Encrypted audio detected; decoding is unsupported · PCMU")).toBeVisible();
});

test("stream diagnostics test the selected video without displaying codes", async ({page}, info) => {
  await configureFixture(page);
  let tested;
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body?.action === "stream_status") return route.fulfill({json:{encryptionEnabled:true,
      codeConfigured:true, codeSource:"camera", streams:[{id:"101", codec:"H.264", enabled:true}]}});
    if (body?.action === "stream_test") {
      tested = body;
      return route.fulfill({json:{state:"decoded", frames:3}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Check stream configuration"}).click();
  await page.getByRole("button", {name:"Test video · 101"}).click();
  await expect(page.getByText("Video decoded · 3 frames")).toBeVisible();
  expect(tested.stream).toBe("101");
  expect(tested).not.toHaveProperty("verification_code");
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.getByRole("button", {name:"Test audio · 101"}).evaluate(el => el.scrollIntoView({block:"center"}));
    await page.screenshot({path:path.join("docs/ui/screenshots", `stream-test-${info.project.name}.png`)});
  }
});

test("stream diagnostics report decoded audio without exposing codes", async ({page}) => {
  await configureFixture(page);
  let tested;
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body?.action === "stream_status") return route.fulfill({json:{encryptionEnabled:false,
      codeConfigured:false, codeSource:"none", streams:[{id:"101", codec:"H.264", enabled:true}]}});
    if (body?.action === "stream_test") {
      tested = body;
      return route.fulfill({json:{state:"decoded", peak_db:-85, mean_db:-90}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Check stream configuration"}).click();
  await page.getByRole("button", {name:"Test audio · 101"}).click();
  await expect(page.getByText("Audio decoded · peak -85 dB · average -90 dB · near silent")).toBeVisible();
  expect(tested.kind).toBe("audio");
  expect(tested).not.toHaveProperty("verification_code");
});

test("search controls initialize on demand and remain available after camera navigation", async ({page}) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  expect(await panel.evaluate(element => !!element.searchInitialized)).toBe(false);
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await expect(page.getByRole("button", {name:"AcuSeek", exact:true})).toBeVisible();
  expect(await panel.evaluate(element => !!element.searchInitialized)).toBe(true);
  await page.getByRole("button", {name:"Cameras", exact:true}).click();
  await page.getByRole("button", {name:"View Courtyard live"}).click();
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await expect(page.getByRole("button", {name:"Search plates", exact:true})).toBeVisible();
  await expect(page.getByLabel("ANPR cameras")).toHaveValues(["1","2","3","4"]);
  const scope = panel.locator(".recorder-scope");
  expect(await scope.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await panel.locator(".search-camera-tools select").selectOption("3");
  await expect(page.getByLabel("ANPR cameras")).toHaveValues(["1","2","3","4"]);
});

test("notification clips open directly and expired clips fall back to recordings", async ({page}) => {
  await configureFixture(page);
  const token = "12345678-1234-1234-1234-123456789abc";
  const time = new Date().toISOString();
  let expired = false, recordings = 0;
  const activity = [];
  await page.route("**/api/hik_assistant/explorer/clip/**", route => expired
    ? route.fulfill({status:404}) : route.fetch({url:"http://127.0.0.1:8124/api/hik_assistant/stream/clip.mp4"})
      .then(response => route.fulfill({response})));
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body?.action === "recordings") recordings++;
    if (["clip_watch", "heartbeat", "watch_end"].includes(body?.action)) activity.push(body);
    return route.continue();
  });
  const url = "/hik-assistant?" + new URLSearchParams({
    entry:"recorder", channel:"1", time, view:"playback", clip:token
  });
  await page.goto(url);
  await expect(page.locator(".viewer .badge")).toHaveText("● Event clip");
  await expect(page.locator(".stage video")).toHaveAttribute("src", /^blob:/);
  await expect.poll(() => page.locator(".stage video").evaluate(video => video.readyState)).toBeGreaterThanOrEqual(2);
  await expect(page.getByRole("button", {name:"Live view", exact:true})).toBeVisible();
  expect(recordings).toBe(0);
  await expect.poll(() => activity.some(item => item.action === "heartbeat" && item.playing)).toBe(true);
  await page.getByRole("button", {name:"‹ Cameras"}).click();
  await expect.poll(() => activity.some(item => item.action === "watch_end")).toBe(true);
  expired = true;
  await page.reload();
  await expect.poll(() => recordings).toBeGreaterThan(0);
});

test("notification clips stream directly and recover when the signed URL fails", async ({page}) => {
  await configureFixture(page);
  const token = "12345678-1234-1234-1234-123456789abc";
  const path = "/api/hik_assistant/explorer/clip/" + token + "?authSig=synthetic";
  let expired = false, recordings = 0, authorization;
  await page.route("**/api/hik_assistant/explorer/clip/**", route => expired
    ? route.fulfill({status:403}) : route.fetch({url:"http://127.0.0.1:8124/api/hik_assistant/stream/clip.mp4",
      headers:{authorization}})
      .then(response => route.fulfill({response})));
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body?.action === "clip_watch") {
      authorization = route.request().headers().authorization;
      return route.fulfill({json:{token:"synthetic-clip-watch", url:path}});
    }
    if (body?.action === "recordings") recordings++;
    return route.continue();
  });
  const time = new Date().toISOString();
  await page.goto("/hik-assistant?" + new URLSearchParams({entry:"recorder", channel:"1", time, view:"playback", clip:token}));
  await expect(page.locator(".stage video")).toHaveAttribute("src", path);
  await expect.poll(() => page.locator(".stage video").evaluate(video => video.readyState)).toBeGreaterThanOrEqual(2);
  expect(recordings).toBe(0);
  expired = true;
  await page.reload();
  await expect.poll(() => recordings).toBeGreaterThan(0);
});

test("ANPR searches cameras independently and scopes review marks", async ({page}) => {
  await openPanel(page);
  const writes = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "plates") {
      if (body.channel === 3) return route.fulfill({status:502, json:{error:"Camera offline"}});
      return route.fulfill({json:{result:[{licensePlate:"TEST" + body.channel,
        picTime:"2026-12-21T12:00:00Z"}], nextPage:null}});
    }
    if (body?.action === "mark") { writes.push(body); return route.fulfill({json:{ok:true}}); }
    if (body?.action === "marks") return route.fulfill({json:{marks:{TEST2:"Reviewed"}}});
    return route.continue();
  });
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"ANPR", exact:true}).click();
  await page.getByRole("button", {name:"Search plates", exact:true}).click();
  await expect(page.getByText("Camera search unavailable: Camera offline")).toBeVisible();
  const card = page.locator("article").filter({hasText:"TEST2"});
  await card.getByLabel("Review label").fill("Reviewed");
  await card.getByRole("button", {name:"Save mark", exact:true}).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({channel:2, plate:"TEST2", label:"Reviewed"});
  await expect(page.locator("article").filter({hasText:"TEST1"})).toBeVisible();
});

test("new ANPR detections preserve review drafts and loaded results", async ({page}) => {
  await openPanel(page);
  let requests = 0;
  const now = Date.now();
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "plates") return route.continue();
    requests++;
    return route.fulfill({json:{result:[{licensePlate:"OLD123", picTime:new Date(now - 60000).toISOString()},
      ...(requests > 1 ? [{licensePlate:"NEW456", picTime:new Date(now - 1000).toISOString()}] : [])]}});
  });
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"ANPR", exact:true}).click();
  await page.getByText("Filter cameras",{exact:true}).click();
  await page.getByLabel("ANPR cameras").selectOption("1");
  await page.getByRole("button", {name:"Search plates", exact:true}).click();
  const old = page.locator("article").filter({hasText:"OLD123"});
  await old.getByLabel("Review label").fill("Draft review");
  await page.locator("hik-assistant-panel").evaluate(panel => {
    const live = panel.plateLive;
    const state = [...live.channels.values()][0];
    panel.schedulePlateRefresh(live.entry, state.channel);
  });
  await expect(page.locator("article").filter({hasText:"NEW456"})).toBeVisible();
  await expect(old.getByLabel("Review label")).toHaveValue("Draft review");
  await expect(page.locator("article").filter({hasText:"OLD123"})).toHaveCount(1);
});

test("live ANPR displays retained alerts before the recorder index responds", async ({page}, info) => {
  await openPanel(page);
  const now = Date.now();
  let hold = false, release, indexedStarted = false;
  const indexed = new Promise(resolve => { release = resolve; });
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "plates") return route.continue();
    if (!hold) return route.fulfill({json:{result:[]}});
    if (body.retainedOnly) return route.fulfill({json:{result:[
      {licensePlate:"ALERT123", picTime:new Date(now - 1000).toISOString()}]}});
    indexedStarted = true;
    await indexed;
    return route.fulfill({json:{result:[{licensePlate:"ALERT123", picTime:new Date(now - 1000).toISOString()}]}});
  });
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"ANPR", exact:true}).click();
  await page.getByText("Filter cameras",{exact:true}).click();
  await page.getByLabel("ANPR cameras").selectOption("1");
  await page.getByRole("button", {name:"Search plates", exact:true}).click();
  await expect.poll(() => page.locator("hik-assistant-panel").evaluate(panel => !!panel.plateLive?.ready)).toBe(true);
  hold = true;
  await page.locator("hik-assistant-panel").evaluate(panel => {
    const live = panel.plateLive;
    panel.schedulePlateRefresh(live.entry, [...live.channels.values()][0].channel);
  });
  try {
    await expect(page.locator("article").filter({hasText:"ALERT123"})).toBeVisible();
    await expect.poll(() => indexedStarted).toBe(true);
    if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet")
      await page.locator("article").filter({hasText:"ALERT123"}).screenshot({
        path:path.join("docs/ui/screenshots", `ha-live-anpr-${info.project.name}.png`)
      });
  } finally { release(); }
  await expect(page.locator("article").filter({hasText:"ALERT123"})).toHaveCount(1);
});

test("single ANPR camera search uses the selected camera", async ({page}) => {
  await openPanel(page);
  const searches = [];
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "plates") return route.continue();
    searches.push(body.channel);
    return route.fulfill({json:{result:[]}});
  });
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"ANPR", exact:true}).click();
  await page.getByText("Filter cameras",{exact:true}).click();
  await page.getByLabel("ANPR cameras").selectOption("2");
  await page.getByRole("button", {name:"Search plates", exact:true}).click();
  await expect.poll(() => searches).toEqual([2]);
});

test("AcuSeek displays partial camera failures with successful results", async ({page}) => {
  await openPanel(page);
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body?.action === "seek") return route.fulfill({json:{status:"running", token:"fixture"}});
    if (body?.action === "search_poll") return route.fulfill({json:{status:"complete", result:{
      matchResults:[{channelID:1, targetType:"human"}],
      failedChannels:[{channel:2, message:"Model unavailable."}]
    }}});
    return route.continue();
  });
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await page.getByLabel("AcuSeek description").fill("person in white");
  await page.getByRole("button", {name:"Search by description"}).click();
  await expect(page.getByText("Courtyard · Model unavailable.")).toBeVisible();
  await expect(page.getByText("Some cameras could not be searched.", {exact:false})).toBeVisible();
});

test("simultaneous players share one HLS library load", async ({page}) => {
  await openPanel(page);
  const result = await page.evaluate(async () => {
    const {loadHls} = await import("/hik-assistant-static/media-loader.js");
    const original = window.Hls, append = document.head.append;
    delete window.Hls;
    let scripts = 0;
    document.head.append = function(script) {
      scripts++;
      window.Hls = {fixture:true};
      queueMicrotask(() => script.onload());
    };
    try {
      const players = await Promise.all(Array.from({length:8}, () => loadHls()));
      return {scripts, shared:players.every(player => player === players[0])};
    } finally { document.head.append = append; window.Hls = original; }
  });
  expect(result).toEqual({scripts:1, shared:true});
});

test("repeated event loads share work and navigation cancels stale requests", async ({page}) => {
  await openPanel(page);
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const original = panel.api;
    let calls = 0, signal, resolve;
    panel.api = (_, data, requestSignal) => {
      calls++; signal = requestSignal;
      return new Promise(done => { resolve = done; });
    };
    const first = panel.loadViewerEvents("fixture", 1);
    const second = panel.loadViewerEvents("fixture", 1, true);
    const shared = first === second;
    panel.cancelViewerHistoryRequest();
    const cancelled = signal.aborted;
    resolve({result:[]});
    await Promise.all([first, second]);
    panel.api = original;
    return {calls, shared, cancelled};
  });
  expect(result).toEqual({calls:1, shared:true, cancelled:true});
});

test("AcuSeek status shows the caller's last recorder failure", async ({page}, info) => {
  await configureFixture(page);
  await page.route("**/api/hik_assistant/explorer", route => {
    if (route.request().postDataJSON()?.action !== "seek_status") return route.continue();
    return route.fulfill({json:{version:"V10.20.10", consent:"authorized", maxChannels:32, maxText:256,
      languages:["English"], engines:[{mode:"openSearch", state:"analyzing"}], channelReported:false,
      engineOverview:[{mode:"openSearch", state:"analyzing", linkedChannels:0}],
      lastSearch:{time:"2026-12-21T12:00:00Z", status:"failed", message:"Recorder model unavailable."}}});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek status"}).click();
  await expect(page.getByRole("status").filter({hasText:"Your last search: failed"})).toContainText("absent from recorder's text-search channel list");
  await expect(page.getByRole("status").filter({hasText:"Your last search: failed"})).toContainText("Recorder model unavailable.");
  await expect(page.getByRole("status").filter({hasText:"Your last search: failed"})).toContainText("No channels are linked");
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.getByRole("status").filter({hasText:"Your last search: failed"}).scrollIntoViewIfNeeded();
    await page.screenshot({path:path.join("docs/ui/screenshots", `acuseek-engine-status-${info.project.name}.png`)});
  }
});

test("event refresh preserves existing rows while inserting new events", async ({page}) => {
  await openPanel(page);
  const result = await page.locator("hik-assistant-panel").evaluate(panel => {
    const history = {entry:"fixture", channel:1};
    const old = {time:"2026-12-21T12:00:00Z", type:"VMD"};
    const latest = {time:"2026-12-21T12:01:00Z", type:"peopleDetection"};
    panel.reconcileViewerHistory(history, [old]);
    const original = panel.eventList.querySelector(".viewer-event");
    panel.reconcileViewerHistory(history, [latest, old]);
    const rows = [...panel.eventList.querySelectorAll(".viewer-event")];
    panel.reconcileViewerHistory(history, [latest, old]);
    return {preserved:rows[1] === original, count:rows.length,
      stable:panel.eventList.querySelectorAll(".viewer-event")[1] === original,
      newest:rows[0].textContent.includes("Person detection")};
  });
  expect(result).toEqual({preserved:true, count:2, stable:true, newest:true});
});

test("multi-camera state updates coalesce and user changes propagate immediately", async ({page}) => {
  await openPanel(page);
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const original = panel._hass, cards = panel.multiCards;
    const updates = [];
    panel.multiCards = [{set hass(value) { updates.push(value); }}];
    const values = Array.from({length:20}, () => ({...original}));
    for (const value of values) panel.hass = value;
    await new Promise(requestAnimationFrame);
    const coalesced = updates.length === 1 && updates[0] === values[19];
    panel.hass = {...original, user:{...original.user, id:"another-user"}};
    const immediate = updates.length === 2 && updates[1].user.id === "another-user";
    panel.multiCards = cards;
    panel.hass = original;
    return {coalesced, immediate};
  });
  expect(result).toEqual({coalesced:true, immediate:true});
});

test("new history events prepend without rebuilding the retained rows", async ({page}) => {
  await openPanel(page);
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const entry = panel.entry.value, channel = Number(panel.channel.value);
    panel.showViewer();
    const old = {time:"2026-12-21T12:00:00Z", type:"VMD"};
    const latest = {time:"2026-12-21T12:01:00Z", type:"peopleDetection"};
    let events = [old];
    panel.api = async () => ({result:events, accessSignature:""});
    await panel.fetchViewerEvents(entry, channel, false, new AbortController().signal);
    const row = panel.eventList.querySelector(".viewer-event");
    events = [latest, old];
    await panel.fetchViewerEvents(entry, channel, true, new AbortController().signal);
    const rows = [...panel.eventList.querySelectorAll(".viewer-event")];
    return {count:rows.length, retained:rows[1] === row, newest:rows[0].textContent.includes("Person detection")};
  });
  expect(result).toEqual({count:2, retained:true, newest:true});
});

test("camera alerts coalesce history refreshes for the selected viewer", async ({page}) => {
  await openPanel(page);
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    panel.showViewer();
    panel.token = "fixture";
    panel.viewerHistory = {};
    const calls = [];
    panel.loadViewerEvents = async (...args) => calls.push(args);
    const event = {entry_id:panel.entry.value, channel_id:Number(panel.channel.value)};
    panel.queueViewerEventRefresh({...event, channel_id:event.channel_id + 1});
    panel.queueViewerEventRefresh(event);
    panel.queueViewerEventRefresh(event);
    await new Promise(resolve => setTimeout(resolve, 750));
    const count = calls.length;
    panel.queueViewerEventRefresh(event);
    await panel.closeViewer();
    await new Promise(resolve => setTimeout(resolve, 550));
    return {count, afterClose:calls.length, automatic:calls[0]?.[2]};
  });
  expect(result).toEqual({count:1, afterClose:1, automatic:true});
});

test("access pairing saves the selected outcome", async ({page}) => {
  await openPanel(page);
  await page.locator("hik-assistant-panel").evaluate(panel => {
    const original = panel.api.bind(panel);
    panel.api = async (action, data) => {
      if (action === "access_links") return {installed:true, devices:[{id:"door", name:"Gate"}],
        event_types:[{device:"door", category:"access", type:"Card"}], links:[]};
      if (action === "settings") return {cameras:[{key:"nvr:1", name:"Gate camera"}]};
      if (action === "save_access_links") { panel.savedAccessLinks = data.links; return {}; }
      return original(action, data);
    };
  });
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Load access links"}).click();
  await page.getByRole("button", {name:"Add link"}).click();
  await page.getByLabel("Outcome", {exact:true}).selectOption("denied");
  await page.getByRole("button", {name:"Save links"}).click();
  await expect.poll(() => page.locator("hik-assistant-panel").evaluate(p => p.savedAccessLinks)).toEqual([
    {device:"door", entry:"nvr", channel:1, category:"all", type:"all", outcome:"denied"}
  ]);
});

test("camera capability requests share work and invalidate on state changes", async ({page}) => {
  await openPanel(page);
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const original = panel._hass;
    let calls = 0;
    const connection = {sendMessagePromise:async () => { calls++; return {frontend_stream_types:["web_rtc"]}; }};
    const states = {"camera.fixture":{}};
    panel._hass = {connection, states};
    await Promise.all([panel.cameraCapabilities("camera.fixture"), panel.cameraCapabilities("camera.fixture")]);
    await panel.cameraCapabilities("camera.fixture");
    const reused = calls;
    states["camera.fixture"] = {};
    await panel.cameraCapabilities("camera.fixture");
    panel._hass = original;
    return {reused, calls};
  });
  expect(result).toEqual({reused:1, calls:2});
});

test("timeline loads subsequent event pages and retries failures", async ({page}) => {
  await openPanel(page);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  const panel = page.locator("hik-assistant-panel");
  await expect.poll(() => panel.evaluate(p => p.timelineItems.length)).toBeGreaterThan(0);
  await panel.evaluate(p => {
    const original = p.api.bind(p);
    let failed = false;
    p.api = (action, data) => {
      if (!data?.markersOnly) return original(action, data);
      if (action !== (p.token ? "viewer_events" : "events") || (p.token && data.token !== p.token))
        throw new Error("Invalid marker session");
      const start = Date.parse(data.start);
      if (!data.page.offset) return Promise.resolve({result:[{time:new Date(start+1000).toISOString(),
        type:"peopleDetection"}], nextPage:{id:"fixture",offset:100}});
      if (!failed) { failed = true; return Promise.reject(new Error("fixture failure")); }
      return Promise.resolve({result:[{time:new Date(start+2000).toISOString(),type:"fieldDetection"}]});
    };
    void p.loadTimeline();
  });
  await page.getByRole("button", {name:"Retry timeline events"}).click();
  await expect.poll(() => panel.evaluate(p => p.timelineEvents.map(e => e.category).sort()))
    .toEqual(["intrusion", "person"]);
  await expect(page.getByRole("button", {name:"Retry timeline events"})).toBeHidden();
});

test("hidden grids cancel previews and release their request slots", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await expect(page.getByRole("button", {name:"View North entrance live"})).toBeVisible();
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const original = panel._hass;
    // Drain real preview requests before measuring the synthetic queue.
    panel.setGridVisible(false);
    for (let i = 0; panel.tileActive && i < 500; i++)
      await new Promise(resolve => setTimeout(resolve, 10));
    if (panel.tileActive) throw new Error("Existing preview requests did not stop.");
    panel.grid.hidden = false;
    let started = 0, aborted = 0;
    panel._hass = Object.create(original);
    panel._hass.fetchWithAuth = (_, {signal}) => new Promise((resolve, reject) => {
      started++;
      signal.addEventListener("abort", () => { aborted++; reject(new Error("aborted")); }, {once:true});
    });
    const nodes = Array.from({length:6}, () => {
      const tile = document.createElement("button");
      panel.shadowRoot.append(tile);
      return {tile, img:document.createElement("img"), time:document.createElement("span"),
        entry:"fixture", channel:1, nearViewport:true};
    });
    panel.cancelTileLoads();
    await new Promise(resolve => setTimeout(resolve, 0));
    const originalTiles = panel.tiles;
    panel.tiles = nodes;
    for (const tile of nodes) panel.queueTile(tile);
    panel.setGridVisible(false);
    // Wait for fetch rejection and the queue's finally handlers to settle.
    for (let i = 0; panel.tileActive && i < 200; i++)
      await new Promise(resolve => setTimeout(resolve, 10));
    const result = {started, aborted, active:panel.tileActive, queued:panel.tileQueue.length};
    panel._hass = original;
    panel.tiles = originalTiles;
    for (const item of nodes) item.tile.remove();
    panel.setGridVisible(true);
    return result;
  });
  expect(result).toEqual({started:4, aborted:4, active:0, queued:0});
});

test("stream cleanup does not delay returning to cameras", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await expect(page.getByRole("button", {name:"View North entrance live"})).toBeVisible();
  const result = await page.locator("hik-assistant-panel").evaluate(async panel => {
    const original = panel.api;
    let release, requested = false;
    panel.api = (action, ...args) => action === "watch_end"
      ? (requested = true, new Promise(resolve => { release = resolve; }))
      : original.call(panel, action, ...args);
    panel.token = "synthetic-session";
    panel.viewer.hidden = false;
    panel.setGridVisible(false);
    await panel.closeViewer();
    await new Promise(resolve => setTimeout(resolve, 0));
    const result = {visible:!panel.grid.hidden, requested};
    release?.({});
    panel.api = original;
    return result;
  });
  expect(result).toEqual({visible:true, requested:true});
});

test("dashboard defers settings and reuses timeline layers while dragging", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"View North entrance live"}).click();
  const panel = page.locator("hik-assistant-panel");
  expect(await panel.evaluate(p => p.settingsArea.childElementCount)).toBe(0);
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  await expect.poll(() => panel.evaluate(p => p.timelineItems?.length || 0)).toBeGreaterThan(0);
  const result = await panel.evaluate(p => {
    p.timelineSlider.value = 43200;
    p.timelineEvents = Array.from({length:10000}, (_, i) => ({
      time:new Date(p.timelineStart + (40000 + i * 0.7) * 1000).toISOString(),
      type:"Person", category:"person"
    }));
    p.timelineDragging = true;
    p.timelineLayerCache = null;
    p.renderTimeline();
    const layer = p.timelineLayerCache.layer;
    const first = layer.firstChild;
    const markers = layer.querySelectorAll("button").length;
    const start = performance.now();
    for (let i = 0; i < 30; i++) {
      p.timelineSlider.value = 43200 + i * 5;
      p.renderTimeline();
    }
    const elapsed = performance.now() - start;
    const reused = layer === p.timelineLayerCache.layer && first === layer.firstChild;
    const transformed = !!layer.style.transform;
    p.timelineDragging = false;
    p.timelineLayerCache = null;
    p.timelineSlider.value = 43200;
    p.renderTimeline();
    const playbackLayer = p.timelineLayerCache.layer;
    p.timelineSlider.value = 43201;
    p.renderTimeline();
    const playbackReused = playbackLayer === p.timelineLayerCache.layer && !!playbackLayer.style.transform;
    p.timelineLayerCache = null;
    return {reused, transformed, playbackReused, elapsed, markers};
  });
  expect(result.reused).toBe(true);
  expect(result.transformed).toBe(true);
  expect(result.playbackReused).toBe(true);
  expect(result.markers).toBeLessThan(1000);
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await expect(page.getByRole("button", {name:"Load settings and activity"})).toBeVisible();
  expect(await panel.evaluate(p => p.settingsArea.childElementCount)).toBeGreaterThan(0);
});

test("AcuSeek builds descriptions from recorder attributes", async ({page}) => {
  await configureFixture(page);
  let selections;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "seek_attributes") return route.fulfill({json:{attributes:[
      {key:1, label:"Tops", max:1, values:[{key:1,label:"Black"},{key:2,label:"White"}]}
    ]}});
    if (body?.action === "seek_description") {
      selections = body.selections;
      return route.fulfill({json:{text:"Person wearing black"}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search",exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek",exact:true}).click();
  await page.getByLabel("AcuSeek target").selectOption("human");
  await page.getByText("Search by attributes", {exact:true}).click();
  await page.getByRole("button", {name:"Load target attributes"}).click();
  await page.getByLabel("Tops").selectOption("1");
  await page.getByRole("button", {name:"Build description"}).click();
  await expect(page.getByLabel("AcuSeek description")).toHaveValue("Person wearing black");
  expect(selections).toEqual([{key:1,values:[1]}]);
});

test("activity history shows search terms and viewing session identifiers", async ({page}, info) => {
  await configureFixture(page);
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "audit_page") return route.continue();
    return route.fulfill({json:{total:3, records:[
      {time:"2026-12-21T12:02:00Z", name:"Alex", entry:"rec", channel:1, action:"search",
       search:{type:"search", target_type:"human", source_entry:"rec", source_channel:1,
         source_time:"2026-12-21T10:30:00Z", similarity:75, target_rect:{x:10,y:20,width:100,height:200},
         start:"2026-12-21T10:00:00Z", end:"2026-12-21T11:00:00Z"}},
      {time:"2026-12-21T12:00:00Z", name:"Alex", entry:"rec", channel:1, action:"seek",
       search:{type:"seek", text:"red delivery van", start:"2026-12-21T10:00:00Z",
         end:"2026-12-21T11:00:00Z", purpose:"Gate review"}},
      {time:"2026-12-21T12:01:00Z", name:"Alex", entry:"rec", channel:1, action:"watch_end",
       detail:"live · Monitoring · 10s viewed", session:{id:"12345678-aaaa", reason:"heartbeat_timeout"}}
    ]}});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Load settings and activity"}).click();
  await expect(page.getByText(/red delivery van.*Gate review/)).toBeVisible();
  await expect(page.getByText(/Session 12345678.*Ended: heartbeat timeout/)).toBeVisible();
  await expect(page.getByText(/Captured.*Crop 10, 20, 100 × 200.*Similarity 75%/)).toBeVisible();
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.locator(".table-wrap").screenshot({
      path:path.join("docs/ui/screenshots", `ha-activity-history-${info.project.name}.png`)
    });
  }
});

test("AcuSeek loads recorder examples automatically and retries failures", async ({page}) => {
  await configureFixture(page);
  let attempts = 0;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "seek_examples") return route.continue();
    attempts++;
    if (attempts === 1) return route.fulfill({status:503, json:{error:"Unavailable"}});
    return route.fulfill({json:{examples:[{key:1, text:"Person in White"}]}});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await expect(page.getByText("Recorder examples unavailable.")).toBeVisible();
  await page.getByRole("button", {name:"Retry examples"}).click();
  const examples = page.getByLabel("Recorder search examples");
  await expect(examples).toBeEnabled();
  await examples.selectOption("1");
  await expect(page.getByLabel("AcuSeek description")).toHaveValue("Person in White");
  expect(attempts).toBe(2);
});

async function openPanel(page, baseline = false) {
  await configureFixture(page, baseline);
  await page.goto("/hik-assistant");
  await expect(page.locator(".camera-tile img[src]").first()).toBeVisible({timeout:30000});
}

async function capture(page, name, project) {
  if (process.env.CAPTURE_UI === "1" && project !== "tablet") {
    const options = {path:path.join("docs/ui/screenshots", `${name}-${project}.png`)};
    if (name === "ha-playback") await page.locator(".viewer").screenshot(options);
    else await page.screenshot(options);
  }
}

for (const access of [false, true]) test((access ? "Akuvox " : "") + "event playback opens directly and reuses authorised buffered video", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  const actions = [];
  let play;
  const stamp = new Date(Date.now() - 300000).toISOString();
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route("**/api/hik_assistant/explorer/image/synthetic-event", route =>
    route.fulfill({path:path.join(__dirname, "generated/scene.jpg"), contentType:"image/jpeg"}));
  await page.route("**/api/hik_assistant/stream/play.m3u8", async route => {
    await held;
    await route.continue();
  });
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (["play","recordings","watch_seek"].includes(body.action)) actions.push(body.action);
    if (access && body.action === "access_frame") {
      return route.fulfill({json:{image:require("node:fs").readFileSync(path.join(__dirname, "generated/scene.jpg"), "base64")}});
    }
    if (body.action === "viewer_events") {
      const response = await route.fetch();
      const data = await response.json();
      data.result = [{...data.result[0],time:stamp, ...(access
        ? {accessEventId:"gate-1", deviceName:"Gate", actor:"Alex Example"}
        : {image:{previewToken:"synthetic-event"}})}];
      return route.fulfill({json:data});
    }
    if (body.action !== "play") return route.continue();
    const response = await route.fetch();
    play = body;
    return route.fulfill({json:{...await response.json(), playbackStart:access ? body.start : body.eventTime, offset:access ? 1 : 0}});
  });
  await panel.getByRole("button", {name:"View North entrance live"}).click();
  const event = panel.locator(".viewer-event").first().getByRole("button").first();
  const thumbnail = panel.locator(".viewer-event img").first();
  await expect.poll(async () => event.evaluate(el => {
    el.scrollIntoView({block:"center"});
    return el.isConnected;
  })).toBe(true);
  await expect.poll(() => thumbnail.evaluate(img => img.naturalWidth)).toBeGreaterThan(0);
  if (access) {
    await expect(event).toContainText("Alex Example");
    if (process.env.CAPTURE_ACTOR === "1") await panel.locator(".viewer-event").first().screenshot({
      path:path.join("docs/ui/screenshots", "actor-" + info.project.name + ".png")
    });
  }
  if (access) await thumbnail.click();
  else await event.click();
  try {
    await expect(panel.locator(".stage .badge")).toContainText("Opening recording");
    expect(actions[0]).toBe("play");
    expect(Date.parse(play.eventTime) - Date.parse(play.start)).toBe(1000);
    await expect(panel.locator(".stage canvas.stage-preview")).toBeVisible();
    await panel.locator(".stage").evaluate(el => el.scrollIntoView({block:"center"}));
    await capture(page, access ? "access-start" : "event-start", info.project.name);
  } finally { release(); }
  await expect(panel.locator(".stage .badge")).toHaveText("Playback");
  await expect(panel.locator(".stage canvas.stage-preview")).toHaveCount(0);
  await expect.poll(() => panel.evaluate(p => p.token && !p.timelinePanel.hidden)).toBe(true);
  await panel.evaluate(async p => {
    const original = p.api.bind(p);
    p.api = (action, data, ...rest) => {
      if (data?.markersOnly && (action !== "viewer_events" || data.token !== p.token))
        return Promise.reject(new Error("Missing playback session"));
      return original(action, data, ...rest);
    };
    try { await p.loadTimeline(); } finally { p.api = original; }
  });
  await expect(panel.getByText("Timeline events unavailable.", {exact:true})).toHaveCount(0);
  await event.click();
  await expect.poll(() => actions.filter(a => a === "watch_seek").length).toBe(1);
  expect(actions.filter(a => a === "play")).toHaveLength(1);
});

test("personal groups preserve recorder identity and two-camera views", async ({page},info) => {
  await configureFixture(page);
  await page.route("**/api/hik_assistant/explorer",async route => {
    if (route.request().postDataJSON().action !== "devices") return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    data.devices.push({id:"annex",name:"Annex",cameras:[
      {id:1,name:"West door",permissions:["live"]},{id:2,name:"Private",permissions:["playback"]}]});
    return route.fulfill({response,json:data});
  });
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await panel.getByText("New group",{exact:true}).click();
  const editor = panel.getByRole("dialog");
  await expect(editor.getByText("Private")).toHaveCount(0);
  await editor.getByLabel("Group name").fill("Entrances");
  await editor.getByLabel("North entrance").check();
  await editor.getByLabel("West door").check();
  await editor.getByText("Save group").click();
  await expect(panel.locator(".camera-tile:visible")).toHaveCount(2);
  await panel.getByText("Large tiles").click();
  await page.reload();
  await panel.getByLabel("Camera group",{exact:true}).selectOption({label:"Entrances"});
  await expect(panel.locator(".large-tiles .camera-tile:visible")).toHaveCount(2);
  await expect(panel.locator(".camera-tile:visible img[src]")).toHaveCount(2);
  await capture(page,"groups",info.project.name);
  await panel.getByText("Group live grid").click();
  const cards = panel.locator(".live-grid hik-assistant-camera");
  await expect(cards).toHaveCount(2);
  await expect(panel.getByLabel("Cameras per page")).toHaveValue("2");
  await cards.last().evaluate(card => card.onOpen());
  await expect(panel.locator(".split-actions")).toContainText("West door");
  await expect(panel.locator(".live-grid .selected")).toHaveCount(1);
  await expect(panel.locator(".split-actions").getByText("Playback")).toHaveCount(0);
  await panel.locator(".split-actions").getByText("Single view").click();
  await expect.poll(() => panel.evaluate(p => p.entry.value)).toBe("annex");
  await panel.getByRole("button",{name:"Cameras",exact:true}).click();
  await panel.getByText("Edit group").click();
  await editor.getByText("Delete group").click();
  await editor.getByText("Confirm deletion").click();
  await expect(panel.locator(".camera-tile:visible")).toHaveCount(5);
});

test("daily event summary filters hours and loads additional pages",async ({page},info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await page.route("**/api/hik_assistant/explorer", route => {
    const data = route.request().postDataJSON();
    if (data.action !== "events") return route.continue();
    const next = data.page.offset === 0;
    const result = (next ? [6,8,8,9,12,15,16,16,16,17,20] : [21]).map((hour,i) =>
      ({time:new Date(2025,0,2,hour,i+data.channel).toISOString(),type:i%2 ? "VMD" : "peopleDetection"}));
    return route.fulfill({json:{result,nextPage:next ? {offset:11} : null}});
  });
  await panel.getByRole("button",{name:"Notifications",exact:true}).click();
  const area = panel.locator(".notifications");
  await area.getByLabel("Event date").fill("2025-01-02");
  await expect(area).toContainText("44 events · Busiest hour 16:00 · Partial results");
  await area.getByText("Load more events").click();
  await expect(area).toContainText("48 events · Busiest hour 16:00");
  await expect(area).not.toContainText("Partial results");
  await area.locator("header").evaluate(el => el.scrollIntoView({block:"start"}));
  await capture(page,"daily",info.project.name);
  await area.getByLabel("Filter by hour").selectOption("16");
  await expect(area.locator(".viewer-event")).toHaveCount(12);
  await area.getByLabel("Event type").selectOption("Motion detection");
  await expect(area.locator(".viewer-event")).toHaveCount(20);
});

test("speaker requires consent and sends only a confirmed message", async ({page}, info) => {
  await configureFixture(page);
  let sent = 0;
  let packets = 0, closed = false;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const req = route.request().postDataJSON();
    if (req.action === "devices") {
      const response = await route.fetch();
      const data = await response.json();
      data.devices[0].cameras[0].permissions.push("talk");
      return route.fulfill({response,json:data});
    }
    if (req.action === "talk_status") return route.fulfill({json:{codec:"g711ulaw"}});
    if (req.action === "talk_open") return route.fulfill({json:{session:"test"}});
    if (req.action === "talk_data") {
      expect(req.sequence).toBe(packets++);
      expect(Buffer.from(req.audio,"base64")).toHaveLength(1600);
      return route.fulfill({json:{accepted:true}});
    }
    if (req.action === "talk_close") {
      closed = true;
      return route.fulfill({json:{closed:true}});
    }
    if (req.action === "talk") {
      expect(req.channel).toBe(1);
      expect(Buffer.from(req.audio,"base64").length).toBeGreaterThan(800);
      sent++;
      return route.fulfill({json:{sent:true}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const context = new AudioContext();
      await context.resume();
      const sink = context.createMediaStreamDestination();
      const silence = context.createConstantSource();
      silence.offset.value = 0;
      silence.connect(sink);
      silence.start();
      window.testStream = sink.stream;
      return window.testStream;
    };
  });
  await panel.getByRole("button",{name:"Talk",exact:true}).click();
  const dialog = panel.getByRole("dialog");
  await dialog.getByText("Start live talk").click();
  await expect.poll(() => packets).toBeGreaterThan(1);
  await dialog.getByText("Stop live talk").click();
  await expect.poll(() => closed).toBe(true);
  expect(await page.evaluate(() => window.testStream.getTracks()[0].readyState)).toBe("ended");
  await dialog.getByText("Close",{exact:true}).click();
  await panel.getByRole("button",{name:"Talk",exact:true}).click();
  await dialog.getByText("Record voice message").click();
  await expect(dialog.getByText("Stop microphone")).toBeVisible();
  await page.waitForTimeout(650);
  await dialog.getByText("Stop microphone").click();
  await expect(dialog.getByText("Send to speaker")).toBeVisible();
  expect(await page.evaluate(() => window.testStream.getTracks()[0].readyState)).toBe("ended");
  expect(sent).toBe(0);
  await capture(page,"talk",info.project.name);
  await dialog.getByText("Send to speaker").click();
  await expect(dialog).toContainText("Camera accepted");
  expect(sent).toBe(1);
});

test("time range download and local gallery retention", async ({page},info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  const gallery = panel.getByRole("button",{name:"Local gallery"});
  await gallery.click();
  const dialog = panel.getByRole("dialog");
  await expect(dialog.getByRole("checkbox")).not.toBeChecked();
  await dialog.getByRole("checkbox").check();
  await dialog.getByText("Close",{exact:true}).click();
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  await expect.poll(() => panel.locator(".stage video").evaluate(v => v.videoWidth)).toBeGreaterThan(0);
  const photo = page.waitForEvent("download");
  await panel.getByRole("button",{name:"Snapshot",exact:true}).click();
  expect((await photo).suggestedFilename()).toContain(".jpg");
  await panel.locator(".toolbar").getByRole("button",{name:"Playback",exact:true}).click();
  await panel.getByText("Download recording",{exact:true}).click();
  await dialog.getByLabel("Start time").fill("2025-01-01T10:00:00");
  await dialog.getByLabel("End time").fill("2025-01-01T10:04:00");
  await dialog.getByText("Download MP4").click();
  await expect(dialog).toContainText("1–120 seconds");
  await dialog.getByLabel("End time").fill("2025-01-01T10:01:00");
  await capture(page,"export",info.project.name);
  await page.route("**/api/hik_assistant/explorer",async route => {
    const data = route.request().postDataJSON();
    if (data.action !== "export") return route.continue();
    expect(Date.parse(data.end)-Date.parse(data.start)).toBe(60000);
    const response = await route.fetch({url:"http://127.0.0.1:8124/api/hik_assistant/stream/clip.mp4",method:"GET"});
    return route.fulfill({response,contentType:"video/mp4"});
  });
  const clip = page.waitForEvent("download");
  await dialog.getByText("Download MP4").click();
  expect((await clip).suggestedFilename()).toContain(".mp4");
  await expect(dialog).toContainText("Download started");
  await page.reload();
  await gallery.click();
  await expect(dialog.locator("article")).toHaveCount(2);
  await expect(dialog.locator("img")).toBeVisible();
  await dialog.locator("video").evaluate(v => v.play());
  await expect.poll(() => dialog.locator("video").evaluate(v => v.videoWidth)).toBeGreaterThan(0);
  await dialog.locator("video").evaluate(v => v.pause());
  await capture(page,"gallery",info.project.name);
  await dialog.getByText("Delete",{exact:true}).first().click();
  await dialog.getByText("Confirm deletion").click();
  await expect(dialog.locator("article")).toHaveCount(1);
});

test("PTZ joystick sends bounded moves, recentres and keeps presets", async ({page}, info) => {
  await openPanel(page);
  await page.emulateMedia({colorScheme:"dark"});
  const moves = [];
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body.action === "ptz_status") return route.fulfill({json:{supported:true,presets:[{id:3,name:"Entrance"}]}});
    if (["ptz","ptz_preset"].includes(body.action)) {
      moves.push(body.direction === "joystick" ? [body.pan,body.tilt] : body.direction || body.preset);
      return route.fulfill({json:{ok:true}});
    }
    return route.continue();
  });
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  await expect.poll(() => panel.locator(".stage video").evaluate(v => v.currentTime)).toBeGreaterThan(0);
  await panel.locator(".toolbar").getByRole("button",{name:"PTZ",exact:true}).click();
  const pad = panel.locator(".ptz-pad");
  await expect.poll(async () => panel.evaluate(p => p.ptzPanel.getBoundingClientRect().bottom <=
    p.shadowRoot.querySelector(".bottom-nav").getBoundingClientRect().top + 1)).toBe(true);
  const box = await pad.boundingBox();
  const x = box.x+box.width/2, y = box.y+box.height/2;
  const cdp = await page.context().newCDPSession(page);
  const touch = (type, dx=0, dy=0) => cdp.send("Input.dispatchTouchEvent",{
    type,touchPoints:type === "touchEnd" || type === "touchCancel" ? [] : [{x:x+dx,y:y+dy}]
  });
  await touch("touchStart");
  await touch("touchMove",3,1);
  expect(moves).toHaveLength(0);
  await touch("touchMove",45,0);
  await expect.poll(() => moves[0]?.[0]).toBeGreaterThan(0);
  expect(moves[0][1]).toBe(0);
  await touch("touchMove",15,15);
  await expect.poll(() => moves.at(-1)?.[1]).toBeLessThan(0);
  expect(moves.at(-1)[0]).toBeGreaterThan(0);
  expect(moves.at(-1)[0]).toBeLessThan(moves[0][0]);
  if (process.env.CAPTURE_PTZ === "1")
    await panel.locator(".ptz-panel").screenshot({path:"docs/ui/screenshots/joystick-"+info.project.name+".png"});
  await touch("touchMove",0,-48);
  await expect.poll(() => moves.at(-1)?.[1]).toBeGreaterThan(0);
  expect(moves.at(-1)[0]).toBe(0);
  await touch("touchEnd");
  await expect(pad).not.toHaveClass(/dragging/);
  await page.waitForTimeout(520);
  expect(moves.at(-1)).toEqual([0,0]);
  const count = moves.length;
  await touch("touchStart");
  await touch("touchMove",-42,0);
  await touch("touchCancel");
  await page.waitForTimeout(550);
  expect(moves[count][0]).toBeLessThan(0);
  expect(moves.at(-1)).toEqual([0,0]);
  await cdp.detach();
  await pad.press("ArrowDown");
  await expect.poll(() => moves.some(v => v[0] === 0 && v[1] < 0)).toBe(true);
  await page.waitForTimeout(480);
  await panel.getByRole("button",{name:"Go to preset"}).click();
  await expect.poll(() => moves.at(-1)).toBe(3);
  await panel.locator(".toolbar").getByRole("button",{name:"Playback",exact:true}).click();
  await expect(pad).toBeHidden();
});

async function panZoomed(page, surface) {
  const session = await page.context().newCDPSession(page);
  const box = await surface.boundingBox();
  const media = surface.locator("video").first();
  const before = await media.boundingBox();
  try {
    for (const [type,x,y] of [["touchStart",.45,.65],["touchMove",.52,.59],["touchMove",.62,.5]]) {
      await session.send("Input.dispatchTouchEvent",{type,touchPoints:[{x:box.x+box.width*x,y:box.y+box.height*y}]});
    }
    await session.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
    await expect.poll(async () => (await media.boundingBox()).x-before.x).toBeGreaterThan(box.width*.12);
    expect((await media.boundingBox()).y-before.y).toBeLessThan(-box.height*.1);
  } finally { await session.detach(); }
}

test("recording starts from authenticated parts and falls back on incompatible media", async ({page}, info) => {
  await openPanel(page);
  const bytes = require("node:fs").readFileSync(path.join(__dirname,"generated/parts.mp4"));
  const split = bytes.indexOf("moof") - 4;
  expect(split).toBeGreaterThan(0);
  const panel = page.locator("hik-assistant-panel");
  const root = "/api/hik_assistant/stream/recorded/";
  let fallback = 0, authenticated = false, supported = true;
  await page.route("**"+root+"**",async route => {
    const name = new URL(route.request().url()).pathname.slice(root.length);
    if (name === "init.mp4") return route.fulfill({body:bytes.subarray(0,split),
      headers:{"Content-Type":supported ? 'video/mp4; codecs="avc1.42c01e"' : "video/mp4",
        Link:'<segment/0.0.m4s>; rel="next"'}});
    if (name === "segment/0.0.m4s") {
      authenticated = !!(await route.request().headerValue("authorization"));
      return route.fulfill({body:bytes.subarray(split),headers:{Link:'<0.1.m4s>; rel="next"'}});
    }
    if (name === "segment/0.1.m4s") return;
    if (name === "master_playlist.m3u8") {
      fallback++;
      const playlist = await route.fetch({url:new URL("/api/hik_assistant/stream/play.m3u8",page.url()).href});
      return route.fulfill({response:playlist,body:(await playlist.text()).replaceAll("segment","../segment")});
    }
    return route.abort();
  });
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  const play = token => panel.evaluate((p,token) => p.watch({token,earlyParts:true,offset:.3,
    playbackStart:new Date(Date.now()-60000).toISOString(),
    url:"/api/hik_assistant/stream/recorded/master_playlist.m3u8"},"playback"),token);
  await play("first");
  await expect.poll(()=>panel.evaluate(p=>p.playbackBufferToken==="first" && p.video.currentTime>.5)).toBe(true);
  expect(authenticated).toBe(true);
  expect(fallback).toBe(0);
  if (process.env.CAPTURE_EARLY) await panel.locator(".stage").screenshot({path:"docs/ui/screenshots/early-"+info.project.name+".png"});
  supported = false;
  await play("second");
  await expect.poll(()=>panel.evaluate(p=>p.playbackBufferToken==="second" && p.video.currentTime>.5)).toBe(true);
  expect(fallback).toBe(1);
  await panel.evaluate(p=>p.endWatch());
});

async function pinchVideo(page, surface, from, to) {
  const session = await page.context().newCDPSession(page);
  const box = await surface.boundingBox();
  const fingers = radius => [-1,1].map((sign,id) => ({
    id:id+1, x:box.x+box.width*(0.4+sign*radius), y:box.y+box.height*0.55
  }));
  try {
    await session.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:fingers(from)});
    // Deliver the gesture over several rendered frames, like physical touch input.
    for (let step = 1; step <= 4; step++) {
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => resolve())));
      await session.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:fingers(from+(to-from)*step/4)});
    }
    await session.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
  } finally { await session.detach(); }
}

test("direct pinch keeps video playing and restores camera swiping", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  const stage = panel.locator(".stage");
  await expect.poll(() => stage.locator("video").evaluate(v => v.currentTime)).toBeGreaterThan(0);
  await stage.scrollIntoViewIfNeeded();
  const token = await panel.evaluate(p => p.token);
  await pinchVideo(page, stage, .1, .2);
  await expect(stage.locator(".media-state")).toContainText("2×");
  expect(await stage.evaluate(el => parseFloat(el.style.getPropertyValue("--zx"))/el.clientWidth)).toBeCloseTo(-.4,1);
  if (process.env.CAPTURE_UI === "1") await stage.screenshot({path:"docs/ui/screenshots/pinch-"+info.project.name+".png"});
  const session = await page.context().newCDPSession(page);
  const box = await stage.boundingBox();
  const drag = async () => {
    for (const [type,offset] of [["touchStart",.7],["touchMove",.4],["touchEnd",0]])
      await session.send("Input.dispatchTouchEvent",{type,touchPoints:offset ? [{x:box.x+box.width*offset,y:box.y+box.height*.6}] : []});
  };
  await drag();
  expect(await stage.evaluate(el => parseFloat(el.style.getPropertyValue("--zx"))/el.clientWidth)).toBeCloseTo(-.7,1);
  await panZoomed(page,stage);
  if (process.env.CAPTURE_PAN === "1") await stage.screenshot({path:"docs/ui/screenshots/pan-"+info.project.name+".png"});
  await pinchVideo(page,stage,.25,.1);
  await expect(stage).not.toHaveClass(/zooming/);
  await panel.evaluate(p => p.enterImmersive(p.viewer, false));
  await pinchVideo(page,stage,.08,.2);
  await expect(stage.locator(".media-state")).toContainText("2.5×");
  await panZoomed(page,stage);
  await pinchVideo(page,stage,.25,.06);
  await expect(stage).not.toHaveClass(/zooming/);
  await panel.evaluate(p => p.exitImmersive());
  expect(await panel.evaluate(p => p.token)).toBe(token);
  await drag();
  await expect.poll(() => panel.evaluate(p => p.channel.value)).not.toBe("1");
  await session.detach();
});

test("video zoom, silent local recording and grid divisions", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  const stage = panel.locator(".stage");
  const video = stage.locator("video");
  await expect.poll(() => video.evaluate(v => v.currentTime)).toBeGreaterThan(0);
  await panel.getByRole("button",{name:"Digital zoom"}).click();
  await expect(stage.locator(".media-state")).toContainText("2×");
  await panel.getByRole("button",{name:"Zoom in video"}).click();
  await expect(stage.locator(".media-state")).toContainText("4×");
  const box = await stage.boundingBox();
  await page.mouse.move(box.x+80,box.y+75);
  await page.mouse.down();
  await page.mouse.move(box.x+115,box.y+95);
  await page.mouse.up();
  expect(await stage.evaluate(el => parseFloat(el.style.getPropertyValue("--zx")) + 1.5*el.clientWidth)).toBeCloseTo(35,0);
  await capture(page,"video-zoom",info.project.name);
  if (info.project.name === "mobile") {
    const cdp = await page.context().newCDPSession(page);
    const fingers = distance => [-1,1].map((sign,id) => ({
      id, x:box.x+box.width/2+sign*distance, y:box.y+box.height/2
    }));
    await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:fingers(40)});
    await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:fingers(60)});
    await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
    await cdp.detach();
    await expect(stage.locator(".media-state")).toContainText("6×");
  }
  await panel.getByRole("button",{name:"Reset video zoom"}).click();
  await expect(stage).not.toHaveClass(/zooming/);
  await panel.getByRole("button",{name:"Record video",exact:true}).click();
  await expect(stage).toHaveClass(/capturing/);
  const start = await video.evaluate(v => v.currentTime);
  await expect.poll(() => video.evaluate(v => v.currentTime)).toBeGreaterThan(start+1);
  const download = page.waitForEvent("download",{timeout:6000});
  await panel.getByRole("button",{name:"Stop recording",exact:true}).click();
  const clip = await download;
  expect(clip.suggestedFilename()).toMatch(/\.(webm|mp4)$/);
  const bytes = require("node:fs").readFileSync(await clip.path());
  expect(await page.evaluate(async data => {
    const v = document.createElement("video");
    v.src = URL.createObjectURL(new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))]));
    await new Promise((resolve,reject) => { v.onloadeddata = resolve; v.onerror = reject; });
    URL.revokeObjectURL(v.src);
    return v.videoWidth;
  }, bytes.toString("base64"))).toBeGreaterThan(0);
  await panel.getByRole("button",{name:"Grid",exact:true}).click();
  const layout = panel.getByLabel("Cameras per page");
  for (const count of [1,4,8,9,12,16]) {
    await layout.selectOption(String(count));
    await expect(panel.locator(".live-grid hik-assistant-camera")).toHaveCount(Math.min(count,4));
    expect(await panel.locator(".live-grid").evaluate(el => getComputedStyle(el).gridTemplateColumns.split(" ").length))
      .toBe(count === 8 && info.project.name === "mobile" ? 2 : Math.ceil(Math.sqrt(count === 8 ? 16 : count)));
  }
});

test("notification filters isolate playback cameras and query the selected day", async ({page}) => {
  await configureFixture(page);
  const queries = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const request = route.request().postDataJSON();
    if (request.action === "devices") {
      const response = await route.fetch();
      const data = await response.json();
      data.devices[0].cameras[0].permissions = ["live"];
      return route.fulfill({response, json:data});
    }
    if (request.action === "events") {
      expect(request.channel).not.toBe(1);
      if (route.request().headers()["x-hik-prefetch"]) return route.continue();
      queries.push(request);
      if (request.channel === 2) {
        const response = await route.fetch();
        const data = await response.json();
        data.result[0].type = "VMD";
        return route.fulfill({response,json:data});
      }
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await expect(panel.locator(".camera-tile")).toHaveCount(4);
  await panel.getByRole("button",{name:"Notifications",exact:true}).click();
  const area = panel.locator(".notifications");
  await expect(area.locator(".viewer-event")).toHaveCount(3);
  expect(queries.some(q => q.channel === 1)).toBe(false);
  await area.getByLabel("Event type").selectOption("Motion detection");
  await expect(area.locator(".viewer-event:visible")).toHaveCount(1);
  expect(queries).toHaveLength(3);
  await area.getByLabel("Notification camera", {exact:true}).selectOption({index:1});
  await expect(area.locator(".viewer-event")).toHaveCount(1);
  await area.getByLabel("Event date").fill("2025-01-02");
  await expect.poll(() => queries.at(-1).start).toBe(await page.evaluate(() => new Date("2025-01-02T00:00:00").toISOString()));
  expect(queries.at(-1).channel).toBe(2);
  await area.getByRole("button",{name:"Last hour"}).click();
  await expect.poll(() => Date.parse(queries.at(-1).end)-Date.parse(queries.at(-1).start)).toBe(3600000);
});

test("recorder layouts and camera notifications open playback", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await capture(page, "connect-home", info.project.name);
  await panel.getByRole("button", {name:"Show camera list"}).click();
  await expect(panel.locator(".list-mode .camera-tile")).toHaveCount(4);
  const toggle = panel.getByRole("button", {name:/Cameras on /});
  await toggle.click();
  await expect(panel.locator(".camera-grid")).toBeHidden();
  await toggle.click();
  await panel.getByRole("button", {name:"Show camera grid"}).click();
  await panel.getByRole("button", {name:"Notifications",exact:true}).click();
  const events = panel.locator(".notifications .viewer-event");
  await expect(events).toHaveCount(4);
  await capture(page, "connect-notifications", info.project.name);
  await events.first().getByRole("button").click();
  await expect(panel.locator(".viewer")).toBeVisible();
  await expect(panel.locator(".notifications")).toBeHidden();
  await expect(panel.locator(".toolbar").getByRole("button", {name:"Live view"})).toBeVisible();
  await panel.getByRole("button", {name:"Cameras",exact:true}).click();
  await panel.getByRole("button", {name:"View North entrance live"}).click();
  await expect(panel.locator(".viewer-event").first()).toBeVisible();
  await expect(panel.locator(".stage video")).toBeVisible();
  await expect.poll(() => panel.locator(".stage video").evaluate(v => v.readyState)).toBeGreaterThan(1);
  await capture(page, "connect-viewer", info.project.name);
  const keys = panel.locator(".toolbar .transport-key:visible");
  await expect(keys).toHaveCount(5);
  expect(await keys.evaluateAll(items => new Set(items.map(item => item.offsetTop)).size)).toBe(1);
  if (info.project.name === "mobile") {
    const stage = await panel.locator(".stage").boundingBox();
    const touch = await page.context().newCDPSession(page);
    const y = stage.y + stage.height / 2;
    for (const [type,x] of [["touchStart",270],["touchMove",180],["touchMove",90],["touchEnd",0]])
      await touch.send("Input.dispatchTouchEvent", {type, touchPoints:x ? [{x,y}] : []});
    await expect(panel.locator(".viewer-head h2")).toHaveText("Courtyard");
  }
  await panel.locator(".toolbar").getByRole("button", {name:"Playback",exact:true}).click();
  await expect(panel.locator(".timeline button").first()).toBeVisible();
  if (info.project.name === "mobile") {
    const bar = await panel.locator(".timeline").boundingBox();
    const marker = await panel.locator(".timeline button").first().boundingBox();
    expect(marker.y + marker.height).toBeLessThanOrEqual(bar.y + bar.height);
    const controls = await panel.locator(".timeline-actions").boundingBox();
    const nav = await panel.locator(".bottom-nav").boundingBox();
    expect(controls.y + controls.height).toBeLessThanOrEqual(nav.y);
  }
  await capture(page, "connect-review", info.project.name);
});

test("current viewers updates when Settings opens without loading policy", async ({page}, info) => {
  await configureFixture(page);
  let polls = 0;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "active_viewers") return route.continue();
    polls++;
    return route.fulfill({json:{active:[{user:polls === 1 ? "Alex" : "Sam", camera_name:"North entrance", kind:"live",
      playing:true, started:"2026-12-21T12:00:00Z", viewing:"Live monitoring"}],
      searches:polls === 1 ? [{user:"Sam", permission:"acuseek", camera_names:["Gate"], detail:"Person"}] : []}});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await expect(page.getByText(/Alex · North entrance · Playing/)).toBeVisible();
  await expect(page.getByText("Sam · acuseek · Gate · Person")).toBeVisible();
  await expect(page.getByRole("status").filter({hasText:/Updated/})).toBeVisible();
  expect(polls).toBeGreaterThan(0);
  if (info.project.name === "desktop") {
    await expect(page.getByText(/Sam · North entrance · Playing/)).toBeVisible({timeout:15000});
    await page.getByRole("button", {name:"Cameras", exact:true}).click();
    await expect(page.getByText(/Sam · North entrance · Playing/)).toBeHidden();
  }
});

test("recorder access enforcement explains and saves the change", async ({page}, info) => {
  await configureFixture(page);
  const changes = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "set_camera_access") {
      changes.push(body);
      return route.fulfill({json:{ok:true}});
    }
    if (body?.action !== "settings") return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    data.recorders = [{id:"recorder", name:"Test recorder", panel_only:false}];
    return route.fulfill({response, json:data});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Load settings and activity"}).click();
  const restrict = page.getByRole("button", {name:"Restrict to Hik Assistant"});
  await expect(restrict).toBeVisible();
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.locator(".camera-access").evaluate(el => el.scrollIntoView({block:"center"}));
    await page.locator(".camera-access").screenshot({
      path:path.join("docs/ui/screenshots", `ha-camera-access-${info.project.name}.png`)
    });
  }
  page.once("dialog", async dialog => {
    expect(dialog.message()).toContain("Existing standard cards may stop working");
    await dialog.accept();
  });
  await restrict.click();
  await expect(page.getByRole("button", {name:"Restore standard entities"})).toBeVisible();
  expect(changes).toHaveLength(1);
  expect(changes[0]).toMatchObject({recorder:"recorder", panel_only:true});
});

test("access policy enforcement confirms affected recorders", async ({page}) => {
  await configureFixture(page);
  let saved;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "save_policy") {
      saved = body;
      return route.fulfill({json:{ok:true}});
    }
    if (body?.action !== "settings") return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    data.recorders = [{id:"recorder", name:"Test recorder", panel_only:false}];
    return route.fulfill({response, json:data});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Load settings and activity"}).click();
  await page.getByLabel("Enforce Hik Assistant access on all recorders").check();
  page.once("dialog", async dialog => {
    expect(dialog.message()).toContain("Test recorder");
    await dialog.accept();
  });
  await page.getByRole("button", {name:"Save access policy"}).click();
  await expect.poll(() => saved?.restrict_recorders).toEqual(["recorder"]);
  expect(saved.policy.enforce_panel_only).toBe(true);
});

test("onsite policy saves proxy exclusions", async ({page}, info) => {
  await configureFixture(page);
  let saved;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "save_policy") {
      saved = body.policy;
      return route.fulfill({json:{ok:true}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Settings", exact:true}).click();
  await page.getByRole("button", {name:"Load settings and activity"}).click();
  await page.getByLabel("Local networks (CIDR, comma separated)").fill("192.168.1.0/24");
  await page.getByLabel("Proxy networks excluded from onsite access (CIDR)").fill("192.168.1.10/32, 192.168.1.11/32");
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.locator(".proxy-policy-field").screenshot({
      path:path.join("docs/ui/screenshots", `ha-proxy-settings-${info.project.name}.png`)
    });
  }
  await page.getByRole("button", {name:"Save access policy"}).click();
  await expect.poll(() => saved?.proxy_networks).toEqual(["192.168.1.10/32", "192.168.1.11/32"]);
  expect(saved.local_networks).toEqual(["192.168.1.0/24"]);
});

test("bottom navigation stays visible and opens Overview in viewing mode", async ({page}, info) => {
  await openPanel(page);
  await capture(page, "ha-bottom-nav", info.project.name);
  const nav = page.getByRole("navigation", {name:"Hik Assistant navigation"});
  const bounds = await nav.boundingBox();
  const viewport = page.viewportSize();
  expect(Math.abs(bounds.y + bounds.height - viewport.height)).toBeLessThanOrEqual(2);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  const after = await nav.boundingBox();
  expect(Math.abs(after.y - bounds.y)).toBeLessThanOrEqual(2);
  await expect(nav.getByRole("button")).toHaveText(["Cameras","Smart Search","Settings","Home"]);
  const overview = await page.locator("hik-assistant-panel").evaluate(panel =>
    panel._hass.panels.lovelace ? "/lovelace" : "/home");
  await nav.getByRole("button",{name:"Home",exact:true}).click();
  await expect(page.locator("hik-assistant-panel")).toBeHidden();
  await expect.poll(() => new URL(page.url()).pathname.split("/")[1]).toBe(overview.slice(1));
  expect(new URL(page.url()).searchParams.has("edit")).toBe(false);
});

test("camera workspace and navigation", async ({page}, info) => {
  const errors = [];
  page.on("pageerror", e => {
    // Home Assistant can supersede a browser View Transition during navigation.
    if (e.name === "AbortError" && /Transition was skipped|New ViewTransition started/i.test(e.message)) return;
    // The HA frontend theme mixin can run before get_config on a fresh fixture.
    // Keep checking all other errors, including errors from our panel.
    if (e.name === "TypeError" && /Cannot read properties of null \(reading 'recovery_mode'\)/.test(e.message)
        && /_applyTheme/.test(e.stack || "") && /\/frontend_latest\//.test(e.stack || "")) return;
    errors.push(String(e));
  });
  await openPanel(page);
  await expect(page.locator(".camera-tile")).toHaveCount(4);
  await expect(page.getByRole("button",{name:"Cameras",exact:true})).toHaveAttribute("aria-pressed","true");
  await capture(page, "ha-cameras", info.project.name);
  await page.getByRole("button",{name:"Smart Search",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Smart Search"})).toBeVisible();
  await page.getByRole("button",{name:"AcuSeek",exact:true}).click();
  await expect(page.getByText("AcuSeek description")).toBeVisible();
  await capture(page, "ha-search", info.project.name);
  await page.getByRole("button",{name:"Settings",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Access and activity"})).toBeVisible();
  await capture(page, "ha-settings", info.project.name);
  await page.getByRole("button",{name:"Cameras",exact:true}).click();
  await expect(page.locator(".camera-tile")).toHaveCount(4);
  expect(errors).toEqual([]);
});

test("playback users can review event history without AcuSearch", async ({page}) => {
  await configureFixture(page);
  const actions = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const action = route.request().postDataJSON()?.action;
    actions.push(action);
    if (action !== "devices") return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    for (const device of data.devices) for (const camera of device.cameras)
      camera.permissions = camera.permissions.filter(p => p !== "acusearch");
    await route.fulfill({response, json:data});
  });
  await page.goto("/hik-assistant");
  await expect(page.locator(".camera-tile img[src]").first()).toBeVisible({timeout:30000});
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await expect.poll(() => actions.includes("viewer_events")).toBe(true);
  await expect(page.locator(".viewer-event").first()).toBeVisible();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  await expect(page.getByRole("group", {name:/Recording timeline/})).toBeVisible();
});

test("live view, playback timeline and camera switching", async ({page}, info) => {
  const seeks = [];
  page.on("request", request => {
    if (request.url().endsWith("/api/hik_assistant/explorer")) {
      const body = request.postDataJSON();
      if (body?.action === "play") seeks.push(body);
    }
  });
  await openPanel(page);
  await page.getByRole("button",{name:"View North entrance live"}).click();
  await expect(page.locator(".viewer")).toBeVisible();
  await expect.poll(() => page.locator(".stage video").evaluate(v => v.readyState), {timeout:30000}).toBeGreaterThan(1);
  await capture(page, "ha-live", info.project.name);
  await page.locator(".toolbar").getByRole("button",{name:"Playback",exact:true}).click();
  const timeline = page.getByRole("group",{name:/Recording timeline/});
  await expect(timeline).toBeVisible();
  await expect(page.getByRole("button",{name:"Play selected time"})).toHaveCount(0);
  await expect(page.locator(".timeline .playhead")).toHaveCSS("left", /.+/);
  await expect(page.locator(".toolbar").getByRole("button",{name:"PTZ"})).toBeHidden();
  await expect(page.locator(".timeline button")).toHaveCount(4);
  await capture(page, "ha-playback", info.project.name);
  await timeline.focus();
  for (let i=0; i<5; i++) await page.keyboard.press("ArrowRight");
  await page.keyboard.press("+");
  await page.keyboard.press("-");
  await timeline.evaluate(el => el.scrollIntoView({block:"center"}));
  const box = await timeline.boundingBox();
  const previousSeeks = seeks.length;
  if (info.project.name === "mobile") {
    const cdp = await page.context().newCDPSession(page);
    const x = box.x + box.width * .3, y = box.y + 20;
    await cdp.send("Input.dispatchTouchEvent", {type:"touchStart",touchPoints:[{x,y}]});
    await cdp.send("Input.dispatchTouchEvent", {type:"touchMove",touchPoints:[{x:x+box.width*.3,y}]});
    await cdp.send("Input.dispatchTouchEvent", {type:"touchEnd",touchPoints:[]});
    await cdp.detach();
  } else {
    await page.mouse.move(box.x + box.width * .3, box.y + 20);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * .6, box.y + 20, {steps:8});
    await page.mouse.up();
  }
  await expect.poll(() => seeks.length).toBeGreaterThan(previousSeeks);
  if (info.project.name === "mobile") {
    const panel = page.locator("hik-assistant-panel");
    const before = await panel.evaluate(p => p.timelineWindow);
    const cdp = await page.context().newCDPSession(page);
    const x = box.x + box.width * .5, y = box.y + 20;
    await cdp.send("Input.dispatchTouchEvent", {type:"touchStart",touchPoints:[{x:x-20,y,id:1},{x:x+20,y,id:2}]});
    await cdp.send("Input.dispatchTouchEvent", {type:"touchMove",touchPoints:[{x:x-45,y,id:1},{x:x+45,y,id:2}]});
    await cdp.send("Input.dispatchTouchEvent", {type:"touchEnd",touchPoints:[]});
    await cdp.detach();
    await expect.poll(() => panel.evaluate(p => p.timelineWindow)).toBeLessThan(before);
    const verticalBefore = await panel.evaluate(p => p.timelineWindow);
    const vertical = await page.context().newCDPSession(page);
    const vx = box.x + box.width * .2, vy = box.y + 8;
    await vertical.send("Input.dispatchTouchEvent", {type:"touchStart",touchPoints:[{x:vx,y:vy,id:1},{x:vx,y:vy+15,id:2}]});
    await vertical.send("Input.dispatchTouchEvent", {type:"touchMove",touchPoints:[{x:vx,y:vy,id:1},{x:vx,y:vy+45,id:2}]});
    await vertical.send("Input.dispatchTouchEvent", {type:"touchEnd",touchPoints:[]});
    await vertical.detach();
    await expect.poll(() => panel.evaluate(p => p.timelineWindow)).toBeLessThan(verticalBefore);
  }
  await expect(page.locator(".ptz-panel")).toBeHidden();
  await expect.poll(() => page.locator("hik-assistant-panel").evaluate(p => p.viewerKind)).toBe("playback");
  await expect(page.locator(".toolbar").getByRole("button",{name:"PTZ"})).toBeHidden();
  await page.getByRole("button",{name:"Cameras",exact:true}).click();
  await page.getByRole("button",{name:"View Courtyard live"}).click();
  await expect(page.locator(".viewer-head h2")).toHaveText("Courtyard");
});

test("playback controls share one row and toggle playback", async ({page}, info) => {
  if (info.project.name === "mobile") await page.setViewportSize({width:320,height:700});
  await openPanel(page);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  const actions = page.locator(".timeline-actions");
  await expect(actions).toBeVisible();
  const controls = actions.getByRole("button");
  await expect(controls).toHaveCount(4);
  const boxes = await Promise.all(Array.from({length:4}, (_, i) => controls.nth(i).boundingBox()));
  expect(Math.max(...boxes.map(b => b.y)) - Math.min(...boxes.map(b => b.y))).toBeLessThanOrEqual(1);
  await expect(actions.getByRole("button", {name:"Back 10 seconds"})).toBeVisible();
  await expect(actions.getByRole("button", {name:"Forward 10 seconds"})).toBeVisible();
  await expect(actions.getByRole("button", {name:"Playback speed 1×"})).toBeVisible();
  await actions.getByRole("button", {name:"Play", exact:true}).click();
  await expect(actions.getByRole("button", {name:"Pause", exact:true})).toBeVisible({timeout:30000});
  await actions.getByRole("button", {name:"Pause", exact:true}).click();
  await expect(actions.getByRole("button", {name:"Play", exact:true})).toBeVisible();
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.locator(".timeline-panel").screenshot({path:path.join("docs/ui/screenshots", `ha-playback-controls-${info.project.name}.png`)});
  }
  await actions.getByRole("button", {name:"Play", exact:true}).click();
  await expect(actions.getByRole("button", {name:"Pause", exact:true})).toBeVisible();
  await actions.getByRole("button", {name:"Playback speed 1×"}).click();
  await expect(actions.getByRole("button", {name:"Playback speed 2×"})).toBeVisible();
});

test("timeline renders recordings without waiting for event layers", async ({page}) => {
  await openPanel(page);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  const panel = page.locator("hik-assistant-panel");
  await expect.poll(() => panel.evaluate(p => p.timelineItems?.length || 0)).toBeGreaterThan(0);
  await panel.evaluate(p => {
    const api = p.api.bind(p);
    p.api = (action, data) => action === "access_events" ? new Promise(resolve => { p.releaseAccess = resolve; }) : api(action, data);
    p.pendingTimeline = p.loadTimeline();
  });
  await expect.poll(() => panel.evaluate(p => p.timelineItems?.length || 0)).toBeGreaterThan(0);
  await panel.evaluate(async p => { p.releaseAccess({result:[]}); await p.pendingTimeline; });
});

test("timeline adds recording pages without blocking the first track", async ({page}) => {
  await openPanel(page);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  const panel = page.locator("hik-assistant-panel");
  await panel.evaluate(p => {
    const api = p.api.bind(p);
    p.api = async (action, data) => {
      if (action !== "recordings") return api(action, data);
      if (data.page?.offset === 0) return {result:[{startTime:"2026-01-01T01:00:00Z", endTime:"2026-01-01T01:10:00Z"}],
        nextPage:{id:"00000000-0000-0000-0000-000000000001", offset:1}};
      return new Promise(resolve => { p.releaseRecording = () => resolve({result:[{
        startTime:"2026-01-01T02:00:00Z", endTime:"2026-01-01T02:10:00Z"}], nextPage:null}); });
    };
    void p.loadTimeline();
  });
  await expect.poll(() => panel.evaluate(p => p.timelineItems.length)).toBe(1);
  await expect(page.getByText("Loading more recordings…")).toBeVisible();
  await panel.evaluate(p => p.releaseRecording());
  await expect.poll(() => panel.evaluate(p => p.timelineItems.length)).toBe(2);
  await expect(page.getByText("Loading more recordings…")).toBeHidden();
});

test("playback continues at the next segment and releases abandoned sessions", async ({page}) => {
  await openPanel(page);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  const result = await page.locator("hik-assistant-panel").evaluate(async p => {
    p.token = "current";
    p.viewerKind = "playback";
    p.timelinePanel.hidden = false;
    const calls = [];
    p.api = async (action, data) => {
      calls.push({action, data});
      if (action === "play") return {token:"next"};
      return {};
    };
    p.watch = async stream => calls.push({action:"watch", token:stream.token});
    const end = "2020-01-01T01:00:00.000Z";
    await p.continuePlayback("current", end);
    p.api = async (action, data) => {
      calls.push({action, data});
      if (action === "play") { p.token = "new-user-seek"; return {token:"abandoned"}; }
      return {};
    };
    await p.continuePlayback("current", end);
    p.token = "new-current";
    await p.continuePlayback("new-current", end);
    return calls;
  });
  expect(result[0].action).toBe("play");
  expect(result[0].data.eventTime).toBe("2020-01-01T01:00:00.000Z");
  expect(result[1]).toEqual({action:"watch", token:"next"});
  expect(result[3]).toEqual({action:"watch_end", data:{token:"abandoned"}});
});

test("timeline indexes only events in the visible time range", async ({page}) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  const result = await panel.evaluate(p => {
    p.timelineEvents = Array.from({length:10000}, (_, i) => ({time:new Date(i * 1000).toISOString()}));
    return p.visibleTimelineEvents(5000000, 5003000).map(item => item.time);
  });
  expect(result).toEqual([5000000, 5001000, 5002000]);
});

test("timeline stays centered while dragging in either direction", async ({page}, info) => {
  await openPanel(page);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button", {name:"Playback", exact:true}).click();
  const timeline = page.getByRole("group", {name:/Recording timeline/});
  await expect(timeline).toBeVisible();
  const panel = page.locator("hik-assistant-panel");
  await expect.poll(() => panel.evaluate(p => p.timelineItems?.length || 0)).toBeGreaterThan(0);
  await panel.evaluate(p => {
    p.cancelTimelineSeek(); p.video.pause(); p.video.ontimeupdate = null;
    p.timelineWindow = 3600; p.timelineSlider.value = 43200; p.renderTimeline();
    p.testHead = p.timelineHead; p.testSeeks = [];
    p.playTimeline = async () => { p.testSeeks.push(Number(p.timelineSlider.value)); };
  });
  await timeline.evaluate(el => el.scrollIntoView({block:"center"}));
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.locator(".timeline-panel").screenshot({path:path.join("docs/ui/screenshots", `ha-centered-timeline-${info.project.name}.png`)});
    await timeline.evaluate(el => el.scrollIntoView({block:"center"}));
  }
  const box = await timeline.boundingBox();
  const workspace = await panel.boundingBox();
  expect(Math.abs(box.x + box.width / 2 - workspace.x - workspace.width / 2)).toBeLessThanOrEqual(2);
  const head = page.locator(".timeline .playhead");
  const center = async () => {
    const h = await head.boundingBox();
    expect(Math.abs(h.x + h.width / 2 - box.x - box.width / 2)).toBeLessThanOrEqual(1);
    expect(await panel.evaluate(p => p.timelineHead === p.testHead)).toBe(true);
  };
  const x = box.x + box.width / 2, y = box.y + 45;
  const cdp = info.project.name === "mobile" ? await page.context().newCDPSession(page) : null;
  const touch = (type, px) => cdp.send("Input.dispatchTouchEvent", {
    type, touchPoints:type === "touchEnd" ? [] : [{x:px,y}]
  });
  if (cdp) await touch("touchStart", x);
  else { await page.mouse.move(x,y); await page.mouse.down(); }
  if (cdp) await touch("touchMove", x + box.width * .2);
  else await page.mouse.move(x + box.width * .2,y, {steps:5});
  await center();
  await expect.poll(() => panel.evaluate(p => Number(p.timelineSlider.value))).toBeLessThan(43200);
  if (cdp) await touch("touchMove", x - box.width * .2);
  else await page.mouse.move(x - box.width * .2,y, {steps:5});
  await center();
  await expect.poll(() => panel.evaluate(p => Number(p.timelineSlider.value))).toBeGreaterThan(43200);
  await page.waitForTimeout(350);
  expect(await panel.evaluate(p => p.testSeeks.length)).toBe(0);
  if (cdp) { await touch("touchEnd", x); await cdp.detach(); }
  else await page.mouse.up();
  await expect.poll(() => panel.evaluate(p => p.testSeeks.length)).toBe(1);
  await center();
  const committed = await panel.evaluate(p => Number(p.timelineSlider.value));
  await timeline.evaluate(el => el.addEventListener("pointerdown", e => { el.testPointerId = e.pointerId; }, {once:true}));
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + box.width * .15, y, {steps:5});
  await timeline.evaluate(el => el.dispatchEvent(new PointerEvent("pointercancel", {pointerId:el.testPointerId})));
  await page.mouse.up();
  await expect.poll(() => panel.evaluate(p => Number(p.timelineSlider.value))).toBe(committed);
  await page.waitForTimeout(350);
  expect(await panel.evaluate(p => p.testSeeks.length)).toBe(1);
  await center();
});

test("dashboard card display options preserve simultaneous live streams", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await panel.evaluate(async p => {
    await import("/hik-assistant-static/camera-card.js");
    const host = document.createElement("section");
    host.id = "card-check";
    host.style.cssText = "position:fixed;inset:0;z-index:999;background:var(--primary-background-color);padding:16px;overflow:auto";
    const pair = document.createElement("div");
    pair.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:8px;max-width:720px;margin:auto";
    host.append(pair);
    document.body.append(host);
    for (const channel of [1,2]) {
      const card = document.createElement("hik-assistant-camera");
      card.hass = p._hass;
      card.setConfig({entry:"recorder",channel,name:"Test recorder · Camera "+channel});
      pair.append(card);
    }
    const card = pair.firstElementChild;
    const editor = card.constructor.getConfigElement();
    editor.style.cssText = "display:block;max-width:480px;margin:16px auto";
    editor.setConfig(card.config);
    editor.hass = p._hass;
    editor.addEventListener("config-changed",e => card.setConfig(e.detail.config));
    host.append(editor);
  });
  const host = page.locator("#card-check");
  const cards = host.locator("hik-assistant-camera");
  await expect.poll(() => cards.evaluateAll(cs=>cs.filter(c=>c.video.currentTime>0).length),{timeout:20000}).toBe(2);
  await cards.first().evaluate(c=>{ c.originalPlayer = c.hls; });
  await expect.poll(() => cards.evaluateAll(cs => cs.every(c =>
    c.hasPlayed && !c.video.hidden && typeof c.cancelVideoGesture === "function"))).toBe(true);
  const frame = cards.first().locator(".frame");
  await frame.click({trial:true});
  await pinchVideo(page, frame, .1, .23);
  await expect(frame).toHaveClass(/zoomed/);
  await panZoomed(page,frame);
  await expect(cards.last().locator(".frame")).not.toHaveClass(/zoomed/);
  await pinchVideo(page, frame, .25, .08);
  await expect(frame).not.toHaveClass(/zoomed/);
  await host.getByLabel("Card title").fill("Front door");
  await host.getByLabel("Card title").press("Tab");
  await expect(cards.first().locator(".caption")).toHaveText("Front door");
  await host.getByLabel("Show HLS delay estimate").uncheck();
  await expect(cards.first().locator(".transport")).toHaveText("● HLS");
  await host.getByLabel("Show title").uncheck();
  await host.getByLabel("Show stream badge").uncheck();
  await expect(cards.first().locator(".caption")).toBeHidden();
  await expect(cards.first().locator(".transport")).toBeHidden();
  await expect(cards.first().getByRole("button")).toHaveAccessibleName("Open live view for Front door");
  await expect(cards.last().locator(".caption")).toBeVisible();
  expect(await cards.first().evaluate(c=>!!c.hls && c.originalPlayer===c.hls && !c.video.paused)).toBe(true);
  await capture(page, "card-display", info.project.name);
});

test("multi-camera layout and selection", async ({page}, info) => {
  await openPanel(page);
  await page.getByRole("button",{name:"Live grid"}).click();
  await expect(page.locator(".live-grid hik-assistant-camera")).toHaveCount(4);
  await expect.poll(() => page.locator(".live-grid hik-assistant-camera").evaluateAll(
    cards => cards.filter(c => c.shadowRoot?.querySelector("video")?.readyState > 1).length
  ), {timeout:30000}).toBeGreaterThanOrEqual(2);
  const tiles = page.locator(".live-grid hik-assistant-camera");
  const frame = tiles.nth(1).locator(".frame");
  await frame.scrollIntoViewIfNeeded();
  await pinchVideo(page, frame, .1, .2);
  await expect(frame).toHaveClass(/zoomed/);
  await panZoomed(page,frame);
  await expect(tiles.first().locator(".frame")).not.toHaveClass(/zoomed/);
  await frame.click();
  await expect(frame).not.toHaveClass(/zoomed/);
  await page.locator(".live-grid hik-assistant-camera").evaluateAll(cards => {
    cards.forEach(card => { card.retainedPlayerTest = true; });
  });
  await page.getByLabel("Cameras per page").selectOption("8");
  expect(await page.locator(".live-grid hik-assistant-camera").evaluateAll(
    cards => cards.every(card => card.retainedPlayerTest))).toBe(true);
  await expect.poll(() => page.locator(".live-grid hik-assistant-camera").evaluateAll(
    cards => cards.filter(c => c.shadowRoot?.querySelector("video")?.readyState > 1).length
  ), {timeout:30000}).toBeGreaterThanOrEqual(2);
  await page.locator(".live-grid hik-assistant-camera").nth(1).getByRole("button").click();
  await expect(page.locator(".split-actions")).toContainText("Courtyard");
  await capture(page, "ha-grid", info.project.name);
  await page.getByRole("button",{name:"Cameras",exact:true}).click();
  await expect(page.locator(".camera-tile")).toHaveCount(4);
});

test("buffered playback scrubs without restarting the recorder", async ({page}) => {
  const plays = [];
  const audits = [];
  page.on("request", request => {
    if (!request.url().endsWith("/api/hik_assistant/explorer")) return;
    const body = request.postDataJSON();
    if (body?.action === "play") plays.push(request);
    if (body?.action === "watch_seek") audits.push(body);
  });
  await openPanel(page);
  await page.getByRole("button",{name:"View North entrance live"}).click();
  await page.locator(".toolbar").getByRole("button",{name:"Playback",exact:true}).click();
  const panel = page.locator("hik-assistant-panel");
  await expect.poll(() => panel.evaluate(p => p.timelineItems?.length || 0)).toBeGreaterThan(0);
  await panel.evaluate(p => { p.timelineSlider.value = "2"; p.shiftTimeline(0); });
  await expect.poll(() => panel.evaluate(p => p.viewerKind === "playback" && p.playbackBufferToken === p.token && !!p.token),
    {timeout:30000}).toBe(true);
  await expect.poll(() => panel.evaluate(p => p.video?.buffered.length ?
    p.video.buffered.end(p.video.buffered.length - 1) : 0), {timeout:30000}).toBeGreaterThan(5);
  const before = plays.length;
  await panel.evaluate(p => { p.timelineSlider.value = "3"; p.shiftTimeline(0); });
  await expect.poll(() => panel.evaluate(p => p.video.currentTime), {timeout:10000}).toBeGreaterThanOrEqual(3);
  expect(plays.length).toBe(before);
  expect(audits).toHaveLength(1);
  expect(audits[0].token).toBeTruthy();
  expect(Number.isFinite(Date.parse(audits[0].time))).toBe(true);
});

test("stream failure is visible and navigation recovers", async ({page}) => {
  await openPanel(page);
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (["native_live", "live"].includes(body?.action))
      return route.fulfill({status:503, json:{error:"Synthetic stream unavailable"}});
    return route.fallback();
  });
  await page.getByRole("button",{name:"View North entrance live"}).click();
  await expect(page.locator(".stage .badge")).toHaveText(/unavailable/i);
  await expect(page.getByRole("status")).toContainText(/unavailable/i);
  await page.getByRole("button",{name:"Cameras",exact:true}).click();
  await expect(page.locator(".camera-tile")).toHaveCount(4);
});

test("AcuSeek applies recorder input limits", async ({page}) => {
  await configureFixture(page);
  await page.route("**/api/hik_assistant/explorer", async route => {
    if (route.request().postDataJSON()?.action === "seek_limits")
      return route.fulfill({json:{maxChannels:2, maxText:40}});
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await expect(page.getByText("All 4 cameras selected · 2 batches")).toBeVisible();
  await expect(page.getByLabel("AcuSeek description")).toHaveAttribute("maxlength", "40");
  const batches = [];
  await page.route("**/api/hik_assistant/explorer", route => {
    const body = route.request().postDataJSON();
    if (body.action === "seek") {
      batches.push(body.channels);
      return route.fulfill({json:{token:"batch"}});
    }
    if (body.action === "search_poll") return route.fulfill({json:{status:"complete",
      result:{matchResults:[{channelID:batches.at(-1)[0],time:"2026-01-01T12:00:00Z"}]}}});
    return route.continue();
  });
  await page.getByLabel("AcuSeek description").fill("vehicle");
  await page.getByRole("button",{name:"Search by description"}).click();
  await expect(page.locator(".cards article")).toHaveCount(2);
  expect(batches).toEqual([[1,2],[3,4]]);
});

test("AcuSeek offers recorder languages and reloads localized examples", async ({page}) => {
  await configureFixture(page);
  const languages = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "seek_limits")
      return route.fulfill({json:{maxChannels:4, maxText:80, languages:["English", "French"]}});
    if (body?.action === "seek_examples") {
      languages.push(body.language);
      return route.fulfill({json:{examples:[{key:1, text:body.language === "French" ? "Personne en blanc" : "Person in White"}]}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  const language = page.getByLabel("AcuSeek language");
  await expect(language.locator('option[value="French"]')).toHaveCount(1);
  await language.selectOption("French");
  const examples = page.getByLabel("Recorder search examples");
  await expect(examples).toBeEnabled();
  await examples.selectOption("1");
  await expect(page.getByLabel("AcuSeek description")).toHaveValue("Personne en blanc");
  expect(languages).toContain("French");
});

test("intelligent camera selection respects search permissions", async ({page}) => {
  await openPanel(page);
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.locator("hik-assistant-panel").evaluate(panel => {
    const cameras = panel.devices.find(d => d.id === panel.entry.value).cameras;
    cameras[0].permissions = ["acuseek"];
    cameras[1].permissions = ["acusearch"];
  });
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await page.getByText("Filter cameras",{exact:true}).click();
  const picker = page.getByLabel("Intelligent search cameras");
  await expect(picker.locator("option")).toHaveCount(3);
  await expect(picker.locator("option").filter({hasText:"Courtyard"})).toHaveCount(0);
  await expect(page.getByText("All 3 cameras selected")).toBeVisible();
  await page.getByRole("button", {name:"Clear selection"}).click();
  await expect(page.getByText("0 of 3 cameras selected")).toBeVisible();
  await page.getByRole("button", {name:"Select all cameras"}).click();
  await expect(picker).toHaveValues(["1","3","4"]);
  await page.getByRole("button", {name:"AcuSearch", exact:true}).click();
  await expect(picker.locator("option").filter({hasText:"North entrance"})).toHaveCount(0);
  await expect(picker).toHaveValues(["2","3","4"]);
  const channels = await page.locator("hik-assistant-panel").evaluate(async p => {
    let searched;
    p.backgroundSearch = async (_,extra) => { searched = extra.channels; return {result:{}}; };
    p.imageToken = "synthetic";
    await p.search("search");
    return searched;
  });
  expect(channels).toEqual([2,3,4]);
  await expect(page.getByText("All 3 cameras selected")).toBeVisible();
});

test("intelligent search explains truncated results", async ({page}, info) => {
  await openPanel(page);
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"AcuSeek", exact:true}).click();
  await page.locator("hik-assistant-panel").evaluate(async panel => {
    panel.searchChannels.options[0].selected = true;
    panel.backgroundSearch = async () => ({result:{resultLimitReached:true, resultLimit:5000,
      matchResults:Array.from({length:65}, (_, i) => ({channelID:1, time:`2026-01-01T12:00:${String(i%60).padStart(2,"0")}Z`}))}});
    await panel.search("seek");
  });
  const notice = page.getByRole("status").filter({hasText:"Showing up to 5000 results"});
  await expect(notice).toBeVisible();
  await notice.scrollIntoViewIfNeeded();
  await capture(page, "ha-search-limit", info.project.name);
  await expect(page.getByText("Load more results (50 of 65)")).toBeVisible();
  await page.getByRole("button", {name:"Load more results (50 of 65)"}).click();
  await expect(page.getByRole("button", {name:/Load more results/})).toBeHidden();
  await expect(page.locator(".cards article")).toHaveCount(65);
});

test("ANPR explains when only channel history is available", async ({page}) => {
  await openPanel(page);
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByRole("button", {name:"ANPR", exact:true}).click();
  await page.route("**/api/hik_assistant/explorer", async route => {
    if (route.request().postDataJSON()?.action === "plates")
      return route.fulfill({json:{result:[], nextPage:null, warning:"Recorder index unavailable. Showing channel history only."}});
    return route.continue();
  });
  await page.getByText("Filter cameras",{exact:true}).click();
  await page.getByLabel("ANPR cameras").selectOption("1");
  await page.getByRole("button", {name:"Search plates", exact:true}).click();
  await expect(page.getByRole("status").filter({hasText:"Showing channel history only"})).toBeVisible();
  await expect(page.getByText("No plates found in this period.")).toHaveCount(0);
});

test("recorder plate list can be reviewed without writing", async ({page}, info) => {
  await configureFixture(page);
  const requests = [];
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "nvr_plate_list") {
      requests.push(body);
      return route.fulfill({json:body.offset ? {rows:[{plate:"TEST2",group:0}],total:101,nextOffset:null} :
        {rows:[{plate:"TEST1",group:1}],total:101,nextOffset:100}});
    }
    if (body?.action === "nvr_mark") throw new Error("Unexpected recorder write");
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByText("Recorder plate list", {exact:true}).click();
  await expect(page.getByRole("button", {name:"TEST1 · Allowlist"})).toBeVisible();
  if (process.env.CAPTURE_UI === "1" && info.project.name !== "tablet") {
    await page.getByText("Recorder plate list", {exact:true}).locator("..").screenshot({
      path:path.join("docs/ui/screenshots", `ha-plate-list-${info.project.name}.png`)
    });
  }
  await page.getByRole("button", {name:"Load more plates"}).click();
  await page.getByRole("button", {name:"TEST2 · Blocklist"}).click();
  await expect(page.getByLabel("Plate number")).toHaveValue("TEST2");
  await expect(page.getByLabel("Recorder plate group")).toHaveValue("0");
  expect(requests.map(r => r.offset)).toEqual([0,100]);
});

test("recorder plate list refreshes changed revisions without discarding unchanged pages", async ({page}) => {
  await configureFixture(page);
  let revision = "first", requests = 0;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action !== "nvr_plate_list") return route.continue();
    requests++;
    return route.fulfill({json:{scope:"recorder", revision, total:101,
      rows:body.offset ? [{plate:"SECOND", group:0}] :
        [{plate:revision === "first" ? "FIRST" : "UPDATED", group:1}],
      nextOffset:body.offset ? null : 100}});
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByText("Recorder plate list", {exact:true}).click();
  await expect(page.getByRole("button", {name:"FIRST · Allowlist"})).toBeVisible();
  await page.getByRole("button", {name:"Load more plates"}).click();
  await expect(page.getByRole("button", {name:"SECOND · Blocklist"})).toBeVisible();
  const panel = page.locator("hik-assistant-panel");
  await panel.evaluate(p => p.refreshRecorderPlateList());
  await expect(page.getByRole("button", {name:"SECOND · Blocklist"})).toBeVisible();
  revision = "second";
  await panel.evaluate(p => p.refreshRecorderPlateList());
  await expect(page.getByRole("button", {name:"UPDATED · Allowlist"})).toBeVisible();
  await expect(page.getByRole("button", {name:"SECOND · Blocklist"})).toBeHidden();
  expect(requests).toBe(4);
});

test("plate review and updates use the selected camera scope", async ({page}) => {
  await configureFixture(page);
  let update, review;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body?.action === "nvr_mark") {
      update = body;
      return route.fulfill({json:{ok:true}});
    }
    if (body?.action === "nvr_plate_list") {
      review = body;
      return route.fulfill({json:{rows:[], total:0, nextOffset:null, scope:body.scope}});
    }
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await page.getByRole("button", {name:"Smart Search", exact:true}).click();
  await page.getByText("Recorder plate list", {exact:true}).click();
  await page.getByLabel("Plate number").fill("TEST1");
  await page.getByLabel("Plate list scope").selectOption("channel");
  await expect.poll(() => review?.scope).toBe("channel");
  await expect(page.getByText("0 matching camera plates")).toBeVisible();
  page.once("dialog", async dialog => {
    expect(dialog.message()).toContain("selected camera");
    await dialog.accept();
  });
  await page.getByRole("button", {name:"Update NVR list"}).click();
  await expect.poll(() => update?.scope).toBe("channel");
});

test("dark theme and immersive controls", async ({page}, info) => {
  await page.emulateMedia({colorScheme:"dark"});
  await openPanel(page);
  await capture(page, "ha-dark-cameras", info.project.name);
  await page.getByRole("button",{name:"View North entrance live"}).click();
  await expect(page.locator(".stage video")).toBeVisible();
  await page.locator(".toolbar").getByRole("button",{name:"Rotate",exact:true}).click();
  await expect(page.locator(".viewer")).toHaveClass(/immersive/);
});

test("capture original interface", async ({page}, info) => {
  test.skip(process.env.CAPTURE_BASELINE !== "1", "Optional baseline capture");
  await openPanel(page, true);
  await capture(page, "ha-before", info.project.name);
});


test("continuous live opens fragmented video and falls back once on disconnect", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  const bytes = require("node:fs").readFileSync(path.join(__dirname,"generated/parts.mp4"));
  await panel.evaluate(async (p, encoded) => {
    const api = p.api.bind(p), hass = p._hass;
    p.pipeAttempts = [];
    p.pipeMoves = [];
    p.api = async (action, data, signal) => {
      if (action === "ptz") { p.pipeMoves.push([data.token,data.pan,data.tilt]); return {}; }
      if (action === "native_live") throw Error("No WebRTC");
      if (action === "live") {
        p.pipeAttempts.push(data.continuous);
        if (data.continuous) return {token:"pipe",quality:"sub",continuous:true,
          url:"/api/hik_assistant/stream/pipe/master_playlist.m3u8"};
      }
      return api(action, data, signal);
    };
    const original = hass.fetchWithAuth.bind(hass);
    hass.fetchWithAuth = (url, options) => {
      if (url !== "/api/hik_assistant/stream/pipe/live.mp4") return original(url, options);
      p.pipeSignal = options.signal;
      const data = Uint8Array.from(atob(encoded), c=>c.charCodeAt(0));
      return Promise.resolve(new Response(new ReadableStream({start(controller) {
        p.pipeController = controller;
        for (let i=0; i<data.length; i+=8192) controller.enqueue(data.slice(i,i+8192));
      }}), {headers:{"X-Hik-Join-Bytes":String(data.length),"Content-Type":'video/mp4; codecs="avc1.42c01e"'}}));
    };
    p.selectCamera(p.tiles[0].entry,p.tiles[0].channel);
    await p.liveView();
  }, bytes.toString("base64"));
  await expect.poll(()=>panel.evaluate(p=>p.video.currentTime>.1 && p.token==="pipe")).toBe(true);
  await expect.poll(()=>panel.evaluate(p=>p.video.buffered.end(0)-p.video.currentTime)).toBeLessThan(.5);
  await panel.locator(".toolbar").getByRole("button",{name:"PTZ",exact:true}).click();
  const pad = panel.locator(".ptz-pad");
  await pad.press("ArrowRight");
  const moves = await panel.evaluate(p=>p.pipeMoves);
  expect(moves[0]).toEqual(["pipe",expect.any(Number),0]);
  expect(moves[0][1]).toBeGreaterThan(0);
  expect(moves.at(-1)).toEqual(["pipe",0,0]);
  if (process.env.CAPTURE_PIPE) await panel.locator(".stage").screenshot({path:"docs/ui/screenshots/pipe-"+info.project.name+".png"});
  await panel.evaluate(p=>p.pipeController.close());
  await expect.poll(()=>panel.evaluate(p=>p.pipeAttempts)).toEqual([true,false]);
  await expect.poll(()=>panel.evaluate(p=>p.pipeSignal.aborted && p.token==="synthetic-live" && p.video.currentTime>.1)).toBe(true);
  await panel.evaluate(p=>p.endWatch());
});

test("restricted cameras skip native live and recordings use authenticated continuous MP4", async ({page}) => {
  await configureFixture(page);
  let native = 0, direct = false, auth = false;
  await page.route("**/api/hik_assistant/explorer", async route => {
    const body = route.request().postDataJSON();
    if (body.action === "devices") {
      const response = await route.fetch();
      const data = await response.json();
      data.devices[0].panelOnly = true;
      return route.fulfill({response,json:data});
    }
    if (body.action === "native_live") native++;
    if (body.action === "play") {
      direct = body.continuous;
      return route.fulfill({json:{url:"/api/hik_assistant/stream/direct/master_playlist.m3u8",
        token:"direct",continuous:true,playbackStart:body.eventTime}});
    }
    return route.continue();
  });
  await page.route("**/api/hik_assistant/stream/direct/live.mp4",async route=>{
    auth = !!(await route.request().headerValue("authorization"));
    await route.fulfill({body:require("node:fs").readFileSync(path.join(__dirname,"generated/parts.mp4")),
      headers:{"Content-Type":'video/mp4; codecs="avc1.42c01e"'}});
  });
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"View North entrance live"}).click();
  await expect.poll(()=>panel.evaluate(p=>p.video.currentTime)).toBeGreaterThan(0);
  expect(native).toBe(0);
  await panel.locator(".viewer-event button").first().click();
  await expect.poll(()=>panel.evaluate(p=>p.playbackBufferToken==="direct" && p.video.currentTime>0)).toBe(true);
  expect(direct).toBe(true);
  expect(auth).toBe(true);
});

test("visible camera grid prepares SD, priority HD and event recording indexes", async ({page}) => {
  await configureFixture(page);
  const feeds = [], recording = [];
  await page.route("**/api/hik_assistant/explorer",async route=>{
    const body = route.request().postDataJSON();
    if (body.action==="devices") {
      const response = await route.fetch();
      const data = await response.json();
      data.devices[0].sharedVideo = true;
      data.devices[0].cameras[0].name = "Test PTZ";
      return route.fulfill({response,json:data});
    }
    if (body.action==="prepare_live") {
      feeds.push([body.channel,body.quality]);
      return route.fulfill({json:{prepared:true}});
    }
    if (body.action==="events" && body.channel===1) {
      return route.fulfill({json:{result:[{time:new Date().toISOString(),accessEventId:"test",type:"access"}]}});
    }
    if (body.action==="recordings") recording.push(body.channel);
    return route.continue();
  });
  await page.goto("/hik-assistant");
  await expect.poll(()=>feeds).toEqual(expect.arrayContaining([[1,"main"],[1,"sub"]]));
  await expect.poll(()=>recording).toContain(1);
  expect(feeds.length).toBeLessThanOrEqual(7);
  expect(feeds.filter(([,q])=>q==="main")).toEqual([[1,"main"]]);
  expect(new Set(feeds.map(row=>row.join("/"))).size).toBe(feeds.length);
});

test("visible camera grid staggers seven SD feeds and cancels pending work", async ({page}) => {
  await configureFixture(page);
  await page.goto("/hik-assistant");
  const panel = page.locator("hik-assistant-panel");
  await expect(panel.locator(".camera-tile").first()).toBeVisible();
  await panel.evaluate(p=>{
    p.stopEventWarmup();
    const first = p.tiles[0];
    p.tiles = Array.from({length:9},(_,i)=>({...first,shared:true,nearViewport:true,channel:i+1}));
    p.sampleFeeds = [];
    p.prepareFeed = (_,ch,quality)=>p.sampleFeeds.push([ch,quality,performance.now()]);
    p.scheduleVideoWarmup();
  });
  await expect.poll(()=>panel.evaluate(p=>p.sampleFeeds.length)).toBe(7);
  const rows = await panel.evaluate(p=>p.sampleFeeds);
  expect(rows.map(([ch,q])=>[ch,q])).toEqual(Array.from({length:7},(_,i)=>[i+1,"sub"]));
  expect(rows[6][2]-rows[0][2]).toBeGreaterThan(1100);
  await panel.evaluate(p=>{
    p.stopEventWarmup();
    p.sampleFeeds = [];
    p.scheduleVideoWarmup();
    p.grid.hidden = true;
  });
  await page.waitForTimeout(500);
  expect(await panel.evaluate(p=>p.sampleFeeds.length)).toBe(0);
});

test("Fast HD is opt-in and hands the prepared video to the viewer without reopening it", async ({page}) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await panel.getByRole("button",{name:"Settings",exact:true}).click();
  const enabled = panel.getByRole("checkbox",{name:/Fast HD on this device/});
  await expect(enabled).not.toBeChecked();
  await enabled.check();
  await page.reload();
  await expect(panel.locator(".camera-tile").first()).toBeVisible();
  const bytes = require("node:fs").readFileSync(path.join(__dirname,"generated/parts.mp4"));
  await panel.evaluate(async (p,encoded)=>{
    const api=p.api.bind(p), hass=p._hass, original=hass.fetchWithAuth.bind(hass);
    p.fastRequests=[];
    p.ended=[];
    p.api=async(action,data,signal)=>{
      if(action==="native_live") throw Error("No WebRTC");
      if(action==="live"){
        const token=data.quality;
        p.fastRequests.push(token);
        return {token,quality:token,continuous:true,hasSub:true,url:"/api/hik_assistant/stream/"+token+"/master_playlist.m3u8"};
      }
      if(action==="watch_end"){ p.ended.push(data.token); return {}; }
      if(action==="heartbeat")return {};
      return api(action,data,signal);
    };
    hass.fetchWithAuth=(url,opts)=>{
      if(!String(url).endsWith("/live.mp4"))return original(url,opts);
      const data=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
      return Promise.resolve(new Response(new ReadableStream({start(c){c.enqueue(data);}}),
        {headers:{"X-Hik-Join-Bytes":String(data.length),"Content-Type":'video/mp4; codecs="avc1.42c01e"'}}));
    };
    p.selectCamera(p.tiles[0].entry,p.tiles[0].channel);
    await p.liveView();
  },bytes.toString("base64"));
  await panel.evaluate(async p=>{
    const start=performance.now();
    while(performance.now()-start<4000){
      const item=p.standby;
      if(item?.last && !item.video.seeking && item.video.readyState>=2){
        p.expectedHd=item.video;
        p.qualityButton.click();
        return;
      }
      await new Promise(r=>setTimeout(r,10));
    }
    throw Error("HD did not become ready");
  });
  await expect.poll(()=>panel.evaluate(p=>[p.video===p.expectedHd,p.token,p.fastRequests,p.ended])).toEqual(
    [true,"main",["sub","main"],["sub"]]);
  await panel.evaluate(p=>p.endWatch());
  await expect.poll(()=>panel.evaluate(p=>p.ended)).toEqual(["sub","main"]);
});


test("Fast HD cancels pending and hidden sessions and rejects stale video", async ({page}) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  const outcome=await panel.evaluate(async p=>{
    p.fastHd.checked=true;
    p.liveQuality="sub";
    p.token="sd";
    p.qualityButton.disabled=false;
    const ended=[];
    let release;
    const pending=new Promise(resolve=>{release=resolve;});
    const stream={token:"pending",continuous:true,quality:"main"};
    const api=p.api.bind(p);
    p.api=async(action,data,...rest)=>{
      if(action==="live")return pending;
      if(action==="watch_end"){ended.push(data.token);return {};}
      return api(action,data,...rest);
    };
    let paused=false;
    Object.defineProperty(p.video,"paused",{configurable:true,get:()=>paused});
    const opening=p.prepareFastHd("sd");
    paused=true;
    p.video.dispatchEvent(new Event("pause"));
    release(stream);
    await opening;
    paused=false;
    let destroyed=0;
    p.liveMedia={playParts:()=>({destroy(){destroyed++;}})};
    stream.token="hidden";
    await p.prepareFastHd("sd");
    p.standby.last=performance.now()-1000;
    const stale=!!p.takeFastHd();
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
    delete document.hidden;
    delete p.video.paused;
    p.token=null;
    return {ended,destroyed,stale,active:!!p.standby};
  });
  expect(outcome).toEqual({ended:["pending","hidden"],destroyed:1,stale:false,active:false});
});

test("settings keep onsite and remote permissions independent and guard invalid edits", async ({page}, info) => {
  await openPanel(page);
  const panel = page.locator("hik-assistant-panel");
  await panel.evaluate(p => {
    const api = p.api.bind(p);
    const call = p._hass.callWS.bind(p._hass);
    p._hass.callWS = (msg,...args) => msg.type === "config/auth/list"
      ? Promise.resolve([{id:"tester",name:"Test operator",is_active:true,group_ids:[]}]) : call(msg,...args);
    p.api = async (action,body,...args) => {
      if (action === "settings") return {policy:{users:{},audit_limit:5000},cameras:[{key:"rec:1",name:"North entrance"}],recorders:[]};
      if (action === "save_policy") { p.savedPolicy = body.policy; return {}; }
      return api(action,body,...args);
    };
  });
  await panel.getByRole("button",{name:"Settings",exact:true}).click();
  await panel.getByLabel("Jump to settings section").selectOption({label:"Activity history"});
  await expect(panel.getByRole("heading",{name:"Activity history"})).toBeFocused();
  await panel.getByRole("button",{name:"Load settings and activity"}).click();
  await panel.getByLabel("Home Assistant user").selectOption("tester");
  await panel.locator(".policy-fields").getByRole("combobox",{name:"Camera",exact:true}).selectOption("rec:1");
  const permissions = ["live","playback","talk","ptz","anpr","mark","plate_list","acusearch","acuseek"];
  for (const name of ["Onsite","Remote"]) {
    const boxes = panel.getByRole("group",{name,exact:true}).getByRole("checkbox");
    await expect(boxes).toHaveCount(permissions.length);
    for (const box of await boxes.all()) await box.check();
  }
  await panel.getByRole("group",{name:"Remote"}).getByLabel("Live view").uncheck();
  expect(await panel.locator(".policy-fields").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  if (process.env.CAPTURE_POLICY) await panel.locator(".policy-fields").screenshot({path:path.join("test-results", "policy-"+info.project.name+".png")});
  await panel.getByText("Advanced policy editor").click();
  const editor = panel.getByLabel("Access policy JSON");
  const original = await editor.inputValue();
  const save = panel.getByRole("button",{name:"Save access policy"});
  await editor.fill("{");
  await expect(save).toBeDisabled();
  await editor.fill(original);
  await save.click();
  await expect.poll(() => panel.evaluate(p => p.savedPolicy?.users.tester["rec:1"])).toEqual({local:permissions,remote:permissions.slice(1)});
});
