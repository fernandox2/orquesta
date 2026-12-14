import { lookupUser } from "./users.ts";

export function canEdit(id: number): boolean {
  const user = lookupUser(id);
  return user !== undefined && user.role !== "viewer";
}
