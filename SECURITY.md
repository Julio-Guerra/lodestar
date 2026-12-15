# Security

Lodestar runs hooks on your machine with your user's permissions, inside Claude Code sessions. It reads and writes only inside the git repository you work in (its working folder `.claude/work/<branch>/`, plus a spec file when you ask for specs in the repository) and reads Claude Code's settings to avoid running its hooks twice. It makes no network call.

## What Lodestar is not

Lodestar is a guardrail against drift, not a security boundary. Its shell guard is best effort: a determined agent can get around it, and Claude Code settings such as `disableAllHooks` can turn hooks off. What it guarantees is that "done" can't be reached without a verdict sealed to the current code (see [Known limitations](docs/limitations.md)).

## Reporting a vulnerability

Please report security issues privately through the repository's "Report a vulnerability" button (GitHub private security advisories) rather than in a public issue. Include what you ran, what happened and what you expected. You'll get an answer within a week.
