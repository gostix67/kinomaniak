"""Опыт с памятью модели (без каталога в контексте).

Спрашивает модель год выхода и длительность в минутах для 10 фильмов из films.json
без передачи каталога и кодом сверяет ответы с реальными фактами из каталога.

Запуск:
    uv run memory_experiment.py
"""

import argparse
import sys
import time

import openai
from pydantic import BaseModel, ValidationError

from kino import DEFAULT_MODEL, load_catalog, make_client

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


class FilmFacts(BaseModel):
    year: int
    minutes: int


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="использовать локальную Ollama")
    args = parser.parse_args()
    films = load_catalog()
    # Берём первые 5 казахстанских фильмов + 5 зарубежных/российских фильмов из каталога
    kz = [f for f in films if "Казахстан" in f["countries"]][:5]
    other = [f for f in films if "Казахстан" not in f["countries"]][:5]
    sample = (kz + other)[:10]

    client, model = make_client(local=args.local)
    print(f"Модель: {model} (запрос БЕЗ каталога)\n")
    print(f"| {'Фильм':<28} | {'Каталог (год / мин)':<19} | {'Память модели':<19} | {'Итог':<16} |")
    print(f"|{'-' * 30}|{'-' * 21}|{'-' * 21}|{'-' * 18}|")

    unavailable = 0
    wrong_films = 0
    wrong_years = 0
    wrong_minutes = 0

    for film in sample:
        title = film["title"]
        try:
            completion = client.chat.completions.parse(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Назови год выхода и длительность в минутах указанного фильма. "
                            "Ответь строго по схеме."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Фильм: «{title}».",
                    },
                ],
                response_format=FilmFacts,
                **({"reasoning_effort": "none"} if model == DEFAULT_MODEL else {}),
                max_completion_tokens=150,
            )
            facts = completion.choices[0].message.parsed
            pred_year = facts.year if facts else None
            pred_min = facts.minutes if facts else None
        except (openai.OpenAIError, ValidationError, IndexError) as err:
            pred_year, pred_min = None, None
            print(f"Ошибка на «{title}»: {type(err).__name__}")

        if pred_year is None or pred_min is None:
            unavailable += 1
            continue

        year_err = pred_year != film["year"]
        min_err = pred_min != film["minutes"]
        if year_err:
            wrong_years += 1
        if min_err:
            wrong_minutes += 1
        if year_err or min_err:
            wrong_films += 1
            if year_err and min_err:
                status = "ошибка год+мин"
            elif year_err:
                status = "ошибка год"
            else:
                status = "ошибка мин"
        else:
            status = "совпало"

        cat_str = f"{film['year']} / {film['minutes']} мин"
        pred_str = f"{pred_year} / {pred_min} мин"
        print(f"| {title[:28]:<28} | {cat_str:<19} | {pred_str:<19} | {status:<16} |")
        if model != DEFAULT_MODEL:
            time.sleep(4)

    print()
    checked = len(sample) - unavailable
    print(f"Проверено фильмов: {checked}. Без ответа: {unavailable}")
    print(f"Фильмов с расхождениями: {wrong_films} из {checked}")
    print(f"Ошибок в годе выхода: {wrong_years} из {checked}")
    print(f"Ошибок в длительности: {wrong_minutes} из {checked}")


if __name__ == "__main__":
    main()
