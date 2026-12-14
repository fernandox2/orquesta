import type { Config } from "./config.ts";

export interface LineItem {
  description: string;
  unitCents: number;
  quantity: number;
}

export interface Invoice {
  lines: LineItem[];
  currency: string;
  subtotalCents: number;
  totalCents: number;
}

export function formatCents(cents: number): string {
  return (cents / 100).toFixed(2);
}

export function buildInvoice(items: LineItem[], config: Config): Invoice {
  const subtotalCents = items.reduce((sum, item) => sum + item.unitCents * item.quantity, 0);
  return {
    lines: items,
    currency: config.currency,
    subtotalCents,
    totalCents: subtotalCents,
  };
}

export function renderInvoice(invoice: Invoice): string {
  const rows = invoice.lines.map(
    (item) => `${item.description} x${item.quantity}: ${formatCents(item.unitCents * item.quantity)}`,
  );
  rows.push(`Total: ${formatCents(invoice.totalCents)} ${invoice.currency}`);
  return rows.join("\n");
}
