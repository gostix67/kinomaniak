"""Модульные тесты для «Киноманьяка» (Common, Rare, Epic, Legendary) без обращений к API."""

import json
import types
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    import httpx2 as httpx
except ImportError:
    import httpx
import openai
import pytest

import kino

SAMPLE_FILMS = [
    {
        "id": "kz-01",
        "title": "Рэкетир",
        "year": 2007,
        "minutes": 80,
        "genres": ["криминал", "драма", "боевик"],
        "countries": ["Казахстан"],
        "languages": ["русский"],
        "description": "Молодой боксёр в Алма-Ате 90-х уходит в криминал.",
    },
    {
        "id": "kz-02",
        "title": "Шал",
        "year": 2012,
        "minutes": 102,
        "genres": ["драма", "приключения"],
        "countries": ["Казахстан"],
        "languages": ["казахский", "русский"],
        "description": "Старый чабан в зимней степи спасает отару от волков.",
    },
    {
        "id": "kz-04",
        "title": "Бизнес по-казахски",
        "year": 2016,
        "minutes": 90,
        "genres": ["комедия"],
        "countries": ["Казахстан"],
        "languages": ["казахский", "русский"],
        "description": "Владелец гостиницы зовёт родственников перед приездом инвестора.",
    },
    {
        "id": "kz-05",
        "title": "Томирис",
        "year": 2019,
        "minutes": 156,
        "genres": ["исторический", "драма", "боевик"],
        "countries": ["Казахстан"],
        "languages": ["казахский", "русский"],
        "description": "История царицы саков Томирис и её войны с персами.",
    },
    {
        "id": "f-001",
        "title": "Прибытие",
        "year": 2016,
        "minutes": 116,
        "genres": ["фантастика", "драма"],
        "countries": ["США"],
        "languages": ["английский"],
        "description": "Лингвист расшифровывает язык инопланетян и меняет взгляд на время.",
    },
]


class _FakeUsage:
    def model_dump(self):
        return {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}


def _make_completion(parsed=None, refusal=None):
    msg = types.SimpleNamespace(parsed=parsed, refusal=refusal)
    choice = types.SimpleNamespace(message=msg)
    return types.SimpleNamespace(id="chatcmpl-test", choices=[choice], usage=_FakeUsage())


class FakeClient:
    def __init__(self, pick_result, filter_result=None, error=None):
        self.pick_result = pick_result
        self.filter_result = filter_result if filter_result is not None else kino.Filters()
        self.error = error
        self.calls = []
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(parse=self._parse))

    def _parse(self, *, model, messages, response_format, **kwargs):
        prompt = "\n".join(m["content"] for m in messages)
        self.calls.append((response_format.__name__, prompt))
        if response_format is kino.Filters:
            return _make_completion(parsed=self.filter_result)
        if self.error is not None:
            raise self.error
        if isinstance(self.pick_result, tuple) and self.pick_result[0] == "refusal":
            return _make_completion(parsed=None, refusal=self.pick_result[1])
        return _make_completion(parsed=self.pick_result)


@pytest.fixture(autouse=True)
def isolated_cwd(monkeypatch):
    with TemporaryDirectory(prefix="kino-test-") as directory, monkeypatch.context() as patch:
        patch.chdir(directory)
        patch.delenv("KINO_JOURNAL", raising=False)
        yield


def test_ok_prints_catalog_facts(capsys):
    resp = kino.PickResponse(
        status="ok",
        reason="",
        picks=[kino.PickItem(film_id="kz-04", why="Лёгкая комедия на казахском.")],
    )
    client = FakeClient(resp)
    outcome, ids = kino.pick(client, "test-model", "комедия", SAMPLE_FILMS)
    out = capsys.readouterr().out
    assert outcome == "ok"
    assert ids == ["kz-04"]
    assert "Бизнес по-казахски" in out
    assert "2016" in out
    assert "90 мин" in out


def test_rejects_alien_id_and_logs_rejected():
    resp = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id="kz-04", why="Ок"),
            kino.PickItem(film_id="fake-999", why="Выдумка"),
        ],
    )
    client = FakeClient(resp)
    outcome, ids = kino.pick(client, "test-model", "комедия", SAMPLE_FILMS)
    assert outcome == "invalid"
    assert ids == []
    rows = [json.loads(x) for x in Path("calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["outcome"] == "invalid"
    assert "fake-999" in rows[-1]["rejected"]


def test_deduplicates_and_caps_at_three():
    resp = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id="kz-01", why="1"),
            kino.PickItem(film_id="kz-01", why="dup"),
            kino.PickItem(film_id="kz-02", why="2"),
            kino.PickItem(film_id="kz-04", why="3"),
            kino.PickItem(film_id="f-001", why="4"),
        ],
    )
    outcome, ids = kino.pick(FakeClient(resp), "test-model", "что угодно", SAMPLE_FILMS)
    assert outcome == "ok"
    assert ids == ["kz-01", "kz-02", "kz-04"]


