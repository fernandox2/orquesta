---
name: prepare
description: "Prepares the current project for Orquesta with .worktreeinclude, exclusions for .claude/worktrees/, and an Orquesta section in the project's CLAUDE.md."
disable-model-invocation: true
---

Prepare this project for Orquesta. Follow `orquesta:task` for the worktree and PR. Make this change in a worktree and submit it in a PR, with no edits to the main checkout.

First check what the project already has (`.worktreeinclude`, `.gitignore`, `.gcloudignore`, `.dockerignore`, and its `CLAUDE.md`). Add only what is missing.

1. **`.worktreeinclude`.** Ask which files ignored by Git each worktree needs, typically development `**/.env` files. Never include production credentials or backups. Use the answer to create or complete the file at the repo root, with one pattern per line.
2. **Exclusions.** Add `.claude/worktrees/` to `.gitignore` and any existing deployment exclusions (`.gcloudignore`, `.dockerignore`, etc.). Before changing a deployment exclusion, warn the user if the edit can trigger a deployment.
3. **Project `CLAUDE.md`.** Add a short “Orquesta” section with the missing items below. Ask for anything you cannot determine from the repo.
   - How to run tests.
   - Wrappers for heavy commands such as builds and test suites.
   - Whether to ask before committing.
   - The CI wait script, if one exists.

Finish with a summary of your changes and what you left intact.
