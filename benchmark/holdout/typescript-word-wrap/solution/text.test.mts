import assert from "node:assert/strict";
import { test } from "node:test";
import { capitalize, truncate, wrapText } from "./text.ts";

test("truncate keeps short text", () => {
  assert.equal(truncate("hello", 10), "hello");
});

test("truncate adds an ellipsis", () => {
  assert.equal(truncate("hello world", 8), "hello...");
});

test("capitalize upper-cases the first letter", () => {
  assert.equal(capitalize("note"), "Note");
});

test("wrapText packs words greedily", () => {
  assert.deepEqual(wrapText("the quick brown fox", 10), ["the quick", "brown fox"]);
});

test("wrapText keeps an overlong word on its own line", () => {
  assert.deepEqual(wrapText("a extraordinary b", 5), ["a", "extraordinary", "b"]);
});

test("wrapText returns no lines for blank text", () => {
  assert.deepEqual(wrapText("  \n ", 10), []);
});
