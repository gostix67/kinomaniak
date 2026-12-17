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
