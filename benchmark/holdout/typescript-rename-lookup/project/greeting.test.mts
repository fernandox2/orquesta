import assert from "node:assert/strict";
import { test } from "node:test";
import { greet } from "./greeting.ts";

test("greet names known users", () => {
  assert.equal(greet(1), "Hello, Ada!");
});

test("greet falls back to guest", () => {
  assert.equal(greet(99), "Hello, guest!");
});
