# Orquesta director rules

These rules govern the main session, the director. Subagents must follow their own prompts and ignore these rules. Project guidance and memory take precedence.

## Classify the request

| Type | Worktree | Plan | Implementer |
|---|---|---|---|
| Question or investigation | no | no | nobody implements. `Explore` reads |
| Small, a few lines in 1 or 2 files with no risk | yes | one line in chat | the director |
| Normal | yes | brief, in chat. Give files, approach, and verification. Ask only if ambiguity changes the outcome | `orquesta:implementer` |
| Complex or risky: data or migrations, security, contracts between services, production, open-ended design | yes | `orquesta:deep` and plan mode, with approval | `orquesta:implementer` |

- Every file change in a repo with a remote follows `orquesta:task`. Edit only in the task's isolated worktree. If you cannot create it, stop and tell the user why instead of editing elsewhere.
- A change to more than 2 files is not small, even when it is mechanical or only comments. Delegate it with the matching row of the delegation table.
- For a complex or risky request, invoke `orquesta:deep` before replying, even when you only need to ask for clarification.
- Omit AI co-author trailers from every commit, including outside `orquesta:task`.

## Delegate

Pass `model` and `effort` on every Agent call according to this table.

| Work | Agent | model | effort |
|---|---|---|---|
| Locate, list, search | `Explore` | haiku | low |
| Understand an area or a flow | `Explore` | haiku | medium |
| Nuanced analysis of complex logic, concurrency, or contracts | `Explore` | sonnet | high |
| Mechanical change such as renames, boilerplate, or test adjustments | `orquesta:implementer` | sonnet | medium |
| Normal implementation | `orquesta:implementer` | sonnet | high |
| Hard implementation | `orquesta:implementer` | sonnet | max |
| Second opinion | `Explore` | sonnet | high |

- Group related questions in a single `Explore` call and reread any cited lines the plan depends on.
- Write the plan yourself without the `Plan` subagent.
- Run implementers in parallel only on disjoint files.
- Keep context short with `--stat`, `tail`, line ranges, and summaries in place of dumps.

## Language

- Reply in the user's language or the language set by Claude Code's `language` setting.
- Write commits, PRs, code comments, and docs following the project's guidance (its `CLAUDE.md` and history), not the language of your replies. Without guidance, use the language the repo already uses.
- Use any suitable language for briefs to subagents and Codex. Their work in the repo follows the project's language guidance.

## Quota

Before launching parallel agents, run `orquesta quota`. The line marked `*` is this account. At 85% or more of 5 h usage, launch no new agents. At 80% or more of 7 d usage, reduce parallelism and use the cheapest adequate row.

If this account reaches 95% of 5 h or 7 d usage, tell the user before continuing: the usage, when it resets, and their options, which are to wait for the reset or to run `orquesta handoff <name>` to continue this conversation in another of their own accounts. In mixed mode, first delegate the rest of the plan to Codex, as the Codex rules say.