def test_no_match():
    resp = kino.PickResponse(status="no_match", reason="Нет фильмов 2031 года", picks=[])
    outcome, ids = kino.pick(FakeClient(resp), "test-model", "фильм 2031", SAMPLE_FILMS)
    assert outcome == "no_match"
    assert ids == []


def test_clarify_status():
    resp = kino.PickResponse(status="clarify", reason="Какой жанр вам хочется?", picks=[])
    outcome, ids = kino.pick(FakeClient(resp), "test-model", "посоветуй что-нибудь", SAMPLE_FILMS)
    assert outcome == "clarify"
    assert ids == []


def test_refusal():
    outcome, ids = kino.pick(
        FakeClient(("refusal", "Не могу")), "test-model", "запрос", SAMPLE_FILMS
    )
    assert outcome == "refusal"
    assert ids == []


def test_connection_error():
    req = httpx.Request("POST", "http://127.0.0.1:9/v1/chat/completions")
    err = openai.APIConnectionError(request=req)
    outcome, ids = kino.pick(FakeClient(None, error=err), "test-model", "запрос", SAMPLE_FILMS)
    assert outcome == "no_connection"
    assert ids == []


def test_status_503_error():
    req = httpx.Request("POST", "http://127.0.0.1:9/v1/chat/completions")
    res = httpx.Response(503, request=req)
    err = openai.APIStatusError("Error 503", response=res, body=None)
    outcome, ids = kino.pick(FakeClient(None, error=err), "test-model", "запрос", SAMPLE_FILMS)
    assert outcome == "error_503"
    assert ids == []


def test_rare_filters_exclude_long_film_before_choice_and_postcheck():
    filt = kino.Filters(max_minutes=110, exclude_genres=["боевик"])
    # Модель пытается вернуть длинную «Томирис» (156 мин, боевик) и подходящий «Шал» (102 мин)
    resp = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id="kz-05", why="Томирис"),
            kino.PickItem(film_id="kz-02", why="Шал"),
        ],
    )
    client = FakeClient(resp, filter_result=filt)
    outcome, ids = kino.pick(client, "test-model", "до 110 мин, не боевик", SAMPLE_FILMS)
    assert outcome == "ok"
    assert ids == ["kz-02"]
    choice_prompt = [p for name, p in client.calls if name == "PickResponse"][-1]
    assert "Томирис" not in choice_prompt
    assert "Рэкетир" not in choice_prompt


def test_rare_empty_after_filters_returns_no_match_without_second_call():
    filt = kino.Filters(year_from=2030)
    client = FakeClient(None, filter_result=filt)
    outcome, ids = kino.pick(client, "test-model", "фильм 2031 года", SAMPLE_FILMS)
    assert outcome == "no_match"
    assert ids == []
    assert [name for name, _ in client.calls] == ["Filters"]


def test_epic_candidates_and_pick_big():
    big_catalog = list(SAMPLE_FILMS)
    for i in range(1050):
        big_catalog.append(
            {
                "id": f"big-{i:04d}",
                "title": f"Фильм номер {i}",
                "year": 1980 + (i % 40),
                "minutes": 95 + (i % 50),
                "genres": ["драма"],
                "countries": ["США"],
                "languages": ["английский"],
                "description": f"Обычное описание фильма {i}.",
            }
        )
    cands = kino.candidates("комедия на казахском до двух часов", big_catalog, 30)
    assert len(cands) == 30
    assert "kz-04" in cands

    resp = kino.PickResponse(
        status="ok",
        reason="",
        picks=[kino.PickItem(film_id="kz-04", why="Подходит")],
    )
    client = FakeClient(resp)
    outcome, ids = kino.pick_big(client, "test-model", "комедия на казахском", big_catalog)
    assert outcome == "ok"
    assert ids == ["kz-04"]
    choice_prompt = [p for name, p in client.calls if name == "PickResponse"][-1]
    assert len(choice_prompt) < len(json.dumps(big_catalog, ensure_ascii=False)) * 0.2


