/**
 * Shortlist sessionStorage set semantics.
 * Run: node --test tests/test_shortlist.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const store = {};
const context = {
  window: {},
  sessionStorage: {
    getItem(k) {
      return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null;
    },
    setItem(k, v) {
      store[k] = String(v);
    },
    removeItem(k) {
      delete store[k];
    },
  },
  JSON,
  Set,
};
vm.runInNewContext(readFileSync(join(root, "static/js/shortlist.js"), "utf8"), context);
const S = context.window.JobBoardsShortlist;

test("add toggle remove and dedupe", () => {
  S.clear();
  assert.equal(S.size(), 0);
  assert.equal(S.add("a"), true);
  assert.equal(S.add("a"), false);
  assert.equal(S.size(), 1);
  assert.equal(S.toggle("b"), true);
  assert.equal(S.toggle("b"), false);
  assert.equal(S.size(), 1);
  S.addMany(["a", "c", "d", "c"]);
  assert.equal(S.size(), 3);
  S.remove("c");
  assert.equal(S.has("c"), false);
  assert.equal(JSON.stringify(S.all().sort()), JSON.stringify(["a", "d"]));
});

test("persists to sessionStorage", () => {
  S.clear();
  S.add("x1");
  S.add("x2");
  const raw = JSON.parse(store["jobboards-shortlist-v1"]);
  assert.equal(raw.v, 1);
  assert.equal(JSON.stringify(raw.ids.sort()), JSON.stringify(["x1", "x2"]));
});
