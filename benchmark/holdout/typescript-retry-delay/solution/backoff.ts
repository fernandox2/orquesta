export const BASE_DELAY_MS = 500;
export const MAX_DELAY_MS = 30000;

export function backoffDelay(attempt: number): number {
  return Math.min(BASE_DELAY_MS * 2 ** attempt, MAX_DELAY_MS);
}