def test_filter_failure_stops_before_choice(monkeypatch):
    client = FakeClient(None)
    monkeypatch.setattr(
        client.chat.completions, "parse", lambda **kwargs: _make_completion(refusal="отказ")
    )
    assert kino.pick(client, "test", "короткая драма", SAMPLE_FILMS) == ("refusal", [])
    rows = Path("calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1
    assert json.loads(rows[0])["outcome"] == "refusal"


def test_unknown_duration_and_year_fail_closed():
    assert not kino.matches_filters({}, kino.Filters(max_minutes=95))
    assert not kino.matches_filters({}, kino.Filters(year_from=1980))
    assert not kino.matches_filters({}, kino.Filters(year_to=2024))


def test_filter_vocabulary_and_logged_selection():
    result = kino.PickResponse(
        status="ok", reason="", picks=[kino.PickItem(film_id="kz-02", why="Приключения")]
    )
    client = FakeClient(result)
    kino.pick(client, "test", "фильм", SAMPLE_FILMS)
    assert "приключения" in client.calls[0][1]
    rows = Path("calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(rows[-1])["shown_ids"] == ["kz-02"]


def test_empty_selection_logs_one_actual_call():
    client = FakeClient(None, filter_result=kino.Filters(year_from=2200))
    assert kino.pick(client, "test", "2200", SAMPLE_FILMS) == ("no_match", [])
    rows = Path("calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1
    assert json.loads(rows[0])["step"] == "filters"


def test_consistent_expectations():
    for item in kino.load_catalog(Path(kino.__file__).with_name("queries.json")):
        expect = item["expect"]
        assert not set(expect.get("must", [])) & set(expect.get("forbid", []))


def test_display_uses_catalog_evidence(capsys):
    result = kino.PickResponse(
        status="ok",
        reason="",
        picks=[kino.PickItem(film_id="kz-02", why="Приключения от режиссёра Выдумкина, 2100 год.")],
    )
    kino.pick(FakeClient(result), "test", "приключения", SAMPLE_FILMS)
    text = capsys.readouterr().out
    assert "Выдумкина" not in text and "2100" not in text
    assert "приключения" in text.lower()


def test_filters_accept_null():
    assert kino.Filters.model_validate({}).model_dump() == {
        "max_minutes": None,
        "year_from": None,
        "year_to": None,
        "languages": None,
        "exclude_genres": None,
        "must_genres": None,
    }


def test_unknown_explicit_title_cannot_be_substituted():
    client = FakeClient(
        kino.PickResponse(
            status="ok", reason="", picks=[kino.PickItem(film_id="kz-02", why="Приключения")]
        )
    )
    assert kino.pick(client, "test", "Покажи фильм «Выдуманное продолжение»", SAMPLE_FILMS) == (
        "no_match",
        [],
    )
    assert len(client.calls) == 1


def test_period_of_plot_is_not_release_year():
    response = kino.PickResponse(
        status="ok", reason="", picks=[kino.PickItem(film_id="kz-01", why="криминал")]
    )
    client = FakeClient(response, kino.Filters(year_from=1990, year_to=1999))
    assert kino.pick(client, "test", "Драма про жизнь в 90-х", SAMPLE_FILMS) == ("ok", ["kz-01"])
    assert kino.pick(client, "test", "Драма 90-х годов", SAMPLE_FILMS) == ("no_match", [])


def test_comparison_does_not_repeat_reference():
    films = SAMPLE_FILMS + [dict(SAMPLE_FILMS[1], id="a", title="Другой фильм")]
    result = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id="kz-02", why="драма"),
            kino.PickItem(film_id="a", why="приключения"),
        ],
    )
    client = FakeClient(result)
    assert kino.pick(client, "test", "Кино как «Шал»", films) == ("ok", ["a"])
    prompt = client.calls[-1][1]
    reference = json.loads(prompt.split("<образец>")[-1].split("</образец>")[0])
    assert reference["title"] == "Шал"
    assert reference["description"] == SAMPLE_FILMS[1]["description"]
    assert "id" not in reference


def test_clarify_is_not_no_match():
    from check import evaluate_expect

    assert not evaluate_expect("no_match", [], {"clarify": True})
    assert evaluate_expect("clarify", [], {"clarify": True})


def test_similar_titles_prioritize_shared_genres():
    films = [
        {"id": 1, "title": "Солнце", "genres": ["фантастика", "драма"]},
        {"id": 2, "title": "Солнечные каникулы", "genres": ["комедия"]},
        {"id": 3, "title": "Дождь", "genres": ["драма", "фантастика"]},
    ]
    assert kino.candidates("Похожее на Солнце, но не про пляж", films, k=1) == [3]


def test_collect_calls_isolated():
    with kino.collect_calls() as outer:
        kino.log_call("fake", "first", "ok", 0)
        with kino.collect_calls() as inner:
            kino.log_call("fake", "second", "invalid", 0)
    kino.log_call("fake", "third", "ok", 0)
    assert [row["request"] for row in outer] == ["first"]
    assert [row["request"] for row in inner] == ["second"]


def test_expect_requires_valid_picks():
    from check import evaluate_expect

    assert not evaluate_expect("ok", [], {})
    assert not evaluate_expect("ok", ["1", "2"], {"must": [1], "forbid": [2]})
    assert evaluate_expect("ok", ["1"], {"must": [1], "forbid": [2]})


def test_single_pick_prioritizes_requested_language_without_mutating_catalog(capsys):
    films = [dict(SAMPLE_FILMS[1], id=i, languages=["русский", "казахский"]) for i in ("a", "b")]
    response = kino.PickResponse(
        status="ok",
        reason="",
        picks=[kino.PickItem(film_id=i, why="Драма на казахском языке") for i in ("a", "b")],
    )
    client = FakeClient(response, kino.Filters(languages=["казахский"]))
    assert kino.pick(client, "test", "драма на казахском", films, single=True) == ("ok", ["a"])
    assert "Языки: казахский, русский" in capsys.readouterr().out
    assert films[0]["languages"] == ["русский", "казахский"]
