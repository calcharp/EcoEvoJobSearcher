/**
 * Node regression tests for static/js/ics.js (RFC 5545 all-day deadlines).
 * Run: node --test tests/test_ics_export.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = readFileSync(join(root, "static/js/ics.js"), "utf8");
const context = {
  window: {},
  TextEncoder,
  URL,
  Blob: class {
    constructor(parts) {
      this.parts = parts;
    }
  },
  Date,
};
vm.runInNewContext(src, context);
const Ics = context.window.JobBoardsIcs;

function job(overrides = {}) {
  return {
    id: "abc123",
    subject_area: "Ecology",
    institution: "Example University",
    location: "Somewhere",
    apply_by: "2027-01-15",
    days_until: 30,
    url: "https://example.com/apply",
    source: "ecoevojobs",
    ...overrides,
  };
}

test("all-day VALUE=DATE with exclusive next-day DTEND", () => {
  const { ics, eventCount } = Ics.buildDeadlineCalendar([job()], {
    origin: "https://calebcharpentier.com",
    baseUrl: "/EcoEvoJobSearcher/",
  });
  assert.equal(eventCount, 1);
  assert.match(ics, /DTSTART;VALUE=DATE:20270115/);
  assert.match(ics, /DTEND;VALUE=DATE:20270116/);
  assert.match(ics, /UID:ecoevo-job-abc123@calebcharpentier\.com/);
  assert.ok(ics.includes("\r\n"));
});

test("year boundary and leap day", () => {
  const a = Ics.buildDeadlineCalendar([job({ id: "y", apply_by: "2026-12-31", days_until: 5 })]);
  assert.match(a.ics, /DTSTART;VALUE=DATE:20261231/);
  assert.match(a.ics, /DTEND;VALUE=DATE:20270101/);
  const b = Ics.buildDeadlineCalendar([job({ id: "l", apply_by: "2028-02-29", days_until: 5 })]);
  assert.match(b.ics, /DTSTART;VALUE=DATE:20280229/);
  assert.match(b.ics, /DTEND;VALUE=DATE:20280301/);
});

test("skips expired and undated", () => {
  const result = Ics.buildDeadlineCalendar([
    job({ id: "ok", apply_by: "2027-06-01", days_until: 10 }),
    job({ id: "gone", apply_by: "2020-01-01", days_until: -3 }),
    job({ id: "none", apply_by: null, days_until: null }),
  ]);
  assert.equal(result.eventCount, 1);
  assert.equal(result.skippedExpired, 1);
  assert.equal(result.skippedNoDeadline, 1);
});

test("escapes commas semicolons newlines and unicode", () => {
  const result = Ics.buildDeadlineCalendar([
    job({
      id: "u",
      subject_area: "Eco; Evo, Jobs\nLine2",
      institution: "Universität Würzburg",
    }),
  ]);
  assert.match(result.ics, /SUMMARY:Apply — Eco\\; Evo\\, Jobs\\nLine2/);
  assert.match(result.ics, /Universität Würzburg/);
});

test("rejects malformed application URLs in description", () => {
  const result = Ics.buildDeadlineCalendar([
    job({
      id: "bad",
      url: "https://a.com/1https://b.com/2",
    }),
  ]);
  assert.doesNotMatch(result.ics, /Application: https:\/\/a\.com\/1https/);
});

test("stable UID across builds", () => {
  const a = Ics.buildDeadlineCalendar([job({ id: "stable" })]);
  const b = Ics.buildDeadlineCalendar([job({ id: "stable" })]);
  const uid = (s) => s.ics.match(/UID:([^\r\n]+)/)[1];
  assert.equal(uid(a), uid(b));
});
