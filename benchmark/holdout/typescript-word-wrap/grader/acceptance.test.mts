import assert from "node:assert/strict";
import { test } from "node:test";
import { wrapText } from "./text.ts";

test("packs words greedily without exceeding the width", () => {
  assert.deepEqual(wrapText("the quick brown fox jumps", 10), ["the quick", "brown fox", "jumps"]);
});

test("a line may be exactly as wide as the width", () => {
  assert.deepEqual(wrapText("abc de fgh", 6), ["abc de", "fgh"]);
});

test("short text stays on one line", () => {
  assert.deepEqual(wrapText("hello world", 80), ["hello world"]);
});

test("runs of whitespace, including newlines, collapse to a single space", () => {
  assert.deepEqual(wrapText("  one   two\n\nthree\tfour  ", 9), ["one two", "three", "four"]);
});

test("a word longer than the width gets its own unbroken line", () => {
  assert.deepEqual(wrapText("a extraordinary b c", 5), ["a", "extraordinary", "b c"]);
});

test("empty or whitespace-only text returns an empty array", () => {
  assert.deepEqual(wrapText("", 10), []);
  assert.deepEqual(wrapText(" \n\t ", 10), []);
});

test("the existing helpers still work", async () => {
  const { truncate, capitalize } = await import("./text.ts");
  assert.equal(truncate("hello world", 8), "hello...");
  assert.equal(capitalize("note"), "Note");
});
