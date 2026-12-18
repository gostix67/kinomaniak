"""Журнал вызовов из calls.jsonl: исход, шаг, токены, секунды и цена.

uv run show.py        последние 10 вызовов и итог по всему журналу
uv run show.py all    все вызовы
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

JOURNAL = Path("calls.jsonl")
LAST = 10


def reasoning(usage):
    details = usage.get("completion_tokens_details") or {}
    return details.get("reasoning_tokens") or 0


def table(rows):
    print(
        f"{'время':8}  {'модель':16}  {'шаг':7}  {'исход':12}  {'вход':>6}  {'выход':>5}  "
        f"{'сек':>5}  {'$':>8}"
    )
    for row in rows:
        usage = row.get("usage") or {}
        print(
            f"{row.get('time', ''):8}  {str(row.get('model', ''))[:16]:16}  "
            f"{str(row.get('step', 'choice'))[:7]:7}  "
            f"{str(row.get('outcome', ''))[:12]:12}  "
            f"{usage.get('prompt_tokens', 0):>6}  "
            f"{usage.get('completion_tokens', 0):>5}  "
            f"{row.get('seconds', 0):>5}  "
            f"{row.get('usd', 0):>8.5f}"
        )


def final_rows(rows):
    """Успешная фильтрация продолжается выбором, остальные исходы уже итоговые."""
    for row in rows:
        if row.get("step") != "filters" or row["outcome"] != "ok":
            yield row


def summary(rows):
    outcomes = Counter(row.get("outcome") for row in rows)
    usages = [row.get("usage") or {} for row in rows]
    total_in = sum(u.get("prompt_tokens", 0) for u in usages)
    total_out = sum(u.get("completion_tokens", 0) for u in usages)
    total_reasoning = sum(reasoning(u) for u in usages)
    total_rejected = sum(len(row.get("rejected") or []) for row in rows)
    usd = sum(row.get("usd", 0) for row in rows if isinstance(row.get("usd"), (int, float)))
    avg_in = round(total_in / len(rows)) if rows else 0
    avg_out = round(total_out / len(rows)) if rows else 0
    avg_sec = round(sum(row.get("seconds", 0) for row in rows) / len(rows), 1) if rows else 0.0

    print()
    print(
        f"Вызовов всего: {len(rows)} ("
        + ", ".join(f"{name} {count}" for name, count in outcomes.most_common())
        + ")"
    )
    print(f"Отклонённых чужих id: {total_rejected}")
    print(
        f"Токенов всего: вход {total_in}, выход {total_out}, из них рассуждения {total_reasoning}"
    )
    print(f"В среднем на вызов: вход {avg_in} токенов, выход {avg_out} токенов, {avg_sec} с")
    print(f"Стоимость всего журнала: ${usd:.4f}")
    if rows:
        luna_one = (avg_in * 0.10 + avg_out * 0.50) / 1_000_000
        print(
            f"Для сравнения: на облачной gpt-6-luna такой вызов стоил бы ~${luna_one:.6f} "
            f"(10 000 вызовов: ~${luna_one * 10_000:.2f})"
        )

    by_model = defaultdict(list)
    for r in rows:
        by_model[str(r.get("model", "unknown"))].append(r)

    if len(by_model) >= 1:
        print("\nПо моделям:")
        for m, mrows in sorted(by_model.items()):
            choice_rows = [r for r in mrows if r.get("step", "choice") != "filters"]
            completed = Counter(row["outcome"] for row in final_rows(mrows))
            print(f"  Итогов запросов у {m}: {completed.total()} {dict(completed)}")
            mc = Counter(r.get("outcome") for r in choice_rows)
            m_in = sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in mrows)
            m_out = sum((r.get("usage") or {}).get("completion_tokens", 0) for r in mrows)
            m_sec = (
                round(sum(r.get("seconds", 0) for r in choice_rows) / len(choice_rows), 2)
                if choice_rows
                else 0.0
            )
            print(
                f"  - {m}: всего строк {len(mrows)}, choice {len(choice_rows)} {dict(mc)}, "
                f"вход {m_in}, выход {m_out}, ср. время choice {m_sec} с"
            )


def main():
    if not JOURNAL.exists():
        print("Журнал пуст: файла calls.jsonl ещё нет")
        return
    lines = JOURNAL.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    if not rows:
        print("Журнал пуст.")
        return
    table(rows if "all" in sys.argv[1:] else rows[-LAST:])
    summary(rows)


if __name__ == "__main__":
    main()
