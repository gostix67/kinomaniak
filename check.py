"""Прогон набора запросов из queries.json и оценка качества работы «Киноманьяка».

Запуск:
    uv run check.py
"""

import json
import sys
import time
from collections import Counter
from pathlib import Path

from kino import load_catalog, make_client, pick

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
    films = load_catalog()
    queries = json.loads(Path("queries.json").read_text(encoding="utf-8"))
    client, model = make_client()

    outcomes = Counter()
    rejected_total = 0
    expected_total = 0
    expected_passed = 0

    print(f"Модель: {model}")
    print(f"Запросов в наборе: {len(queries)}\n")

    for idx, item in enumerate(queries, 1):
        query = item["query"]
        expect = item.get("expect")
        before = read_journal_len()
        print(f"[{idx}/{len(queries)}] Запрос: {query}")
        outcome, ids = pick(client, model, query, films)
        new_rows = read_journal_rows(before)
        outcomes[outcome] += 1
        rejected_total += sum(len(r.get("rejected") or []) for r in new_rows)

        if expect:
            expected_total += 1
            passed = evaluate_expect(outcome, ids, expect)
            if passed:
                expected_passed += 1
            mark = "OK" if passed else "FAIL"
            print(f"   -> Ожидание ({expect}): {mark} (outcome={outcome}, ids={ids})")
        else:
            print(f"   -> Результат: outcome={outcome}, ids={ids}")
        print()
        if idx < len(queries):
            time.sleep(5)

    print("=" * 50)
    print(f"Модель: {model}")
    print(f"Исходы: {dict(outcomes)}")
    print(f"Чужих id поймано: {rejected_total}")
    print(f"Пройдено: {expected_passed} из {expected_total} запросов с ожиданием")


if __name__ == "__main__":
    main()
