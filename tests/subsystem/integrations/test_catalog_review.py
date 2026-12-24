"""Review age: a featured app's review can't lag 120 days behind, and time alone never fails a pull request."""
from datetime import date, timedelta

import scripts.catalog_review as review

DAY = date(2026, 12, 24)


def app(name, *reviewed, rank=None, checked="", ended=()):
    ways = [{"kind": "hosted", "reviewed": day} for day in reviewed]
    ways += [{"kind": "local", "lifecycle": "archived", "reviewed": day} for day in ended]
    return {"name": name, "featured_rank": rank, "ways": ways, "facts": {"checked": checked}}


def ago(days):
    return (DAY - timedelta(days=days)).isoformat()


def test_a_featured_app_fails_past_120_days_and_any_app_warns_past_240():
    rows = [app("Fresh", ago(120), rank=1), app("Late", ago(121), rank=2), app("Quiet", ago(240)), app("Forgotten", ago(241))]
    failures, warnings = review.problems(rows, DAY)
    assert [line.split(" is ")[0] for line in failures] == ["Late"]
    assert [line.split(" was ")[0] for line in warnings] == ["Forgotten"]


def test_the_oldest_live_way_counts_and_an_ended_one_does_not():
    failures, _ = review.problems([app("Half checked", ago(1), ago(200), rank=1), app("Moved on", ago(1), rank=2, ended=[ago(300)])], DAY)
    assert len(failures) == 1 and failures[0].startswith("Half checked")


def test_a_featured_app_without_a_date_fails():
    assert "has no review date" in review.problems([app("Undated", rank=1)], DAY)[0][0]


def test_an_app_without_ways_is_judged_by_its_own_check():
    assert review.problems([app("Record only", rank=1, checked=ago(5))], DAY) == ([], [])


def test_the_directory_is_reviewed():
    """Judged against its own newest review, so this fails for the edit that leaves an app behind, never for the date."""
    rows = review.directory()
    assert review.problems(rows, review.newest(rows))[0] == []
