# Bot Bros

**A crew of Claude Code plugins that keep agent-written code honest.**

Agents write a lot of code fast. Left alone they narrate every line in comments, write
PR descriptions nobody reads, merge their own work past red checks, and ship UI that
fails contrast. You can fix each of those once, in one repo — and then you start a second
repo and fix them all again.

Bot Bros is the second repo's fix. Each rule lives here once; every project installs it.
Improve a rule, and every project gets the improvement — as a pinned, bot-bumped PR it
can go red on, never as a surprise on `main`.

## Install (about a minute)

In any repo, new or existing:

```text
/plugin marketplace add pixieofhugs/bot-bros
/plugin install bros@bot-bros
/bros:setup
```

Setup looks at your repo, installs what's missing (asking first), asks a few questions
with a recommended answer for each, and writes one config file: `.bros.toml`. The only
thing you might type yourself is a GitHub login.

## The crew

| Bro | Does | Status |
|---|---|---|
| **bros** | `/bros:setup` — installs and configures the rest | v0 |
| **hush** | Comment budget + PR-body budget. Agents stop narrating. | v0 |
| **bouncer** | Merge guard (owner's PR, green checks, a review), protected paths, safe issue-comment reading, GitHub hardening audit | v0 |
| **foreman** | The `reviewer` and `triage` agents, `bros merge`, `bros stack`, `bros board`, `bros reap`, and the `planner-bot`, `builder-bot`, `merge-bot`, `bug-bot` and `git-reaper` skills | v0 |
| **squint** | The `/squint:squint` skill (contrast, design fidelity, payload budget) and the [`@pixieofhugs/squint`](packages/squint) npm package: WCAG maths, CSS vars per theme, a rendered-page scanner | v0 |
| **ratchet** (CLI) | Lint findings may only shrink: per file and rule, both ways, no cheating | v0 |
| **snek / tsk** | Python / TypeScript rules and lint-on-edit | planned |

foreman's bots are the generic loop. What only your repo knows (which writer agents own which
files, how to shoot a UI change, where the ADRs live) goes in planning, build and merge notes
that your `CLAUDE.md` routes to. A bot with no notes says what it skipped.

## How it's built

Two layers, on purpose:

- **Advice** — skills, agents and hooks that shape how an agent works. Plugins; they float
  to the latest version, because better advice never breaks a build.
- **Enforcement** — the `bros` CLI, run in CI through this repo's GitHub Action at a pinned
  tag. Dependabot bumps the tag, so a stricter rule arrives as a PR.

Nothing fails silently. A hook that can't run — `bros` missing, no `.bros.toml`, `gh`
logged out, a payload it can't read — says what broke and how to fix it, to the agent,
which can then fix it for you.

Everything that *enforces* is a plain CLI, so it works whatever wrote the code — Claude,
another agent, or a person. The Claude-specific parts are thin wrappers around it.

```yaml
# .github/workflows/bros.yml (setup writes this)
- uses: pixieofhugs/bot-bros@<commit-sha> # v0.2.0
  with: { command: "comments origin/${{ github.base_ref }}" }
```

## CLI

| Command | Does |
|---|---|
| `bros check [--all]` | Runs the `[[check]]` commands whose `paths` match your changes; last line is a quotable verdict |
| `bros comments [base]` | Comment budget on the branch: `max(floor, ratio × code)` new comment lines per file |
| `bros comments --hook` | Same, per edit, as a Claude Code hook |
| `bros merge <N>... [--queue FILE]` | Lands PRs: readies, updates, waits for green, needs a `blocking=0` review at the current head, retargets any PR stacked on it, then merges through bouncer's guard. A PR touching `[merge] ui` globs also needs `.claude/reviews/shots/<N>/`. Queue mode stops at the first that doesn't land |
| `bros stack <N>...` | Merges the PRs onto the base, in order, in one persistent `<repo>-stack` worktree and runs `bros check --all` there: branches that pass alone can fail together |
| `bros pr-body` | Warns when a PR body passes `[pr_body] words` |
| `bros issue <N>` | An issue with only collaborators' comments; strangers' text never reaches the agent |
| `bros board [--repo OWNER/NAME]` | The open `ready-for-agent` issues in one table: open blockers, the PR in flight, size, and the newest collaborator `Verified-at` stamp |
| `bros reap [--json]` | git-reaper's survey: every worktree and local branch as REMOVE / REVIEW / KEEP with a reason, from exit-checked signals and a fresh PR list. Changes nothing |
| `bros audit` | GitHub hardening check: ✓/✗/? per setting, with the command that fixes each ✗ |
| `bros guard <paths\|issue-comments\|merge>` | Runs a bouncer hook for another harness (OpenCode, git hooks) — same file the plugin runs |
| `bros ratchet [name] [--shrink\|--init]` | Linter findings (ruff, eslint JSON) per `path::code` may only shrink, and so may the allowlist against `base`. Refuses rule-less suppressions; for ruff, also config that switches rules or files off and unpinned `select`/line length. Not covered yet: eslint config files, per-rule limits, notebooks |
| `bros scrub [--hash <word>]` | Fails on emails, home-directory paths, or denied words in tracked files. `[scrub] deny_sha256` refuses a word without publishing it |

## Contributing

`bros check --all` runs everything CI runs: the suite (including an end-to-end run against `tests/fixture/` — a
tiny Python + TypeScript project that stands in for "some other repo" so nothing
project-specific sneaks into a rule), the scrub, the ruff ratchet, the comment budget and the
squint package's tests.

MIT licensed.
