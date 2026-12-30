---
paths:
  - "skills/**"
  - "tests/test_skills.py"
  - "tools/title_rules.py"
  - "tests/test_title_rules.py"
---

# Beads-workflow skills design notes

Path-scoped: Claude Code loads this file when a matching path is read.
The one-paragraph summary lives in the root `CLAUDE.md`; this is the
rationale an editor needs. Keep new design notes here, not there.

Seven Claude Code skills, one directory each under `skills/<name>/SKILL.md`.
Six moved here from the owner's private dotfiles (beads-utils-3bf.2), where
they had run as `~/.claude/commands/*.md` since 2026-03; `/review-titles` was
written here (beads-utils-wnb). They divide the work of a session and are not
interchangeable:

| Skill | Scope | When |
| --- | --- | --- |
| `/start-task` | one task | Before writing code. Interviews first, then creates and claims a bead, and waits for a go-ahead. |
| `/finalize` | one task | When a bead's work is done. Self-review, tests, gates, a senior review, a commit once the user has run the work, then `bd close` (after the merge, if there is a pull request). Runs per bead. |
| `/close-shop` | the **session** | Once, at the end. Audits every standing memory and every open bead before adding anything new. |
| `/defer` | one bead | Parks a bead without closing it, recording the gate for revisiting. The hook `defer-hint.sh` points at it. |
| `/review-titles` | the open beads | Checks each title against `title-rules.md` and the code, says which are kept, then retitles the rest one at a time on a one-word answer. |
| `/status` | the project | A twenty-line orientation. |
| `/changelog` | the repo | A changelog entry for the range since the last tag, in the file's own style. |

## Why skills, linked by directory, and not a plugin

Plugin commands are always typed `/<plugin>:<name>`; the docs give no alias
mechanism. These are typed many times a day, so they stay bare. A personal
skill in `~/.claude/skills/<name>/SKILL.md` answers to `/<name>`, and a
*symlinked* skill directory loads the same way (verified 2026-11-09 with a
throwaway `/zz-probe` skill, linked and then removed). So `make
install-claude` links each `skills/<name>` directory into
`~/.claude/skills/`, refusing to replace anything that is not already a
symlink, as `install` does for scripts. The repo stays the single source;
an edit takes effect at the next session with no reinstall.

## Extensions: two places, user first

`/start-task`, `/finalize`, `/defer`, `/close-shop` and `/review-titles` read
an extension file and follow it, from two places in order:

1. `~/.claude/skill-extensions/<name>.md`, the user's own: standing
   permissions and conventions that hold in every project.
2. `.claude/skill-extensions/<name>.md` in the project: that project's steps
   (type regeneration, always-check documents).

The user level exists because of the port: the dotfiles `/close-shop`
carried the owner's standing permission to push beads data and memory
commits without asking. A public skill cannot grant that, so it now says
"pushing is the user's call" and defers to the user's extension, where the
owner's carve-out lives. `tests/test_skills.py` holds the line: the public
`/close-shop` grants itself nothing. The one push it makes without asking is
the memories repo's, through `commit-memories.sh`: that is the push the
SessionEnd hook makes anyway whenever the repo has an upstream, so the
upstream the user configured is the consent, and the skill says so rather
than pretending it never pushes.

## The title rules are a file, not a section of the skill

The rules a title is judged by live in `skills/review-titles/title-rules.md`,
not in `SKILL.md`, because they are needed at two moments. `/review-titles`
reads them when it runs. But a title is written far more often than it is
reviewed, at every `bd create`, and a skill is not in context then. So
`make install-claude` offers to link the file as
`~/.claude/rules/bead-titles.md`. Claude Code loads every file in that
directory into every session, in every project, and it follows the symlink
(checked 2026-11-17 on Claude Code 2.1.326: a canary in a symlinked rules
file reached a `claude -p` run started outside `~`).

The first version had the user's global `CLAUDE.md` import the file
(`@~/.claude/skills/review-titles/title-rules.md`). Claude Code treats an
import from outside the project as an external include and asks once per
project before loading it, and a global `CLAUDE.md` is read in every project,
so every project asked (beads-utils-bn6, the title rules moved to
~/.claude/rules). A rules file has no import, so nothing is asked.

The cost is that the install now changes every session by itself, which a
skill (run on demand) and a hook (inert until wired into `settings.json`) do
not. So `tools/title_rules.py` asks first: on a terminal it says what linking
does and how to undo it, `?` prints the rules, and only `y` links. A pipe is
never asked; there it links only with `TITLE_RULES=yes`, the same never-prompt-
a-pipe rule `tools/doctor.py` follows.

The rules first stood in the owner's global `CLAUDE.md`, and the bead asked
the skill to point there. That is the pointer this port scrubbed once already
(below), and `test_nothing_personal_is_in_the_public_text` refuses one. Two
copies were rejected because they drift. Keeping the rules in the user's
extension file would leave the public skill with none. With the link there is
one copy, and it is public. The leak check covers every file under `skills/`,
not just `SKILL.md`, for this file's sake.

`/review-titles` takes every length from `jq`, never by eye: an agent
counting characters gets them wrong, and the length is often the thing the
user is deciding on. No script does a mechanical pre-pass: length is one
`jq` filter, and milestone codes and design-doc coinages need judgment.

## What was scrubbed, and what deliberately was not

