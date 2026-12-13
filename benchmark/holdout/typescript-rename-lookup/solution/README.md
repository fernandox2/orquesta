# Accounts

A tiny user directory.

- `lookupUser(id)` returns the user with that id, or `undefined`.
- `greet(id)` builds a greeting from `lookupUser`.
- `canEdit(id)` allows admins and editors, using `lookupUser`.
