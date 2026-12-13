export interface Config {
  currency: string;
  taxRatePercent: number;
}

export const DEFAULT_CONFIG: Config = { currency: "USD", taxRatePercent: 0 };
