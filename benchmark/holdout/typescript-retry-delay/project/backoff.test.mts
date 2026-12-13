import assert from "node:assert/strict";
import { test } from "node:test";
import { BASE_DELAY_MS, MAX_DELAY_MS, backoffDelay } from "./backoff.ts";

test("the first attempt waits the base delay", () => {
  assert.equal(backoffDelay(0), BASE_DELAY_MS);
});

test("each attempt doubles the delay", () => {
  assert.equal(backoffDelay(3), BASE_DELAY_MS * 8);
});

test("the delay never exceeds the cap", () => {
  assert.equal(backoffDelay(40), MAX_DELAY_MS);
});
