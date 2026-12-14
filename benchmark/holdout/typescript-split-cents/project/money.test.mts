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
