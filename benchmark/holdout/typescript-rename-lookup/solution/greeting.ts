import { lookupUser } from "./users.ts";

export function greet(id: number): string {
  const user = lookupUser(id);
  return user ? `Hello, ${user.name}!` : "Hello, guest!";
}
