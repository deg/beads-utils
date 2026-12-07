"""End-to-end runs: each script as a real subprocess.

These catch what in-process tests structurally cannot -- argparse wiring, the
sibling `from bdutils import ...` import resolving off sys.path[0], and the
exit code the shell actually sees. Output assertions are deliberately narrow
(one key line, not the whole render); the detailed behavior lives in the
per-script unit tests.

Note that piping stdout inverts two defaults: want_color('auto') is False and
_open_pager() returns None, so these runs are plain and unpaged unless a flag
says otherwise. That is the same thing that happens in a pipeline, which is
why it is the right default to assert against.
"""
from __future__ import annotations

import csv
import json
import os

import pytest

import bdutils

from conftest import BIN, write_session

pytestmark = pytest.mark.e2e

SCRIPTS = [
    "bd-complete", "bd-dolt-check", "bd-dolt-diff", "bd-export-csv",
    "bd-log", "bd-verify-backup", "bd-view", "claude-session-find", "claude-session-list",
    "claude-session-rename", "claude-session-report", "claude-sessions-review",
    "claude-traffic-monitor", "bd-find-live", "bd-tree", "claude-memory-check",
    "claude-memory-setup",
]


def issue(iid, **fields):
    base = {
        "id": iid, "title": f"Title {iid}", "status": "open", "priority": 2,
        "issue_type": "task", "created_at": "2026-04-01T13:05:00Z",
    }
    base.update(fields)
    return base


# --- Every script, uniformly ---------------------------------------------


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_script_reports_the_shared_version(script, run_script):
    """The collection versions as one unit -- this is CI's smoke test too."""
    result = run_script(script, "--version")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"{script} {bdutils.__version__}"


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_script_has_working_help(script, run_script):
    result = run_script(script, "--help")
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout


def test_the_script_list_matches_what_the_repo_ships():
    """A new script must be added here, the way CI discovers them by shebang."""
    shipped = {
        p.name for p in BIN.iterdir()
        if p.is_file() and p.stat().st_mode & 0o111
        and p.read_bytes()[:2] == b"#!"
    }
    assert shipped == set(SCRIPTS)


# --- bd-log ---------------------------------------------------------------


