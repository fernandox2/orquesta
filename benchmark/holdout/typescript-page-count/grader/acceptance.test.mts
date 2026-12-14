import assert from "node:assert/strict";
import { test } from "node:test";
import { pageCount, pageSlice } from "./pagination.ts";

test("a partial last page counts as a page", () => {
  assert.equal(pageCount(21, 10), 3);
  assert.equal(pageCount(1, 10), 1);
  assert.equal(pageCount(9, 10), 1);
});

test("exact multiples do not add a page", () => {
  assert.equal(pageCount(20, 10), 2);
  assert.equal(pageCount(10, 10), 1);
});

test("no items means no pages", () => {
  assert.equal(pageCount(0, 10), 0);
});

test("pageSlice is unchanged", () => {
  assert.deepEqual(pageSlice([1, 2, 3, 4, 5], 3, 2), [5]);
});
