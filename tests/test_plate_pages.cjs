const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function setup() {
  let Panel;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../custom_components/hik_assistant/frontend/panel.js"), "utf8"), {
    HTMLElement:class {}, Date, Set, Map, Number, String,
    customElements:{define:(_, cls) => { Panel = cls; }}
  });
  const panel = Object.create(Panel.prototype);
  const node = () => ({children:[], replaceChildren() { this.children = []; }, remove() { this.removed = true; }});
  Object.assign(panel, {_hass:{user:{}}, entry:{value:"rec"}, channel:{value:"1"},
    searchChannels:{selectedOptions:[{value:"1"}]}, results:node(), devices:[],
    range:() => ({start:"start", end:"end", plate:"ABC"}),
    el(tag, text, parent) { const n = {...node(), tag, text}; parent?.children.push(n); return n; },
    button(parent, title, fn) { const n = {...node(), title, fn}; parent.children.push(n); return n; }
  });
  return panel;
}

test("ANPR pages retain the original query and omit duplicate detections", async () => {
  const panel = setup(), calls = [];
  panel.api = async (action, args) => {
    calls.push({action, args});
    return calls.length === 1 ? {result:[{plateNo:"ABC", picTime:"2026-01-01T12:00:00Z"}],
      nextPage:{id:"search", offset:100}} : {result:[{plateNo:"ABC", picTime:"2026-01-01T12:00:00Z"},
      {plateNo:"DEF", picTime:"2026-01-01T12:00:01Z"}]};
  };
  await panel.search("plates");
  const more = panel.results.children.find(n => n.title === "Load more detections");
  panel.entry.value = "different";
  await more.fn();
  assert.equal(calls[1].args.entry, "rec");
  assert.equal(calls[1].args.page.offset, 100);
  assert.equal(more.removed, true);
  const section = panel.results.children.at(-1);
  assert.equal(section.children[0].children.length, 1);
  assert.equal(panel.platePageLoaded, true);
});
