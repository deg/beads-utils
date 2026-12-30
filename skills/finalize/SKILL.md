---
name: finalize
description: Finalize work on one bead — self-review, refactor, add tests, run lint and tests until clean, get a senior review, then commit once the user has verified the work, and close the bead (after the merge, if there is a pull request). Use for /finalize, or when the user says a task's work is done. Runs once per bead; /close-shop closes the session.
---

# Finalize work on an issue

Perform the following steps **in order**. Do not skip steps.

## 1. Self-Review

Before changing anything, review your own work with a critical eye:

- Collect **the bead's whole change**: its commits plus everything uncommitted. A bare
  `git diff` shows neither the commits nor new files. Run `git add -N <new files>` so new
  files show in diffs, then `git diff <the commit before the bead's first>`, or
  `git diff HEAD` if nothing is committed yet.
- Check for **wrong-approach errors**: did you pick a strategy that's more complex than needed? Is there a simpler, more standard way to achieve the same thing?
- Check for **misread-code errors**: did you assume something about the existing codebase that isn't true? Verify key assumptions by re-reading the relevant code.
- Check for **logic inversions**: RTL/LTR swaps, off-by-one errors, flipped conditionals, wrong operator
- Check for **regressions**: did you break something that was working before?

If you find problems, fix them now before proceeding. Do not mention the self-review to the user unless you found and fixed something — then briefly note what you caught.

Then call `advisor()` for a transcript-aware second opinion — it sees your full session reasoning, so it catches wrong-approach and misread-code errors early, while changes are still small and cheap to undo. Surface any real findings to the user and fix what you both agree on before proceeding. (If no `advisor` tool is available in the session, say so once and go on.)

## 2. Refactor Session Code
- Review all code changes made in the current session
- Eliminate code duplication (DRY principle)
- Ensure callers appear before callees in each file (top-down organization)
- Fill in missing docstrings/comments -- focus on **"why"**, not "what"; audience is senior devs
- Ensure consistent patterns with the existing codebase
- **Do NOT make functional changes** -- refactoring only

## 3. Add Tests
- Add new tests covering the new code where appropriate
- Test docstrings must explain: why the test matters, what bug it prevents, what it covers
- Tests go in files mirroring source structure

## 4. User- and Project-Specific Steps
Extensions are read from two places, user first, then project, and both are followed:
- `~/.claude/skill-extensions/finalize.md` — the user's own conventions, the same in every project.
- `.claude/skill-extensions/finalize.md` in the project — that project's: API type regeneration, doc updates, and the like.

If neither exists, skip this step.

## 5. Run Linting
- Run `make lint` from the project root
- Fix ALL linting errors and warnings
- Minimize suppressing comments -- rewrite code to pass checks instead
- Ensure consistent formatting

## 6. Run Tests
- Run `make test` from the project root
- Fix any failing tests
- Ensure critical paths and new code are covered by tests

## 7. Iterate Until Stable
- If linting or tests fail, fix the issues and repeat steps 5-6
- Continue until both `make lint` and `make test` pass cleanly
- Only proceed when both commands succeed with zero errors

## 8. Senior Review

With the change complete, lint-clean, and tests passing, get two reviews **before**
committing: the advisor's, which knows the session, and a cold one, which does not. For a
trivial diff (a typo, a one-line doc fix), step 1's advisor call is enough if it ran: go
on to step 9.

- **Call `advisor()` on the finished change**, even though step 1 called it: the tests,
  docs and claims written since then are new to it. It catches what a cold read of the
  diff tends to miss, such as stale docs and claims nobody checked. Call it before
  starting the cold review, because it sees the whole transcript and would echo any
  findings already there. (Skip this if no `advisor` tool is available.)
- **List the bead's files afresh**, since steps 2–7 may have added some (new tests above
  all). Run `git add -N` on any new ones, then `git diff --name-only <base>`, where
  `<base>` is the commit before the bead's first, or `HEAD` if nothing is committed
  yet. Keep deleted files and both names of a rename in the list, so the review sees
  what was removed.
