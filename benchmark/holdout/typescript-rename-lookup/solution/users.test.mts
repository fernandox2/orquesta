import assert from "node:assert/strict";
import { test } from "node:test";
import { lookupUser } from "./users.ts";

test("lookupUser returns a known user", () => {
  assert.equal(lookupUser(2)?.name, "Grace");
});

test("lookupUser returns undefined for an unknown id", () => {
  assert.equal(lookupUser(99), undefined);
});
