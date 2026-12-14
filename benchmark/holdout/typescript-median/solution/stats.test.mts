import assert from "node:assert/strict";
import { test } from "node:test";
import { mean, median } from "./stats.ts";

test("mean averages the values", () => {
  assert.equal(mean([2, 4, 6]), 4);
  assert.equal(mean([]), undefined);
});

test("median picks the middle of an odd count", () => {
  assert.equal(median([3, 1, 2]), 2);
});

test("median averages the middle pair of an even count", () => {
  assert.equal(median([4, 1, 3, 2]), 2.5);
});

test("median of nothing is undefined", () => {
  assert.equal(median([]), undefined);
});

test("median compares numbers, not strings", () => {
  assert.equal(median([10, 9, 100]), 10);
  assert.equal(median([-5, 20, 3]), 3);
});

test("median leaves its input untouched", () => {
  const values = Object.freeze([10, 9, 1]);
  assert.equal(median(values), 9);
  assert.deepEqual([...values], [10, 9, 1]);
});
