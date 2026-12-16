/**
 * Shortlist share URL encode/decode.
 * Run: node --test tests/test_shortlist_share.mjs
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
  location: { href: "https://calebcharpentier.com/EcoEvoJobSearcher/index.html" },
  JobBoardsBase: "/EcoEvoJobSearcher/",
  JobBoardsPageUrl(page) {
    return `/EcoEvoJobSearcher/${page}`;
  },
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
  URL,
  URLSearchParams,
  JSON,
  Set,
  Map,
};
vm.runInNewContext(readFileSync(join(root, "static/js/shortlist.js"), "utf8"), context);
const S = context.window.JobBoardsShortlist;

test("buildShareUrl uses clean homepage and fragment", () => {
  const built = S.buildShareUrl(["868065c1b091ee42", "7c4afb123069a014"], {
    origin: "https://calebcharpentier.com/EcoEvoJobSearcher/",
  });
  assert.equal(built.ok, true);
  assert.match(built.url, /^https:\/\/calebcharpentier\.com\/EcoEvoJobSearcher\/index\.html#sl=/);
  assert.doesNotMatch(built.url, /open=|recent=|inst=/);
  assert.ok(built.url.includes("868065c1b091ee42"));
  assert.ok(built.url.includes("7c4afb123069a014"));
});

test("dedupes and lowercases ids", () => {
  const built = S.buildShareUrl(["ABC1234567890def", "abc1234567890def", "zzz"]);
  assert.equal(built.ok, true);
  assert.equal(built.count, 1);
  const parsed = S.parseShareFragment(built.url.slice(built.url.indexOf("#")));
  assert.equal(parsed.ok, true);
  assert.equal(JSON.stringify(parsed.ids), JSON.stringify(["abc1234567890def"]));
});

test("parse rejects oversized fragment", () => {
  const huge = `#sl=${"a".repeat(13000)}`;
  const parsed = S.parseShareFragment(huge);
  assert.equal(parsed.ok, false);
  assert.equal(parsed.error, "oversized");
});

test("parse reports malformed vs missing jobs via resolve", () => {
  const parsed = S.parseShareFragment("#sl=not-a-valid-id,868065c1b091ee42");
  assert.equal(parsed.ok, true);
  assert.equal(parsed.ids.length, 1);
  assert.equal(parsed.invalid, 1);
  const jobs = [{ id: "868065c1b091ee42", title: "A" }];
  const resolved = S.resolveSharedJobs(
    ["868065c1b091ee42", "1111111111111111"],
    jobs
  );
  assert.equal(resolved.jobs.length, 1);
  assert.equal(JSON.stringify(resolved.missingIds), JSON.stringify(["1111111111111111"]));
});

test("empty shortlist cannot build share url", () => {
  const built = S.buildShareUrl([]);
  assert.equal(built.ok, false);
  assert.equal(built.error, "empty");
});

test("round trip preserves order of first-seen ids", () => {
  const ids = ["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb", "cccccccccccccccc"];
  const built = S.buildShareUrl(ids, {
    origin: "http://127.0.0.1:8765/",
    basePath: "./",
  });
  const hash = built.url.slice(built.url.indexOf("#"));
  const parsed = S.parseShareFragment(hash);
  assert.equal(JSON.stringify(parsed.ids), JSON.stringify(ids));
});
