import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";
import * as users from "./users.ts";
import { greet } from "./greeting.ts";
import { canEdit } from "./permissions.ts";

const root = import.meta.dirname;

test("lookupUser is exported and behaves like the old findUser", () => {
  assert.equal(typeof users.lookupUser, "function");
  assert.equal(users.lookupUser(2)?.name, "Grace");
  assert.equal(users.lookupUser(99), undefined);
});

test("findUser is no longer exported", () => {
  assert.equal("findUser" in users, false);
});

test("the callers still work", () => {
  assert.equal(greet(1), "Hello, Ada!");
  assert.equal(greet(99), "Hello, guest!");
  assert.equal(canEdit(2), true);
  assert.equal(canEdit(3), false);
  assert.equal(canEdit(99), false);
});

test("no source or test file still mentions findUser", () => {
  const sources = readdirSync(root).filter(
    (name) => /\.(ts|mts)$/.test(name) && name !== "acceptance.test.mts",
  );
  assert.ok(sources.length >= 6);
  for (const name of sources) {
    assert.equal(readFileSync(`${root}/${name}`, "utf8").includes("findUser"), false, name);
  }
});

test("the README documents lookupUser instead of findUser", () => {
  const readme = readFileSync(`${root}/README.md`, "utf8");
  assert.equal(readme.includes("findUser"), false);
  assert.equal(readme.includes("lookupUser"), true);
});
