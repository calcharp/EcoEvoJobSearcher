/**
 * Institution filter + default stack behavior.
 * Run: node --test tests/test_filters_institution.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

function load(path, context) {
  vm.runInNewContext(readFileSync(join(root, path), "utf8"), context);
}

const context = {
  window: {},
  location: { search: "", href: "http://localhost/" },
  document: {
    getElementById() {
      return null;
    },
  },
  sessionStorage: {
    _data: {},
    getItem(k) {
      return Object.prototype.hasOwnProperty.call(this._data, k) ? this._data[k] : null;
    },
    setItem(k, v) {
      this._data[k] = String(v);
    },
    removeItem(k) {
      delete this._data[k];
    },
  },
  URLSearchParams,
  JSON,
  console,
};
load("static/js/static-query.js", context);
load("static/js/filters.js", context);

const Q = context.window.JobBoardsStaticQuery;
const F = context.window.JobBoardsFilters;

test("distinct campuses stay distinct", () => {
  assert.notEqual(
    Q.normalizeInstitutionKey("University of California, Davis"),
    Q.normalizeInstitutionKey("University of California, Berkeley")
  );
  const davis = { institution: "University of California, Davis" };
  assert.equal(Q.matchesInstitution(davis, "University of California, Davis"), true);
  assert.equal(Q.matchesInstitution(davis, "University of California, Berkeley"), false);
});

test("ampersand and punctuation normalize conservatively", () => {
  assert.equal(
    Q.normalizeInstitutionKey("Texas A&M University"),
    Q.normalizeInstitutionKey("Texas A and M University")
  );
});

test("empty URL uses open-only defaults without recent", () => {
  const stack = F.parseUrlOrDefaults("");
  assert.ok(stack.some((f) => f.type === "open"));
  assert.ok(!stack.some((f) => f.type === "recent"));
});

test("explicit recent=1 is honored", () => {
  const stack = F.parseUrlOrDefaults("?open=1&recent=1");
  assert.ok(stack.some((f) => f.type === "recent"));
});

test("institution query param is parsed and encoded", () => {
  const stack = F.parseUrlOrDefaults("?open=1&inst=University%20of%20Minnesota");
  assert.ok(stack.some((f) => f.type === "institution" && f.value === "University of Minnesota"));
  F.init(stack);
  const url = F.toUrl();
  assert.match(url, /inst=University(%20|\+)of(%20|\+)Minnesota/);
  assert.doesNotMatch(url, /recent=1/);
});

test("clear returns open-only defaults", () => {
  F.init(F.parseUrlOrDefaults("?open=1&recent=1&inst=X"));
  F.clear();
  const stack = F.getStack();
  assert.ok(stack.some((f) => f.type === "open"));
  assert.ok(!stack.some((f) => f.type === "recent"));
  assert.ok(!stack.some((f) => f.type === "institution"));
});
