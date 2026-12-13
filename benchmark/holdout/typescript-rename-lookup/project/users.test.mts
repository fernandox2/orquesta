import assert from "node:assert/strict";
import { test } from "node:test";
import { findUser } from "./users.ts";

test("findUser returns a known user", () => {
  assert.equal(findUser(2)?.name, "Grace");
});

test("findUser returns undefined for an unknown id", () => {
  assert.equal(findUser(99), undefined);
});
