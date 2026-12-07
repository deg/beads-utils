"""Tests for bd-tree, the open beads under one bead drawn as what waits for what.

What matters: each bead appears exactly once, under the blocker at the end of
its longest chain; a second blocker is never dropped silently (it is named as
"also needs" and gets a stub line), unless the first already implies it; and
only `blocks` edges are drawn. bd's own `bd dep tree` fails the second point,
which is why this script exists.
"""
from __future__ import annotations

import bdutils
from conftest import load_script

bd_tree = load_script("bd-tree")

ROOT = "e"


def bead(iid, *, needs=(), status="open", parent=ROOT, title=None, deps=()):
    """A `bd list --json` record. `needs` are `blocks` edges to other beads."""
    dependencies = [{"issue_id": iid, "depends_on_id": parent, "type": "parent-child"}] if parent else []
    dependencies += [{"issue_id": iid, "depends_on_id": b, "type": "blocks"} for b in needs]
    dependencies += [{"issue_id": iid, "depends_on_id": b, "type": t} for b, t in deps]
    record = {"id": iid, "title": title or f"Title {iid}", "status": status,
              "dependencies": dependencies}
    if parent:
        record["parent"] = parent
    return record


def forest_of(*beads):
    by_id = {b["id"]: b for b in beads}
    members = {b["id"] for b in beads if b.get("parent") and b["status"] != "closed"}
    return bd_tree.build_forest(members, by_id), by_id


def states_of(*beads):
    """What bd would report: every open `blocks` target as a blocker."""
    by_id = {b["id"]: b for b in beads}
    blocked_by = {b["id"]: bd_tree.open_blockers(b, by_id) for b in beads}
    return bdutils.bead_states(list(beads), {k: v for k, v in blocked_by.items() if v})


def lines_of(*beads, states=None, width=None):
    forest, by_id = forest_of(*beads)
    groups = bd_tree.layout(forest, by_id, states_of(*beads) if states is None else states, ROOT)
    return bd_tree.render(groups, width, color=False)


# --- placement -------------------------------------------------------------


def test_a_bead_sits_under_the_blocker_with_the_longest_chain():
    """The mbz-afeu shape: .35 waits on .33 (end of a chain) and .34 (alone)."""
    forest, _ = forest_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["e.2"]),
        bead("e.9"), bead("e.5", needs=["e.9", "e.3"]),
    )
    assert forest.placed_under["e.5"] == "e.3"
    assert forest.also_needs["e.5"] == ["e.9"]
    assert forest.stubs["e.9"] == ["e.5"]


def test_each_bead_is_drawn_once():
    lines = lines_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["e.1"]),
        bead("e.4", needs=["e.2", "e.3"]),
    )
    drawn = [ln for ln in lines if "Title e.4" in ln]
    assert len(drawn) == 1


def test_a_blocker_already_implied_is_not_listed_as_also_needs():
    """e.3 waits on e.2, which waits on e.1: 'also needs e.1' would only repeat the branch."""
    forest, _ = forest_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["e.2", "e.1"]),
    )
    assert forest.placed_under["e.3"] == "e.2"
    assert "e.3" not in forest.also_needs
    assert "e.1" not in forest.stubs


def test_a_blocker_implied_through_another_branch_is_also_dropped():
    """e.4 sits under e.3 and also waits on e.9, which e.3 reaches only through
    e.2's "also needs": e.9 is not above e.4 in the tree, but it is implied."""
    forest, _ = forest_of(
        bead("e.1"), bead("e.9"), bead("e.2", needs=["e.1", "e.9"]),
        bead("e.3", needs=["e.2"]), bead("e.4", needs=["e.3", "e.9"]),
    )
    assert forest.placed_under["e.4"] == "e.3"
    assert forest.also_needs["e.2"] == ["e.9"]
    assert forest.also_needs.get("e.4") is None
    assert forest.stubs["e.9"] == ["e.2"]


def test_a_blocker_another_extra_blocker_waits_on_is_dropped():
    """e.5 sits under e.2 and also waits on e.3 and e.4; e.4 already waits on
    e.3, so naming e.3 too would repeat what e.4's own line says. Found by a
    cold review: the first cut reduced only against the placed blocker."""
    forest, _ = forest_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3"), bead("e.4", needs=["e.3"]),
        bead("e.5", needs=["e.2", "e.3", "e.4"]),
    )
    assert forest.placed_under["e.5"] == "e.2"
    assert forest.also_needs["e.5"] == ["e.4"]
    assert "e.5" not in forest.stubs.get("e.3", [])


