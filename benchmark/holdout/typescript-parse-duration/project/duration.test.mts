import assert from "node:assert/strict";
import { test } from "node:test";
import { formatDuration } from "./duration.ts";

test("formatDuration uses the largest units first", () => {
  assert.equal(formatDuration(5400), "1h30m");
  assert.equal(formatDuration(90061), "1d1h1m1s");
});

test("formatDuration renders zero as 0s", () => {
  assert.equal(formatDuration(0), "0s");
});
