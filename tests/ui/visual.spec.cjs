const {test, expect} = require("@playwright/test");
const {configureFixture} = require("./fixture-browser.cjs");
const path = require("node:path");

// Chromium and font rendering are pinned by the Linux CI environment.
test.skip(process.platform !== "linux", "Visual baselines are generated on Linux.");

test("workspace visual layout", async ({page}, info) => {
  test.skip(info.project.name === "tablet", "Desktop and mobile have separate baselines.");
  await page.emulateMedia({colorScheme:"dark", reducedMotion:"reduce"});
  await configureFixture(page);
  await page.goto("/hik-assistant");
  await expect(page.locator(".camera-tile img[src]").first()).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  const options = {stylePath:path.join(__dirname, "visual-mask.css"), animations:"disabled",
    maxDiffPixelRatio:0.005};
  const main = page.locator("hik-assistant-panel main");
  await expect(main).toHaveScreenshot("cameras.png", options);
  await page.getByRole("button", {name:"View North entrance live"}).click();
  await expect(page.locator(".stage video")).toBeVisible();
  await expect(page.locator(".viewer .badge")).not.toHaveText("Connecting");
  await expect(main).toHaveScreenshot("live.png", options);
  await page.locator(".toolbar").getByRole("button", {name:"Playback",exact:true}).click();
  await expect(page.locator(".timeline-panel")).toBeVisible();
  await expect(page.locator(".timeline-legend span")).toHaveCount(5);
  await expect(main).toHaveScreenshot("playback.png", options);
  await page.getByRole("button", {name:"Cameras",exact:true}).click();
  await page.getByRole("button", {name:"Smart Search",exact:true}).click();
  await expect(page.getByRole("heading", {name:"Smart Search"})).toBeVisible();
  await expect(main).toHaveScreenshot("search.png", options);
  await page.getByRole("button", {name:"Settings",exact:true}).click();
  await expect(page.getByRole("heading", {name:"Access and activity"})).toBeVisible();
  await expect(page.getByText("No active background searches.")).toBeVisible();
  await expect(main).toHaveScreenshot("settings.png", options);
});
