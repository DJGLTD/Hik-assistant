async function configureFixture(page, baseline = false) {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (baseline && url.pathname === "/hik-assistant-static/panel.js") {
      const {execFileSync} = require("node:child_process");
      const ref = process.env.HIK_UI_BASELINE_REF || "origin/main";
      const body = execFileSync("git", ["show", ref + ":custom_components/hik_assistant/frontend/panel.js"]);
      return route.fulfill({contentType:"application/javascript", body});
    }
    return route.continue();
  });
  await page.routeWebSocket("**/api/websocket", ws => {
    const server = ws.connectToServer();
    ws.onMessage(message => {
      try {
        const data = JSON.parse(message);
        // The minimal HA fixture omits optional service-description dependencies.
        if (data.type === "get_services") {
          ws.send(JSON.stringify({id:data.id,type:"result",success:true,result:{}}));
          return;
        }
      } catch {}
      server.send(message);
    });
  });
}
module.exports = {configureFixture};