def test_bd_log_renders_events_newest_first(run_script, fake_bd):
    fake_bd.issues([
        issue("p-1", created_at="2026-04-01T10:00:00Z"),
        issue("p-2", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log")
    assert result.returncode == 0, result.stderr
    lines = [ln for ln in result.stdout.splitlines() if ln.startswith("+")]
    assert lines[0].split()[3] == "p-2"
    assert lines[1].split()[3] == "p-1"


def test_bd_log_reports_when_nothing_matches(run_script, fake_bd):
    fake_bd.issues([])
    result = run_script("bd-log")
    assert result.returncode == 0
    assert result.stdout.strip() == "no matching events"


def test_bd_log_only_narrows_the_event_kinds(run_script, fake_bd):
    fake_bd.issues([issue("p-1", closed_at="2026-04-03T10:00:00Z")])
    result = run_script("bd-log", "--only=close")
    assert "✓" in result.stdout
    assert "+" not in result.stdout


def test_bd_log_limit_trims_the_list(run_script, fake_bd):
    fake_bd.issues([issue(f"p-{i}", created_at=f"2026-04-0{i}T10:00:00Z")
                    for i in range(1, 5)])
    result = run_script("bd-log", "-n", "2")
    assert len([ln for ln in result.stdout.splitlines() if ln.startswith("+")]) == 2


def test_bd_log_rejects_a_negative_limit(run_script, fake_bd):
    result = run_script("bd-log", "-n", "-1")
    assert result.returncode != 0
    assert "error: --limit must be >= 0" in result.stderr


def test_bd_log_requires_id_alongside_children(run_script, fake_bd):
    result = run_script("bd-log", "--children")
    assert result.returncode != 0
    assert "--children needs --id" in result.stderr


def test_bd_log_warns_about_an_id_with_no_events(run_script, fake_bd):
    fake_bd.issues([])
    result = run_script("bd-log", "--id", "p-nope")
    assert result.returncode == 0
    assert "warning: no events for: p-nope (not found)" in result.stderr


def test_bd_log_names_only_the_filters_actually_passed(run_script, fake_bd):
    """Listing every filter that *could* explain the absence misleads."""
    fake_bd.issues([])
    result = run_script("bd-log", "--id", "p-nope", "--open")
    assert "excluded by --open" in result.stderr
    assert "--since" not in result.stderr


def test_bd_log_no_deferred_drops_currently_deferred_beads(run_script, fake_bd):
    fake_bd.issues([
        issue("p-live", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-parked", status="deferred", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--open", "--no-deferred")
    assert result.returncode == 0, result.stderr
    assert "p-live" in result.stdout
    assert "p-parked" not in result.stdout
    # Still bd's own default scope: the exclusion is local, not a --status list.
    argv, = fake_bd.calls
    assert "--all" not in argv
    assert not any(a.startswith("--status") for a in argv)


def test_bd_log_no_deferred_composes_with_the_default_scope(run_script, fake_bd):
    """Without --open it means "everything, closed included, except deferred"."""
    fake_bd.issues([
        issue("p-done", status="closed", closed_at="2026-04-01T10:00:00Z"),
        issue("p-parked", status="deferred", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--no-deferred")
    assert result.returncode == 0, result.stderr
    assert "p-done" in result.stdout
    assert "p-parked" not in result.stdout
    argv, = fake_bd.calls
    assert "--all" in argv


def test_bd_log_no_deferred_does_not_sever_a_subtree_through_a_deferred_parent(
    run_script, fake_bd,
):
    """The filter must run *after* the --children walk, never before it.

    Deferring a bead in the *middle* of a chain is the shape that tells the
    two orderings apart. The walk starts from the named root unconditionally,
    so a deferred root with one child passes either way (a cold-eyes review
    caught exactly that fixture being inert). With a deferred middle bead,
    dropping it first removes the only parent edge to the leaf, and the leaf
    is lost; dropping it after the walk keeps the leaf and sheds only the
    middle. Mirrors test_bd_log's
    test_scope_filter_on_intermediate_does_not_sever_deeper_descendants.
    """
    fake_bd.issues([
        issue("p-root", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-mid", parent="p-root", status="deferred",
              created_at="2026-04-02T10:00:00Z"),
        issue("p-leaf", parent="p-mid", status="open",
              created_at="2026-04-03T10:00:00Z"),
    ])
    result = run_script("bd-log", "--id", "p-root", "--children", "--no-deferred")
    assert result.returncode == 0, result.stderr
    assert "p-root" in result.stdout
    assert "p-leaf" in result.stdout
    assert "p-mid" not in result.stdout
    assert "warning:" not in result.stderr


def test_bd_log_no_deferred_composes_with_a_status_list(run_script, fake_bd):
    """The one documented composition nothing else exercises.

    --status delegates to bd (which here returns both rows, as it would for
    --status=open,deferred); --no-deferred then narrows locally, and the
    status list still reaches bd untouched.
    """
    fake_bd.issues([
        issue("p-live", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-parked", status="deferred", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--status=open,deferred", "--no-deferred")
    assert result.returncode == 0, result.stderr
    assert "p-live" in result.stdout
    assert "p-parked" not in result.stdout
    argv, = fake_bd.calls
    assert "--status=open,deferred" in argv


def test_bd_log_no_deferred_is_named_when_it_empties_a_requested_id(run_script, fake_bd):
    fake_bd.issues([issue("p-parked", status="deferred", created_at="2026-04-01T10:00:00Z")])
    result = run_script("bd-log", "--id", "p-parked", "--no-deferred")
    assert result.returncode == 0, result.stderr
    assert "no events for: p-parked (not found, or excluded by --no-deferred)" in result.stderr


def test_bd_log_no_blocked_drops_the_ids_bd_blocked_reports(run_script, fake_bd):
    """The rows bd holds back are dropped though their own status says 'open'.

    p-held is exactly the reported case: status 'open', but waiting on a
    dependency. Nothing in the 'bd list' payload distinguishes it from p-free,
    which is why the answer has to come from 'bd blocked'.
    """
    fake_bd.json_rule("blocked", payload=[issue("p-held")])
    fake_bd.issues([
        issue("p-free", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-held", status="open", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--open", "--no-blocked")
    assert result.returncode == 0, result.stderr
    assert "p-free" in result.stdout
    assert "p-held" not in result.stdout


def test_bd_log_asks_bd_for_the_blocked_set_only_when_the_flag_is_passed(
    run_script, fake_bd,
):
    """One extra subprocess, and only for the run that wants it."""
    fake_bd.json_rule("blocked", payload=[])
    fake_bd.issues([issue("p-free", status="open", created_at="2026-04-01T10:00:00Z")])

    run_script("bd-log", "--open")
    assert not any("blocked" in argv for argv in fake_bd.calls)

    run_script("bd-log", "--open", "--no-blocked")
    assert ["blocked", "--json"] in fake_bd.calls


def test_bd_log_no_blocked_composes_with_no_deferred(run_script, fake_bd):
    """Two axes, not one: a bead can be blocked, deferred, both or neither.

    p-both is listed by 'bd blocked' *and* carries status deferred, so the
    two filters overlap without conflicting; each still sheds its own bead.

    Note for anyone adding a --status counterpart to this test: fake_bd
    matches a rule token as a substring of *any* argv entry, so the "blocked"
    rule below would also swallow a 'bd list --status=blocked' call. Keep the
    two apart, or match on something narrower than the bare word.
    """
    fake_bd.json_rule("blocked", payload=[issue("p-held"), issue("p-both")])
    fake_bd.issues([
        issue("p-free", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-held", status="open", created_at="2026-04-02T10:00:00Z"),
        issue("p-parked", status="deferred", created_at="2026-04-03T10:00:00Z"),
        issue("p-both", status="deferred", created_at="2026-04-04T10:00:00Z"),
    ])
    result = run_script("bd-log", "--open", "--no-deferred", "--no-blocked")
    assert result.returncode == 0, result.stderr
    assert "p-free" in result.stdout
    for gone in ("p-held", "p-parked", "p-both"):
        assert gone not in result.stdout


def test_bd_log_no_blocked_composes_with_a_status_list(run_script, fake_bd):
    """The composition the help text promises and nothing else exercises.

    The status list has to avoid the word 'blocked': fake_bd matches a rule
    token as a substring of *any* argv entry, so a --status=blocked here would
    be answered by the 'blocked' rule below and the test would pass having
    exercised the wrong call entirely. open,in_progress makes the same point
    safely -- bd gets the list untouched, and the local filter narrows it.
    """
    fake_bd.json_rule("blocked", payload=[issue("p-held")])
    fake_bd.issues([
        issue("p-free", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-held", status="in_progress", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--status=open,in_progress", "--no-blocked")
    assert result.returncode == 0, result.stderr
    assert "p-free" in result.stdout
    assert "p-held" not in result.stdout
    list_argv, = [a for a in fake_bd.calls if a[:1] == ["list"]]
    assert "--status=open,in_progress" in list_argv


def test_bd_log_does_not_ask_bd_for_the_blocked_set_when_no_beads_survived(
    run_script, fake_bd,
):
    """No rows left means no answer bd could give would change anything.

    'bd blocked' costs a subprocess (~0.3s against a real repo), so the scope
    filters running first is what makes skipping it safe and worthwhile.
    """
    fake_bd.json_rule("blocked", payload=[issue("p-held")])
    fake_bd.issues([])
    result = run_script("bd-log", "--status=closed", "--no-blocked")
    assert result.returncode == 0, result.stderr
    assert not any("blocked" in argv for argv in fake_bd.calls)


def test_bd_log_no_blocked_does_not_sever_a_subtree_through_a_blocked_parent(
    run_script, fake_bd,
):
    """The filter must run *after* the --children walk, never before it.

    Same three-level shape as the --no-deferred version: the blocked bead is
    in the *middle*, because the walk seeds the named root unconditionally and
    a two-level fixture would pass under either ordering.
    """
    fake_bd.json_rule("blocked", payload=[issue("p-mid")])
    fake_bd.issues([
        issue("p-root", status="open", created_at="2026-04-01T10:00:00Z"),
        issue("p-mid", parent="p-root", status="open",
              created_at="2026-04-02T10:00:00Z"),
        issue("p-leaf", parent="p-mid", status="open",
              created_at="2026-04-03T10:00:00Z"),
    ])
    result = run_script("bd-log", "--id", "p-root", "--children", "--no-blocked")
    assert result.returncode == 0, result.stderr
    assert "p-root" in result.stdout
    assert "p-leaf" in result.stdout
    assert "p-mid" not in result.stdout
    assert "warning:" not in result.stderr


def test_bd_log_no_blocked_is_named_when_it_empties_a_requested_id(run_script, fake_bd):
    fake_bd.json_rule("blocked", payload=[issue("p-held")])
    fake_bd.issues([issue("p-held", status="open", created_at="2026-04-01T10:00:00Z")])
    result = run_script("bd-log", "--id", "p-held", "--no-blocked")
    assert result.returncode == 0, result.stderr
    assert "no events for: p-held (not found, or excluded by --no-blocked)" in result.stderr


def test_bd_log_count_flags_trail_the_log_and_precede_the_legend(run_script, fake_bd):
    fake_bd.issues([
        issue("p-1", created_at="2026-04-01T10:00:00Z", started_at="2026-04-02T10:00:00Z"),
        issue("p-2", created_at="2026-04-03T10:00:00Z"),
    ])
    result = run_script("bd-log", "--oneline", "--count-events", "--count-beads",
                        "--legend=always")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[:3] == [
        "+ 2026-04-03 10:00  p-2  P2 task  Title p-2",
        "▶ 2026-04-02 10:00  p-1  P2 task  Title p-1",
        "+ 2026-04-01 10:00  p-1  P2 task  Title p-1",
    ]
    # A bead with two entries is one bead; the counts come before the key.
    assert lines[3:7] == ["", "3 events", "2 beads", ""]
    assert lines[7].startswith("key")


def test_bd_log_counts_what_the_limit_left(run_script, fake_bd):
    fake_bd.issues([
        issue("p-1", created_at="2026-04-01T10:00:00Z"),
        issue("p-2", created_at="2026-04-02T10:00:00Z"),
        issue("p-3", created_at="2026-04-03T10:00:00Z"),
    ])
    result = run_script("bd-log", "-n", "2", "--count-events", "--count-beads")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-2:] == ["2 events", "2 beads"]


def test_bd_log_counts_are_zero_when_nothing_matches(run_script, fake_bd):
    fake_bd.issues([])
    result = run_script("bd-log", "--count-events", "--count-beads", "--count-memories")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "no matching events", "0 events", "0 beads", "0 memories",
    ]


def test_bd_log_count_trailer_is_absent_without_a_count_flag(run_script, fake_bd):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T10:00:00Z")])
    result = run_script("bd-log", "--oneline")
    assert result.stdout.splitlines() == ["+ 2026-04-01 10:00  p-1  P2 task  Title p-1"]


def test_bd_log_id_warning_fires_before_the_limit_trims(run_script, fake_bd):
    """Deliberate: -n cutting a bead's events off must not read as "missing".

    p-1 and p-2 both have events, but `-n 1` shows only one of them. Neither id
    may be warned about -- the check runs against the full event list.
    """
    fake_bd.issues([
        issue("p-1", created_at="2026-04-01T10:00:00Z"),
        issue("p-2", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--id", "p-1,p-2", "-n", "1")
    assert result.returncode == 0, result.stderr
    assert "warning:" not in result.stderr
    assert len([ln for ln in result.stdout.splitlines() if ln.startswith("+")]) == 1


def test_bd_log_since_filters_by_date(run_script, fake_bd):
    fake_bd.issues([
        issue("p-old", created_at="2026-03-01T10:00:00Z"),
        issue("p-new", created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--since", "2026-04-01")
    assert result.returncode == 0, result.stderr
    assert "p-new" in result.stdout
    assert "p-old" not in result.stdout


def test_bd_log_since_is_named_in_the_id_warning_when_it_is_the_cause(
        run_script, fake_bd):
    fake_bd.issues([issue("p-1", created_at="2026-03-01T10:00:00Z")])
    result = run_script("bd-log", "--id", "p-1", "--since", "2026-04-01")
    assert "excluded by --since" in result.stderr


def test_bd_log_children_walks_the_whole_subtree(run_script, fake_bd):
    fake_bd.issues([
        issue("p-root"),
        issue("p-mid", parent="p-root"),
        issue("p-leaf", parent="p-mid"),
        issue("p-other"),
    ])
    result = run_script("bd-log", "--id", "p-root", "--children")
    assert result.returncode == 0, result.stderr
    assert "p-leaf" in result.stdout
    assert "p-other" not in result.stdout


def test_bd_log_oneline_emits_exactly_one_row_per_event(run_script, fake_bd):
    """Two events, two lines -- no title line, and no blank separator either."""
    fake_bd.issues([
        issue("p-1", title="First", created_at="2026-04-01T10:00:00Z",
              closed_at="2026-04-02T10:00:00Z", close_reason="a whole "
              "paragraph that the block form would put on its own line"),
    ])
    result = run_script("bd-log", "--oneline")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert all(ln.strip() for ln in lines)
    assert all("First" in ln for ln in lines)
    assert "paragraph" not in result.stdout


def test_bd_log_oneline_aligns_the_id_column_across_rows(run_script, fake_bd):
    fake_bd.issues([
        issue("p-1", title="Short id", created_at="2026-04-01T10:00:00Z"),
        issue("p-considerably-longer", title="Long id",
              created_at="2026-04-02T10:00:00Z"),
    ])
    result = run_script("bd-log", "--oneline")
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    assert [ln.index("Short id") for ln in lines if "Short id" in ln] == \
           [ln.index("Long id") for ln in lines if "Long id" in ln]


def test_bd_log_oneline_sizes_columns_after_the_limit_trims(run_script, fake_bd):
    """A long id that -n cut off must not pad the rows that survived."""
    fake_bd.issues([
        issue("p-1", title="Kept", created_at="2026-04-02T10:00:00Z"),
        issue("p-considerably-longer", title="Trimmed",
              created_at="2026-04-01T10:00:00Z"),
    ])
    result = run_script("bd-log", "--oneline", "-n", "1")
    assert result.stdout.splitlines() == [
        "+ 2026-04-02 10:00  p-1  P2 task  Kept",
    ]


# --- bd-log: the memory row of the grid -----------------------------------
#
# Memory history is reconstructed from Dolt commit history (bd records no
# timestamps for a memory), so these runs need a fake `dolt` *and* a database
# directory for locate_dolt_db() to find. Without both, memory events are
# simply unavailable -- which is itself the subject of two tests below.


@pytest.fixture
def dolt_db(project):
    (project / ".beads" / "embeddeddolt" / "testdb" / ".dolt").mkdir(parents=True)
    return project


def memory_rows(fake_dolt, *rows):
    fake_dolt.default(stdout=json.dumps({"rows": list(rows)}))


def memory_row(key, diff_type="added", commit="c1",
               date="2026-04-05 13:05:00.000000", value="remembered text"):
    row = {"diff_type": diff_type, "to_commit": commit,
           "to_key": f"kv.memory.{key}"}
    if date is not None:
        row["to_commit_date"] = date
    row["from_value" if diff_type == "removed" else "to_value"] = value
    return row


def test_bd_log_shows_memory_events_beside_bead_events(run_script, fake_bd,
                                                      fake_dolt, dolt_db):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", cwd=dolt_db)
    assert result.returncode == 0, result.stderr
    assert "a-memory" in result.stdout
    assert "p-1" in result.stdout


def test_bd_log_about_memories_drops_the_bead_half(run_script, fake_bd,
                                                   fake_dolt, dolt_db):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--about=memories", cwd=dolt_db)
    assert "a-memory" in result.stdout
    assert "p-1" not in result.stdout


def test_bd_log_no_deferred_leaves_the_memory_row_alone(run_script, fake_bd,
                                                        fake_dolt, dolt_db):
    """Like --open, it narrows beads without implying --about=beads."""
    fake_bd.issues([issue("p-parked", status="deferred",
                          created_at="2026-04-01T10:00:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--no-deferred", cwd=dolt_db)
    assert result.returncode == 0, result.stderr
    assert "a-memory" in result.stdout
    assert "p-parked" not in result.stdout
    assert "warning:" not in result.stderr


def test_bd_log_no_deferred_is_reported_inert_without_a_beads_row(run_script, fake_bd,
                                                                  fake_dolt, dolt_db):
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--about=memories", "--no-deferred", cwd=dolt_db)
    assert result.returncode == 0, result.stderr
    assert "--no-deferred has no effect without --about=beads" in result.stderr
    assert "a-memory" in result.stdout


def test_bd_log_no_blocked_leaves_the_memory_row_alone(run_script, fake_bd,
                                                       fake_dolt, dolt_db):
    """A memory is never blocked, so the flag refines beads without picking them."""
    fake_bd.json_rule("blocked", payload=[issue("p-held")])
    fake_bd.issues([issue("p-held", status="open",
                          created_at="2026-04-01T10:00:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--no-blocked", cwd=dolt_db)
    assert result.returncode == 0, result.stderr
    assert "a-memory" in result.stdout
    assert "p-held" not in result.stdout
    assert "warning:" not in result.stderr


def test_bd_log_no_blocked_is_reported_inert_without_a_beads_row(run_script, fake_bd,
                                                                 fake_dolt, dolt_db):
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--about=memories", "--no-blocked", cwd=dolt_db)
    assert result.returncode == 0, result.stderr
    assert "--no-blocked has no effect without --about=beads" in result.stderr
    assert "a-memory" in result.stdout
    # Inert means not consulted: no 'bd blocked' call was made at all.
    assert not any("blocked" in argv for argv in fake_bd.calls)


def test_bd_log_counts_memories_apart_from_beads_and_include_pending_ones(
    run_script, fake_bd, fake_dolt, dolt_db,
):
    """An uncommitted memory change is a shown entry, so it is counted, even
    though -n does not spend its budget on it: -n 1 here leaves one dated
    event plus the pending one, i.e. two events."""
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(
        fake_dolt,
        memory_row("committed", commit="c1"),
        memory_row("committed", diff_type="modified", commit="c2",
                   date="2026-04-06 13:05:00.000000"),
        memory_row("pending", commit="WORKING", date=None),
    )
    result = run_script("bd-log", "-n", "1", "--count-events", "--count-beads",
                        "--count-memories", cwd=dolt_db)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-3:] == ["2 events", "0 beads", "2 memories"]


def test_bd_log_only_and_about_select_one_cell_of_the_grid(run_script, fake_bd,
                                                          fake_dolt, dolt_db):
    memory_rows(
        fake_dolt,
        memory_row("added-one", "added"),
        memory_row("gone-one", "removed", commit="c2", value="was here"),
    )
    result = run_script("bd-log", "--about=memories", "--only=end", cwd=dolt_db)
    assert "gone-one" in result.stdout
    assert "added-one" not in result.stdout


def test_bd_log_open_leaves_the_memory_row_alone(run_script, fake_bd,
                                                 fake_dolt, dolt_db):
    """--open is the one predicate bd-log defines itself, so it can be carried
    across entities: 'still in force' covers every memory not yet forgotten."""
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--open", cwd=dolt_db)
    assert "p-1" in result.stdout
    assert "a-memory" in result.stdout


@pytest.mark.parametrize(
    "args",
    [
        ("--id", "p-1"),
        ("--id", "p-1", "--children"),
        ("--status=open",),
        ("--status=closed",),
    ],
)
def test_bd_log_filters_it_cannot_interpret_imply_the_bead_row(args, run_script,
                                                               fake_bd,
                                                               fake_dolt,
                                                               dolt_db):
    """--id enumerates what to log, and a memory is never one of those ids;
    without this, asking about one bead returns its two events under every
    memory in the repo -- nineteen of them, on a real project.

    --status is an uninterpreted pass-through (bd owns the vocabulary, and it
    has custom statuses), so bd-log cannot tell a live-ish list from a done-ish
    one. Guessing shipped a real defect: --status=closed returned the whole
    memory log, leaving it six-eighths identical to --status=open at -n 8.
    Both spellings are covered because the answer must not turn on the value.
    """
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", *args, cwd=dolt_db)
    assert "p-1" in result.stdout
    assert "a-memory" not in result.stdout


def test_bd_log_open_is_not_a_synonym_for_status_open(run_script, fake_bd,
                                                      fake_dolt, dolt_db):
    """The premise that let --status inherit --open's behavior was simply
    false, and this pins why: --open passes *no* status flag, taking bd's own
    default scope, so it also covers in_progress/blocked/deferred.
    """
    fake_bd.issues([])
    run_script("bd-log", "--open", cwd=dolt_db)
    run_script("bd-log", "--status=open", cwd=dolt_db)
    open_argv, status_argv = fake_bd.calls
    assert not [a for a in open_argv if a.startswith("--status")]
    assert "--status=open" in status_argv


def test_bd_log_explicit_about_overrides_the_implication(run_script, fake_bd,
                                                         fake_dolt, dolt_db):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--id", "p-1", "--about=beads,memories",
                        cwd=dolt_db)
    assert "a-memory" in result.stdout


def test_bd_log_says_when_a_bead_filter_cannot_apply(run_script, fake_bd,
                                                     fake_dolt, dolt_db):
    memory_rows(fake_dolt, memory_row("a-memory"))
    result = run_script("bd-log", "--about=memories", "--open", cwd=dolt_db)
    assert result.returncode == 0
    assert "--open has no effect" in result.stderr


def test_bd_log_is_silent_about_missing_memory_history_by_default(run_script,
                                                                 fake_bd, project):
    """`project` has no Dolt database. Complaining here would put a warning on
    every single run in a JSONL-only repo, for something never asked for."""
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    result = run_script("bd-log")
    assert result.returncode == 0
    assert "memory" not in result.stderr
    assert "p-1" in result.stdout


def test_bd_log_reports_missing_memory_history_when_asked_for_it(run_script,
                                                                 fake_bd, project):
    result = run_script("bd-log", "--about=memories")
    assert result.returncode == 0
    assert "no memory history available" in result.stderr


def test_bd_log_sorts_an_uncommitted_memory_change_first(run_script, fake_bd,
                                                         fake_dolt, dolt_db):
    fake_bd.issues([issue("p-1", created_at="2026-09-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("fresh", commit="WORKING", date=None))
    result = run_script("bd-log", "--oneline", cwd=dolt_db)
    # Line 0 is the group label; the pending event leads the events themselves.
    assert result.stdout.splitlines()[1].startswith("* (uncommitted)")


def test_bd_log_limit_does_not_budget_for_uncommitted_changes(run_script,
                                                              fake_bd,
                                                              fake_dolt,
                                                              dolt_db):
    """-n asks how far back through the *history* to go, and a pending change
    isn't in the history yet -- 'git log -n 1' doesn't count your working tree
    against the one either. Without this, a repo carrying a few uncommitted
    memories answers '-n 2' with nothing but those.
    """
    fake_bd.issues([issue(f"p-{i}", created_at=f"2026-04-0{i}T13:05:00Z")
                    for i in range(1, 4)])
    memory_rows(
        fake_dolt,
        memory_row("pending-a", commit="WORKING", date=None),
        memory_row("pending-b", commit="WORKING", date=None),
    )
    result = run_script("bd-log", "--oneline", "-n", "1", cwd=dolt_db)
    assert "pending-a" in result.stdout
    assert "pending-b" in result.stdout
    assert len([ln for ln in result.stdout.splitlines() if "p-3" in ln]) == 1
    assert "p-2" not in result.stdout


def test_bd_log_labels_the_uncommitted_group(run_script, fake_bd, fake_dolt,
                                             dolt_db):
    """The '(uncommitted)' stamp says these have no date; the header says why."""
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("pending", commit="WORKING", date=None))
    for extra in ([], ["--oneline"]):
        result = run_script("bd-log", *extra, cwd=dolt_db)
        lines = result.stdout.splitlines()
        assert lines[0] == "uncommitted -- no date until committed"
        # ...and the group is closed off from the dated log in either form,
        # whose entries are 1 and 2 lines tall respectively -- hence finding
        # the boundary rather than indexing a fixed offset.
        first_dated = next(i for i, ln in enumerate(lines) if "p-1" in ln)
        assert lines[first_dated - 1] == ""


def test_bd_log_omits_the_label_when_nothing_is_pending(run_script, fake_bd,
                                                       fake_dolt, dolt_db):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    memory_rows(fake_dolt, memory_row("committed-one"))
    result = run_script("bd-log", "--oneline", cwd=dolt_db)
    assert "uncommitted" not in result.stdout


def test_bd_log_pending_only_output_has_no_trailing_separator(run_script,
                                                              fake_bd,
                                                              fake_dolt,
                                                              dolt_db):
    fake_bd.issues([])
    memory_rows(fake_dolt, memory_row("pending", commit="WORKING", date=None))
    result = run_script("bd-log", "--oneline", cwd=dolt_db)
    assert result.stdout.splitlines()[-1].startswith("*")


def test_bd_log_since_keeps_an_uncommitted_memory_change(run_script, fake_bd,
                                                         fake_dolt, dolt_db):
    """A NULL date fails every SQL comparison, so pushing --since into the
    query would have dropped exactly the newest events."""
    fake_bd.issues([])
    memory_rows(fake_dolt, memory_row("fresh", commit="WORKING", date=None))
    result = run_script("bd-log", "--since", "2099-01-01", cwd=dolt_db)
    assert "fresh" in result.stdout


# --- bd-log: the trailing symbol key --------------------------------------
#
# want_legend() and render_legend() each have unit tests, but nothing tested
# that they are *wired to stdout*: inverting `if legend:` in main(), or
# dropping the argparse registration, broke no test. The `auto` default is
# structurally uncoverable here -- run_script pipes stdout, so auto is False
# in every e2e run, which is indistinguishable from the feature being off --
# so these pin the two explicit modes, and the unit test with isatty patched
# covers auto.


def test_bd_log_legend_always_prints_the_key_after_the_log(run_script, fake_bd):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    result = run_script("bd-log", "--oneline", "--legend=always")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0].startswith("+")           # the log comes first
    # ...then a blank, then the key's three lines: header, beads, memories.
    assert lines[-4] == ""
    assert lines[-3].split() == ["key", "create", "change", "end"]
    assert lines[-2].split()[0] == "beads"
    assert lines[-1].split()[0] == "memories"


def test_bd_log_legend_never_suppresses_the_key(run_script, fake_bd):
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    result = run_script("bd-log", "--oneline", "--legend=never")
    assert "key" not in result.stdout


def test_bd_log_legend_is_off_by_default_through_a_pipe(run_script, fake_bd):
    """Asserted deliberately, not merely relied upon.

    Several assertions elsewhere in this file (the uncommitted-group ones in
    particular) index from the end of stdout and would break if the key
    appeared, so the default has to be pinned somewhere on purpose rather than
    left as an accident of how these tests capture output.
    """
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    result = run_script("bd-log", "--oneline")
    assert result.stdout.splitlines()[-1].startswith("+")


def test_bd_log_legend_explains_every_glyph_the_log_can_print(run_script, fake_bd):
    """A seventh event kind must not be able to appear with nothing naming it."""
    fake_bd.issues([issue("p-1", created_at="2026-04-01T13:05:00Z")])
    key = run_script("bd-log", "--legend=always").stdout.splitlines()[-2:]
    for glyph in ("+", "▶", "✓", "*", "~", "x"):
        assert any(glyph in ln for ln in key), glyph


def test_bd_log_oneline_keeps_the_per_kind_color(run_script, fake_bd):
    fake_bd.issues([issue("p-1")])
    result = run_script("bd-log", "--oneline", "--color=always")
    assert "\033[34m" in result.stdout


def test_bd_log_color_always_survives_a_pipe(run_script, fake_bd):
    fake_bd.issues([issue("p-1")])
    result = run_script("bd-log", "--color=always")
    assert "\033[34m" in result.stdout


def test_bd_log_color_never_suppresses_the_escapes(run_script, fake_bd):
    """--color=never, not the bare default.

    Asserting that a *piped* default run is plain proves nothing: the pipe
    already makes want_color("auto") false, so the assertion survives deleting
    the isatty check entirely. The auto branch is covered by the unit test that
    patches isatty; here only an explicit mode is falsifiable.
    """
    fake_bd.issues([issue("p-1")])
    assert "\033[" not in run_script("bd-log", "--color=never").stdout


def test_bd_log_color_always_overrides_no_color(run_script, fake_bd):
    """An explicit --color beats the environment; NO_COLOR only governs 'auto'.

    Asserting NO_COLOR with *no* --color flag would prove nothing here: piped
    stdout already makes 'auto' resolve to False, so the assertion would hold
    with the NO_COLOR check deleted. The unit test that patches isatty is the
    one covering that branch.
    """
    fake_bd.issues([issue("p-1")])
    result = run_script("bd-log", "--color=always", env={"NO_COLOR": "1"})
    assert "\033[34m" in result.stdout


def test_bd_log_rejects_a_directory_that_is_not_a_beads_project(run_script, tmp_path):
    result = run_script("bd-log", str(tmp_path))
    assert result.returncode != 0
    assert "no .beads/ directory" in result.stderr


def test_bd_log_rejects_an_unknown_event_verb(run_script, fake_bd):
    result = run_script("bd-log", "--only=finish")
    assert result.returncode != 0
    assert "unknown event verb(s): finish" in result.stderr


def test_bd_log_rejects_an_empty_status(run_script, fake_bd):
    """An unset shell variable must not read as "no filter".

    `--status="$UNSET_VAR"` used to fall through to --all *and* drop out of
    the filters implying --about=beads, so it silently returned every bead
    plus the whole memory log.
    """
    fake_bd.issues([issue("p-1")])
    result = run_script("bd-log", "--status=")
    assert result.returncode != 0
    assert "--status must name at least one status" in result.stderr


def test_bd_log_rejects_an_unknown_entity(run_script, fake_bd):
    result = run_script("bd-log", "--about=widgets")
    assert result.returncode != 0
    assert "unknown entity/entities: widgets" in result.stderr


def test_bd_log_refuses_status_together_with_open(run_script, fake_bd):
    result = run_script("bd-log", "--status=open", "--open")
    assert result.returncode == 2
    assert "not allowed with" in result.stderr


# --- bd-export-csv --------------------------------------------------------


def test_bd_export_csv_writes_a_csv_and_prints_its_path(run_script, fake_bd, tmp_path):
    fake_bd.default(stdout="\n".join(
        json.dumps(issue(i)) for i in ("beads-1", "beads-2")
    ))
    out_path = tmp_path / "out.csv"
    result = run_script("bd-export-csv", ".", "-o", str(out_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(out_path.resolve())

    with out_path.open() as f:
        rows = list(csv.DictReader(f))
    assert [r["id"] for r in rows] == ["beads-1", "beads-2"]
    assert rows[0]["type"] == "task"


def test_bd_export_csv_sorts_by_the_requested_keys(run_script, fake_bd, tmp_path):
    fake_bd.default(stdout="\n".join(
        json.dumps(issue(i, priority=p)) for i, p in (("b-1", 3), ("b-2", 1))
    ))
    out_path = tmp_path / "out.csv"
    run_script("bd-export-csv", ".", "-o", str(out_path), "--sort=priority")
    with out_path.open() as f:
        assert [r["id"] for r in csv.DictReader(f)] == ["b-2", "b-1"]


def test_bd_export_csv_writes_a_header_only_file_for_an_empty_project(
        run_script, fake_bd, tmp_path):
    fake_bd.default(stdout="")
    out_path = tmp_path / "out.csv"
    result = run_script("bd-export-csv", ".", "-o", str(out_path))
    assert result.returncode == 0
    assert "warning: no issues in project" in result.stderr
    assert out_path.read_text().startswith("id,title,type")


def test_bd_export_csv_rejects_an_unknown_sort_key(run_script, fake_bd, tmp_path):
    result = run_script("bd-export-csv", ".", "--sort=nonsense")
    assert result.returncode != 0
    assert "unknown key 'nonsense'" in result.stderr


# --- bd-complete ----------------------------------------------------------


def test_bd_complete_ids_emits_tab_separated_candidates(run_script, fake_bd):
    fake_bd.issues([issue("beads-utils-v9o", title="A title")])
    result = run_script("bd-complete", "ids")
    assert result.returncode == 0
    assert result.stdout == "beads-utils-v9o\tA title\n"


def test_bd_complete_stays_silent_and_succeeds_when_bd_fails(run_script, fake_bd):
    """A completion helper must never garble the prompt."""
    fake_bd.default(stderr="boom\n", exit_code=1)
    result = run_script("bd-complete", "ids")
    assert result.returncode == 0
    assert result.stdout == ""


# --- bd-view --------------------------------------------------------------


def test_bd_view_renders_a_bead(run_script, fake_bd):
    fake_bd.json_rule("show", payload=[issue("b-1", description="The **body**.")])
    fake_bd.json_rule("dep", payload=[])
    fake_bd.json_rule("comments", payload=[])
    result = run_script("bd-view", "b-1")
    assert result.returncode == 0, result.stderr
    assert "b-1" in result.stdout
    assert "Title b-1" in result.stdout


def test_bd_view_reports_an_unknown_bead_without_a_traceback(run_script, fake_bd):
    fake_bd.default(stdout=json.dumps({"error": "issue not found: b-9"}), exit_code=1)
    result = run_script("bd-view", "b-9")
    assert result.returncode != 0
    assert result.stderr.startswith("error: ")
    assert "Traceback" not in result.stderr


# --- bd-dolt-check / bd-dolt-diff ----------------------------------------


def test_bd_dolt_check_rejects_a_non_beads_directory(run_script, tmp_path):
    result = run_script("bd-dolt-check", str(tmp_path))
    assert result.returncode != 0
    assert "no .beads/ directory" in result.stderr


def test_bd_dolt_diff_rejects_a_non_beads_directory(run_script, tmp_path):
    result = run_script("bd-dolt-diff", str(tmp_path))
    assert result.returncode != 0
    assert "no .beads/ directory" in result.stderr


# --- Claude session scripts ----------------------------------------------


@pytest.fixture
def fake_home(tmp_path, project):
    """A HOME whose ~/.claude/projects holds sessions for `project`.

    Two sessions, deliberately: one real conversation carrying every content
    channel the report script can toggle (prose, a slash command with its skill
    body, a tool call and its result), and one `/clear` ghost whose only entry
    is wrapper plumbing -- which is what the empty-session filter exists for.
    """
    home = tmp_path / "home"
    projects = home / ".claude" / "projects"
    mangled = str(project).replace("/", "-").replace(".", "-")
    pdir = projects / mangled

    write_session(pdir, "abcd1234-ef56-7890", [
        {"type": "custom-title", "customTitle": "A recorded session"},
        {"type": "user", "uuid": "u1", "cwd": str(project),
         "timestamp": "2026-05-27T09:11:00Z",
         "message": {"role": "user", "content": "please fix the pager"}},
        # A slash command, plus the skill body Claude Code injects as its child.
        {"type": "user", "uuid": "u2", "timestamp": "2026-05-27T09:12:00Z",
         "message": {"role": "user", "content":
                     "<command-message>finalize</command-message>"
                     "<command-name>/finalize</command-name>"
                     "<command-args>beads-utils-86m</command-args>"}},
        {"type": "user", "uuid": "u3", "parentUuid": "u2",
         "timestamp": "2026-05-27T09:12:01Z",
         "message": {"role": "user", "content": "BOILERPLATE_SKILL_BODY step one"}},
        {"type": "assistant", "timestamp": "2026-05-27T09:13:00Z",
         "message": {"role": "assistant", "content": [
             {"type": "text", "text": "on it"},
             {"type": "tool_use", "id": "t1", "name": "Bash",
              "input": {"command": "TOOL_INPUT_MARKER"}},
         ]}},
        {"type": "user", "uuid": "u4", "timestamp": "2026-05-27T09:13:05Z",
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "t1",
              "content": "TOOL_RESULT_MARKER"},
         ]}},
    ])

    # A `/clear` ghost: a user entry made entirely of wrapper tags, so
    # has_human_prose() finds nothing and the session counts as 0p/0r.
    write_session(pdir, "ffff0000-0000-0000", [
        {"type": "user", "cwd": str(project), "timestamp": "2026-05-27T08:00:00Z",
         "message": {"role": "user", "content":
                     "<command-name>/clear</command-name>"
                     "<local-command-stdout></local-command-stdout>"}},
    ])
    return home


def test_claude_session_list_shows_the_current_projects_session(run_script, fake_home):
    result = run_script("claude-session-list", env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "abcd1234-ef56-7890" in result.stdout
    # 2, not 4, from the four user entries: the /finalize turn is pure wrapper
    # tags and the tool-result turn carries no prose, so has_human_prose()
    # excludes both. Only the typed prompt and the skill body count.
    assert "2 prompts / 1 reply" in result.stdout
    assert "A recorded session" in result.stdout


def test_claude_session_list_hides_a_clear_ghost_and_says_so(run_script, fake_home):
    """A wrapper-only session registers 0p/0r; that's what the filter is for."""
    result = run_script("claude-session-list", env={"HOME": str(fake_home)})
    assert "ffff0000-0000-0000" not in result.stdout
    assert "(1 empty session hidden; use --all to show)" in result.stderr


def test_claude_session_list_all_brings_the_empty_session_back(run_script, fake_home):
    result = run_script("claude-session-list", "-a", env={"HOME": str(fake_home)})
    assert "ffff0000-0000-0000" in result.stdout
    assert "0 prompts / 0 replies" in result.stdout
    assert "hidden" not in result.stderr


def test_claude_session_list_min_prompts_is_stricter_than_the_default(
        run_script, fake_home):
    result = run_script("claude-session-list", "--min-prompts", "4",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0
    assert "abcd1234" not in result.stdout
    assert "no sessions to show" in result.stdout


def test_claude_session_list_refuses_all_together_with_min_prompts(
        run_script, fake_home):
    result = run_script("claude-session-list", "-a", "--min-prompts", "1",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 2
    assert "not allowed with" in result.stderr


def test_claude_session_list_quiet_suppresses_the_hidden_count_footer(
        run_script, fake_home):
    """-q output feeds a pipe; a footer would be noise even on stderr."""
    result = run_script("claude-session-list", "-q", env={"HOME": str(fake_home)})
    assert result.stderr == ""


def test_claude_session_list_errors_for_a_project_with_no_sessions(
        run_script, fake_home, tmp_path):
    elsewhere = tmp_path / "unrecorded"
    (elsewhere / ".beads").mkdir(parents=True)
    result = run_script("claude-session-list", cwd=elsewhere,
                        env={"HOME": str(fake_home)})
    assert result.returncode != 0
    assert "no Claude sessions recorded" in result.stderr
    assert "Traceback" not in result.stderr


def test_claude_session_list_oneline_prints_a_header(run_script, fake_home):
    result = run_script("claude-session-list", "--oneline", env={"HOME": str(fake_home)})
    assert result.stdout.splitlines()[0].startswith("ID")
    assert "COUNTS" in result.stdout.splitlines()[0]


def test_claude_session_list_quiet_prints_only_uuids(run_script, fake_home):
    """Pipe-friendly: the output feeds `claude --resume`."""
    result = run_script("claude-session-list", "-q", env={"HOME": str(fake_home)})
    assert result.stdout.strip() == "abcd1234-ef56-7890"


def test_claude_session_list_global_spans_every_project(run_script, fake_home,
                                                        tmp_path):
    other = fake_home / ".claude" / "projects" / "-some-other-project"
    write_session(other, "9999aaaa-bbbb-cccc", [
        {"type": "custom-title", "customTitle": "Elsewhere"},
        {"type": "user", "cwd": "/some/other/project",
         "timestamp": "2026-05-27T07:00:00Z",
         "message": {"role": "user", "content": "a prompt"}},
    ])
    result = run_script("claude-session-list", "-g", env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "9999aaaa-bbbb-cccc" in result.stdout
    assert "abcd1234-ef56-7890" in result.stdout
    assert "project" in result.stdout  # the project label line -g adds


def test_claude_session_find_locates_a_matching_session(run_script, fake_home):
    result = run_script("claude-session-find", "pager", env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "abcd1234-ef56-7890" in result.stdout


def test_claude_session_find_quiet_prints_only_uuids(run_script, fake_home):
    result = run_script("claude-session-find", "-q", "pager", env={"HOME": str(fake_home)})
    assert result.stdout.strip() == "abcd1234-ef56-7890"


def test_claude_session_find_oneline_drops_the_snippet_lines(run_script,
                                                             fake_home):
    """One line per hit, carrying the same fields, with the snippets gone.

    Not "identical to the block form's first line": --oneline pads the project
    label to align the columns, so the two forms diverge the moment two hits
    have labels of different widths. That padding is covered separately, by
    the --global test below -- it cannot be reached here, where every hit
    comes from one project dir and therefore shares one label.
    """
    block = run_script("claude-session-find", "pager",
                       env={"HOME": str(fake_home)})
    assert any(ln.startswith('  "') for ln in block.stdout.splitlines())

    result = run_script("claude-session-find", "--oneline", "pager",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    assert "abcd1234-ef56-7890" in lines[0]
    assert "(1 hit)" in lines[0]


def test_claude_session_find_oneline_aligns_across_project_labels(run_script,
                                                                  fake_home):
    """The label padding, which is the whole point of the --oneline layout.

    It can only ever do anything under --global: within one project dir every
    hit shares a label, so max() equals every element and the padding is a
    no-op. The default-scope test above therefore passes without touching this
    code at all -- a second project with a deliberately longer name is the
    only way to reach it.
    """
    other = fake_home / ".claude" / "projects" / "-a-much-longer-project-name"
    write_session(other, "9999aaaa-bbbb-cccc", [
        # Label is the cwd's basename, so this one is 26 chars against the
        # `project` fixture's 7 -- the width gap the padding has to close.
        {"type": "user", "cwd": "/somewhere/a-much-longer-project-name",
         "timestamp": "2026-05-27T07:00:00Z",
         "message": {"role": "user", "content": "please fix the pager here too"}},
    ])
    result = run_script("claude-session-find", "-g", "--oneline", "pager",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 2
    # Both uuids start at the same column despite labels of different lengths.
    columns = {ln.index(ln.split()[3]) for ln in lines}
    assert len(columns) == 1, lines


def test_claude_session_find_rejects_oneline_with_quiet(run_script, fake_home):
    result = run_script("claude-session-find", "--oneline", "-q", "pager",
                        env={"HOME": str(fake_home)})
    assert result.returncode != 0
    assert "not allowed with" in result.stderr


def test_claude_session_find_global_spans_every_project(run_script, fake_home):
    """Covers main()'s --global branch, which walks CLAUDE_PROJECTS directly.

    Added because folding the duplicated helpers into claudeutils
    (beads-utils-8ju) touched exactly this list comprehension, and nothing
    else in the suite reaches it: the default branch goes through
    find_project_dir instead, and a missing projects directory exits at the
    guard several lines earlier.
    """
    other = fake_home / ".claude" / "projects" / "-some-other-project"
    write_session(other, "9999aaaa-bbbb-cccc", [
        {"type": "user", "cwd": "/some/other/project",
         "timestamp": "2026-05-27T07:00:00Z",
         "message": {"role": "user", "content": "please fix the pager elsewhere"}},
    ])
    scoped = run_script("claude-session-find", "pager", env={"HOME": str(fake_home)})
    assert "9999aaaa-bbbb-cccc" not in scoped.stdout  # cwd's project only

    result = run_script("claude-session-find", "-g", "pager",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "9999aaaa-bbbb-cccc" in result.stdout
    assert "abcd1234-ef56-7890" in result.stdout


def test_claude_session_find_all_searches_tool_content(run_script, fake_home):
    """-a widens the search domain past human-typed prose."""
    default = run_script("claude-session-find", "TOOL_INPUT_MARKER",
                         env={"HOME": str(fake_home)})
    assert "abcd1234" not in default.stdout
    widened = run_script("claude-session-find", "-a", "TOOL_INPUT_MARKER",
                         env={"HOME": str(fake_home)})
    assert widened.returncode == 0, widened.stderr
    assert "abcd1234-ef56-7890" in widened.stdout


def test_claude_session_find_reports_no_match(run_script, fake_home):
    """Exit 1 and a stderr line -- an empty stdout alone would also be true of
    a crash, or of any of the script's six early error() exits."""
    result = run_script("claude-session-find", "zzz-absent",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 1
    assert "no matching sessions" in result.stderr
    assert "abcd1234" not in result.stdout


def test_claude_session_report_renders_the_discussion(run_script, fake_home):
    result = run_script("claude-session-report", "abcd1234-ef56-7890",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "# Session: A recorded session" in result.stdout
    assert "## User" in result.stdout
    assert "please fix the pager" in result.stdout
    assert "## Claude" in result.stdout
    assert "on it" in result.stdout


def test_claude_session_report_resolves_a_title_substring(run_script, fake_home):
    result = run_script("claude-session-report", "recorded",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "please fix the pager" in result.stdout


def test_claude_session_report_reports_an_unknown_session(run_script, fake_home):
    result = run_script("claude-session-report", "no-such-session",
                        env={"HOME": str(fake_home)})
    assert result.returncode != 0
    assert "no session found" in result.stderr
    assert "Traceback" not in result.stderr


def test_claude_session_report_hides_the_opt_in_channels_by_default(
        run_script, fake_home):
    """The default render is the *discussion*: prose, replies, slash commands.

    The absence assertions are the point. Tool I/O and the repeated-verbatim
    skill body are the bulk of a raw transcript, and leaving them out is what
    makes the default readable.
    """
    result = run_script("claude-session-report", "abcd1234-ef56-7890",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert "please fix the pager" in result.stdout      # prompts: on
    assert "/finalize" in result.stdout                 # slash commands: on
    assert "TOOL_INPUT_MARKER" not in result.stdout     # tools: off
    assert "TOOL_RESULT_MARKER" not in result.stdout
    assert "BOILERPLATE_SKILL_BODY" not in result.stdout  # slash bodies: off


def test_claude_session_report_tools_flag_adds_tool_io(run_script, fake_home):
    result = run_script("claude-session-report", "abcd1234-ef56-7890", "--tools",
                        env={"HOME": str(fake_home)})
    assert "TOOL_INPUT_MARKER" in result.stdout
    assert "TOOL_RESULT_MARKER" in result.stdout
    assert "BOILERPLATE_SKILL_BODY" not in result.stdout  # still off


def test_claude_session_report_slash_bodies_flag_adds_the_skill_body(
        run_script, fake_home):
    result = run_script("claude-session-report", "abcd1234-ef56-7890",
                        "--slash-bodies", env={"HOME": str(fake_home)})
    assert "BOILERPLATE_SKILL_BODY" in result.stdout
    assert "<details>" in result.stdout                   # collapsed on GitHub
    assert "TOOL_INPUT_MARKER" not in result.stdout       # still off


def test_claude_session_report_all_turns_on_every_channel(run_script, fake_home):
    result = run_script("claude-session-report", "abcd1234-ef56-7890", "--all",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    for marker in ("please fix the pager", "/finalize",
                   "TOOL_INPUT_MARKER", "TOOL_RESULT_MARKER",
                   "BOILERPLATE_SKILL_BODY"):
        assert marker in result.stdout, marker


def test_claude_session_report_no_prompts_drops_the_human_turns(run_script, fake_home):
    result = run_script("claude-session-report", "abcd1234-ef56-7890",
                        "--no-prompts", env={"HOME": str(fake_home)})
    assert "please fix the pager" not in result.stdout
    assert "on it" in result.stdout    # replies stay on


# --- Cross-cutting --------------------------------------------------------


@pytest.mark.parametrize("script", ["bd-log", "bd-dolt-diff"])
def test_paging_scripts_accept_no_pager(script, run_script, fake_bd):
    fake_bd.issues([])
    result = run_script(script, "--no-pager")
    assert "unrecognized arguments" not in result.stderr


def test_bd_view_accepts_no_pager(run_script, fake_bd):
    """Run bd-view for real rather than pairing --no-pager with --help.

    argparse exits during parsing for --help, and for a missing required
    positional, in both cases *before* the unknown-argument check runs -- so
    either shortcut would pass with --no-pager deleted from the parser.
    """
    fake_bd.json_rule("show", payload=[issue("b-1")])
    fake_bd.json_rule("dep", payload=[])
    fake_bd.json_rule("comments", payload=[])
    result = run_script("bd-view", "b-1", "--no-pager")
    assert result.returncode == 0, result.stderr
    assert "unrecognized arguments" not in result.stderr


@pytest.mark.parametrize(
    "mode,colored", [("always", True), ("never", False), ("auto", False)],
)
def test_bd_log_accepts_every_color_mode(mode, colored, run_script, fake_bd):
    """Each mode must reach want_color and produce the matching output.

    The issue list must be non-empty: bd-log prints "no matching events" and
    returns *before* want_color() is called, so an empty fixture would make
    all three modes produce byte-identical output and assert nothing. ("auto"
    is False here only because stdout is piped -- see the --color=never test.)
    """
    fake_bd.issues([issue("p-1")])
    result = run_script("bd-log", f"--color={mode}")
    assert result.returncode == 0, result.stderr
    assert ("\033[" in result.stdout) is colored


def test_no_script_prints_a_traceback_for_a_bad_project_path(run_script, tmp_path):
    """The convention: errors are one lowercase line, never a traceback."""
    for script in ("bd-log", "bd-export-csv", "bd-dolt-check", "bd-dolt-diff",
                   "bd-verify-backup"):
        result = run_script(script, str(tmp_path))
        assert "Traceback" not in result.stderr, script
        assert result.stderr.startswith("error: "), script


def test_claude_session_rename_sets_the_title_the_list_shows(run_script, fake_home):
    """Rename, then read back through claude-session-list -- the real reader."""
    result = run_script("claude-session-rename", "abcd1234-ef56-7890", "Renamed here",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "abcd1234-ef56-7890: A recorded session -> Renamed here"
    listed = run_script("claude-session-list", "--oneline", env={"HOME": str(fake_home)})
    assert "Renamed here" in listed.stdout
    assert "A recorded session" not in listed.stdout


def test_claude_session_rename_refuses_a_running_session(run_script, fake_home):
    live = fake_home / ".claude" / "sessions"
    live.mkdir()
    (live / "1.json").write_text(json.dumps({"pid": os.getpid(),
                                             "sessionId": "abcd1234-ef56-7890"}))
    result = run_script("claude-session-rename", "abcd1234-ef56-7890", "Nope",
                        env={"HOME": str(fake_home)})
    assert result.returncode == 1
    assert f"is running (pid {os.getpid()})" in result.stderr


# --- claude-sessions-review -----------------------------------------------


@pytest.fixture
def failing_home(tmp_path, project):
    """A HOME whose project has the same zsh failure in two sessions, plus a
    one-off timeout and a user rejection."""
    home = tmp_path / "home"
    pdir = home / ".claude" / "projects" / str(project).replace("/", "-").replace(".", "-")

    def failure(tid, text, ts="2026-10-01T10:00:00Z"):
        return [
            {"type": "assistant", "cwd": str(project), "timestamp": ts,
             "message": {"role": "assistant", "content": [
                 {"type": "tool_use", "id": tid, "name": "Bash",
                  "input": {"command": "grep -r x --include=*.py"}}]}},
            {"type": "user", "timestamp": ts, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tid, "is_error": True,
                 "content": text}]}},
        ]

    glob = "Exit code 1\n(eval):1: no matches found: --include=*.py"
    write_session(pdir, "aaaa1111-0000", [
        {"type": "custom-title", "customTitle": "First session"},
        *failure("t1", glob),
        *failure("t2", "Exit code 143\nCommand timed out after 2m 0s"),
        *failure("t3", "The user doesn't want to proceed with this tool use."),
    ])
    write_session(pdir, "bbbb2222-0000", failure("t1", glob, "2026-10-20T10:00:00Z"))
    return home


def test_claude_sessions_review_reports_the_recurring_failure(run_script, failing_home):
    result = run_script("claude-sessions-review", env={"HOME": str(failing_home)})
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "3 failures in 2 sessions; 1 pattern seen in 2+ sessions"
    assert lines[2] == "zsh: no matches found"
    assert "First session" in result.stdout
    assert "timed out" not in result.stdout          # a one-off, hidden...
    assert "1 pattern seen in fewer than 2 sessions hidden" in result.stderr  # ...and said so


def test_claude_sessions_review_json_carries_every_kind(run_script, failing_home):
    result = run_script("claude-sessions-review", "--json", "--min-sessions", "1",
                        env={"HOME": str(failing_home)})
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert {p["kind"] for p in doc["patterns"]} == {"failure", "denied"}
    assert doc["totals"] == {"occurrences": 4, "sessions": 2,
                             "patterns": 3, "hidden_patterns": 0}
    assert doc["patterns"][0]["message"] == "zsh: no matches found"


def test_claude_sessions_review_since_narrows_the_window(run_script, failing_home):
    result = run_script("claude-sessions-review", "--since", "2026-10-15",
                        env={"HOME": str(failing_home)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("1 failure in 1 session; 0 patterns")


def test_claude_sessions_review_rejects_a_zero_bar(run_script, failing_home):
    result = run_script("claude-sessions-review", "--min-sessions", "0",
                        env={"HOME": str(failing_home)})
    assert result.returncode == 1
    assert "error: --min-sessions must be >= 1" in result.stderr


def test_claude_sessions_review_limit_still_counts_every_pattern(run_script, failing_home):
    """-n caps what is printed, not what the summary says qualified."""
    result = run_script("claude-sessions-review", "--min-sessions", "1", "-n", "1",
                        env={"HOME": str(failing_home)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == (
        "3 failures in 2 sessions; 2 patterns seen in 1+ sessions (showing 1)")
    assert "timed out" not in result.stdout


def test_claude_sessions_review_json_totals_survive_a_limit(run_script, failing_home):
    """/dream reads `totals` to know the list it got was cut, so -n must not
    shrink the pattern count, and the hidden count must be the real one."""
    result = run_script("claude-sessions-review", "--json", "-n", "1",
                        env={"HOME": str(failing_home)})
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert len(doc["patterns"]) == 1
    assert doc["totals"]["patterns"] == 1      # only the glob reaches 2 sessions
    assert doc["totals"]["hidden_patterns"] == 2
    cut = json.loads(run_script("claude-sessions-review", "--json", "-n", "1",
                                "--min-sessions", "1",
                                env={"HOME": str(failing_home)}).stdout)
    assert (len(cut["patterns"]), cut["totals"]["patterns"]) == (1, 3)
