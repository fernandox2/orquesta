const UNITS: ReadonlyArray<readonly [string, number]> = [
  ["d", 86400],
  ["h", 3600],
  ["m", 60],
  ["s", 1],
];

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
