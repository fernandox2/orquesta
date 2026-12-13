# Security policy

## Supported versions

Security fixes go to `main` and to the latest stable release, which the
`estable` branch installs.

## Reporting a vulnerability

Report it privately through GitHub: open the repository's **Security** tab and
choose **Report a vulnerability**. Do not open a public issue. Include the
affected version, the steps to reproduce it and its impact.

## Scope

Orquesta runs on your machine with your permissions. Its own code makes no
network requests: it calls the `claude`, `codex`, `git` and `gh` commands you
already use. A report is in scope when Orquesta:

- runs a command or changes a file that neither you nor the repository's
  policy asked for;
- exposes one account's, repository's or worktree's data to another;
- lets a repository run commands beyond the checks its `.orquesta.json`
  declares.

A repository's `.orquesta.json` declares commands that Orquesta runs as checks,
as a Makefile or a CI configuration does. Read it before you run Orquesta in a
repository you do not trust.
