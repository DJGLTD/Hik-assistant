const {chromium} = require("@playwright/test");
const {execFileSync} = require("node:child_process");
const {configureFixture} = require("./fixture-browser.cjs");
const fs = require("node:fs");
module.exports = async () => {
  execFileSync(process.execPath, ["tests/ui/onboard.cjs"], {stdio:"inherit"});
  fs.mkdirSync("tests/ui/.auth", {recursive:true});
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await configureFixture(page);
    await page.goto("http://127.0.0.1:8124/hik-assistant");
    await page.getByRole("textbox",{name:"Username"}).fill("ui_test");
    await page.locator("input[type=password]").fill("synthetic-test-only");
    await page.getByRole("button",{name:"Log in"}).click();
    await page.locator(".camera-tile img[src]").first().waitFor({timeout:30000});
    await page.context().storageState({path:"tests/ui/.auth/state.json"});
  } finally { await browser.close(); }
};
