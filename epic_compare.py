"""Парное сравнение большого каталога и поиска по 30 кандидатам."""

import argparse
import json
import os
import time
from pathlib import Path

from benchmark import EPIC_QUERIES
from check import evaluate_expect
from kino import candidates, collect_calls, load_catalog, make_client, pick, pick_big

RETRYABLE = {"error_429", "error_503", "no_connection"}


def measure(outcome, ids, expect, rows):
    usages = [r.get("usage") or {} for r in rows]
    return {
        "outcome": outcome,
        "ids": ids,
        "passed": evaluate_expect(outcome, ids, expect),
        "input": sum(u.get("prompt_tokens") or 0 for u in usages),
        "output": sum(u.get("completion_tokens") or 0 for u in usages),
        "seconds": round(sum(r["seconds"] for r in rows), 2),
        "usd": round(sum(r.get("usd", 0) for r in rows), 6),
    }


def main():
    films = load_catalog("films_big.json")
    expectations = {q["query"]: q["expect"] for q in load_catalog("queries.json")}
    must = {q: set(e["must"]) for q, e in expectations.items() if e.get("must")}
    hits = sum(bool(set(candidates(q, films)) & ids) for q, ids in must.items())
    print(f"Отбор: {hits}/{len(must)}", flush=True)
    client, model = make_client()
    if client.base_url.host != "generativelanguage.googleapis.com":
        raise SystemExit("Для сравнения настройте Gemini в .env с достаточным контекстом.")
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("epic_run"))
    args = parser.parse_args()
    folder = args.output
    folder.mkdir(exist_ok=True)
    path = folder / "report.json"
    journal = folder / "calls.jsonl"
    if journal.resolve() == Path("calls.jsonl").resolve():
        raise SystemExit("Выберите отдельную папку для журнала сравнения.")
    os.environ["KINO_JOURNAL"] = str(journal)
    results = []
    report = {
        "model": model,
        "films": len(films),
        "hits": hits,
        "total": len(must),
        "results": results,
    }
    if path.exists():
        previous = json.loads(path.read_text(encoding="utf-8"))
        if any(previous[key] != report[key] for key in ("model", "films", "hits", "total")):
            raise SystemExit("Изменилась конфигурация. Выберите другую папку --output.")
        results.extend(previous["results"])
    for index, query in enumerate(EPIC_QUERIES):
        if index == len(results):
            results.append({"query": query, "expect": expectations[query]})
        item = results[index]
        if item["query"] != query or item["expect"] != expectations[query]:
            raise SystemExit("Изменились запросы. Выберите другую папку --output.")
        for mode in ("full", "shortlist"):
            for attempt in range(3):
                if mode in item:
                    last = item[mode]["outcome"]
                    if last not in RETRYABLE:
                        break
                    if attempt:
                        time.sleep(65)
                    item.setdefault("retries", []).append({"mode": mode, **item[mode]})
                with collect_calls() as rows:
                    if mode == "full":
                        outcome, ids = pick(client, model, query, films, use_filters=False)
                    else:
                        outcome, ids = pick_big(client, model, query, films)
                item[mode] = measure(outcome, ids, item["expect"], rows)
                temporary = path.with_suffix(".tmp")
                temporary.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                temporary.replace(path)
                print(mode, item[mode], flush=True)
                if outcome not in RETRYABLE:
                    break
            if (
                item[mode]["outcome"].startswith("error_")
                or item[mode]["outcome"] == "no_connection"
            ):
                raise SystemExit("Повторите запуск позже для продолжения.")


if __name__ == "__main__":
    main()
