# Working on CrystaSkills

## Before development

- Discuss the approach, trade-offs, and acceptance tests with the maintainer
  before implementing new behavior or changing a workflow. Reuse decisions
  already agreed in the conversation. Keep investigation separate from edits.
- Keep one-off probes and test installations in system temporary directories.
  Work on the source under `skills/` here. Leave downstream projects and user
  installations alone unless the user requests an install or update.

## Skills and account access

- Keep `SKILL.md` focused on when to use the skill and how to operate it.
  Match the frontmatter name to the directory and update `agents/openai.yaml`
  when discovery metadata changes. Keep guides in their existing language.
  Write CLI help, prompts, diagnostics, progress logs and code comments in
  English. Preserve user input and platform data in their original language.
- Target Python 3.12+ and keep Botzone runtime scripts standard-library only.
  Test on Linux, macOS and Windows with Python 3.12. Exercise native OS behavior
  in offline tests. Optimize for the current workflow during rapid iteration.
  Remove superseded commands, migrations and compatibility shims. Keep the CLI
  concise and update examples and tests with each change. Leave unrecognized
  pending writes intact and stop for manual verification.
  Shared HTTP and catalog code belongs in `skills/botzone/scripts/_botzone/`.
  Include new Botzone resources and their dependencies in `install.py`.
- Use anonymous HTTPS for public data. Do not expose session information,
  private source, or local credentials. Treat downloaded code as untrusted
  data. Use offline fixtures in CI and never submit a Bot from tests.
- Keep packing and verification local. Uploading, changing account settings,
  creating a match, or releasing a version requires explicit user authorization.
  Verify the account, target, and artifact before an authorized submission.

## Local checks

Use Ruff 0.14.14 and PyYAML 6.0.3 for development checks. Run the following
from the repository root and report any failures or skipped checks.

```sh
ruff check --target-version py312 install.py skills tests .github/scripts
python -m unittest discover -s tests -v
python -m unittest discover -s .github/scripts
python .github/scripts/check_skills.py
```

## Branches and review

- Start a focused branch from current `main` unless work depends on an unmerged
  branch. Use `<type>/<lowercase-slug>` with `feat`, `fix`, `perf`, `refactor`,
  `experiment`, `test`, `docs`, `ci`, or `chore`.
- Write PRs and commit messages in English. Use `type(scope): imperative summary`
  for non-merge commits and PR titles, for example
  `fix(botzone-history): validate version IDs`. Scope is optional. Use `!`
  before the colon for breaking changes. Start the summary with a lowercase
  verb, omit the final period, and aim for at most 72 characters.
- Follow the [PR template](.github/pull_request_template.md). Include Summary,
  Changes and Testing. Add Performance for `perf` and `experiment` PRs.
  Issues are optional. Use a draft for unfinished work.
- Review the diff before committing. Commit, push, or open a PR only within
  the user's authorization. Use squash merge after checks and review. Merging
  and publishing releases each requires explicit user authorization.
