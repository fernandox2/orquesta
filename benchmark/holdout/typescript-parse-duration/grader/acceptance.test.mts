import assert from "node:assert/strict";
import { test } from "node:test";
import { formatDuration, parseDuration } from "./duration.ts";

test("parses single parts", () => {
  assert.equal(parseDuration("45s"), 45);
  assert.equal(parseDuration("2m"), 120);
  assert.equal(parseDuration("3h"), 10800);
  assert.equal(parseDuration("2d"), 172800);
});

test("sums several parts", () => {
  assert.equal(parseDuration("1h30m"), 5400);
  assert.equal(parseDuration("1d1h1m1s"), 90061);
});

test("units may repeat and appear in any order", () => {
  assert.equal(parseDuration("1m1m"), 120);
  assert.equal(parseDuration("30s1h"), 3630);
  assert.equal(parseDuration("90m"), 5400);
});

test("multi-digit and zero amounts are accepted", () => {
  assert.equal(parseDuration("0s"), 0);
  assert.equal(parseDuration("100s"), 100);
});

test("malformed input throws a RangeError", () => {
  for (const input of ["", "10", "h", "5x", "1h 30m", "1h30", "-5s", "1.5h", "abc", "1h30m!"]) {
    assert.throws(() => parseDuration(input), RangeError, JSON.stringify(input));
  }
});

test("formatDuration is unchanged", () => {
  assert.equal(formatDuration(5400), "1h30m");
});
