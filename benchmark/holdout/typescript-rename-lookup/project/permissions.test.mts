import assert from "node:assert/strict";
import { test } from "node:test";
import { canEdit } from "./permissions.ts";

test("admins and editors can edit", () => {
  assert.equal(canEdit(1), true);
  assert.equal(canEdit(2), true);
});

test("viewers and unknown users cannot", () => {
  assert.equal(canEdit(3), false);
  assert.equal(canEdit(99), false);
});
