"""Автоматический возобновляемый прогон бенчмарков Rare (R05), Epic (E05) и Legendary (L03).

Что делает:
1. Читает calls.jsonl и считает, сколько уже есть choice-прогонов по каждой модели и каждому запросу.
2. Докатывает недостающие прогоны, чередуя модели:
   - gemini-3.5-flash-lite: до 5 прогонов набора из 30 запросов (закрывает L03 и R05)
   - gemini-3.1-flash-lite: до 3 прогонов набора из 30 запросов (закрывает R05)
   При временных 429/503 делает паузу и повторяет, при прерывании Ctrl+C продолжает с того же места.
3. Делает замер Epic на films_big.json (1000+ фильмов):
   - 2 запроса с передачей ВСЕГО большого каталога в промпт (закрывает E05)
   - те же 2 запроса + ещё 3 через pick_big (отбор 30 кандидатов без LLM)
4. Печатает готовые таблицы и обновляет benchmark_summary.json для README.md.

Запуск:
    uv run benchmark.py
"""

import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from check import evaluate_expect
from kino import load_catalog, make_client, pick, pick_big

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

JOURNAL = Path("calls.jsonl")
TARGETS = [
    ("gemini-3.5-flash-lite", 5),
    ("gemini-3.1-flash-lite", 3),
]
EPIC_QUERIES = [
    "Что посмотреть с мамой на казахском, до двух часов, но не боевик",
    "Исторический фильм про легендарную царицу саков из Казахстана",
    "Посоветуй фильм как Интерстеллар, но не про космос",
    "Қазақ тіліндегі күлкілі комедия, екі сағатқа дейін",
    "Мультфильм, который выйдет в 2031 году",
]


def load_rows():
    if not JOURNAL.exists():
        return []
    rows = []
    for line in JOURNAL.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def count_completed(rows, model, queries):
    reqs = [
        str(r.get("request", ""))
        for r in rows
        if r.get("model") == model
        and r.get("step", "choice") != "filters"
        and r.get("outcome") in ("ok", "no_match", "clarify")
    ]
    return {q["query"]: sum(q["query"] in req for req in reqs) for q in queries}


def has_whole_big_run(rows, big_films):
    whole = len(json.dumps(big_films, ensure_ascii=False))
    longest = max((len(str(r.get("request", ""))) for r in rows), default=0)
    tokens = max(
        (
            int((r.get("usage") or {}).get("prompt_tokens") or 0)
            for r in rows
            if isinstance(r.get("usage"), dict)
        ),
        default=0,
    )
    return longest >= whole * 0.5 or tokens >= whole / 8


def safe_call(fn, client, model, query, films, **kwargs):
    for attempt in range(1, 5):
        outcome, ids = fn(client, model, query, films, **kwargs)
        if outcome in ("error_429", "error_503", "error_500", "no_connection"):
            wait = 12 * attempt
            print(f"   [Пауза {wait} с после {outcome}, попытка {attempt}/4]", flush=True)
            time.sleep(wait)
            continue
        return outcome, ids
    return outcome, ids


