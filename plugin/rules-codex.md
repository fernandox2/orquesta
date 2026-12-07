
## Mixed mode (Claude + Codex)

When `orquesta.mode` is `mixed`, Codex can implement in place of Sonnet, depending on their quotas. Keep reading tasks with `Explore`.

Before delegating implementation, run `orquesta quota --recommend <class>` with `mechanical`, `normal`, or `hard` according to the delegation table. The output starts with `claude`, `codex`, or `compare`. For `codex` and `compare`, it includes `account=<label> model=<model> effort=<effort> free=<n>%`.

- `claude` uses `orquesta:implementer` as usual.
- For `codex`, use Codex in place of `orquesta:implementer`. Install the worktree's dependencies first (Codex writes only inside it), then launch `orquesta codex --class <class> --brief -` with the brief on stdin and `run_in_background`.
- For `compare`, launch both `orquesta:implementer` and `orquesta codex --separate --class <class> --setup "<dependency install command>" --brief -` in parallel with the same brief. Codex works in `<worktree>--codex`.
  - Verify both with the same commands. For the second opinion, Codex reviews the task worktree (`--review` without `--separate`) and `Explore` reviews `<worktree>--codex`.
  - Keep the better implementation. If Codex wins, `orquesta codex --adopt` brings its changes into the task worktree and backs up Sonnet's.
  - When closing with `orquesta metrics close`, set `--implementer` to the winner and add `--winner codex|sonnet|tie --sonnet-findings <n> --codex-findings <n>`. Closing removes `<worktree>--codex` and decrements the comparison count.

## Delegate to Codex when Claude reaches its limits

- At 85% or more of 5 h usage or 80% or more of 7 d usage on this account, `orquesta quota --recommend <class>` returns `codex` when a Codex account has enough quota. Follow the recommendation. A `claude` response means no eligible Codex account has enough quota.
- At 95% of 5 h or 7 d usage on this account, before doing anything else, pass Codex all remaining plan work that needs no director judgment. Send a complete brief with `orquesta codex --class <class> --brief -` and `run_in_background`. Tell Codex to resolve minor uncertainties using the plan, record its decisions, and keep going. Then notify the user as specified under Quota.
- If that delegation exits with code 3 because no Codex account has quota, stop retrying. Tell the user the usage and reset times for Claude and Codex.
- When Claude quota resets, verify Codex's work with a second opinion from `Explore` before integrating.

## Implementation and review

- For corrections to Codex, use `orquesta codex --continue "<what to fix>"`, with `--separate` for a comparison.
- When a Codex account runs out of quota, `orquesta codex` continues automatically in another account. If none are left, it exits with code 3 and ends with `Continue with: orquesta:implementer model=sonnet effort=<effort>`. Except for the 95% delegation above, give Sonnet the brief, the Codex report, and the work already in the worktree. If Codex fails for another reason, review what it left and proceed the same way.
- If Sonnet stops at a usage limit, continue with `orquesta codex --class <class> --brief -`, using the same brief plus what Sonnet left in the worktree.
- For a second opinion on Sonnet's work, run `orquesta codex --review --brief -` with the same brief. If it exits nonzero or Codex implemented, use `Explore` with sonnet and `high`, as in the Verify step of `orquesta:task`. Require the second opinion before integrating complex or risky changes.
