"""Telegram-интерфейс к локальному подбору фильмов."""

import io
import json
import os
import re
import time
from contextlib import redirect_stdout
from copy import deepcopy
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


WATCHED = re.compile(
    r"(?:(?:я|мы)\s+)?(?:уже\s+)?(?:смотрел|видел|посмотрел)[аи]?(?:\s+уже)?(?:[,: ]+(.+))?",
    re.IGNORECASE,
)


def normalize_title(text):
    return text.strip(' «»"“”').casefold().replace("ё", "е")


@dataclass
class Conversation:
    query: str = ""
    pending: bool = False
    excluded: set = field(default_factory=set)
    last_id: str | int | None = None
    awaiting_title: bool = False

    def exclude_title(self, title, films):
        matches = [f for f in films if normalize_title(f["title"]) == normalize_title(title)]
        if not matches:
            self.awaiting_title = True
            return "Не нашёл фильм. Пришлите точное название или /cancel."
        self.awaiting_title = False
        self.excluded.update(f["id"] for f in matches)
        tip = "Напишите «ещё»." if self.query and not self.pending else "Какой фильм ищете?"
        return f"Исключил «{matches[0]['title']}» до /reset. {tip}"

    def answer(self, text, films, recommend):
        text = text.strip()
        command = " ".join(text.casefold().split()).rstrip("?! .…")
        last = next((f for f in films if f["id"] == self.last_id), None)
        if command == "/help":
            return (
                "Укажите жанр, язык или время. Например, «комедия на казахском до двух часов». "
                "«Ещё» или «уже смотрел» покажет следующий фильм. «Уже смотрел Шал» исключит его по названию. "
                "Команда /reset сбрасывает разговор."
            )
        if command in {"/start", "/reset"}:
            self.query = ""
            self.pending = False
            self.excluded.clear()
            self.last_id = None
            self.awaiting_title = False
            return "Какой фильм ищете? Укажите жанр, язык или сколько есть времени."
        if command == "/cancel":
            self.awaiting_title = False
            return "Отменил ввод названия. Можно продолжить поиск."
        if command in {
            "почему",
            "почему он",
            "почему этот фильм",
            "почему именно он",
            "почему именно эти фильмы",
        }:
            if not last:
                return "Сначала подберём фильм. Какой жанр вам интересен?"
            details = [f"Вы просили «{self.query}». Вот что указано для фильма «{last['title']}»."]
            if last.get("genres"):
                details.append("Жанры: " + ", ".join(last["genres"]))
            if last.get("languages"):
                details.append("Языки: " + ", ".join(last["languages"]))
            if last.get("minutes"):
                details.append(f"Длительность: {last['minutes']} мин")
            return "\n".join(details)
        more = command in {
            "ещё",
            "еще",
            "/more",
            "другой",
            "другой фильм",
            "давай ещё",
            "давай еще",
        }
        watched = WATCHED.fullmatch(text.rstrip("!.? …"))
        prefix = ""
        if watched:
            title = watched[1]
            if title and title.casefold() not in {"его", "это", "этот фильм"}:
                return self.exclude_title(title, films)
            if not last:
                self.awaiting_title = True
                return "Какой фильм вы уже смотрели? Пришлите название или /cancel."
            prefix = f"«{last['title']}» больше не предложу.\n\n"
            more = True
        elif self.awaiting_title and not more:
            return self.exclude_title(text, films)
        self.awaiting_title = False
        if command in {"что посмотреть", "посоветуй фильм", "посоветуй кино", "кино", "фильм"}:
            self.query = ""
            self.last_id = None
            self.pending = True
            return "Какой жанр?"
        text = re.sub(r"\bдвуч(?=\s+час)", "двух", text, flags=re.IGNORECASE)
        if more and (not self.query or self.pending):
            return "Какие фильмы вам интересны?"
        if not more:
            self.last_id = None
            self.query = f"{self.query}\n{text}" if self.pending and self.query else text
        available = [f for f in films if f["id"] not in self.excluded]
        if not available:
            return prefix + "Вы просмотрели весь каталог. Начать заново можно командой /reset."
        outcome, ids, reply = recommend(self.query, available)
        self.pending = outcome == "clarify"
        if outcome == "ok":
            self.excluded.update(ids)
            self.last_id = ids[0]
            return prefix + reply
        if outcome == "no_match" and more:
            return prefix + (
                "Новых фильмов по этому запросу не нашлось. Измените условия, например жанр или язык. "
                "Просмотренные фильмы останутся скрыты до /reset."
            )
        return prefix + reply


def handle_message(message, chats, films, recommend, telegram):
    if not message.get("text") or message["chat"]["type"] != "private":
        return
    chat_id = message["chat"]["id"]
    conversation = chats.get(chat_id, Conversation())
    # Новые исключения вступают в силу после успешной доставки.
    draft = deepcopy(conversation)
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
            reply += "\n\nДругой вариант — /more или «уже смотрел»."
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
