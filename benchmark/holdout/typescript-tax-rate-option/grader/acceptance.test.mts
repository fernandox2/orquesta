import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_CONFIG } from "./config.ts";
import { parseArgs, run } from "./cli.ts";
import { buildInvoice, renderInvoice } from "./invoice.ts";

const items = [{ description: "Widget", unitCents: 500, quantity: 2 }];

test("the default tax rate is 0", () => {
  assert.equal(DEFAULT_CONFIG.taxRatePercent, 0);
  assert.equal(parseArgs([]).taxRatePercent, 0);
  assert.equal(parseArgs(["--currency", "EUR"]).currency, "EUR");
});

test("parseArgs reads --tax-rate", () => {
  assert.equal(parseArgs(["--tax-rate", "8.5"]).taxRatePercent, 8.5);
  assert.equal(parseArgs(["--currency", "EUR", "--tax-rate", "10"]).taxRatePercent, 10);
  assert.equal(parseArgs(["--tax-rate", "0"]).taxRatePercent, 0);
});

test("parseArgs rejects a missing, non-numeric or negative tax rate", () => {
  assert.throws(() => parseArgs(["--tax-rate"]), RangeError);
  assert.throws(() => parseArgs(["--tax-rate", "abc"]), RangeError);
  assert.throws(() => parseArgs(["--tax-rate", "-1"]), RangeError);
});

test("buildInvoice computes the tax in cents", () => {
  const invoice = buildInvoice(items, { currency: "USD", taxRatePercent: 8.5 });
  assert.equal(invoice.subtotalCents, 1000);
  assert.equal(invoice.taxCents, 85);
  assert.equal(invoice.totalCents, 1085);
});

test("the tax is rounded to the nearest cent", () => {
  const invoice = buildInvoice(
    [{ description: "Pen", unitCents: 333, quantity: 1 }],
    { currency: "USD", taxRatePercent: 10 },
  );
  assert.equal(invoice.taxCents, 33);
  assert.equal(invoice.totalCents, 366);
});

test("a zero rate adds no tax", () => {
  const invoice = buildInvoice(items, { currency: "USD", taxRatePercent: 0 });
  assert.equal(invoice.taxCents, 0);
  assert.equal(invoice.totalCents, 1000);
});

test("renderInvoice prints the tax line between the items and the total", () => {
  const text = renderInvoice(buildInvoice(items, { currency: "USD", taxRatePercent: 8.5 }));
  assert.equal(text, "Widget x2: 10.00\nTax (8.5%): 0.85\nTotal: 10.85 USD");
});

test("renderInvoice omits the tax line when the rate is 0", () => {
  const text = renderInvoice(buildInvoice(items, { currency: "USD", taxRatePercent: 0 }));
  assert.equal(text, "Widget x2: 10.00\nTotal: 10.00 USD");
});

test("run threads the option from the command line to the output", () => {
  assert.equal(
    run(["--currency", "EUR", "--tax-rate", "8"], items),
    "Widget x2: 10.00\nTax (8%): 0.80\nTotal: 10.80 EUR",
  );
  assert.equal(run([], items), "Widget x2: 10.00\nTotal: 10.00 USD");
});
