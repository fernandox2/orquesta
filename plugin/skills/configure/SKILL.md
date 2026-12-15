---
name: configure
description: Lets you choose which Orquesta changes to apply to this Claude Code account and git setup. Asks for confirmation before changing anything.
argument-hint: "[--statusline] [--explore] [--subagent-model] [--terminal] [--all] [--auto-cleanup] [--compact-window N|off] [--remove]"
disable-model-invocation: true
---

With `--remove` in `$ARGUMENTS`, run `orquesta configure --dry-run $ARGUMENTS`, show the output verbatim, ask for confirmation, and only then run it without `--dry-run`.

Otherwise:

1. Explain: "Orquesta measures by default. Turn on routing with `git config --global orquesta.route true`, and the worktree guard with `git config --global orquesta.isolate auto` (recommended), `block` (strict) or `ask`."
2. List each change with its effect, ask which to apply (preselect any in `$ARGUMENTS`), and wait for the answer:
   - Status line (`--statusline`): shows the account and quota; replaces a custom status line.
   - Explore agent (`--explore`): installs Orquesta's read-only `Explore`; keeps a custom one.
   - Subagent model (`--subagent-model`): subagents without a model use Sonnet.
   - Terminal commands (`--terminal`): adds `orquesta` to the shell startup file (the user PATH on Windows).
   - Automatic cleanup (`--auto-cleanup`): removes merged branches and worktrees when a session starts.
   - Earlier compaction (`--compact-window N`, at least 100000; `off` removes it): sets `autoCompactWindow`, so compaction runs near 92% of N. Compactions are more frequent and lose detail, while Orquesta's PreCompact hook, with routing on, asks the summary to keep the working state. A window `/autocompact` saved for one model takes precedence for that model, and configure names those models. `CLAUDE_CODE_AUTO_COMPACT_WINDOW` overrides both.
   - Routing: routes work between models.
   - Worktree guard: `auto` (recommended) requires a worktree for critical tasks and lets one session at a time edit the main checkout (under auto, the first session that edits the main checkout keeps it while it is active or has uncommitted changes there; other sessions use a task worktree), `block` (strict) always requires one, and `ask` asks first. Keep a level already in effect unless the user chooses another.
3. If any option with a flag was chosen, run `orquesta configure --dry-run` with those flags and show the output verbatim. Show the git config commands for the chosen levels too. Ask for confirmation.
4. If confirmed, run the same `orquesta configure` command without `--dry-run`, plus the git config commands for the chosen levels. Show the result. After `--terminal`, tell the user to open a new terminal.

Also tell the user:

- Install the plugin and run `/orquesta:configure` separately for each Claude Code account (each `CLAUDE_CONFIG_DIR`). The git config settings are not per account.
- Automatic cleanup is off by default. With `--auto-cleanup`, it runs when a session starts, at most once every 10 minutes per repo. It removes local branches and worktrees with merged PRs, removing worktrees only when they have no changes or processes in them, along with their containers labeled `orquesta.worktree=<name>`. It also fast-forwards the main checkout if it is on the default branch. It never deletes unmerged work. Enable it with `git config --global orquesta.cleanup true` and disable it for a repo with `git config orquesta.cleanup false`.
- With `--subagent-model`, subagents without a model use Sonnet through `CLAUDE_CODE_SUBAGENT_MODEL=sonnet` in `settings.json`, unless a setting or environment variable already defines it. To keep the director's model, set it to `inherit`.
- To undo the account changes, run `orquesta configure --remove`. It does not unset the git config settings.