- **Run Claude Code's `/code-review`** with the Skill tool (skill `code-review`). Its
  arguments are `high --include-nits --max-findings default`, then the target:
  - **Nothing committed yet:** the files, `<file> <file> ...`.
  - **Only commits:** the range, `<base>..HEAD`.
  - **Both:** two calls, one with the files and one with the range. A range drops
    uncommitted work, and how a path target treats commits is up to the reviewing agent:
    one read only the working tree.

  Why each argument:
  - **`high`.** Without a level it reuses the one the user last typed, even in an
    earlier session. Never `max` or `ultra`: they start many reviewer agents, and
    spending that is the user's call.
  - **`--include-nits`.** On recent models, below `max`, a broken `CLAUDE.md` rule is
    graded a nit and left out unless asked for. Bugs that predate the change stay out:
    they are not this bead's.
  - **`--max-findings default`.** A cap on findings is sticky too. One the user once set
    would cut this list short without saying so.
  - **A target.** With none it reviews every commit ahead of `origin`'s default branch,
    which sweeps in other beads' unpushed work, and it skips untracked files.
  - **Never `--fix`.** The user decides on each finding (below).

  It runs in the background, as a separate agent with none of your reasoning, so it
  reads the code cold, not anchored to how you narrated your own work. **Do not start
  step 9 until its findings have arrived.** End the turn to wait for them if you must.
- If `/code-review` is not available, spawn one fresh subagent (`general-purpose`)
  instead, given only the bead's diff and a one-line scope, for the same cold read.
- **Check each finding before proposing a fix.** Confirm its failure scenario can happen
  in this code. A reviewer's hypothetical is not by itself a reason to add code.
- **Surface every finding to the user**, each with your proposed response (fix / won't-fix / not-a-bug). The user decides what to act on — do not silently apply or dismiss findings.
- If the user opts to fix something, make the fix and re-run steps 5–6 (lint and test) before continuing. Only proceed to close once gates pass again.

## 9. Close Issue

**Close the bead last — after the commit, or after the merge if there is a pull request.**
The neighbour check below can change what the commit message should say, and work that the
user's own run or a reviewer sends back for a fix must not leave a closed bead behind it.

- **Check which *other* beads this work changed.** Closing your own bead is the easy
  half; the beads that quietly became done — or half-done — are the ones nobody looks at
  again. Cast a narrow net, scoped to this change: this is a task close, not the
  session-wide sweep `/close-shop` runs.
  - `bd show <id>` for what this bead hangs off, and `bd list --parent=<parent>` for its
    siblings if it has a parent.
  - `bd search <keyword>` on the files, subsystem, or symptom you just touched. An older
    bead filed against the same bug from a different angle is exactly what this catches and
    nothing else does.
  Then, per hit, one of:
  - **Now also done** — your change satisfies it. State the evidence and **ask before
    closing**; do not close someone else's bead on your own reading of the diff.
  - **Partially done** — `bd update <id> --append-notes=...` with what your change already
    covers and what is left, so the next agent does not redo the covered half.
  - **Now wrong** — its description assumes something your change made untrue. Correct the
    description.
  - **Superseded** — `bd supersede <old> --with=<new>`, not a silent close.

  A bead that is merely blocked or no longer wanted is **not** done: that is `/defer`'s job,
  and closing to park destroys discoverability.
- If the work is on a branch with work-in-progress commits, squash them into meaningful,
  atomic checkpoints before merging: often one commit per bead, but keep more when each
  carries a meaningful quantum of work.
- Create a git commit message with the bead ID parenthesized at the end of the first line, e.g.: `Add report lineage fields (proj-d3j.2)`
- Check the bead's notes for design decisions and context that should inform the commit message
- **Commit only after the user has verified the work.** Tell them how: the command to
  run and the output to expect, or for a doc or an image, the file to look at. Then ask
  whether they have run it (or looked). Commit when they report that it works, or say
  outright to commit without trying it. Do not ask "OK to commit?": a yes to that answers
  the proposal, not whether the code works, and your own gates passing is evidence for
  presenting the work, not a substitute for the user running it. Show the proposed commit
  message too, but do not fold it into the question: a yes to a bundle of approvals is
  still not a report that the work runs.
- **Does this work merge through a pull request?** It does if the project's instructions
  say so for this user, or if the branch already has one. Then **do not close the bead
  yet**: the review may still change the work. Leave it in progress, run
  `bd update <id> --append-notes="Committed on <branch>; close after its pull request merges."`,
  and tell the user that the push and the pull request come next. After the merge, run
  `bd close <id> --reason="..." --suggest-next`, naming the commit as it landed on the
  main branch, since a squash or a rebase changes the hash. Any other bead this change
  finishes waits for the merge too.
- Otherwise close it now: `bd close <id> --suggest-next`. What `--suggest-next` prints is
  work that just became *startable* — next-work, not beads to re-verdict against the
  neighbour check above.
- **DO NOT run `bd sync` or `git push`**
- **Then ask the user: was that the session's last bead?** If it was, `/close-shop` is next.
  You cannot know the answer — the session may well continue — so ask rather than guess, and
  ask rather than stay silent: `/close-shop` is the only thing that ever re-reads the
  standing memories and the still-open beads, and it only helps if it gets typed.
- Work on this bead is complete from the agent's perspective, except for closing it after
  a merge. Stop here.
