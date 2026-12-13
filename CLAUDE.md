# Orquesta development

Orquesta has two provider-specific plugins. This guide covers the shared development workflow. The Claude session rules live in `plugin/rules.md`.

## Structure

| Path | Purpose |
|---|---|
| `.claude-plugin/marketplace.json` | Marketplace manifest pointing to `./plugin` |
| `plugin/.claude-plugin/plugin.json` | Plugin manifest. Its `version` determines the Claude release tag. See [Release Claude Code](#release-claude-code). |
| `CHANGELOG.md` | Changes and dates for each release |
| `plugin/rules.md` | Brief session rules. The task skill supplies change-specific instructions. |
| `plugin/agents/`, `plugin/skills/`, `plugin/hooks/hooks.json` | Plugin components loaded by Claude Code |
| `plugin/extras/Explore.md` | Read-only agent. Plugins cannot replace the built-in `Explore`, so `orquesta configure` copies it to the account. |
| `plugin/bin/orquesta`, `plugin/bin/orquesta.cmd` | Launchers for POSIX shells and for cmd and PowerShell on Windows |
| `plugin/lib/orquesta_main.py` | Subcommand table, dispatch, and version |
| `plugin/lib/cmd_*.py` | Implementation of each `orquesta` subcommand |
| `plugin/lib/orquesta_platform.py` | Platform-specific paths, processes, links, and operations |
| `plugin/lib/orquesta_cuenta.py` | Stable copy of the launchers, commands and libraries, shell scripts, manifest, rules, implementer, and `extras/Explore.md`. Used by `orquesta configure` and `orquesta hook session-start`. |
| `plugin/lib/orquesta_registro.py` | Data directory (`ORQUESTA_DATA`), task identity, `metricas.jsonl` and `cuota.jsonl` logs, and three read states (data, no data, and unknown format) |
| `plugin/lib/orquesta_route.py`, `plugin/lib/orquesta_policy.py`, `plugin/lib/orquesta_ledger.py` | Shared routing, verification policy and local task measurements |
| `plugin/lib/orquesta_provider.py` | Claude's native command, usage and quota adapter |
| `codex-plugin/` and `scripts/build_codex.py` | Codex manifest, skill, hooks and native adapter. The builder bundles the same core and creates an independent marketplace. |
| `benchmark/` and `scripts/benchmark.py` | Reproducible direct and routed trials, with acceptance measured independently |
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
python3 scripts/build_codex.py
python3 scripts/benchmark.py --offline
claude plugin validate .
claude plugin validate plugin
sh -n plugin/bin/orquesta
bash -n plugin/shell/orquesta.sh
zsh -n plugin/shell/orquesta.zsh
```

Unit tests run in temporary directories with fake provider executables and accounts. Public benchmark fixtures require Python, Node and Go. Include a test for each behavior change.

## Release Claude Code

1. A PR bumps `version` in `plugin/.claude-plugin/plugin.json` and adds its entry at the top of `CHANGELOG.md`. Follow semver (PATCH for fixes, MINOR for compatible additions, MAJOR for breaking changes). Set `version` only in `plugin.json`, not in the marketplace entry.
2. Merge when CI is green.
3. From a clean, up-to-date checkout of main, run `claude plugin tag plugin --dry-run` and then `claude plugin tag plugin --push`.
4. Publish a GitHub release for the tag. Mark release candidates as prereleases and keep them on their tags.
5. For a stable release, publish the provider benchmark result and fast-forward `estable` to the stable tag with `git push origin "orquesta--v<version>^{commit}:refs/heads/estable"`.

The stable marketplace follows `estable`. Stable promotion normally requires a passing [provider release check](benchmark/README.md#holdout-evidence). Claude 3.0.0 was promoted from rc.7 with a maintainer-approved exception for that release. The [release measurement](benchmark/README.md#claude-300-release-measurement) records the unmet criteria.

## Release Codex

Build the local marketplace with `python3 scripts/build_codex.py`. Update
the matching version in the Codex manifests for a release. Test installation
with `codex plugin marketplace add ./dist/codex` and
`codex plugin add orquesta-codex@orquesta-native`. Codex has its own benchmark
qualification and release cycle.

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

To test either provider end to end, use the public benchmark cases with
its launcher, or run `orquesta run --brief -` inside an authorized worktree
with `ORQUESTA_DATA` pointed at a temporary directory. These tests use real quota.