Gone: every path into the private dotfiles (the skills now call
`bd-find-live`, `claude-memory-check` and `~/.claude/hooks/commit-memories.sh`
by their installed names), a client project's bead id in `/finalize`'s
commit-message example, a client's domain in `/changelog`'s example, the
owner's name, the dates on two anecdotes, and a pointer to a rule in the
owner's global `CLAUDE.md` (the rule is stated in full where it was cited).
Kept, anonymised: the signature-format incident in `/close-shop`, because
the point it makes (contradicting evidence is not falsifying evidence) is
the one that stops the audit doing damage. The test's leak check uses
generic markers only; client names are never written into this repo, and
the sweep for them is a manual grep before each commit.

`/changelog`'s category vocabulary (`[bug-fix]`, `[feature]`, `[cleanup]`)
is not this repo's (`[breaking]`, `[feature]`, `[fix]`, `[refactor]`,
`[cleanup]`); the skill reads the existing CHANGELOG and matches its style,
so both are right where they are used.

## `/finalize`'s cold review is `/code-review` (beads-utils-7s4)

Claude Code ships `/code-review`, which does one of `/finalize`'s nine steps: the cold
review in step 8. The other steps (tests, extensions, the lint-and-test loop, the
neighbouring-bead check, commit and close) have no built-in equivalent, so `/finalize`
calls `/code-review` instead of being replaced by it.

The evidence, from an audit of 18 `/finalize` runs in 12 sessions (December 2026):
- **The hand-built cold subagent** that step 8 used to spawn found about 65 real findings
  in 16 of 17 runs.
- **The step 1 advisor** found about 12.
- **A second advisor call in step 8** ran in about 9 runs and had a visible effect in few
  of them: 5 or 6 findings of its own, plus 3 bugs the subagent found as well. The
  advisor's replies are encrypted in transcripts, so its counts are a floor.
- **`/code-review` at `high`** ran in one session and found defects the subagent and the
  advisor had both passed.

One session was thin evidence, so a trial ran all three side by side in step 8 of five
`/finalize` runs (beads-utils-2z0, compare /finalize's three review passes after a trial;
December 2026):

| Pass | Found | Real | Real, not reported by `/code-review` |
| --- | --- | --- | --- |
| `/code-review high` | 46 | 36 | |
| Cold subagent | 24 | 16 | 2, one of them also the advisor's |
| Advisor | 20 | 18 | about 10 |

- **The subagent is only a fallback**, for a Claude Code without `/code-review`. Beside
  `/code-review` it added one finding of its own in five runs.
- **Step 8 calls the advisor again**, after step 1's call. What it adds is of another
  kind: stale docs and test instructions, unverified claims, test gaps. Three of the five
  runs made a second call, and it seems to have added about one real finding in each.
- **The advisor goes first**, since it sees the transcript and would echo the others.
- **Limits.** The agent that did the work judged which findings were real. Some of the
  advisor's were fixed before `/code-review` ran, so it could not have reported them.
  Which advisor call made a finding was inferred from the messages around it.

How it is called, each choice checked rather than assumed:
- **A target, not the default.** In a scratch repo with a bug planted in each place a
  change can sit (`claude -p "/code-review low <target>"`, once per target):
  - With no target it reviewed an earlier bead's unpushed commit too, and skipped an
    untracked file.
  - A range target reviewed only its commits, dropping uncommitted work.
  - Paths reviewed the change at those paths, uncommitted and `git add -N` files
    included, but not an older bug already pushed in a file with a new edit.
  - What a path target does with commits is the reviewing agent's choice, not defined
    by the skill. At `low` it found an unpushed commit's bug, and after a push it still
    found the bug in an otherwise unchanged file. But a live run at `high` read only
    `git diff HEAD -- <files>`. So commits always get a range review, and uncommitted
    work a path review.
  - Step 8 lists the files just before the call, after step 3 has added its tests,
    from `git diff --name-only`, so deletions and both sides of a rename are passed. A
    file an earlier unpushed bead also touched brings that bead's edits along, which is
    accepted.
- **An explicit level.** Without one, the level is sticky across sessions (the docs say
  so), so a review the user once ran at `max` would make every later bead start a
  `max` review.
- **`--include-nits`.** On Fable and Opus 5.5 or later, below `max`, nits are hidden,
  and a broken `CLAUDE.md` rule is a nit. The cold subagent used to report those.
  `--include-pre-existing` is not passed: older bugs are not the bead's.
- **`--max-findings default`.** The cap is sticky like the level. Passing `default`
  resets a cap the user set for their own reviews, which is accepted: a list cut short
  without notice is worse.
- **No `--fix`.** Every finding goes to the user with a proposed response, as before.
- **It reads cold.** The docs say a terminal review runs as a background subagent with
  its own context, and the Skill tool reported a forked launch. Called from a skill, its
  findings arrive later as a notification, so the skill says not to start step 9 until
  they have.

`/simplify` was considered for step 2 and not added: it applies its fixes without asking,
starts four agents per bead, and does not cover step 2's house style (callers before
callees, docstrings that say why).

## Manual checks

```bash
make install-claude CLAUDE_HOME=/tmp/claude-home && ls -l /tmp/claude-home/skills   # links, not copies
head -4 skills/*/SKILL.md                                                           # every frontmatter
grep -rn 'skill-extensions' skills/                                                 # the two-place lookup, user first
/review-titles                         # in a real beads project: kept list first, then one bead per message
```
