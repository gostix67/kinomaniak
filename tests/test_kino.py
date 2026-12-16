"""Модульные тесты для kino.py с заглушкой вместо OpenAI API."""

import json
import types

import openai
import pytest

try:
    import httpx2 as httpx
except ImportError:
    import httpx

import kino

FAKE_REQUEST = httpx.Request("POST", "http://127.0.0.1:9/v1/chat/completions")

SAMPLE_FILMS = [
    {
        "id": "f-001",
        "title": "Прибытие",
        "year": 2016,
        "minutes": 116,
        "genres": ["фантастика", "драма"],
        "countries": ["США"],
        "languages": ["английский"],
        "description": "Лингвист пытается понять язык пришельцев.",
    },
    {
        "id": "f-002",
        "title": "Шал",
        "year": 2012,
        "minutes": 102,
        "genres": ["драма", "приключения"],
        "countries": ["Казахстан"],
        "languages": ["казахский", "русский"],
        "description": "Старый чабан спасает отару в зимней степи.",
    },
    {
        "id": "f-003",
        "title": "Бизнес по-казахски",
        "year": 2016,
        "minutes": 90,
        "genres": ["комедия"],
        "countries": ["Казахстан"],
        "languages": ["казахский", "русский"],
        "description": "Владелец гостиницы зовёт на работу родственников.",
    },
    {
        "id": "f-004",
        "title": "Томирис",
        "year": 2019,
        "minutes": 156,
        "genres": ["исторический", "драма"],
        "countries": ["Казахстан"],
        "languages": ["казахский", "русский"],
        "description": "История легендарной царицы степи.",
    },
]


class FakeUsage:
    def model_dump(self):
        return {"prompt_tokens": 200, "completion_tokens": 50, "total_tokens": 250}


def make_completion(parsed=None, refusal=None):
    message = types.SimpleNamespace(parsed=parsed, refusal=refusal)
    choice = types.SimpleNamespace(message=message)
    return types.SimpleNamespace(id="chatcmpl-test", choices=[choice], usage=FakeUsage())


class FakeClient:
    def __init__(self, result=None, error=None):
        self._result = result
        self._error = error
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(parse=self._parse)
        )

    def _parse(self, **_kwargs):
        if self._error is not None:
            raise self._error
        return self._result


def read_journal(tmp_path):
    lines = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_valid_pick_prints_catalog_data(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parsed = kino.PickResponse(
        status="ok",
        reason="",
        picks=[kino.PickItem(film_id="f-002", why="Сильная драма о степи.")],
    )
    client = FakeClient(result=make_completion(parsed=parsed))

    outcome, ids = kino.pick(client, "test-model", "казахская драма", SAMPLE_FILMS)
    out = capsys.readouterr().out

    assert outcome == "ok"
    assert ids == ["f-002"]
    assert "Шал" in out
    assert "2012" in out
    assert "Старый чабан" in out
    rows = read_journal(tmp_path)
    assert len(rows) == 1
    assert rows[0]["outcome"] == "ok"
    assert rows[0]["model"] == "test-model"


def test_alien_id_returns_invalid_and_logs_rejected(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parsed = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id="f-001", why="Подходит"),
            kino.PickItem(film_id="f-999", why="Выдуманный фильм"),
        ],
    )
    client = FakeClient(result=make_completion(parsed=parsed))

    outcome, ids = kino.pick(client, "test-model", "фантастика", SAMPLE_FILMS)
    out = capsys.readouterr().out

    assert outcome == "invalid"
    assert ids == []
    assert "Прибытие" not in out
    rows = read_journal(tmp_path)
    assert rows[-1]["outcome"] == "invalid"
    assert rows[-1]["rejected"] == ["f-999"]


def test_duplicate_id_is_deduplicated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parsed = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id="f-003", why="Комедия"),
            kino.PickItem(film_id="f-003", why="Повтор"),
        ],
    )
    client = FakeClient(result=make_completion(parsed=parsed))

    outcome, ids = kino.pick(client, "test-model", "комедия", SAMPLE_FILMS)

    assert outcome == "ok"
    assert ids == ["f-003"]


def test_more_than_three_picks_capped_to_three(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parsed = kino.PickResponse(
        status="ok",
        reason="",
        picks=[
            kino.PickItem(film_id=f["id"], why="Подходит") for f in SAMPLE_FILMS
        ],
    )
    client = FakeClient(result=make_completion(parsed=parsed))

    outcome, ids = kino.pick(client, "test-model", "любой фильм", SAMPLE_FILMS)

    assert outcome == "ok"
    assert len(ids) == 3
    assert ids == ["f-001", "f-002", "f-003"]


def test_no_match(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parsed = kino.PickResponse(
        status="no_match",
        reason="Фильмов 2031 года нет в каталоге.",
        picks=[],
    )
    client = FakeClient(result=make_completion(parsed=parsed))

    outcome, ids = kino.pick(client, "test-model", "фильм 2031 года", SAMPLE_FILMS)

    assert outcome == "no_match"
    assert ids == []
    rows = read_journal(tmp_path)
    assert rows[-1]["outcome"] == "no_match"


def test_refusal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = FakeClient(result=make_completion(parsed=None, refusal="Не могу помочь."))

    outcome, ids = kino.pick(client, "test-model", "что угодно", SAMPLE_FILMS)

    assert outcome == "refusal"
    assert ids == []
    assert read_journal(tmp_path)[-1]["outcome"] == "refusal"


def test_connection_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    err = openai.APIConnectionError(request=FAKE_REQUEST)
    client = FakeClient(error=err)

    outcome, ids = kino.pick(client, "test-model", "комедия", SAMPLE_FILMS)

    assert outcome == "no_connection"
    assert ids == []
    assert read_journal(tmp_path)[-1]["outcome"] == "no_connection"


def test_api_status_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    resp = httpx.Response(503, request=FAKE_REQUEST)
    err = openai.APIStatusError("Error code: 503", response=resp, body=None)
    client = FakeClient(error=err)

    outcome, ids = kino.pick(client, "test-model", "комедия", SAMPLE_FILMS)

    assert outcome == "error_503"
    assert ids == []
    assert read_journal(tmp_path)[-1]["outcome"] == "error_503"
