"""The org leaderboard (035): pinned eval and training runs ranked by suite, the headline
columns, a training run's eval steps, and org-wide run search."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.api.src.core import leaderboard as boards
from app.api.src.core.history import History
from app.api.src.core.leaderboard import (
    Board,
    EvalStep,
    Scored,
    eval_steps,
    leaderboard,
    training_scored,
)
from app.api.src.core.search import command_score, search_score
from app.api.src.core.store import Org, Project, Run
from flock.eval.metrics import MULTIPLE_CHOICE_METRICS
from flock.eval.tasks import TASKS

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tests.app.conftest import Client, FlockServer

BF16 = {"dtype": "bfloat16", "attention": "sdpa", "sdpa_backend": "flash", "batch_tokens": 16384}


# Which way every metric a registered task reports reads, written out so that a new one has to
# be given a direction here, and `loss`, which a training run logs beside them.
HIGHER = {"acc_raw", "acc_per_token", "acc_per_char", "acc_per_byte", "acc_uncond", "acc_greedy"}
HIGHER |= {"pass_at_1", "f1", "margin", "pass_rate"}
LOWER = {"bpb", "bits_per_byte", "loss_per_token", "perplexity", "loss"}
LOWER |= {"pass_at_1_stderr", "f1_stderr", "margin_stderr", "pass_rate_stderr"}


def scored(
    run: str,
    scores: dict[str, float],
    *,
    created_at: float = 0.0,
    source: str = "eval",
    model: str | None = None,
    hashes: dict[str, str] | None = None,
    members: dict[str, list[str]] | None = None,
    settings: dict[str, Any] | None = None,
    task_hashes: dict[str, str] | None = None,
    step: int | None = None,
) -> Scored:
    """An entry with suite `a` (accuracy over tasks t1, t2) and `b` (bits per byte over u1)."""
    tasks = {key.split("/")[0] for key in scores if not key.startswith("suites/")}
    return Scored(
        project="p",
        run=run,
        name=run,
        created_at=created_at,
        source=source,  # ty: ignore[invalid-argument-type]
        model=model or f"m-{run}",
        scores=scores,
        members=members if members is not None else {"a": ["t1", "t2"], "b": ["u1"]},
        suite_hashes=hashes if hashes is not None else {"a": "ha", "b": "hb"},
        task_hashes=task_hashes if task_hashes is not None else {t: f"h{t}" for t in tasks},
        settings=BF16 if settings is None else settings,
        step=step,
    )


def suite_scores(acc: float, bpb: float) -> dict[str, float]:
    """Suite `a` as the mean of two tasks' `acc_raw`, and `b` as one task's bits per byte."""
    return {
        "t1/acc_raw": acc,
        "t2/acc_raw": acc,
        "u1/bpb": bpb,
        "suites/a": acc,
        "suites/b": bpb,
    }


def rows_by_run(board: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["run"]: row for row in board["rows"]}


def test_columns_are_top_suites_with_their_scales_accuracy_first() -> None:
    members = {"a": ["t1", "t2"], "b": ["u1"], "all_bpb": ["b"]}
    hashes = {"a": "ha", "b": "hb", "all_bpb": "hall"}
    scores = {**suite_scores(0.5, 1.2), "suites/all_bpb": 1.2}
    board = leaderboard([scored("r1", scores, members=members, hashes=hashes)], None)

    assert [column["key"] for column in board["columns"]] == ["a", "all_bpb"]
    assert board["columns"][0] == {
        "key": "a",
        "scale": "accuracy",
        "hash": "ha",
        "children": [],
        "heldout": False,
    }
    assert board["suites"]["all_bpb"] == {
        "scale": "bpb",
        "hash": "hall",
        "children": ["b"],
        "heldout": False,
    }
    assert board["suites"]["b"]["scale"] == "bpb"
    assert board["headline"] is None


def test_a_flat_suite_takes_the_scale_its_member_suites_share() -> None:
    # `paloma` as eval scores it: the mean of every task, not the mean of its sources.
    def run(name: str, big: float, small: float) -> Scored:
        scores = {
            "u1/bits_per_byte": big,
            "u2/bits_per_byte": big,
            "u3/bits_per_byte": small,
            "suites/src:big": big,
            "suites/src:small": small,
            "suites/flat": (2 * big + small) / 3,
        }
        members = {"src:big": ["u1", "u2"], "src:small": ["u3"], "flat": ["src:big", "src:small"]}
        hashes = {"src:big": "h1", "src:small": "h2", "flat": "hf"}
        return scored(name, scores, members=members, hashes=hashes)

    board = leaderboard([run("x", 1.0, 3.0), run("y", 1.2, 1.4)], None)

    assert board["columns"] == [
        {
            "key": "flat",
            "scale": "bpb",
            "hash": "hf",
            "children": ["src:big", "src:small"],
            "heldout": False,
        }
    ]
    rows = rows_by_run(board)
    # Lower is better, and the one column counts once in the mean rank, not once per source.
    assert (rows["x"]["cells"]["flat"]["rank"], rows["y"]["cells"]["flat"]["rank"]) == (2, 1)
    assert board["mean_over"] == ["flat"]

    # Members on two scales share none, so the score stays unranked.
    mixed = scored(
        "z",
        {**suite_scores(0.5, 1.2), "suites/both": 0.9},
        members={"a": ["t1", "t2"], "b": ["u1"], "both": ["a", "b"]},
        hashes={"a": "ha", "b": "hb", "both": "hboth"},
    )
    assert leaderboard([mixed], None)["suites"]["both"]["scale"] is None


def test_competition_ranks_ties_and_mean_rank_order() -> None:
    board = leaderboard(
        [
            scored("x", suite_scores(0.6, 1.0)),
            scored("y", suite_scores(0.6, 1.4)),
            scored("z", suite_scores(0.4, 1.2)),
        ],
        None,
    )
    rows = rows_by_run(board)

    # Equal accuracies share the better rank; lower bits per byte is better.
    assert [rows[r]["cells"]["a"]["rank"] for r in "xyz"] == [1, 1, 3]
    assert [rows[r]["cells"]["b"]["rank"] for r in "xyz"] == [1, 3, 2]
    assert [rows[r]["mean_rank"] for r in "xyz"] == [1.0, 2.0, 2.5]
    assert [row["run"] for row in board["rows"]] == ["x", "y", "z"]
    assert rows["x"]["cells"]["b"]["heat"] == 1.0
    assert rows["y"]["cells"]["b"]["heat"] == 0.0


def test_every_registered_metric_has_a_direction() -> None:
    reported = {metric for task in TASKS.values() for metric in task.reported_metrics}

    assert HIGHER | LOWER == reported | set(MULTIPLE_CHOICE_METRICS) | {"loss"}


@pytest.mark.parametrize("metric", sorted(HIGHER | LOWER))
@given(values=st.lists(st.floats(-1e6, 1e6), min_size=2, max_size=4))
def test_a_tasks_metric_named_as_a_column_ranks_its_better_values_first(
    metric: str, values: list[float]
) -> None:
    key = f"t/{metric}"
    entries = [
        scored(f"r{i}", {key: value}, members={}, hashes={}) for i, value in enumerate(values)
    ]
    rows = leaderboard(entries, [key])["rows"]

    ranked = [row["cells"][key]["value"] for row in rows]
    assert ranked == sorted(values, reverse=metric in HIGHER)
    assert [row["mean_rank"] for row in rows] == [1 + ranked.index(value) for value in ranked]


def test_one_row_per_model_at_its_newest_comparable_run() -> None:
    board = leaderboard(
        [
            scored("old", suite_scores(0.5, 1.0), model="m", created_at=1),
            scored("new", suite_scores(0.7, 1.0), model="m", created_at=2),
            scored(
                "fp32",
                suite_scores(0.9, 1.0),
                model="m",
                created_at=3,
                settings={**BF16, "dtype": "float32"},
            ),
            scored("other", suite_scores(0.6, 1.0), created_at=1),
        ],
        None,
    )
    rows = rows_by_run(board)

    # The newest run on the usual settings stands for the model; the others nest, unranked.
    assert set(rows) == {"new", "other"}
    assert [entry["run"] for entry in rows["new"]["older"]] == ["fp32", "old"]
    assert all(cell["rank"] is None for cell in rows["new"]["older"][0]["cells"].values())
    assert rows["new"]["older"][0]["differs"] == ["dtype"]
    assert board["other_settings"] == []
    assert board["settings"] == BF16


def test_eval_runs_on_other_settings_are_hidden_and_unranked() -> None:
    board = leaderboard(
        [
            scored("a1", suite_scores(0.5, 1.0), created_at=1),
            scored("a2", suite_scores(0.6, 0.9), created_at=2),
            scored("fp32", suite_scores(0.9, 0.5), settings={**BF16, "dtype": "float32"}),
        ],
        None,
    )

    assert [row["run"] for row in board["rows"]] == ["a2", "a1"]
    (hidden,) = board["other_settings"]
    assert hidden["run"] == "fp32" and hidden["differs"] == ["dtype"]
    assert hidden["mean_rank"] is None
    assert all(cell["rank"] is None for cell in hidden["cells"].values())
    # The hidden run's better scores don't take the best ranks.
    assert rows_by_run(board)["a2"]["cells"]["a"]["rank"] == 1


def test_a_ranked_eval_of_a_checkpoint_stands_for_the_run_that_saved_it() -> None:
    def rows(
        *checkpoints: Scored, added: bool = False, step: int = 200, board: Board | None = None
    ) -> set[str]:
        training = scored("train", suite_scores(0.55, 1.3), source="training", step=step)
        training.added = added
        for checkpoint in checkpoints:
            checkpoint.saved = ("p", "train", 200)
        others = [scored("e1", suite_scores(0.5, 1.0)), scored("e2", suite_scores(0.6, 1.2))]
        return set(rows_by_run(leaderboard([*others, *checkpoints, training], None, board)))

    # Up to the checkpoint's step, and never a row a member added by hand.
    assert "train" not in rows(scored("full", suite_scores(0.7, 0.9)))
    assert "train" not in rows(scored("full", suite_scores(0.7, 0.9)), step=100)
    assert "train" in rows(scored("full", suite_scores(0.7, 0.9)), step=300)
    assert "train" in rows(scored("full", suite_scores(0.7, 0.9)), added=True)
    # An eval run that is not ranked stands for nothing: other settings, still running, or
    # nested under a newer run of the same model that is.
    fp32 = scored("full", suite_scores(0.7, 0.9), settings={**BF16, "dtype": "float32"})
    assert "train" in rows(fp32)
    running = scored("full", suite_scores(0.7, 0.9))
    running.state = "running"
    assert "train" in rows(running)
    again = scored("again", suite_scores(0.7, 0.9), model="m-full", created_at=5)
    again.state = "running"
    assert "train" in rows(scored("full", suite_scores(0.7, 0.9)), again)
    # Nor one that scores no suite the in-loop row scores.
    apart = scored("full", {"x1/acc_raw": 0.5, "suites/x": 0.5}, members={"x": ["x1"]})
    assert "train" in rows(apart)
    # On a board, its key column counts, under the hash the column settles on.
    proxy = Board(1, "proxy", "b", "b")
    assert "train" not in rows(scored("full", suite_scores(0.7, 0.9)), board=proxy)
    other_hash = scored("full", suite_scores(0.7, 0.9), hashes={"a": "ha", "b": "old"})
    assert "train" in rows(other_hash, board=proxy)
    no_key = scored("full", {"t1/acc_raw": 0.7, "t2/acc_raw": 0.7, "suites/a": 0.7})
    assert "train" in rows(no_key, board=proxy)
    # A board keyed on a suite with no score of its own reads as the org's board does.
    tier = Board(2, "tier", "decide", "decide")
    assert "train" not in rows(
        scored("full", suite_scores(0.7, 0.9), members=TIER_MEMBERS), board=tier
    )


def test_another_suite_hash_shows_a_dash_and_a_missing_hash_is_unranked() -> None:
    board = leaderboard(
        [
            scored("r1", suite_scores(0.5, 1.0)),
            scored("r2", suite_scores(0.6, 1.0)),
            scored("r3", suite_scores(0.9, 1.0), hashes={"a": "other", "b": "hb"}),
            scored("r4", suite_scores(0.8, 1.0), hashes={"b": "hb"}),
        ],
        None,
    )
    rows = rows_by_run(board)

    assert rows["r3"]["cells"]["a"] == {
        "value": 0.9,
        "other_hash": "other",
        "rank": None,
        "heat": None,
    }
    assert rows["r4"]["cells"]["a"]["rank"] is None
    assert rows["r4"]["cells"]["a"]["other_hash"] is None
    assert rows["r2"]["cells"]["a"]["rank"] == 1


def test_in_loop_rows_are_ranked_whatever_their_settings_and_hashes() -> None:
    training = scored(
        "train",
        suite_scores(0.55, 1.3),
        source="training",
        model="run:flock/p/train",
        hashes={"a": "limited-a", "b": "limited-b"},
        settings={"limit": 500, "dtype": "bfloat16", "batch_tokens": 16384},
        step=900,
    )
    board = leaderboard(
        [scored("e1", suite_scores(0.5, 1.0)), scored("e2", suite_scores(0.6, 1.2)), training],
        None,
    )
    row = rows_by_run(board)["train"]

    # Ranked beside the eval runs, marked so a page can say how it differs (E11).
    assert row["source"] == "training" and row["step"] == 900
    assert row["settings"] == {"limit": 500, "dtype": "bfloat16", "batch_tokens": 16384}
    assert row["differs"] == []
    assert row["cells"]["a"]["rank"] == 2
    assert row["cells"]["a"]["other_hash"] == "limited-a"
    assert row["cells"]["b"]["rank"] == 3
    assert row["mean_rank"] == 2.5
    # The columns stay the eval runs': in-loop hashes don't vote.
    assert board["columns"][0]["hash"] == "ha"
    assert board["settings"] == BF16


def test_a_suite_only_an_in_loop_row_scored_leaves_the_mean_rank_alone() -> None:
    training = scored(
        "train",
        {**suite_scores(0.55, 1.3), "v1/bits_per_byte": 3.0, "suites/fineweb": 3.0},
        source="training",
        members={"a": ["t1", "t2"], "b": ["u1"], "fineweb": ["v1"]},
        hashes={"a": "la", "b": "lb", "fineweb": "lf"},
        step=200,
    )
    board = leaderboard(
        [scored("e1", suite_scores(0.5, 1.0)), scored("e2", suite_scores(0.6, 1.2)), training],
        None,
    )
    rows = rows_by_run(board)

    # The suite is a column, and the in-loop row is ranked in it, but the mean counts only the
    # columns the eval runs are ranked in.
    assert "fineweb" in [column["key"] for column in board["columns"]]
    assert rows["train"]["cells"]["fineweb"]["rank"] == 1
    assert board["mean_over"] == ["a", "b"]
    assert rows["e1"]["mean_rank"] == 2.0 and rows["train"]["mean_rank"] == 2.5
    # With no eval run pinned, the in-loop rows' columns count.
    assert leaderboard([training], None)["mean_over"] == ["a", "b", "fineweb"]


def test_an_older_training_run_without_hashes_is_unverified_but_ranked() -> None:
    canary = scored(
        "canary",
        {"fineweb_en/bits_per_byte": 0.9, "fineweb_zh_hant/bits_per_byte": 1.1},
        source="training",
        members={},
        hashes={},
        task_hashes={},
        settings={"limit": 500, "dtype": "bfloat16", "batch_tokens": 16384},
        step=11785,
    )
    bank = scored(
        "bank",
        {"fineweb_en/bits_per_byte": 0.8, "fineweb_zh_hant/bits_per_byte": 1.3},
        members={},
        hashes={},
    )
    headline = ["fineweb_en/bits_per_byte", "fineweb_zh_hant/bits_per_byte"]
    board = leaderboard([canary, bank], headline)
    rows = rows_by_run(board)

    assert not rows["canary"]["verified"] and rows["bank"]["verified"]
    # A task's metric as a headline column (D255), lower is better for bits per byte.
    assert board["columns"][0] == {
        "key": "fineweb_en/bits_per_byte",
        "scale": "bits_per_byte",
        "hash": "hfineweb_en",
        "children": [],
        "heldout": False,
    }
    assert rows["canary"]["cells"]["fineweb_en/bits_per_byte"]["rank"] == 2
    assert rows["canary"]["cells"]["fineweb_zh_hant/bits_per_byte"]["rank"] == 1
    assert rows["canary"]["mean_rank"] == rows["bank"]["mean_rank"] == 1.5


def test_the_mean_rank_counts_only_the_headline_columns() -> None:
    entries = [scored("x", suite_scores(0.6, 1.4)), scored("y", suite_scores(0.5, 1.0))]
    top = leaderboard(entries, None)
    headline = leaderboard(entries, ["a"])

    assert top["mean_over"] == ["a", "b"]
    assert rows_by_run(top)["x"]["mean_rank"] == 1.5
    assert headline["mean_over"] == ["a"]
    assert [column["key"] for column in headline["columns"]] == ["a"]
    assert rows_by_run(headline)["x"]["mean_rank"] == 1.0
    assert [row["run"] for row in headline["rows"]] == ["x", "y"]
    # Every scored suite still has its cells, for a column opened beside it.
    assert rows_by_run(headline)["x"]["cells"]["b"]["rank"] == 2


def test_a_headline_column_no_run_scored_is_listed_empty() -> None:
    board = leaderboard([scored("x", suite_scores(0.6, 1.4))], ["a", "missing"])

    assert board["columns"][1] == {
        "key": "missing",
        "scale": None,
        "hash": None,
        "children": [],
        "heldout": False,
    }
    assert board["mean_over"] == ["a"]


def test_heldout_suites_are_listed_off_by_default_and_never_in_the_mean_rank() -> None:
    members = {"a": ["t1", "t2"], "b": ["u1"], "heldout:bbh": ["bbh_x", "bbh_y"]}
    hashes = {"a": "ha", "b": "hb", "heldout:bbh": "hh"}

    def entries(heldout: bool) -> list[Scored]:
        out = []
        # y leads every held-out score, which would put it first if they counted.
        for run, acc, bpb, held in (("x", 0.6, 1.0, 0.1), ("y", 0.5, 1.4, 0.9)):
            scores = suite_scores(acc, bpb)
            if heldout:
                scores |= {"bbh_x/acc_raw": held, "bbh_y/acc_raw": held, "suites/heldout:bbh": held}
            out.append(scored(run, scores, members=members, hashes=hashes))
        return out

    plain, held = leaderboard(entries(False), None), leaderboard(entries(True), None)

    assert held["columns"] == plain["columns"]
    assert held["mean_over"] == plain["mean_over"] == ["a", "b"]
    for run in "xy":
        assert rows_by_run(held)[run]["mean_rank"] == rows_by_run(plain)[run]["mean_rank"]
    # Listed for the headline menu, flagged, and ranked within its own column.
    assert held["suites"]["heldout:bbh"]["heldout"] is True
    assert rows_by_run(held)["y"]["cells"]["heldout:bbh"]["rank"] == 1

    # Named by the headline, its columns show and still don't count.
    columns = ["a", "heldout:bbh", "bbh_x/acc_raw"]
    shown = leaderboard(entries(True), columns)
    assert [column["heldout"] for column in shown["columns"]] == [False, True, True]
    assert shown["mean_over"] == ["a"]
    assert rows_by_run(shown)["y"]["mean_rank"] == 2.0


def test_heldout_is_read_from_each_runs_members_and_the_headline() -> None:
    # x logs `heldout:bbh` unscored, holding bbh_x; y scores bbh_x and t9 under a suite `s` that
    # x's members put under the held-out suite and y's don't.
    x_members = {"a": ["t1", "t2"], "b": ["u1"], "heldout:bbh": ["bbh_x", "s"], "s": []}
    y_members = {"a": ["t1", "t2"], "b": ["u1"], "s": ["t9"]}
    scores = suite_scores(0.5, 1.0) | {"bbh_x/acc_raw": 0.1, "t9/acc_raw": 0.2}
    entries = [
        scored("x", scores, members=x_members),
        scored(
            "y",
            suite_scores(0.6, 1.2) | {"bbh_x/acc_raw": 0.9, "t9/acc_raw": 0.1},
            members=y_members,
        ),
    ]
    board = leaderboard(entries, ["a", "bbh_x/acc_raw", "t9/acc_raw", "heldout:mmlu_pro"])

    assert [column["heldout"] for column in board["columns"]] == [False, True, False, True]
    assert board["mean_over"] == ["a", "t9/acc_raw"]


# A run of the `decide` tier: the tier has no score, its part `decide:x` is one task's bits per
# byte, and `ceval` is scored beside them.
TIER_MEMBERS = {"a": ["t1", "t2"], "b": ["u1"], "decide": ["decide:x", "texts", "ceval"]}
# `texts` has no score either and opens to `b`, and lists the tier again.
TIER_MEMBERS |= {"decide:x": ["u2"], "texts": ["b", "decide"], "ceval": ["c1"]}
TIER_HASHES = {"a": "ha", "b": "hb", "decide:x": "hx", "ceval": "hc"}


def tier_scored(run: str, acc: float, bpb: float, part: float, ceval: float) -> Scored:
    scores = suite_scores(acc, bpb) | {"u2/bpb": part, "suites/decide:x": part}
    scores |= {"c1/acc_raw": ceval, "suites/ceval": ceval}
    return scored(run, scores, members=TIER_MEMBERS, hashes=TIER_HASHES)


def test_the_topics_tiers_parts_are_off_the_orgs_board_and_never_in_its_mean_rank() -> None:
    # y leads the topic, which would put it first if it counted.
    members = {"a": ["t1", "t2"], "b": ["u1"], "topics": ["topics:x"], "topics:x": ["u2"]}
    hashes = {"a": "ha", "b": "hb", "topics:x": "hx"}
    entries = [
        scored(
            run,
            suite_scores(acc, bpb) | {"u2/bpb": part, "suites/topics:x": part},
            members=members,
            hashes=hashes,
        )
        for run, acc, bpb, part in (("x", 0.6, 1.0, 2.0), ("y", 0.5, 1.4, 1.0))
    ]
    board = leaderboard(entries, None)

    assert [column["key"] for column in board["columns"]] == ["a", "b"]
    assert board["mean_over"] == ["a", "b"]
    assert [row["run"] for row in board["rows"]] == ["x", "y"]
    assert "topics:x" in board["suites"]


def test_the_behaviour_tests_are_off_the_orgs_board_and_never_ranked() -> None:
    # y has the larger margin, which would put it first if it counted.
    members = {"a": ["t1", "t2"], "b": ["u1"], "behaviour": ["behaviour:x"], "behaviour:x": ["u2"]}
    hashes = {"a": "ha", "b": "hb", "behaviour:x": "hx"}
    entries = [
        scored(
            run,
            suite_scores(acc, bpb) | {"u2/margin": margin, "suites/behaviour:x": margin},
            members=members,
            hashes=hashes,
        )
        for run, acc, bpb, margin in (("x", 0.6, 1.0, 0.1), ("y", 0.5, 1.4, 0.9))
    ]
    board = leaderboard(entries, None)

    assert [column["key"] for column in board["columns"]] == ["a", "b"]
    assert board["mean_over"] == ["a", "b"]
    assert [row["run"] for row in board["rows"]] == ["x", "y"]
    assert "behaviour:x" in board["suites"]


def test_a_tiers_parts_and_ceval_are_off_the_orgs_board_and_never_in_its_mean_rank() -> None:
    # y leads C-Eval and the tier's part, which would put it first if they counted.
    entries = [tier_scored("x", 0.6, 1.0, 2.0, 0.1), tier_scored("y", 0.5, 1.4, 1.0, 0.9)]
    board = leaderboard(entries, None)

    assert [column["key"] for column in board["columns"]] == ["a", "b"]
    assert board["mean_over"] == ["a", "b"] and board["board"] is None
    assert board["ordered_by"] is None
    assert [row["run"] for row in board["rows"]] == ["x", "y"]
    # Both stay listed for the headline menu, and ranked within their own column.
    assert {"ceval", "decide:x"} <= set(board["suites"])
    # A part holds nothing here: a suite under one is a default column as before.
    under = dict(TIER_MEMBERS) | {"decide:x": ["b"]}
    entries_under = [
        scored(
            run,
            suite_scores(acc, 1.0) | {"suites/decide:x": 1.0},
            members=under,
            hashes=TIER_HASHES,
        )
        for run, acc in (("x", 0.6), ("y", 0.5))
    ]
    assert [c["key"] for c in leaderboard(entries_under, None)["columns"]] == ["a", "b"]
    assert rows_by_run(board)["y"]["cells"]["ceval"]["rank"] == 1

    # Named by the headline they show; C-Eval and its task still don't count, the part does.
    shown = leaderboard(entries, ["a", "ceval", "c1/acc_raw", "decide:x"])
    assert shown["mean_over"] == ["a", "decide:x"]


def test_a_board_shows_its_suites_columns_ordered_by_its_key_column() -> None:
    entries = [tier_scored("x", 0.6, 1.0, 2.0, 0.1), tier_scored("y", 0.5, 1.4, 1.0, 0.9)]
    entries.append(scored("z", suite_scores(0.9, 1.2)))

    # `decide` has no score: the scored suites under it are the columns, the key column first,
    # C-Eval left out.
    proxy = leaderboard(entries, ["a"], Board(1, "proxy", "decide", "decide:x"))
    assert proxy["board"] == {"name": "proxy", "suite": "decide", "key": "decide:x"}
    assert proxy["ordered_by"] == "decide:x"
    assert [column["key"] for column in proxy["columns"]] == ["decide:x", "b"]
    assert proxy["headline"] is None and proxy["mean_over"] == ["decide:x", "b"]
    # Lower bits per byte first; z never scored the key column, so it comes last.
    assert [row["run"] for row in proxy["rows"]] == ["y", "x", "z"]
    assert rows_by_run(proxy)["z"]["mean_rank"] is None

    # A scored suite is its own column, and a task's metric may be the key.
    task = leaderboard(entries, None, Board(2, "reading", "a", "t1/acc_raw"))
    assert [column["key"] for column in task["columns"]] == ["t1/acc_raw", "a"]
    assert [row["run"] for row in task["rows"]] == ["z", "x", "y"]

    # A board on a reference suite shows it, uncounted; a later row's longer list of the tier
    # adds its columns.
    assert leaderboard(entries, None, Board(4, "ref", "ceval", "ceval"))["mean_over"] == []
    longer = dict(TIER_MEMBERS) | {"decide": ["decide:x", "a"]}
    late = scored("w", suite_scores(0.1, 9.0), members=longer, created_at=9.0)
    wide = leaderboard([*entries, late], None, Board(1, "proxy", "decide", "decide:x"))
    assert [column["key"] for column in wide["columns"]] == ["decide:x", "b", "a"]

    # A key column nobody scored is listed empty, and the rows keep their names' order.
    empty = leaderboard(entries, None, Board(3, "new", "report", "report:en"))
    assert [(c["key"], c["scale"]) for c in empty["columns"]] == [("report:en", None)]
    assert [row["run"] for row in empty["rows"]] == ["x", "y", "z"]

    # A key that is a suite with no score of its own, the tier itself, orders nothing: it is
    # no column, and the rows read in mean-rank order over the tier's columns.
    tier = leaderboard(entries, None, Board(5, "tier", "decide", "decide"))
    assert tier["ordered_by"] is None
    assert [column["key"] for column in tier["columns"]] == ["decide:x", "b"]
    assert tier["mean_over"] == ["decide:x", "b"]
    assert [(row["run"], row["mean_rank"]) for row in tier["rows"]] == [
        ("x", 1.5),
        ("y", 2.0),
        ("z", None),
    ]


def test_eval_steps_read_in_loop_evals_by_global_step() -> None:
    history = History()
    history.append_rows(
        0,
        [
            {"_step": 0, "global_step": 10, "train/loss": 3.0},
            {"_step": 1, "global_step": 10, "eval/t1/acc_raw": 0.25, "eval/suites/a": 0.25},
            {"_step": 2, "global_step": 20, "train/loss": 2.0},
            {"_step": 3, "eval/t1/acc_raw": float("nan")},
            {"_step": 4, "global_step": 20, "eval/t1/acc_raw": 0.5, "eval/suites/a": 0.5},
        ],
    )

    # A row without `global_step` falls back to `_step`; a NaN isn't a score. Each step keeps
    # the `_step` of the row its scores came from.
    assert eval_steps(history) == {
        10: EvalStep({"t1/acc_raw": 0.25, "suites/a": 0.25}, {"t1/acc_raw": 1, "suites/a": 1}),
        20: EvalStep({"t1/acc_raw": 0.5, "suites/a": 0.5}, {"t1/acc_raw": 4, "suites/a": 4}),
    }


def test_a_step_evaluated_again_dates_from_its_oldest_kept_score() -> None:
    history = History()
    history.append_rows(
        0,
        [
            {"_step": 0, "global_step": 500, "eval/t1/acc_raw": 0.4, "eval/t1/bpb": 1.2},
            # Rewound and evaluated again: the new bits per byte diverged.
            {"_step": 1, "global_step": 500, "eval/t1/acc_raw": 0.5, "eval/t1/bpb": float("inf")},
        ],
    )

    (found,) = eval_steps(history).values()
    assert found.values == {"t1/acc_raw": 0.5, "t1/bpb": 1.2}
    assert found.row == 0


# Each value is what bits-ui 2.19.5's computeCommandScore, and the web's searchScore over it,
# return for the case, run under Node 22 on 2026-12-01.
COMMAND_SCORES = [
    ("bank-eval", "bank-eval", [], 1),
    ("bank-eval", "bank", [], 0.99),
    ("bank-eval", "be", [], 0.891),
    ("Bank", "bank", [], 0.9999),
    ("bank", "xyz", [], 0),
    ("bank-eval", "bnak", [], 0.099),
    ("canary-11w4", "c11", [], 0.891),
    ("proxy_76m/s0", "p76", [], 0.792),
    ("abc", "acb", [], 0.1),
    ("olmo bank eval", "bank", ["r2", "beta"], 0.891),
    ("zli7myil", "zli7", ["canary"], 0.99),
    ("Llama-3.2-1B", "llama 1b", [], 0.8997300269991001),
    ("a.b#c", "bc", [], 0.6400000000000001),
    ("aab", "ab", [], 0.17),
]
SEARCH_SCORES = [
    ("eval bank", "bank-eval", [], 0.8495351670178228),
    ("bankeval", "bank-eval", [], 0.9),
    ("bnak", "bank-eval", [], 0.099),
    ('"eval bank"', "bank-eval", [], 0),
    ('"bank eval"', "bank-eval", [], 0.9),
    ("zzz", "bank-eval", ["abc123", "proj"], 0),
    ("abc123", "bank-eval", ["abc123", "proj"], 0.891),
    ("olmo canary", "canary-11w4", ["zli7myil", "canary", "allenai/olmo"], 0.8009494366063317),
    ("11w4 canry", "canary-11w4", ["zli7myil"], 0.3483422587154766),
    ('"bank', "bank-eval", [], 0.9),
    ("  ", "x", [], 1),
    ("evals-api", "evals-api-test run", ["r", "p"], 0.99),
]


def test_eval_steps_skip_steps_that_arent_finite() -> None:
    history = History()
    history.append_rows(
        0,
        [
            {"_step": 0, "global_step": float("inf"), "eval/t1/acc_raw": 0.25},
            {"_step": float("inf"), "global_step": float("-inf"), "eval/t1/acc_raw": 0.5},
        ],
    )

    # An infinite `global_step` falls back to `_step`; with neither finite, the row is no step.
    assert eval_steps(history) == {0: EvalStep({"t1/acc_raw": 0.25}, {"t1/acc_raw": 0})}


def test_validation_counts_only_from_the_history_row_it_was_written_at() -> None:
    run = Run(
        pk=1,
        project=Project(1, Org(1, "flock"), "p"),
        name="r",
        display_name=None,
        state="finished",
        created_at=0.0,
        updated_at=0.0,
        heartbeat_at=0.0,
        tags=[],
    )
    validation = {
        "task_hashes": {"t1": "h1"},
        "suite_members": {},
        "suite_hashes": {},
        "limit": 200,
        "dtype": "bfloat16",
        "batch_tokens": 4096,
        "since": 300,
        "since_row": 30,
    }
    config = {"validation": validation, "validation_limit": 500, "model_dtype": "torch.float32"}

    after = training_scored(run, config, 400, EvalStep({"t1/acc_raw": 0.5}, {"t1/acc_raw": 40}))
    before = training_scored(run, config, 200, EvalStep({"t1/acc_raw": 0.4}, {"t1/acc_raw": 20}))
    # Resumed from step 300 with new settings: step 500, evaluated before the rewind, is a
    # later step but an earlier row.
    rewound = training_scored(run, config, 500, EvalStep({"t1/acc_raw": 0.6}, {"t1/acc_raw": 29}))

    assert after.verified and after.settings == {
        "limit": 200,
        "dtype": "bfloat16",
        "batch_tokens": 4096,
    }
    # A step before a resume changed the settings doesn't claim them.
    assert not before.verified and before.settings["limit"] == 500
    assert before.settings["dtype"] == "float32"
    assert not rewound.verified
    unversioned = training_scored(
        run,
        {"validation": {**validation, "since_row": None}},
        400,
        EvalStep({"t1/acc_raw": 0.5}, {"t1/acc_raw": 40}),
    )
    assert not unversioned.verified
    assert not training_scored(
        run, config, 400, EvalStep({"t1/acc_raw": 0.5}, {"t1/acc_raw": None})
    ).verified


@pytest.mark.parametrize(("command", "search", "keywords", "expected"), COMMAND_SCORES)
def test_command_score_is_bits_uis(
    command: str, search: str, keywords: list[str], expected: float
) -> None:
    assert command_score(command, search, keywords) == expected


@pytest.mark.parametrize(("search", "label", "keywords", "expected"), SEARCH_SCORES)
def test_search_score_is_the_webs(
    search: str, label: str, keywords: list[str], expected: float
) -> None:
    assert search_score(search, label, keywords) == expected


ORG = "/api/v1/orgs/flock"


def log_eval_run(api: Client, project: str, run: str, acc: float, created: str = "") -> None:
    config = {
        "model": f"org/model-{run}",
        "model_digest": None,
        **BF16,
        "device": "NVIDIA H200",
        "task_hashes": {"t1": "h1", "t2": "h2", "u1": "hu"},
        "suite_members": {"a": ["t1", "t2"], "b": ["u1"]},
        "suite_hashes": {"a": "ha", "b": "hb"},
    }
    api.create_run(project, run, config=config)
    api.patch(f"/api/v1/projects/flock/{project}/runs/{run}", {"job_type": "eval"})
    api.stream(project, run, summary=suite_scores(acc, 1.0 + acc), complete=0)


def log_training_run(api: Client, project: str, run: str, config: dict[str, Any]) -> None:
    api.create_run(project, run, config=config)
    api.stream(
        project,
        run,
        history=[
            {"_step": 0, "global_step": 100, "train/loss": 3.0},
            {
                "_step": 1,
                "global_step": 100,
                **{f"eval/{k}": v for k, v in suite_scores(0.3, 1.9).items()},
            },
            {
                "_step": 2,
                "global_step": 200,
                **{f"eval/{k}": v for k, v in suite_scores(0.55, 1.4).items()},
            },
        ],
        complete=0,
    )


def test_pin_an_eval_and_a_training_run_and_read_the_leaderboard_back(
    flock: FlockServer, api: Client
) -> None:
    log_eval_run(api, "bank", "e1", 0.5)
    log_eval_run(api, "bank", "e2", 0.6)
    validation = {
        "task_hashes": {"t1": "l1", "t2": "l2", "u1": "lu"},
        "suite_members": {"a": ["t1", "t2"], "b": ["u1"]},
        "suite_hashes": {"a": "la", "b": "lb"},
        "limit": 500,
        "dtype": "bfloat16",
        "batch_tokens": 16384,
        "since": 100,
        "since_row": 1,
    }
    log_training_run(api, "train", "t1run", {"validation": validation})
    log_training_run(
        api,
        "train",
        "canary",
        {
            "model_dtype": "torch.bfloat16",
            "validation_limit": 500,
            "validation_batch_tokens": 16384,
        },
    )
    api.create_run("train", "noeval")
    api.stream("train", "noeval", history=[{"train/loss": 1.0}], complete=0)
    # Eval keys with no finite value, and a flock eval log run with an empty summary.
    api.create_run("train", "nan", config={"validation": True})
    api.stream("train", "nan", history=['{"global_step": 1, "eval/t1/acc_raw": NaN}'], complete=0)
    api.create_run("bank", "empty", config={"task_hashes": {"t1": "h1"}})
    api.stream("bank", "empty", summary={}, complete=0)
    # Odd values where the provenance goes: the row is unverified, the board still reads.
    log_training_run(api, "train", "odd", {"validation": True, "suite_hashes": [1]})
    member = flock.add_user("m@x.io").api

    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/e1").status == 200
    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/e2").status == 200
    pinned = member.request("PUT", f"{ORG}/leaderboard/runs/train/t1run", body={"step": 100})
    assert pinned.status == 200 and pinned.json()["source"] == "training"
    assert member.request("PUT", f"{ORG}/leaderboard/runs/train/canary").status == 200
    for run in ("train/noeval", "train/nan", "bank/empty"):
        refused = member.request("PUT", f"{ORG}/leaderboard/runs/{run}")
        assert refused.status == 409 and "no eval scores" in refused.json()["error"], run
    assert member.request("PUT", f"{ORG}/leaderboard/runs/train/odd").status == 200
    assert (
        member.request("PUT", f"{ORG}/leaderboard/runs/train/t1run", body={"step": 150}).status
        == 409
    )
    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/e1", body={"step": 1}).status == 409
    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/nope").status == 404

    board = member.get(f"{ORG}/leaderboard").json()
    rows = rows_by_run(board)
    assert set(rows) == {"e1", "e2", "t1run", "canary", "odd"}
    assert not rows["odd"]["verified"] and rows["odd"]["settings"]["limit"] is None
    assert rows["t1run"]["step"] == 100 and rows["t1run"]["verified"]
    assert rows["t1run"]["values"]["suites/a"] == 0.3
    assert rows["canary"]["step"] == 200 and not rows["canary"]["verified"]
    assert rows["canary"]["settings"] == {"limit": 500, "dtype": "bfloat16", "batch_tokens": 16384}
    assert rows["e1"]["pinned_by"]["name"] == "m"
    # Canary ranks 2 and 1, so mean 1.5: in-loop rows rank beside eval runs (E11).
    # (`odd` logged canary's scores, so they tie.)
    order = [row["run"] for row in board["rows"]]
    assert set(order[:2]) == {"canary", "odd"} and order[2:] == ["e2", "e1", "t1run"]

    # Pinning again moves the pin; unpinning drops the row.
    assert (
        member.request("PUT", f"{ORG}/leaderboard/runs/train/t1run", body={"step": 200}).status
        == 200
    )
    assert member.request("DELETE", f"{ORG}/leaderboard/runs/bank/e1").status == 204
    rows = rows_by_run(member.get(f"{ORG}/leaderboard").json())
    assert rows["t1run"]["step"] == 200 and "e1" not in rows
    # The pins alone, for a run's menu: oldest pin first, a moved pin at its new step.
    assert member.get(f"{ORG}/leaderboard/runs").json() == {
        "runs": [
            {"project": "bank", "run": "e2", "step": None},
            {"project": "train", "run": "t1run", "step": 200},
            {"project": "train", "run": "canary", "step": None},
            {"project": "train", "run": "odd", "step": None},
        ]
    }

    steps = member.get("/api/v1/projects/flock/train/runs/t1run/eval-steps").json()
    assert steps == {"steps": [100, 200]}
    at = member.get("/api/v1/projects/flock/train/runs/t1run/eval-steps", step=200).json()
    assert at["values"]["suites/a"] == 0.55
    assert member.get("/api/v1/projects/flock/train/runs/t1run/eval-steps", step=7).status == 404


def test_the_leaderboard_reads_only_the_runs_written_since_the_last_visit(
    flock: FlockServer, api: Client, queries: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[str] = []
    for name in ("eval_scored", "training_scored"):
        score = getattr(boards, name)

        def spied(run: Run, *args: Any, _score: Any = score) -> Scored:
            read.append(run.name)
            return _score(run, *args)

        monkeypatch.setattr(boards, name, spied)

    def visit() -> tuple[dict[str, dict[str, Any]], int, list[str]]:
        """The rows, with how many queries they took and the runs whose scores were read."""
        queries.clear()
        read.clear()
        rows = rows_by_run(api.get(f"{ORG}/leaderboard").json())
        return rows, len(queries), sorted(read)

    def pin(run: str) -> None:
        assert api.request("PUT", f"{ORG}/leaderboard/runs/{run}").status == 200

    for i in range(2):
        log_eval_run(api, "bank", f"e{i}", 0.5)
        log_training_run(api, "train", f"t{i}", {})
        pin(f"bank/e{i}")
        pin(f"train/t{i}")
    _, few, first = visit()
    assert first == ["e0", "e1", "t0", "t1"]
    assert visit()[2] == []

    # Six more runs don't take a query each (Flock's own background work may add one or two).
    for i in range(2, 5):
        log_eval_run(api, f"bank{i}", f"e{i}", 0.5)
        log_training_run(api, f"train{i}", f"t{i}", {})
        pin(f"bank{i}/e{i}")
        pin(f"train{i}/t{i}")
    rows, many, new = visit()
    assert len(rows) == 10 and new == ["e2", "e3", "e4", "t2", "t3", "t4"] and many < few + 6

    # A later eval step and a new summary are each seen at once, only those runs are read, and
    # their scores replace the old ones.
    kept = len(flock.store.sampled)
    later = {"_step": 3, "global_step": 300, "eval/suites/a": 0.9}
    api.stream("train", "t0", history=[later], offset=3)
    api.stream("bank", "e0", summary=suite_scores(0.8, 1.0))
    rows, _, new = visit()
    assert new == ["e0", "t0"] and len(flock.store.sampled) == kept
    assert rows["t0"]["step"] == 300 and rows["t0"]["values"] == {"suites/a": 0.9}
    assert rows["e0"]["values"]["suites/a"] == 0.8


def test_the_leaderboard_reads_no_history_of_a_run_without_evals(
    flock: FlockServer, api: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = api.request("PUT", f"{ORG}/leaderboard/boards/proxy", body={"suite": "b", "key": "b"})
    assert made.status == 200
    log_training_run(api, "train", "scored", {"leaderboards": ["proxy"]})
    api.create_run("train", "early", config={"leaderboards": ["proxy"]})
    api.stream("train", "early", history=[{"_step": 0, "global_step": 100, "train/loss": 3.0}])
    read: list[str] = []
    histories = flock.store.histories

    async def recorded(runs: Sequence[Run], *args: Any, **options: Any) -> list[Any]:
        read.extend(run.name for run in runs)
        return await histories(runs, *args, **options)

    monkeypatch.setattr(flock.store, "histories", recorded)

    rows = rows_by_run(api.get(f"{ORG}/leaderboard", board="proxy").json())

    assert set(rows) == {"scored"} and read == ["scored"]


def test_the_leaderboard_without_values_still_names_every_metric(api: Client) -> None:
    log_eval_run(api, "bank", "e1", 0.5)
    assert api.request("PUT", f"{ORG}/leaderboard/runs/bank/e1").status == 200

    whole = api.get(f"{ORG}/leaderboard").json()
    lean = api.get(f"{ORG}/leaderboard", values="false").json()

    assert whole["metrics"] == ["t1/acc_raw", "t2/acc_raw", "u1/bpb"]
    assert whole["rows"][0].pop("values") == suite_scores(0.5, 1.5)
    assert lean == whole


def test_a_named_board_holds_the_runs_that_name_it_and_those_added_to_it(
    flock: FlockServer, api: Client
) -> None:
    log_eval_run(api, "bank", "e1", 0.5)
    log_eval_run(api, "bank", "e2", 0.6)
    # Two training runs name boards in their config; the second also holds an odd name.
    log_training_run(api, "train", "sweep1", {"leaderboards": ["proxy"]})
    log_training_run(api, "train", "sweep2", {"leaderboards": ["proxy", "other", 7]})
    log_training_run(api, "train", "plain", {"leaderboards": "proxy"})
    log_training_run(api, "train", "typo", {"leaderboards": ["prxy"]})
    api.create_run("train", "noeval", config={"leaderboards": ["proxy"]})
    # An eval run that names the board and logged no score.
    api.create_run("bank", "empty", config={"task_hashes": {"t1": "h1"}, "leaderboards": ["proxy"]})
    api.stream("bank", "empty", summary={}, complete=0)
    member = flock.add_user("m@x.io").api

    made = member.request("PUT", f"{ORG}/leaderboard/boards/proxy", body={"suite": "b", "key": "b"})
    assert made.json() == {"name": "proxy", "suite": "b", "key": "b"}
    for name, body in (
        ("Proxy", {"suite": "b", "key": "b"}),
        ("proxy", {"suite": "a/b", "key": "b"}),
    ):
        refused = member.request("PUT", f"{ORG}/leaderboard/boards/{name}", body=body)
        assert refused.status == 422, name
    assert member.get(f"{ORG}/leaderboard", board="nope").status == 404

    # The runs that name it, without a pin; a run with no eval scores is left out.
    board = member.get(f"{ORG}/leaderboard", board="proxy").json()
    assert board["board"] == {"name": "proxy", "suite": "b", "key": "b"}
    assert board["boards"] == [board["board"]]
    rows = rows_by_run(board)
    assert set(rows) == {"sweep1", "sweep2"}
    assert rows["sweep2"]["declared"] == ["proxy", "other"] and not rows["sweep2"]["added"]
    assert rows["sweep1"]["step"] == 200

    # A member adds a baseline by hand, and moves a run that names the board to another step.
    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/e1?board=proxy").status == 200
    moved = member.request(
        "PUT", f"{ORG}/leaderboard/runs/train/sweep1?board=proxy", body={"step": 100}
    )
    assert moved.status == 200
    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/e1?board=nope").status == 404
    rows = rows_by_run(member.get(f"{ORG}/leaderboard", board="proxy").json())
    assert set(rows) == {"e1", "sweep1", "sweep2"}
    assert rows["e1"]["added"] and rows["e1"]["declared"] == []
    assert member.get(f"{ORG}/leaderboard/runs", board="proxy").json() == {
        "runs": [
            {"project": "bank", "run": "e1", "step": None},
            {"project": "train", "run": "sweep1", "step": 100},
        ]
    }
    assert rows["sweep1"]["step"] == 100 and rows["sweep1"]["declared"] == ["proxy"]

    # The org's own board: its pins and every run that names a board someone made, the added run
    # and the run naming no such board not among them.
    assert member.request("PUT", f"{ORG}/leaderboard/runs/bank/e2").status == 200
    own = member.get(f"{ORG}/leaderboard").json()
    assert set(rows_by_run(own)) == {"e2", "sweep1", "sweep2"} and own["board"] is None
    assert rows_by_run(own)["sweep1"]["step"] == 200
    assert member.get(f"{ORG}/leaderboard/runs").json() == {
        "runs": [{"project": "bank", "run": "e2", "step": None}]
    }

    # Taken off, a run that names the board stays; the board goes with its added runs.
    for run in ("bank/e1", "train/sweep1"):
        assert member.request("DELETE", f"{ORG}/leaderboard/runs/{run}?board=proxy").status == 204
    rows = rows_by_run(member.get(f"{ORG}/leaderboard", board="proxy").json())
    assert set(rows) == {"sweep1", "sweep2"} and rows["sweep1"]["step"] == 200
    assert member.request("DELETE", f"{ORG}/leaderboard/boards/proxy").status == 204
    assert member.request("DELETE", f"{ORG}/leaderboard/boards/proxy").status == 404
    own = member.get(f"{ORG}/leaderboard").json()
    assert own["boards"] == [] and set(rows_by_run(own)) == {"e2"}


def test_a_training_row_says_whether_its_run_is_still_training(
    flock: FlockServer, api: Client
) -> None:
    log_training_run(api, "train", "done", {})
    api.create_run("train", "live")
    evals = {f"eval/{k}": v for k, v in suite_scores(0.3, 1.9).items()}
    api.stream("train", "live", history=[{"_step": 0, "global_step": 100, **evals}])
    member = flock.add_user("m@x.io").api
    for run in ("done", "live"):
        assert member.request("PUT", f"{ORG}/leaderboard/runs/train/{run}").status == 200

    rows = rows_by_run(member.get(f"{ORG}/leaderboard").json())
    assert rows["done"]["state"] == "finished" and rows["live"]["state"] == "running"


def test_headline_columns_are_an_org_setting(flock: FlockServer, api: Client) -> None:
    member = flock.add_user("m@x.io").api

    assert member.get(f"{ORG}/leaderboard/suites").json() == {"suites": None}
    put = member.request("PUT", f"{ORG}/leaderboard/suites", body={"suites": ["b", "t1/acc_raw"]})
    assert put.json() == {"suites": ["b", "t1/acc_raw"]}
    assert api.get(f"{ORG}/leaderboard/suites").json() == {"suites": ["b", "t1/acc_raw"]}
    assert api.get(f"{ORG}/leaderboard").json()["headline"] == ["b", "t1/acc_raw"]
    assert (
        member.request("PUT", f"{ORG}/leaderboard/suites", body={"suites": ["b", "b"]}).status
        == 422
    )
    assert (
        member.request("PUT", f"{ORG}/leaderboard/suites", body={"suites": ["a b"]}).status == 422
    )
    assert member.request("PUT", f"{ORG}/leaderboard/suites", body={"suites": []}).json() == {
        "suites": None
    }


def test_leaderboard_routes_are_for_members_only(flock: FlockServer, api: Client) -> None:
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    log_eval_run(api, "bank", "e1", 0.5)
    outsider = flock.add_user("o@x.io", org="lab").api

    assert outsider.get(f"{ORG}/leaderboard").status == 404
    assert outsider.request("PUT", f"{ORG}/leaderboard/runs/bank/e1").status == 404
    body = {"suite": "a", "key": "a"}
    assert outsider.request("PUT", f"{ORG}/leaderboard/boards/proxy", body=body).status == 404
    assert outsider.get(f"{ORG}/runs/search", q="e1").status == 404
    assert outsider.get("/api/v1/projects/flock/bank/runs/e1/eval-steps").status == 404
    assert flock.anonymous().get(f"{ORG}/leaderboard").status == 401


def test_run_search_ranks_runs_across_the_orgs_projects(flock: FlockServer, api: Client) -> None:
    api.create_run("alpha", "r1", display_name="bank-eval-olmo", config={"model": "allenai/olmo"})
    api.create_run("beta", "r2", display_name="olmo bank eval")
    api.create_run("beta", "r3", display_name="canary-11w4")
    api.patch("/api/v1/projects/flock/beta/runs/r3", {"job_type": "train"})

    newest = api.get(f"{ORG}/runs/search").json()["runs"]
    assert [run["id"] for run in newest] == ["r3", "r2", "r1"]
    assert newest[0]["project"] == "beta" and newest[0]["job_type"] == "train"

    found = api.get(f"{ORG}/runs/search", q="eval bank").json()["runs"]
    assert {run["id"] for run in found} == {"r1", "r2"}
    # Typed in the name's own order, `r1` ranks first; separators don't count.
    assert [run["id"] for run in api.get(f"{ORG}/runs/search", q="bankeval").json()["runs"]] == [
        "r1",
        "r2",
    ]
    assert [run["id"] for run in api.get(f"{ORG}/runs/search", q="r3").json()["runs"]] == ["r3"]
    assert api.get(f"{ORG}/runs/search", q="canary", limit=1).json()["runs"][0]["id"] == "r3"
    assert found[0]["model"] in ("allenai/olmo", None)
