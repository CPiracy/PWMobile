const assert = require("node:assert/strict");
const g = require("./geometry.js");
const fs = require("node:fs");
const path = require("node:path");
global.window = {};
require("./assets/catalog.js");
const {layout, sprites} = window.art;
assert.equal(sprites.length, 20087);
const files = new Set(sprites.map(s => s.f));
assert.equal(files.size, 330);
for (const name of [...files, "left.png", "right.png", "font.ttf"]) {
  assert.ok(fs.statSync(path.join(__dirname, "assets", name)).size > 0, name);
}
const rows = g.rows(layout, "TFFL");
assert.deepEqual(rows.map(r => r.y), [70, 34, -6, -46]);
assert.equal(g.buttons(layout).width, 200);
assert.equal(g.buttons(layout).y, -102);
assert.equal(g.buttons(layout).x, 122.5);
assert.equal(g.issues(layout).length, 0);
assert.ok(g.issues({...layout, height: 210}).length);
assert.ok(g.issues({...layout, field_width: 700}).length);
console.log("Layout OK");
