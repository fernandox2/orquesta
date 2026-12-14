import assert from "node:assert/strict";
import { test } from "node:test";
import { formatCents, splitCents } from "./money.ts";

const plain = (shares: number[]) => shares.map((share) => share + 0);

test("the shares always add up to the total", () => {
  for (const [total, parts] of [[100, 3], [1, 3], [999, 7], [10, 4], [-100, 3], [-7, 3]]) {
    const shares = splitCents(total, parts);
    assert.equal(shares.length, parts);
    assert.equal(shares.reduce((sum, share) => sum + share, 0), total, `${total}/${parts}`);
  }
});

test("extra cents go to the earliest shares", () => {
  assert.deepEqual(plain(splitCents(100, 3)), [34, 33, 33]);
  assert.deepEqual(plain(splitCents(101, 4)), [26, 25, 25, 25]);
  assert.deepEqual(plain(splitCents(2, 3)), [1, 1, 0]);
});

test("an even split stays even", () => {
  assert.deepEqual(plain(splitCents(300, 3)), [100, 100, 100]);
  assert.deepEqual(plain(splitCents(0, 2)), [0, 0]);
});

test("a single part keeps the whole amount", () => {
  assert.deepEqual(plain(splitCents(999, 1)), [999]);
});

test("negative totals split by magnitude and keep their sign", () => {
  assert.deepEqual(plain(splitCents(-100, 3)), [-34, -33, -33]);
  assert.deepEqual(plain(splitCents(-7, 3)), [-3, -2, -2]);
});

test("parts must be a positive integer", () => {
  for (const parts of [0, -2, 2.5, Number.NaN]) {
    assert.throws(() => splitCents(100, parts), RangeError, String(parts));
  }
});

test("formatCents is unchanged", () => {
  assert.equal(formatCents(1050), "10.50");
});
