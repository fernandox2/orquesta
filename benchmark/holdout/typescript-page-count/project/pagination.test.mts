import assert from "node:assert/strict";
import { test } from "node:test";
import { pageCount, pageSlice } from "./pagination.ts";

test("pageCount counts full pages", () => {
  assert.equal(pageCount(20, 10), 2);
});

test("pageSlice returns the requested page", () => {
  assert.deepEqual(pageSlice([1, 2, 3, 4, 5], 2, 2), [3, 4]);
  assert.deepEqual(pageSlice([1, 2, 3, 4, 5], 3, 2), [5]);
});
