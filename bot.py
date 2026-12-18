"""Telegram-интерфейс к локальному подбору фильмов."""

import io
import json
import os
import re
import time
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from kino import load_catalog, make_client, pick


def bot_catalog():
    """Объединяет основной и казахстанский каталоги без повторных карточек."""
    films = load_catalog() + load_catalog("films_kz.json")
    return list({film["id"]: film for film in films}.values())


@dataclass
class Conversation:
    query: str = ""
    pending: bool = False
    excluded: set = field(default_factory=set)

    def answer(self, text, films, recommend):
        text = text.strip()
        command = text.casefold()
        if command == "/help":
            return (
                "Укажите жанр, язык или время. Например, «комедия на казахском до двух часов». "
                "Напишите «ещё» для новой подборки или «уже смотрел Брат», чтобы исключить фильм. "
                "Команда /reset сбрасывает разговор."
            )
        if command in {"/start", "/reset"}:
            self.query = ""
            self.pending = False
            self.excluded.clear()
            return "Какой фильм ищете? Укажите жанр, язык или сколько есть времени."
        if command.rstrip("?! .") in {
            "что посмотреть",
            "посоветуй фильм",
            "посоветуй кино",
            "кино",
            "фильм",
        }:
            self.query = ""
            self.pending = True
            return "Какой жанр?"
        watched = re.fullmatch(r"уже смотрел[аи]?\s+(.+)", text, re.IGNORECASE)
        if watched:
            title = watched[1].strip(' «»"').casefold()
            ids = [f["id"] for f in films if f["title"].casefold() == title]
            if not ids:
                return "Такого названия в каталоге нет. Как оно написано в карточке?"
            self.excluded.update(ids)
            name = next(f["title"] for f in films if f["id"] == ids[0])
            return f"Исключил «{name}» до /reset. Напишите «ещё» или задайте новый запрос."
        more = command.rstrip("!. ") in {"ещё", "еще", "/more"}
        if more:
            if not self.query or self.pending:
                return "Какие фильмы вам интересны?"
        elif self.pending and self.query:
            self.query += "\n" + text
        else:
            self.query = text
        available = [f for f in films if f["id"] not in self.excluded]
        if not available:
            return "Вы просмотрели весь каталог. Начать заново можно командой /reset."
        outcome, ids, reply = recommend(self.query, available)
        self.pending = outcome == "clarify"
        if outcome == "ok":
            self.excluded.update(ids)
            return reply
        if outcome == "no_match" and more:
            return (
                "Новых фильмов по этому запросу не нашлось. Измените условия, например жанр или язык. "
                "Просмотренные фильмы останутся скрыты до /reset."
            )
        return reply


def handle_message(message, chats, films, recommend, telegram):
    if not message.get("text") or message["chat"]["type"] != "private":
        return
    chat_id = message["chat"]["id"]
    conversation = chats.get(chat_id, Conversation())
    # Новые исключения вступают в силу после успешной доставки.
    draft = Conversation(conversation.query, conversation.pending, conversation.excluded.copy())
    reply = draft.answer(message["text"], films, recommend)
    telegram("sendMessage", {"chat_id": chat_id, "text": reply[:4000]})
    chats[chat_id] = draft


def main():
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Добавьте TELEGRAM_BOT_TOKEN в файл .env.")
    films = bot_catalog()
    os.environ["KINO_JOURNAL"] = "bot_calls.jsonl"
    client, model = make_client(local=True)
    chats = {}

    def recommend(query, catalog):
        output = io.StringIO()
        with redirect_stdout(output):
            outcome, ids = pick(client, model, query, catalog, single=True)
        reply = output.getvalue().strip()
        if outcome == "ok":
            reply += "\n\nЕщё один вариант? Нажмите /more."
        return outcome, ids, reply

    def telegram(method, payload):
        request = Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=45) as response:
            return json.load(response)["result"]

    offset = 0
    while True:
        try:
            updates = telegram(
                "getUpdates", {"offset": offset, "timeout": 30, "allowed_updates": ["message"]}
            )
            for update in updates:
                try:
                    handle_message(update.get("message", {}), chats, films, recommend, telegram)
                except HTTPError as exc:
                    if exc.code != 403:
                        raise
                offset = update["update_id"] + 1
        except HTTPError as exc:
            if exc.code in (401, 404, 409):
                raise SystemExit(
                    f"Telegram вернул HTTP {exc.code}. Проверьте токен и другие запуски бота."
                ) from None
            time.sleep(5)
        except (OSError, HTTPException, json.JSONDecodeError):
            time.sleep(5)


if __name__ == "__main__":
    main()
