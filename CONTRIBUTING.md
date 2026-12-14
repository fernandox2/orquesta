# Contributing to Orquesta

Issues and pull requests are welcome. Open an issue before starting a new
feature or a change in behavior. Bug fixes and documentation corrections can go
straight to a pull request.

A change to routing or to the director's behavior needs
[end-to-end benchmark](benchmark/README.md#end-to-end-trials) evidence before
it reaches a stable release.

## Development

You need Git, Python 3.8 or later, and a shell compatible with Bash 3.2. The
benchmark fixtures also need Node and Go. Run the same checks as CI:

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

Tests run in temporary directories with fake provider executables, so they
never call a model. To try your checkout in Claude Code without installing it,
run `CLAUDE_CONFIG_DIR=$(mktemp -d) claude --plugin-dir ./plugin`.

## Conventions

- Write code, CLI messages, docs, commits and pull requests in English. Update
  `README.md` and `README.es.md` together.
- Use only the Python standard library.
- Add a test for each change in behavior.
- Comment only a reason that the code cannot show.
- Keep personal paths, accounts and data out of the repository.
- Document a change in the same pull request as its code, with an entry at the
  top of `CHANGELOG.md`.
- Follow the [stability policy](README.md#stability) when a change touches the
  public interface.
