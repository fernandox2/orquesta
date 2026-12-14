import assert from "node:assert/strict";
import { test } from "node:test";
import { backoffDelay } from "./backoff.ts";

test("the first attempt waits 500 milliseconds", () => {
  assert.equal(backoffDelay(0), 500);
});

test("each attempt doubles the delay", () => {
  assert.equal(backoffDelay(1), 1000);
  assert.equal(backoffDelay(3), 4000);
  assert.equal(backoffDelay(5), 16000);
});

test("the existing cap still applies", () => {
  assert.equal(backoffDelay(6), 30000);
  assert.equal(backoffDelay(20), 30000);
});
