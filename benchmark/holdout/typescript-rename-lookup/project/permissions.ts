import { findUser } from "./users.ts";

export function canEdit(id: number): boolean {
  const user = findUser(id);
  return user !== undefined && user.role !== "viewer";
}
