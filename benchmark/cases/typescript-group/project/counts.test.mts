import assert from "node:assert/strict";
import { test } from "node:test";
import { groupCounts } from "./counts.ts";

test("counts repeated strings", () => {
  assert.equal(groupCounts(["one", "one", "two"])["one"], 2);
});
