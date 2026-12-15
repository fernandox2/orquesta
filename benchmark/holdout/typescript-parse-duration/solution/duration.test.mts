import assert from "node:assert/strict";
import { test } from "node:test";
import { formatDuration, parseDuration } from "./duration.ts";

test("formatDuration uses the largest units first", () => {
  assert.equal(formatDuration(5400), "1h30m");
  assert.equal(formatDuration(90061), "1d1h1m1s");
});

test("formatDuration renders zero as 0s", () => {
  assert.equal(formatDuration(0), "0s");
});

test("parseDuration sums its parts", () => {
  assert.equal(parseDuration("1h30m"), 5400);
  assert.equal(parseDuration("2d"), 172800);
  assert.equal(parseDuration("30s1h"), 3630);
});

test("parseDuration accepts zero amounts and repeated units", () => {
  assert.equal(parseDuration("0s"), 0);
  assert.equal(parseDuration("1h0m"), 3600);
  assert.equal(parseDuration("1m1m"), 120);
});

test("parseDuration rejects malformed input", () => {
  for (const input of ["", "10", "h", "5x", "1h 30m", "-5s"]) {
    assert.throws(() => parseDuration(input), RangeError);
  }
});
