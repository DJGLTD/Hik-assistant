const {defineConfig, devices} = require("@playwright/test");
module.exports = defineConfig({
  testDir: "./tests/ui",
  testMatch: "**/*.spec.cjs",
  globalSetup: "./tests/ui/global-setup.cjs",
  timeout: 60000,
  workers: 1,
  reporter: "list",
  snapshotPathTemplate: "{testDir}/visual/{projectName}/{arg}{ext}",
  use: {baseURL:"http://127.0.0.1:8124", storageState:"tests/ui/.auth/state.json", trace:"retain-on-failure"},
  projects: [
    {name:"desktop", use:{...devices["Desktop Chrome"], viewport:{width:1440,height:1000}}},
    {name:"tablet", use:{...devices["iPad (gen 7)"], browserName:"chromium"}},
    {name:"mobile", use:{...devices["iPhone 13"], browserName:"chromium"}}
  ]
});