def main():
    films = load_catalog("films.json")
    queries = json.loads(Path("queries.json").read_text(encoding="utf-8"))
    client, _ = make_client()

    rows = load_rows()
    counts = {m: count_completed(rows, m, queries) for m, _ in TARGETS}

    # Формируем очередь оставшихся (model, query_item) с чередованием моделей
    queues = {}
    for model, target_runs in TARGETS:
        todo = []
        for r_num in range(1, target_runs + 1):
            for item in queries:
                if counts[model][item["query"]] < r_num:
                    todo.append(item)
        queues[model] = todo
        print(
            f"Модель {model}: осталось выполнить {len(todo)} запросов (цель {target_runs}x{len(queries)})"
        )

    interleaved = []
    max_len = max((len(v) for v in queues.values()), default=0)
    for i in range(max_len):
        for model, _ in TARGETS:
            if i < len(queues[model]):
                interleaved.append((model, queues[model][i]))

    total_todo = len(interleaved)
    stats_runs = defaultdict(lambda: {"passed": 0, "total": 0})

    for idx, (model, item) in enumerate(interleaved, 1):
        q = item["query"]
        exp = item.get("expect") or {}
        print(f"[{idx}/{total_todo}] ({model}) {q}", flush=True)
        outcome, ids = safe_call(pick, client, model, q, films)
        passed = evaluate_expect(outcome, ids, exp)
        stats_runs[model]["total"] += 1
        if passed:
            stats_runs[model]["passed"] += 1
        mark = "OK" if passed else "FAIL"
        print(f"   -> {mark} ({outcome}, ids={ids})", flush=True)
        if idx < total_todo:
            time.sleep(2.2)

    # Epic: сравнение «весь films_big.json в промпт» vs «pick_big (30 кандидатов)»
    epic_report = {}
    big_path = Path("films_big.json")
    if big_path.exists():
        big_films = load_catalog("films_big.json")
        epic_model = TARGETS[0][0]
        rows = load_rows()
        print(
            f"\n=== Epic-эксперимент на films_big.json ({len(big_films)} фильмов) ===", flush=True
        )

        if not has_whole_big_run(rows, big_films):
            print(
                "1) Прогон со ВСЕМ большим каталогом в промпте (use_filters=False)...", flush=True
            )
            t0 = time.time()
            out_w, ids_w = safe_call(
                pick, client, epic_model, EPIC_QUERIES[0], big_films, use_filters=False
            )
            dt_w = round(time.time() - t0, 1)
            print(f"   Весь каталог: outcome={out_w}, ids={ids_w}, {dt_w} с", flush=True)
            time.sleep(4)
        else:
            print("1) Прогон со всем большим каталогом уже есть в calls.jsonl — пропускаю.")

        print("2) Прогон 5 запросов через pick_big (30 кандидатов без LLM)...", flush=True)
        big_results = []
        for q in EPIC_QUERIES:
            t0 = time.time()
            out_b, ids_b = safe_call(pick_big, client, epic_model, q, big_films)
            dt_b = round(time.time() - t0, 1)
            big_results.append({"query": q, "outcome": out_b, "ids": ids_b, "seconds": dt_b})
            print(f"   pick_big: {q[:45]}... -> {out_b} {ids_b} ({dt_b} с)", flush=True)
            time.sleep(3)
        epic_report = {"big_count": len(big_films), "pick_big_sample": big_results}

    # Итоговая сводка по всему журналу
    all_rows = load_rows()
    by_model = {}
    for model, _ in TARGETS:
        m_choice = [
            r for r in all_rows if r.get("model") == model and r.get("step", "choice") != "filters"
        ]
        m_all = [r for r in all_rows if r.get("model") == model]
        min_runs = min(
            (sum(q["query"] in str(r.get("request", "")) for r in m_choice) for q in queries),
            default=0,
        )
        avg_in = (
            round(
                sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in m_choice)
                / len(m_choice)
            )
            if m_choice
            else 0
        )
        avg_out = (
            round(
                sum((r.get("usage") or {}).get("completion_tokens", 0) for r in m_choice)
                / len(m_choice)
            )
            if m_choice
            else 0
        )
        avg_sec = (
            round(sum(r.get("seconds", 0) for r in m_choice) / len(m_choice), 2)
            if m_choice
            else 0.0
        )
        by_model[model] = {
            "total_rows": len(m_all),
            "choice_rows": len(m_choice),
            "min_runs_per_query": min_runs,
            "outcomes": dict(Counter(r.get("outcome") for r in m_choice)),
            "avg_prompt_tokens": avg_in,
            "avg_completion_tokens": avg_out,
            "avg_seconds": avg_sec,
            "session_passed": stats_runs[model]["passed"],
            "session_total": stats_runs[model]["total"],
        }

    summary_data = {
        "total_journal_rows": len(all_rows),
        "total_outcomes": dict(Counter(r.get("outcome") for r in all_rows)),
        "models": by_model,
        "epic": epic_report,
    }
    Path("benchmark_summary.json").write_text(
        json.dumps(summary_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("\n=== ГОТОВО! Итог сохранён в benchmark_summary.json ===")
    print(json.dumps(summary_data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
