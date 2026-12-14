export function formatCents(cents: number): string {
  const sign = cents < 0 ? "-" : "";
  const absolute = Math.abs(cents);
  return `${sign}${Math.floor(absolute / 100)}.${String(absolute % 100).padStart(2, "0")}`;
}

export function splitCents(totalCents: number, parts: number): number[] {
  return Array.from({ length: parts }, () => Math.round(totalCents / parts));
}
