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

test("parseArgs reads the tax rate", () => {
  assert.equal(parseArgs([]).taxRatePercent, 0);
  assert.equal(parseArgs(["--tax-rate", "8.5"]).taxRatePercent, 8.5);
});

test("parseArgs rejects an invalid tax rate", () => {
  assert.throws(() => parseArgs(["--tax-rate", "abc"]), RangeError);
  assert.throws(() => parseArgs(["--tax-rate", "-1"]), RangeError);
  assert.throws(() => parseArgs(["--tax-rate"]), RangeError);
});

test("run adds a tax line", () => {
  assert.equal(run(["--tax-rate", "8.5"], items), "Widget x2: 10.00\nTax (8.5%): 0.85\nTotal: 10.85 USD");
});
