import { findUser } from "./users.ts";

export function greet(id: number): string {
  const user = findUser(id);
  return user ? `Hello, ${user.name}!` : "Hello, guest!";
}
