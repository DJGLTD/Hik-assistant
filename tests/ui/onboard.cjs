const {request} = require("@playwright/test");
const base = "http://127.0.0.1:8124";
async function main() {
  const api = await request.newContext({baseURL:base});
  const identity = await api.get("/api/hik_ui_fixture/identity");
  if (!identity.ok() || (await identity.json()).fixture !== "hik-assist-ui-v1")
    throw Error("Refusing to onboard an unverified Home Assistant instance");
  const status = await api.get("/api/onboarding");
  if (status.status() === 404) { await api.dispose(); return; }
  if (!status.ok()) throw Error("Cannot inspect fixture onboarding");
  const steps = await status.json();
  if (steps.some(s => s.step === "user" && !s.done)) {
    const res = await api.post("/api/onboarding/users", {data:{
      name:"UI Test",username:"ui_test",password:"synthetic-test-only",client_id:base+"/",language:"en"
    }});
    if (!res.ok()) throw Error("Fixture onboarding failed");
    const {auth_code} = await res.json();
    const token = await api.post("/auth/token", {form:{
      grant_type:"authorization_code",code:auth_code,client_id:base+"/"
    }});
    if (!token.ok()) throw Error("Fixture token exchange failed");
    const {access_token} = await token.json();
    const headers = {Authorization:"Bearer " + access_token};
    for (const [step, data] of [["core_config",{}],["analytics",{}],
      ["integration",{client_id:base+"/",redirect_uri:base+"/"}]]) {
      const result = await api.post("/api/onboarding/"+step, {headers,data});
      if (!result.ok()) throw Error("Fixture onboarding step failed: "+step);
    }
  } else if (steps.some(s => !s.done)) {
    throw Error("Incomplete fixture onboarding. Finish the local onboarding or start a fresh fixture.");
  }
  await api.dispose();
}
main().catch(e=>{console.error(e.message);process.exit(1)});
