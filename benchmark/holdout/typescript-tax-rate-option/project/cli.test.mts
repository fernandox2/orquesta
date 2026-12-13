import assert from "node:assert/strict";
import { test } from "node:test";
import { parseArgs, run } from "./cli.ts";

const items = [{ description: "Widget", unitCents: 500, quantity: 2 }];

test("parseArgs falls back to the defaults", () => {
  assert.equal(parseArgs([]).currency, "USD");
});

test("parseArgs reads the currency", () => {
  assert.equal(parseArgs(["--currency", "EUR"]).currency, "EUR");
});

test("parseArgs rejects unknown options", () => {
  assert.throws(() => parseArgs(["--bogus"]), /Unknown option/);
});

test("run renders the invoice", () => {
  assert.equal(run(["--currency", "EUR"], items), "Widget x2: 10.00\nTotal: 10.00 EUR");
});
