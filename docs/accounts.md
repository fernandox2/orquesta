# Using several accounts

Use only accounts you own and are entitled to use, and check your plan's terms before moving work between accounts.

Account discovery and setup are described in [Several accounts](../README.md#several-accounts).

## Picking an account for a task

`orquesta task <name>` runs in the current account: `CLAUDE_CONFIG_DIR`, or `~/.claude` when it is unset.

- `--account <label>` runs the task in that account.
- `--account auto` picks the account with the most remaining quota.
- `git config --global orquesta.accountPick auto` makes that the choice whenever `--account` is not given. Leave out `--global` to set it for one repo.

`auto` is reserved, so an account in `~/.claude-auto` cannot be selected by label in `orquesta task`.

## Handoff between accounts

`orquesta handoff <name> [--to <account>]` transfers the conversation to another of your accounts.

1. It finds worktree `<name>` in the repo's `.claude/worktrees/`.
2. It uses the account with the most recent conversation for that worktree as the source. The destination is the account specified by `--to`. With no `--to`, `orquesta quota --pick` chooses the account with the most remaining quota, skipping the source and any signed-out accounts.
3. It copies the conversation, its subagent directory, and tool results to the destination. It preserves destination files newer than the source and leaves the source intact.
4. It opens `claude --resume <id>` in the worktree with the destination account and the same model and permission mode as `orquesta task` (`ORQUESTA_MODEL` and `ORQUESTA_PERMISSION_MODE`).

If a process is still in the worktree, the command advises closing the previous session and proceeds. With `--dry-run`, it shows the files it would copy and the session it would resume.

## Shared memory across accounts

Each account saves its own project memory, so sessions in different accounts cannot see what others learn. `orquesta memory` shares one memory per project across accounts using links.

- `orquesta memory status` shows how each account's memory relates to the central memory.
- `orquesta memory merge <source-account> <central-account> [--dry-run] [--project <text>]` merges the source account's memory into the central memory and creates links. It first backs up what it replaces to `<account>/orquesta/respaldo-memoria/`. `<account>/orquesta/memoria-central` records which memory is central. With `--dry-run`, it previews the changes.
- `orquesta memory link` links projects that are not yet connected to the central memory.

After merging, each new session runs `orquesta memory link --quiet` in the background if `<account>/orquesta/memoria-central` exists. This links new projects at session start only, excluding `/clear` and compaction.
