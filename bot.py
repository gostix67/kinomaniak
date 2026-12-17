"""Telegram-интерфейс к локальному подбору фильмов."""
import io
import json
import os
import re
import time
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv
from openai import OpenAI

from kino import DEFAULT_BASE_URL, DEFAULT_MODEL, load_catalog, pick


@dataclass
class Conversation:
    query: str = ""
    pending: bool = False
    excluded: set = field(default_factory=set)

    def answer(self, text, films, recommend):
        text = text.strip()
        command = text.casefold()
        if command in {"/start", "/reset"}:
            self.query = ""
            self.pending = False
            self.excluded.clear()
            return "Какой фильм ищете? Укажите жанр, язык или сколько есть времени."
        if command.rstrip("?! .") in {"что посмотреть", "посоветуй фильм", "посоветуй кино", "кино", "фильм"}:
            self.query = text
            self.pending = True
            return "Какой жанр?"
        watched = re.fullmatch(r"уже смотрел[аи]?\s+(.+)", text, re.I)
        if watched:
            title = watched[1].strip(' «»"').casefold()
            ids = [f["id"] for f in films if f["title"].casefold() == title]
            if not ids:
                return "Такого названия в каталоге нет. Как оно написано в карточке?"
            self.excluded.update(ids)
            return "Запомнил. Напишите «ещё» для следующей подборки."
        if command in {"ещё", "еще"}:
            if not self.query:
                return "Какие фильмы вам интересны?"
        elif self.pending:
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


def main():
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Добавьте TELEGRAM_BOT_TOKEN в файл .env.")
    films = load_catalog()
    client = OpenAI(base_url=DEFAULT_BASE_URL, api_key="ollama", timeout=180)
    chats = {}

    def recommend(query, catalog):
        output = io.StringIO()
        with redirect_stdout(output):
            outcome, ids = pick(client, DEFAULT_MODEL, query, catalog)
        return outcome, ids, output.getvalue().strip()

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
            updates = telegram("getUpdates", {"offset": offset, "timeout": 30,
                                              "allowed_updates": ["message"]})
            for update in updates:
                message = update.get("message", {})
                if message.get("text") and message["chat"]["type"] == "private":
                    chat_id = message["chat"]["id"]
                    conversation = chats.setdefault(chat_id, Conversation())
                    # Применяем изменения после успешной отправки ответа.
                    draft = Conversation(conversation.query, conversation.pending,
                                         conversation.excluded.copy())
                    reply = draft.answer(message["text"], films, recommend)
                    telegram("sendMessage", {"chat_id": chat_id, "text": reply[:4000]})
                    chats[chat_id] = draft
                offset = update["update_id"] + 1
        except HTTPError as exc:
            if exc.code in (401, 404, 409):
                raise SystemExit(f"Telegram вернул HTTP {exc.code}. Проверьте токен и другие запуски бота.") from None
            if exc.code == 403 and exc.geturl().endswith("/sendMessage"):
                offset = update["update_id"] + 1
            else:
                time.sleep(5)
        except (URLError, TimeoutError):
            time.sleep(5)


if __name__ == "__main__":
    main()
