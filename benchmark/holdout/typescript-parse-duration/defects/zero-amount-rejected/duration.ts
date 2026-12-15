const UNITS: ReadonlyArray<readonly [string, number]> = [
  ["d", 86400],
  ["h", 3600],
  ["m", 60],
  ["s", 1],
];

const SECONDS_PER_UNIT: Record<string, number> = Object.fromEntries(UNITS);

export function formatDuration(totalSeconds: number): string {
  let remaining = totalSeconds;
  let result = "";
  for (const [unit, size] of UNITS) {
    const amount = Math.floor(remaining / size);
    if (amount > 0) {
      result += `${amount}${unit}`;
      remaining -= amount * size;
    }
  }
  return result === "" ? "0s" : result;
}

export function parseDuration(input: string): number {
  if (!/^([1-9]\d*[dhms])+$/.test(input)) {
    throw new RangeError(`Invalid duration: ${JSON.stringify(input)}`);
  }
  let total = 0;
  for (const [, amount, unit] of input.matchAll(/(\d+)([dhms])/g)) {
    total += Number(amount) * SECONDS_PER_UNIT[unit];
  }
  return total;
}
