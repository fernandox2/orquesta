import assert from "node:assert/strict";
import { test } from "node:test";
import { capitalize, truncate } from "./text.ts";

test("truncate keeps short text", () => {
  assert.equal(truncate("hello", 10), "hello");
});

test("truncate adds an ellipsis", () => {
  assert.equal(truncate("hello world", 8), "hello...");
});

test("capitalize upper-cases the first letter", () => {
  assert.equal(capitalize("note"), "Note");
});
