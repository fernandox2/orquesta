---
name: configure
description: Sets up Orquesta for this Claude Code account (status line, Explore agent, model, terminal commands). Asks for confirmation before changing anything.
argument-hint: "[--auto-cleanup] [--no-explore] [--statusline] [--remove]"
disable-model-invocation: true
---

Set up Orquesta for the current account. A plugin cannot set the status line or model, replace the `Explore` agent, or add commands to the terminal. Use `orquesta configure` for those changes.

1. Run `orquesta configure --dry-run $ARGUMENTS` and show the output verbatim.
2. Briefly explain the proposed changes and any warnings. Ask whether to apply them and wait for the answer.
3. If the user agrees, run `orquesta configure $ARGUMENTS` without `--dry-run` and show the result.
4. Tell the user to open a new terminal to use `orquesta`.

Also tell the user:

- Install the plugin and run `/orquesta:configure` separately for each Claude Code account (each `CLAUDE_CONFIG_DIR`).
- Automatic cleanup is off by default. With `--auto-cleanup`, it runs when a session starts, at most once every 10 minutes per repo. It removes local branches and worktrees with merged PRs, removing worktrees only when they have no changes or processes in them, along with their containers labeled `orquesta.worktree=<name>`. It also fast-forwards the main checkout if it is on the default branch. It never deletes unmerged work. Enable it with `git config --global orquesta.cleanup true` and disable it for a repo with `git config orquesta.cleanup false`.
- To undo the setup, run `orquesta configure --remove`.
