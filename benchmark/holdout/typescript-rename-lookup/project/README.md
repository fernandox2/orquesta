# Accounts

A tiny user directory.

- `findUser(id)` returns the user with that id, or `undefined`.
- `greet(id)` builds a greeting from `findUser`.
- `canEdit(id)` allows admins and editors, using `findUser`.
