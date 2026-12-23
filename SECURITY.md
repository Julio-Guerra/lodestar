# Security

Lodestar runs hooks on your machine with your user's permissions, inside Claude Code sessions. In the git repository you work in, it writes only its working folder `.claude/work/<branch>/`, one line in `.git/info/exclude`, and a spec file when you ask for specs in the repository. It reads Claude Code's settings to avoid running its hooks twice. Outside the repository, it writes in two places: a copy of Lodestar that isn't the installed plugin (such as a repository's own copy) writes run-once markers to the system temp folder (`lodestar-hooks/`), so the same hook doesn't run twice; and `migrate.sh`, when you run it, writes backups under the Claude config folder (`~/.claude`, or `$CLAUDE_CONFIG_DIR`): a copy of `settings.json` and a folder holding the old install's files. It makes no network call.

## What Lodestar is not

Lodestar is a guardrail against drift, not a security boundary. Its shell guard is best effort: a determined agent can get around it, and Claude Code settings such as `disableAllHooks` can turn hooks off. It notices changes to the intent and to its own records rather than preventing them: short of an agent forging those records, "done" isn't reached without a verdict sealed to the current code (see [Known limitations](docs/limitations.md)).

## Reporting a vulnerability

Please report security issues privately through the repository's "Report a vulnerability" button (GitHub private security advisories) rather than in a public issue. Include what you ran, what happened and what you expected. You'll get an answer within a week.
