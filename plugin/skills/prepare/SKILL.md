---
name: prepare
description: Prepares a Git project for Orquesta by declaring its required checks and review policy.
disable-model-invocation: true
---

Use the task workflow to prepare the project in a linked worktree. Run the bundled `orquesta prepare` from the project root. When the developer wants the policy kept out of the repository, run `orquesta prepare --local` instead: it writes the policy to the Git common directory, which every worktree shares and CI never reads. Review the generated .orquesta.json against the existing CI and project guidance. Reuse the project's commands and wrappers. Scope checks and critical or performance paths by component. Request the task-specific inputs needed for worktrees if the project requires ignored development files. Record only the paths needed for development in .worktreeinclude. Exclude secrets and production settings.
