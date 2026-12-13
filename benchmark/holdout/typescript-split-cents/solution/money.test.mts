import assert from "node:assert/strict";
import { test } from "node:test";
import { formatCents, splitCents } from "./money.ts";

test("formatCents renders dollars and cents", () => {
  assert.equal(formatCents(1050), "10.50");
  assert.equal(formatCents(-5), "-0.05");
});

test("splitCents splits evenly when it can", () => {
  assert.deepEqual(splitCents(300, 3), [100, 100, 100]);
});

test("splitCents gives the extra cents to the earliest shares", () => {
  assert.deepEqual(splitCents(100, 3), [34, 33, 33]);
  assert.deepEqual(splitCents(101, 4), [26, 25, 25, 25]);
});

test("splitCents handles negative totals by magnitude", () => {
  assert.deepEqual(splitCents(-100, 3), [-34, -33, -33]);
});

test("splitCents rejects invalid part counts", () => {
  assert.throws(() => splitCents(100, 0), RangeError);
  assert.throws(() => splitCents(100, 2.5), RangeError);
});
