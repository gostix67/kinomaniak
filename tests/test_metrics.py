from epic_compare import measure
from show import final_rows


def test_measure_counts_both_calls_and_checks_forbid():
    rows = [
        {"seconds": 1.0, "usage": {"prompt_tokens": 10, "completion_tokens": 2}},
        {"seconds": 1.5, "usage": {"prompt_tokens": 5}, "usd": 0.1},
    ]
    result = measure("ok", ["a", "b"], {"must": ["a"], "forbid": ["b"]}, rows)
    assert not result["passed"]
    assert result["input"] == 15
    assert result["output"] == 2
    assert result["seconds"] == 2.5
    assert result["usd"] == 0.1


def test_final_rows_include_failures_without_choice():
    rows = [
        {"step": "filters", "outcome": "ok"},
        {"step": "choice", "outcome": "ok"},
        {"step": "filters", "outcome": "error_503"},
        {"step": "filters", "outcome": "no_match"},
    ]
    assert list(final_rows(rows)) == rows[1:]


def test_epic_resume_does_not_repeat_completed_calls(monkeypatch):
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace

    import epic_compare as epic

    calls = []

    def full(*args, **kwargs):
        calls.append("full")
        return "ok", ["a"]

    def shortlist(*args):
        calls.append("shortlist")
        return ("error_429", []) if len(calls) == 2 else ("ok", ["a"])

    client = SimpleNamespace(base_url=SimpleNamespace(host="generativelanguage.googleapis.com"))
    monkeypatch.setattr(epic, "make_client", lambda: (client, "demo"))
    monkeypatch.setattr(epic, "EPIC_QUERIES", ["test"])
    monkeypatch.setattr(
        epic, "load_catalog", lambda path: [{"query": "test", "expect": {"must": ["a"]}}]
    )
    monkeypatch.setattr(epic, "candidates", lambda *args: ["a"])
    monkeypatch.setattr(epic, "pick", full)
    monkeypatch.setattr(epic, "pick_big", shortlist)
    monkeypatch.setattr(epic, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setenv("KINO_JOURNAL", "test.jsonl")
    with TemporaryDirectory() as folder:
        monkeypatch.setattr("sys.argv", ["epic_compare.py", "--output", folder])
        epic.main()
        epic.main()
        report = json.loads((Path(folder) / "report.json").read_text(encoding="utf-8"))
    assert calls == ["full", "shortlist", "shortlist"]
    assert report["results"][0]["shortlist"]["passed"]
    assert report["results"][0]["retries"][0]["outcome"] == "error_429"


def test_catalogs_and_expectations_are_consistent():
    from kino import load_catalog

    small = load_catalog()
    big = load_catalog("films_big.json")
    local = load_catalog("films_kz.json")
    index = {film["id"]: film for film in big}
    assert len(index) == len(big) >= 1000
    assert 40 <= len(small) <= 60
    assert 10 <= len(local) <= 20
    assert all("Казахстан" in film["countries"] for film in local)
    assert all(index[film["id"]] == film for film in small + local)
    assert all(film["source"].startswith("https://") for film in big)
    ids = {film["id"] for film in small}
    for item in load_catalog("queries.json"):
        expected = item["expect"]
        must = set(expected.get("must", []))
        forbid = set(expected.get("forbid", []))
        assert must.isdisjoint(forbid), item["query"]
        assert (must | forbid) <= ids, item["query"]
