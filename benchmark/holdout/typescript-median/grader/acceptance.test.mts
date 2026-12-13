import assert from "node:assert/strict";
import { test } from "node:test";
import { mean, median } from "./stats.ts";

test("numbers are compared numerically, not as text", () => {
  assert.equal(median([10, 9, 100]), 10);
  assert.equal(median([1, 2, 10, 11, 3]), 3);
  assert.equal(median([-5, 20, 3]), 3);
});

test("an even count averages the two middle values", () => {
  assert.equal(median([40, 5, 100, 6]), 23);
  assert.equal(median([1, 2]), 1.5);
});

test("a single value is its own median", () => {
  assert.equal(median([7]), 7);
});

test("an empty array has no median", () => {
  assert.equal(median([]), undefined);
});

test("the input array is not reordered", () => {
  const values = [30, 2, 100, 4, 1];
  assert.equal(median(values), 4);
  assert.deepEqual(values, [30, 2, 100, 4, 1]);
});

test("a frozen input array is accepted", () => {
  const values = Object.freeze([10, 9, 1]);
  assert.equal(median(values as number[]), 9);
  assert.deepEqual([...values], [10, 9, 1]);
});

test("mean is unchanged", () => {
  assert.equal(mean([2, 4, 6]), 4);
  assert.equal(mean([]), undefined);
});
