# Orquesta development

Orquesta is a Claude Code plugin with its own marketplace. This guide is for Orquesta developers. The director's rules live in `plugin/rules.md`.

## Structure

| Path | Purpose |
|---|---|
| `.claude-plugin/marketplace.json` | Marketplace manifest pointing to `./plugin` |
| `plugin/.claude-plugin/plugin.json` | Plugin manifest. Its `version` determines what the team receives. See “Release a version.” |
| `CHANGELOG.md` | Changes and dates for each release |
| `plugin/rules.md` | Director rules. Claude Code skips a plugin's `CLAUDE.md`, so `orquesta hook session-start` delivers the rules, capped at 10,000 characters including `rules-codex.md`. |
| `plugin/rules-codex.md` | Additional rules for `orquesta.mode mixed` |
| `plugin/agents/`, `plugin/skills/`, `plugin/hooks/hooks.json` | Plugin components loaded by Claude Code |
| `plugin/extras/Explore.md` | Read-only agent. Plugins cannot replace the built-in `Explore`, so `orquesta configure` copies it to the account. |
| `plugin/bin/orquesta`, `plugin/bin/orquesta.cmd` | Launchers for POSIX shells and for cmd and PowerShell on Windows |
| `plugin/lib/orquesta_main.py` | Subcommand table, dispatch, and version |
| `plugin/lib/cmd_*.py` | Implementation of each `orquesta` subcommand |
| `plugin/lib/orquesta_platform.py` | Platform-specific paths, processes, links, and operations |
| `plugin/lib/orquesta_cuenta.py` | Stable copy of the launchers, commands and libraries, shell scripts, manifest, rules, implementer, and `extras/Explore.md`. Used by `orquesta configure` and `orquesta hook session-start`. |
| `plugin/lib/orquesta_registro.py` | Data directory (`ORQUESTA_DATA`), task identity, `metricas.jsonl` and `cuota.jsonl` logs, and three read states (data, no data, and unknown format) |
| `plugin/lib/orquesta_codex.py` | Codex accounts and quota, and the implementation recommendation |
| `plugin/lib/orquesta_transcripciones.py` | Reads saved conversations for `orquesta tokens` and `orquesta metrics` |
| `plugin/shell/orquesta.sh`, `plugin/shell/orquesta.zsh` | Add the stable launcher's directory to the PATH. The 1.x zsh setup also indicates the new command names. |
| `plugin/evals/` | Director evals. Each case has a directory (`prompt.md`, `scaffold.sh`, `graders/`). Other files include the sample repos in `_comun/repo.sh`, the `correr.sh` runner (runs `claude plugin eval` with a clean `PATH`), `resumen.py` (summarizes and compares runs), and [the eval guide](plugin/evals/README.md) (case coverage, cost, and manual tests). |
| `test/test_*.py` | `unittest` tests |
| `test/evals.test.sh` | Tests for eval tools (`trazas.py`, `resumen.py`, `idiomas.py`, and `correr.sh`) on macOS and Linux only |

## Conventions

- The repo is in English, including new code, CLI messages, docs, commits, and PRs.
- `README.md` and `README.es.md` change in the same PR.
- Existing internal names, including Spanish identifiers in older code and data keys on disk, stay as they are.
- Replies to the user follow Claude Code's `language` setting.
- Add code comments only to explain a reason that cannot be inferred.
- Keep Bash compatible with 3.2 (the macOS version). Use Python 3.8 or later with only the standard library.
- Use generic names and paths. Keep personal paths, accounts, and data out of repo files.
- Use the namespaced agent and skill names in rules and skills (`orquesta:implementer`, `orquesta:task`, `orquesta:deep`, `orquesta:configure`, `orquesta:prepare`). `Explore` keeps its unprefixed name.

## Tests

```sh
python3 -m unittest discover -s test -p "test_*.py"
bash test/evals.test.sh
claude plugin validate .
claude plugin validate plugin
sh -n plugin/bin/orquesta
bash -n plugin/shell/orquesta.sh
zsh -n plugin/shell/orquesta.zsh
```

Tests run in temporary directories with a fake `HOME` and never touch the real accounts or repos. Include a test for each behavior change.

## Release a version

1. A PR bumps `version` in `plugin/.claude-plugin/plugin.json` and adds its entry at the top of `CHANGELOG.md`. Follow semver (PATCH for fixes, MINOR for compatible additions, MAJOR for breaking changes). Set `version` only in `plugin.json`, not in the marketplace entry.
2. Merge when CI is green.
3. From a clean, up-to-date checkout of main, run `claude plugin tag plugin --dry-run` and then `claude plugin tag plugin --push`.
4. Fast-forward `estable` to the tag with `git push origin "orquesta--v<version>^{commit}:refs/heads/estable"`.

GitHub installs receive changes on main only after a version bump.

## Follow main

Maintainers load their main checkout as a local marketplace, which reads the current files each session. In each account, run these commands.

```sh
claude plugin marketplace remove orquesta
claude plugin marketplace add "<path to the main checkout>"
claude plugin install orquesta@orquesta
```

Keep the checkout on main and up to date. Leave the files installed by `/orquesta:configure` alone.

## Manual testing

`claude --plugin-dir ./plugin` loads the plugin without installing it. To use a separate test account, run `CLAUDE_CONFIG_DIR=<temporary directory> claude --plugin-dir ./plugin`.

Automated tests use a fake `codex`. To test against real Codex, use a sample repo with a remote, a worktree, and `ORQUESTA_DATA=<temporary directory>`. Run `orquesta codex --brief -` from the worktree. This uses real quota.