def test_a_tie_between_blockers_goes_to_the_lower_id():
    forest, _ = forest_of(bead("e.10"), bead("e.9"), bead("e.3", needs=["e.10", "e.9"]))
    assert forest.placed_under["e.3"] == "e.9"
    assert forest.also_needs["e.3"] == ["e.10"]


def test_closed_blockers_and_closed_members_are_left_out():
    forest, _ = forest_of(
        bead("e.1", status="closed"), bead("e.2", needs=["e.1"]),
    )
    assert forest.members == {"e.2"}
    assert forest.placed_under == {}
    assert forest.loose == ["e.2"]
    assert forest.also_needs == {}
    assert forest.outside == []


def test_only_blocks_edges_are_drawn():
    forest, _ = forest_of(
        bead("e.1"),
        bead("e.2", deps=[("e.1", "relates-to"), ("e.1", "discovered-from")]),
        bead("e.1.1", parent="e.1"),
    )
    assert forest.placed_under == {}
    assert forest.also_needs == {}


def test_a_dependency_cycle_does_not_hang_the_walk():
    """bd refuses cycles, so only termination is promised: a cycle's beads are
    not drawn. A walk that could hang on one would still be a bug."""
    forest, by_id = forest_of(bead("e.1", needs=["e.2"]), bead("e.2", needs=["e.1"]))
    bd_tree.layout(forest, by_id, {}, ROOT)


# --- blockers outside the scope -----------------------------------------------


def test_an_open_blocker_outside_the_scope_is_named_and_listed():
    other = bead("x-9", parent=None, title="Elsewhere")
    forest, by_id = forest_of(bead("e.1", needs=["x-9"]), other)
    assert forest.also_needs["e.1"] == ["x-9"]
    assert forest.outside == ["x-9"]
    assert bd_tree.outside_lines(forest, by_id, {"x-9": "ready"}) == ["x-9  Elsewhere  [ready]"]


def test_a_closed_blocker_outside_the_scope_is_not():
    forest, _ = forest_of(bead("e.1", needs=["x-9"]), bead("x-9", parent=None, status="closed"))
    assert forest.outside == []
    assert forest.also_needs == {}


def test_a_blocker_bd_does_not_list_counts_as_open():
    forest, by_id = forest_of(bead("e.1", needs=["external:other:x-1"]))
    assert forest.outside == ["external:other:x-1"]
    assert bd_tree.outside_lines(forest, by_id, {}) == [
        "external:other:x-1  (not in this project)"]


# --- rendering ---------------------------------------------------------------


def test_the_tree_reads_as_branches_with_short_ids():
    lines = lines_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["e.2"]),
        bead("e.4", needs=["e.1"]), bead("e.5"),
    )
    assert lines == [
        ".1        Title e.1  [ready]",
        "├─ .2     Title e.2",
        "│  └─ .3  Title e.3",
        "└─ .4     Title e.4",
        "",
        ".5        Title e.5  [ready]",
    ]


def test_a_stub_points_back_at_the_bead_drawn_elsewhere():
    lines = lines_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["e.2", "e.9"]),
        bead("e.9"),
    )
    assert lines == [
        ".1        Title e.1  [ready]",
        "└─ .2     Title e.2",
        "   └─ .3  Title e.3  <- also needs .9",
        "",
        ".9        Title e.9  [ready]",
        "└─ .3     (above)",
    ]


def test_a_stub_says_below_when_the_bead_comes_later():
    lines = lines_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["e.2", "e.0"]),
        bead("e.0"),
    )
    assert lines[:2] == [".0        Title e.0  [ready]", "└─ .3     (below)"]


def test_waiting_is_shown_only_where_the_position_does_not_say_it():
    other = bead("x-9", parent=None)
    lines = lines_of(
        bead("e.1"), bead("e.2", needs=["e.1"]), bead("e.3", needs=["x-9"]), other,
        states={"e.1": "ready", "e.2": "waiting", "e.3": "waiting"},
    )
    assert "Title e.2" in lines[1] and "[" not in lines[1]
    assert lines[3] == ".3     Title e.3  [waiting]  <- also needs x-9"


def test_in_progress_overrides_the_state_and_gated_shows_under_a_blocker():
    lines = lines_of(
        bead("e.1", status="in_progress"), bead("e.2", needs=["e.1"]),
        states={"e.1": "ready", "e.2": "gated"},
    )
    assert lines == [".1     Title e.1  [in progress]", "└─ .2  Title e.2  [gated]"]


