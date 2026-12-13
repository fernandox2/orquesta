import { DEFAULT_CONFIG } from "./config.ts";
import type { Config } from "./config.ts";
import { buildInvoice, renderInvoice } from "./invoice.ts";
import type { LineItem } from "./invoice.ts";

export function parseArgs(argv: string[]): Config {
  const config: Config = { ...DEFAULT_CONFIG };
  for (let index = 0; index < argv.length; index++) {
    const flag = argv[index];
    if (flag === "--currency") {
      config.currency = argv[++index];
    } else {
      throw new Error(`Unknown option: ${flag}`);
    }
  }
  return config;
}

export function run(argv: string[], items: LineItem[]): string {
  return renderInvoice(buildInvoice(items, parseArgs(argv)));
}
