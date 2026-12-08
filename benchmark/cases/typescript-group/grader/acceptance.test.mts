import assert from "node:assert/strict";
import { test } from "node:test";
import { groupCounts } from "./counts.ts";

test("counts every string as an own key", () => {
  const source = Object.freeze(["__proto__", "", "toString", "__proto__", "constructor"]);
  const result = groupCounts(source);
  assert.equal(Object.hasOwn(result, "__proto__"), true);
  assert.equal(result["__proto__"], 2);
  assert.equal(result["constructor"], 1);
  assert.equal(result["toString"], 1);
  assert.equal(result[""], 1);
});
