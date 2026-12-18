from bot import Conversation


def test_followup_more_exclusion_and_reset():
    films = [
        {"id": "1", "title": "Первый"},
        {"id": "2", "title": "Второй"},
        {"id": "3", "title": "Третий"},
    ]
    calls = []

    def recommend(query, catalog):
        ids = [f["id"] for f in catalog]
        calls.append((query, ids))
        if query == "Кино":
            return "clarify", [], "Какой жанр?"
        return "ok", ids[:1], catalog[0]["title"]

    chat = Conversation()
    assert chat.answer("Кино", films, recommend) == "Какой жанр?"
    assert chat.answer("комедия", films, recommend) == "Первый"
    assert "Кино" in calls[-1][0] and "комедия" in calls[-1][0]
    chat.answer("уже смотрел «Второй»", films, recommend)
    assert chat.answer("ещё", films, recommend) == "Третий"
    assert calls[-1][1] == ["3"]
    chat.answer("/reset", films, recommend)
    assert chat.answer("комедия", films, recommend) == "Первый"


def test_vague_request_asks_one_question_before_model():
    chat = Conversation()
    assert chat.answer("Что посмотреть?", [], None).count("?") == 1
    assert chat.pending


def test_state_is_private_and_reset_is_local():
    films = [{"id": 1, "title": "Брат"}, {"id": 2, "title": "Шал"}]

    def recommend(query, catalog):
        first = catalog[0]
        return "ok", [first["id"]], first["title"]

    left, right = Conversation(), Conversation()
    left.answer("Уже смотрела Брат", films, recommend)
    assert left.answer("драма", films, recommend) == "Шал"
    assert right.answer("драма", films, recommend) == "Брат"
    left.answer("/reset", films, recommend)
    assert right.answer("/more", films, recommend) == "Шал"
    assert left.answer("драма", films, recommend) == "Брат"


def test_telegram_retry_does_not_consume_recommendation():
    import pytest

    from bot import handle_message

    chats = {}
    message = {"chat": {"type": "private", "id": 7}, "text": "комедия"}

    def recommend(query, catalog):
        return "ok", [1], "Показан первый фильм"

    def fail(method, payload):
        raise TimeoutError()

    with pytest.raises(TimeoutError):
        handle_message(message, chats, [{"id": 1}], recommend, fail)
    assert 7 not in chats
