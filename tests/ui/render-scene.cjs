const {chromium} = require("@playwright/test");
const {pathToFileURL} = require("node:url");
const path = require("node:path");
(async () => {
 require("node:fs").mkdirSync("tests/ui/generated", {recursive:true});
 const browser = await chromium.launch();
 const page = await browser.newPage({viewport:{width:960,height:540},deviceScaleFactor:1});
 await page.goto(pathToFileURL(path.resolve("tests/ui/scene.svg")).href);
 await page.screenshot({path:"tests/ui/generated/scene.jpg",type:"jpeg",quality:90});
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
