/**
 * Multi-term search + clearSearchPhrases behavior.
 * Run: node --test tests/test_search_tokens.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

function loadFilters() {
  const context = {
    window: {},
    location: { search: "", href: "http://localhost/" },
    document: { getElementById() { return null; } },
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
  vm.runInNewContext(readFileSync(join(root, "static/js/filters.js"), "utf8"), context);
  return context.window.JobBoardsFilters;
}

test("clearSearchPhrases removes tokens but keeps open and position", () => {
  const F = loadFilters();
  F.init([
    { type: "open", label: "Open" },
    { type: "clause", phrase: "ecology", join: "OR" },
    { type: "clause", phrase: "morphology", join: "OR" },
    { type: "position", value: "postdoc", label: "Type: Postdoc" },
  ]);
  F.clearSearchPhrases();
  const stack = F.getStack();
  assert.ok(stack.some((f) => f.type === "open"));
  assert.ok(stack.some((f) => f.type === "position" && f.value === "postdoc"));
  assert.equal(
    stack.filter((f) => f.type === "clause" && String(f.phrase || "").trim()).length,
    0
  );
});

test("clearSearchPhrases preserves source-only clauses", () => {
  const F = loadFilters();
  F.init([
    { type: "clause", phrase: "ecology", source: "all", join: "OR" },
    { type: "clause", phrase: "", source: "evoldir", join: "OR" },
  ]);
  F.clearSearchPhrases();
  const clauses = F.getClauses();
  assert.ok(clauses.some((c) => c.source === "evoldir" && !String(c.phrase || "").trim()));
  assert.ok(!clauses.some((c) => String(c.phrase || "").trim()));
});

test("setAllClauseJoins switches OR to AND", () => {
  const F = loadFilters();
  F.init([
    { type: "clause", phrase: "a", join: "OR" },
    { type: "clause", phrase: "b", join: "OR" },
    { type: "clause", phrase: "c", join: "OR" },
  ]);
  assert.equal(F.getPhraseClauseJoinMode(), "OR");
  F.setAllClauseJoins("AND");
  assert.equal(F.getPhraseClauseJoinMode(), "AND");
  assert.ok(F.getClauses().every((c) => c.join === "AND"));
});

test("duplicate phrase add is ignored", () => {
  const F = loadFilters();
  F.init([{ type: "open" }, { type: "clause", phrase: "ecology", join: "OR" }]);
  F.add({ type: "clause", phrase: "Ecology", source: "all" });
  assert.equal(
    F.getClauses().filter((c) => String(c.phrase || "").trim()).length,
    1
  );
});

test("URL round-trips multiple phrases", () => {
  const F = loadFilters();
  F.init([
    { type: "open" },
    { type: "clause", phrase: "machine learning", join: "OR" },
    { type: "clause", phrase: "phylogenetics", join: "OR" },
  ]);
  const url = F.toUrl();
  assert.match(url, /c=/);
  const qs = url.includes("?") ? url.slice(url.indexOf("?")) : url;
  const restored = F.parseUrl(qs);
  const phrases = restored
    .filter((f) => f.type === "clause")
    .map((f) => f.phrase)
    .filter(Boolean);
  assert.equal(JSON.stringify(phrases), JSON.stringify(["machine learning", "phylogenetics"]));
});

test("reset defaults clear recent and phrases", () => {
  const F = loadFilters();
  F.init([
    { type: "open" },
    { type: "recent" },
    { type: "clause", phrase: "ecology" },
    { type: "institution", value: "X", label: "Institution: X" },
  ]);
  F.clear();
  const stack = F.getStack();
  assert.ok(stack.some((f) => f.type === "open"));
  assert.ok(!stack.some((f) => f.type === "recent"));
  assert.ok(!stack.some((f) => f.type === "institution"));
  assert.ok(!stack.some((f) => f.type === "clause" && String(f.phrase || "").trim()));
});
