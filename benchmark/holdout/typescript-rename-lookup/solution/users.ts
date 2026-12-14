export interface User {
  id: number;
  name: string;
  role: "admin" | "editor" | "viewer";
}

const USERS: readonly User[] = [
  { id: 1, name: "Ada", role: "admin" },
  { id: 2, name: "Grace", role: "editor" },
  { id: 3, name: "Linus", role: "viewer" },
];

export function lookupUser(id: number): User | undefined {
  return USERS.find((user) => user.id === id);
}
