"""Прогон набора запросов из queries.json и оценка качества работы «Киноманьяка».

Запуск:
    uv run check.py
    uv run check.py --model gemini-3.1-flash-lite --runs 3 --delay 3
    uv run check.py --big
"""

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

from kino import load_catalog, make_client, pick, pick_big

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

JOURNAL = Path("calls.jsonl")


def read_journal_len():
    if not JOURNAL.exists():
        return 0
    return len([x for x in JOURNAL.read_text(encoding="utf-8").splitlines() if x.strip()])


def read_journal_rows(start_idx):
    if not JOURNAL.exists():
        return []
    lines = [x for x in JOURNAL.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [json.loads(line) for line in lines[start_idx:]]


def evaluate_expect(outcome, ids, expect):
    str_ids = [str(i) for i in ids]
    if expect.get("clarify"):
        return outcome == "clarify"
    if expect.get("no_match"):
        return outcome == "no_match"
    if outcome != "ok":
        return False
    must = [str(i) for i in expect.get("must", [])]
    forbid = [str(i) for i in expect.get("forbid", [])]
    if must and not any(i in must for i in str_ids):
        return False
    if forbid and any(i in forbid for i in str_ids):
        return False
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="переопределить имя модели из .env")
    parser.add_argument("--runs", type=int, default=1, help="сколько раз прогнать набор")
    parser.add_argument("--delay", type=float, default=3.0, help="пауза между запросами, сек")
    parser.add_argument("--big", action="store_true", help="использовать films_big.json и pick_big")
    parser.add_argument("--local", action="store_true", help="использовать локальную Ollama")
    parser.add_argument("--report", type=Path, help="сохранить подробные результаты в JSON")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("Нужен хотя бы один прогон")

    films = load_catalog("films_big.json" if args.big else "films.json")
    queries = json.loads(Path("queries.json").read_text(encoding="utf-8"))
    client, default_model = make_client(local=args.local)
    model = args.model or default_model
    runner = pick_big if args.big else pick

    results = []
    stable = {q["query"] for q in queries if q.get("expect")}
    for run_idx in range(1, args.runs + 1):
        outcomes = Counter()
        rejected_total = 0
        violations = 0
        expected_total = 0
        expected_passed = 0

        print(f"=== Прогон {run_idx}/{args.runs} | Модель: {model} | Каталог: {len(films)} ===")
        for idx, item in enumerate(queries, 1):
            query = item["query"]
            expect = item.get("expect")
            before = read_journal_len()
            print(f"[{idx}/{len(queries)}] Запрос: {query}")
            start = time.perf_counter()
            outcome, ids = runner(client, model, query, films)
            elapsed = time.perf_counter() - start
            new_rows = read_journal_rows(before)
            outcomes[outcome] += 1
            rejected_total += sum(len(r.get("rejected") or []) for r in new_rows)

            if expect:
                expected_total += 1
                passed = evaluate_expect(outcome, ids, expect)
                if passed:
                    expected_passed += 1
                else:
                    stable.discard(query)
                forbidden = set(map(str, expect.get("forbid", [])))
                violations += int(bool(forbidden.intersection(map(str, ids))))
                results.append({
                    "run": run_idx, "query": query, "outcome": outcome,
                    "ids": ids, "passed": passed, "seconds": round(elapsed, 2),
                    "tokens": sum((r.get("usage") or {}).get("total_tokens", 0) for r in new_rows),
                    "usd": sum(r.get("usd", 0) for r in new_rows),
                    "rejected": [i for r in new_rows for i in r.get("rejected", [])],
                })
                mark = "OK" if passed else "FAIL"
                print(f"   -> Ожидание ({expect}): {mark} (outcome={outcome}, ids={ids})")
            else:
                print(f"   -> Результат: outcome={outcome}, ids={ids}")
            print()
            if idx < len(queries) and args.delay > 0:
                time.sleep(args.delay)

        print("=" * 50)
        print(f"Модель: {model} (прогон {run_idx}/{args.runs})")
        print(f"Исходы: {dict(outcomes)}")
        print(f"Чужих id поймано: {rejected_total}")
        print(f"Запросов с запрещёнными фильмами: {violations}")
        if expected_total:
            print(f"Пройдено: {expected_passed}/{expected_total} ({expected_passed/expected_total:.1%})")
            print(f"Пройдены во всех {run_idx} прогонах: {len(stable)}/{expected_total}")
        if args.report:
            report = {"model": model, "catalog_size": len(films), "runs": run_idx,
                      "passed_all": sorted(stable), "results": results}
            temporary = args.report.with_suffix(args.report.suffix + ".tmp")
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(args.report)


if __name__ == "__main__":
    main()
