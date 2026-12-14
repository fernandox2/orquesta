import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_CONFIG } from "./config.ts";
import { buildInvoice, renderInvoice } from "./invoice.ts";

const items = [{ description: "Widget", unitCents: 500, quantity: 2 }];

test("buildInvoice totals the line items", () => {
  const invoice = buildInvoice(items, DEFAULT_CONFIG);
  assert.equal(invoice.subtotalCents, 1000);
  assert.equal(invoice.totalCents, 1000);
});

test("renderInvoice lists lines and the total", () => {
  const text = renderInvoice(buildInvoice(items, DEFAULT_CONFIG));
  assert.equal(text, "Widget x2: 10.00\nTotal: 10.00 USD");
});