def test_children_are_in_natural_id_order():
    lines = lines_of(bead("e.1"), bead("e.10", needs=["e.1"]), bead("e.9", needs=["e.1"]))
    assert [ln.split()[1] for ln in lines[1:]] == [".9", ".10"]


def test_ids_outside_the_root_keep_their_full_id():
    assert bd_tree.short_id("e.4.2", "e") == ".4.2"
    assert bd_tree.short_id("ex.4", "e") == "ex.4"
    assert bd_tree.short_id("other-1", "e") == "other-1"


def test_a_width_cuts_titles_but_keeps_the_tags_aligned():
    lines = lines_of(
        bead("e.1", title="A" * 60), bead("e.2", title="short"),
        states={"e.1": "ready", "e.2": "ready"}, width=40,
    )
    assert all(len(ln) <= 40 for ln in lines)
    assert "..." in lines[0]
    assert lines[0].index("[ready]") == lines[1].index("[ready]")


def test_a_width_leaves_room_for_the_also_needs_note():
    """The first cut reserved room for the tag only, so a line carrying
    '<- also needs' ran past the width it was told to fit."""
    lines = lines_of(
        bead("e.1", title="A" * 60), bead("e.2", title="B" * 60),
        bead("e.3", needs=["e.1", "e.2"], title="C" * 60), width=48,
    )
    noted = [ln for ln in lines if "also needs" in ln]
    assert noted and all(len(ln) <= 48 for ln in noted), noted
    assert all(len(ln) <= 48 for ln in lines), lines


def test_no_width_never_cuts():
    lines = lines_of(bead("e.1", title="A" * 300))
    assert "A" * 300 in lines[0]


def test_color_paints_the_tag():
    forest, by_id = forest_of(bead("e.1"))
    groups = bd_tree.layout(forest, by_id, {"e.1": "ready"}, ROOT)
    [line] = bd_tree.render(groups, None, color=True)
    assert "\033[32m[ready]\033[0m" in line


# --- end to end ----------------------------------------------------------------


def program(fake_bd):
    fake_bd.json_rule("blocked", payload=[{"id": "e.2", "blocked_by": ["e.1"]}])
    fake_bd.issues([
        bead("e", parent=None, title="The epic"),
        bead("e.1", title="First"), bead("e.2", needs=["e.1"], title="Second"),
        bead("e.3", status="closed"),
    ])


def test_main_prints_the_header_and_the_tree(run_script, fake_bd, project):
    program(fake_bd)
    result = run_script("bd-tree", ROOT, str(project))
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "e  The epic  (2 open below it)\n\n"
        ".1     First   [ready]\n"
        "└─ .2  Second\n"
    )


def test_main_never_lets_bd_page_the_listing(run_script, fake_bd, project):
    program(fake_bd)
    run_script("bd-tree", ROOT, str(project))
    [argv] = [a for a in fake_bd.calls if a[0] == "list"]
    assert "--all" in argv and argv[argv.index("--limit") + 1] == "0"


def test_markdown_is_a_dated_snapshot_with_the_tree_fenced(run_script, fake_bd, project):
    program(fake_bd)
    result = run_script("bd-tree", ROOT, str(project), "--markdown", "--color=always")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert out.startswith("# Open beads under e, by dependency\n")
    assert "A snapshot taken " in out and "`bd-tree e`" in out
    assert "```\n.1     First   [ready]\n└─ .2  Second\n```\n" in out
    assert "\033[" not in out


def test_a_root_with_nothing_open_below_it_says_so(run_script, fake_bd, project):
    fake_bd.json_rule("blocked", payload=[])
    fake_bd.issues([bead("e", parent=None, title="The epic"), bead("e.1", status="closed")])
    result = run_script("bd-tree", ROOT, str(project))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "e  The epic: no open beads below it\n"


def test_an_unknown_root_is_an_error(run_script, fake_bd, project):
    program(fake_bd)
    result = run_script("bd-tree", "nope", str(project))
    assert result.returncode == 1
    assert "error: no bead 'nope'" in result.stderr


def test_a_failing_bd_is_reported_not_swallowed(run_script, fake_bd, project):
    fake_bd.default(stderr="boom\n", exit_code=2)
    result = run_script("bd-tree", ROOT, str(project))
    assert result.returncode != 0
    assert "boom" in result.stderr and "bd list failed" in result.stderr
