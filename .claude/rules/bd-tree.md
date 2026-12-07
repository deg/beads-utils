---
paths:
  - "bin/bd-tree"
  - "tests/test_bd_tree.py"
---

# bd-tree design notes

Path-scoped: Claude Code loads this file when a matching path is read.
The one-paragraph summary lives in the root `CLAUDE.md`; this is the
rationale an editor needs. Keep new design notes here, not there.

`bd-tree <id>` — The open beads under one bead, drawn as a tree of what
waits for what. It generalizes a tree David drew by hand for an epic in
nutshell-mvp (mbz-afeu) on 2026-12-06, and the layout rule below reproduces
that tree. Design agreed in beads-utils-cec.

## Why not bd's own views

- `bd graph --open <epic>` is not limited to the epic: it pulls in the
  whole group of connected beads (other epics too), repeats beads, and lays
  them out by parent-child.
- `bd dep tree <id> --direction=up` starts from one bead, mixes parent-child
  with blocking links, and shows a bead with two blockers under one of them
  without naming the other. Its connector lines were visibly broken
  (bd 1.3.4).
- Mermaid, dot and HTML are left to `bd graph` and `bd dep tree --format`.

## Decisions

- **Exactly one root.** Several roots would be two trees in a row; none
  would be the whole project, unreadable as a tree and better answered by
  `bd ready` or `bd-find-live`. A root with nothing open below it prints a
  line saying so and exits 0.
- **Scope** is the root's descendants by the `parent` field
  (`bdutils.descendant_ids`, shared with `bd-log --children`), minus closed
  beads. The root itself is the heading, not a node.
- **Only `blocks` edges are drawn**, read from each record's `dependencies`
  in one `bd list --all --limit 0 --json`. This is a deliberate exception to
  the rule `bd-log`'s `blocked_ids` states (bd owns which types block): bd
  counts parent-child as blocking too, and drawing it would bury the order
  of work under the hierarchy the scope already expresses. `relates-to` is
  not drawn either, so a "needs" kept only as a related link does not show.
  The tags still come from bd's own answer (`bd blocked`), below.
- **Placement**: each bead sits once, under its blocker with the longest
  chain of waiting in front of it, so the longest path through the work
  reads as one branch. A tie goes to the lower id (natural order, `.9`
  before `.10`).
- **"<- also needs"** names a bead's other open blockers, except those any
  of its blockers already waits on, directly or through others (a transitive
  reduction): naming those would repeat what a line above already says. The
  first cut reduced only against the blocker the bead sits under, and a cold
  review found `.5 <- also needs .3, .4` with `.4` itself waiting on `.3`.
  Open blockers outside the scope are always named, and listed with their
  titles under "Needed from outside it". A blocker `bd list` does not know
  (another project's) counts as open, since nothing here can say it is done.
- **Stubs**: each blocker named in "also needs" gets a leaf line under it,
  `<id> (above)` or `(below)`, pointing at where the waiting bead is drawn,
  so every blocker shows everything it holds up. A bead with only stubs
  under it is a tree of its own, not a loose bead.
- **Loose beads**, which neither wait on nor hold up anything in the scope,
  come last as a flat list.
- **Tags** are `in progress` when that is the status, else the bead's state
  from `bdutils.bead_states` (ready / waiting / gated / deferred, the
  vocabulary of beads-utils-8id). `waiting` is left off a bead drawn under a
  blocker, since the position already says it; it still shows on a root that
  waits only on something outside.
- **Ids** are shortened relative to the root (`.4.2`); others stay full.
  Titles are cut to fit the terminal, never rewritten. A line with an
  "also needs" note cuts its own title further so the note fits, and gives
  up the aligned tag column to do it (never below 20 characters of title). `--width=0`, a pipe
  and `--markdown` never cut.
- **`--markdown`** is a dated snapshot to paste into a doc: a heading, a line
  saying it goes stale and naming the live command, the tree in a fenced
  block, and the outside beads as a list. No color.
- **Cycles are not handled.** bd refuses them (`bd dep add` checks each
  new edge; a bulk add that skips it still gets a whole-graph check), so the
  walks only promise to terminate: a cycle's beads would not be drawn.
- Closed beads (`--all`) were left out until asked for: `bd-log --children`
  already shows an epic's history.

## Manual checks

```bash
./bin/bd-tree beads-utils-86m                  # A parent with one open child
./bin/bd-tree beads-utils-3bf                  # Nothing open below it
./bin/bd-tree beads-utils-86m --markdown      # The same as a pasteable snapshot
```
