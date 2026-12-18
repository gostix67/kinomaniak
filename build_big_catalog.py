"""Сборка большого каталога films_big.json (1000+ фильмов) без WDQS SPARQL (уровень Epic E01).

Использует обычные MediaWiki / Wikibase REST API (без SPARQL-эндпоинта):
1. Русская Википедия (categorymembers + pageprops) -> список фильмов по годам и их Wikidata QID.
2. Wikidata wbgetentities (пачками по 50) -> точные факты (год P577, длительность P2047,
   жанры P136, страны P495, языки P364) и русские описания.

Запуск:
    uv run build_big_catalog.py
"""

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from http.client import HTTPException
from pathlib import Path

from build_catalog import (
    clean_title,
    normalize_country,
    normalize_genre,
    normalize_language,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

HEADERS = {
    "User-Agent": "KinomaniakEpicStudentProject/2.0 (https://github.com/student/kinomaniak; educational)",
    "Accept": "application/json",
}

YEARS_TO_SCAN = [
    2023,
    2022,
    2021,
    2020,
    2019,
    2018,
    2017,
    2016,
    2015,
    2014,
    2013,
    2012,
    2011,
    2010,
    2009,
    2008,
    2007,
    2006,
    2005,
    2004,
    2003,
    2002,
    2001,
    2000,
    1999,
    1998,
    1997,
]

SKIP_INSTANCE_QIDS = {
    "Q5398426",  # television series
    "Q581714",  # animated series
    "Q21191270",  # television series episode
    "Q7889",  # video game
}


def fetch_json(url: str) -> dict:
    for attempt in range(1, 5):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (OSError, ValueError, HTTPException) as exc:
            wait = 2 * attempt
            print(f"   Повтор {attempt}/4 после ошибки ({exc}), пауза {wait} с...", flush=True)
            time.sleep(wait)
    return {}


def fetch_category_pages(year: int, limit: int = 250) -> list[tuple[int, str]]:
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "format": "json",
            "list": "categorymembers",
            "cmtitle": f"Категория:Фильмы_{year}_года",
            "cmnamespace": 0,
            "cmlimit": limit,
        }
    )
    data = fetch_json(f"https://ru.wikipedia.org/w/api.php?{params}")
    members = data.get("query", {}).get("categorymembers", [])
    result = []
    for item in members:
        title = item.get("title", "")
        if not title or title.startswith("Список ") or "(значения)" in title:
            continue
        result.append((int(item["pageid"]), title))
    return result


def fetch_qids_by_pageids(page_items: list[tuple[int, str]]) -> dict[str, str]:
    """Возвращает словарь {qid: clean_ru_title} пачками по 50 pageids."""
    qid_to_title = {}
    for i in range(0, len(page_items), 50):
        batch = page_items[i : i + 50]
        ids_str = "|".join(str(pid) for pid, _ in batch)
        params = urllib.parse.urlencode(
            {
                "action": "query",
                "format": "json",
                "prop": "pageprops",
                "ppprop": "wikibase_item",
                "pageids": ids_str,
            }
        )
        data = fetch_json(f"https://ru.wikipedia.org/w/api.php?{params}")
        pages = data.get("query", {}).get("pages", {})
        for page in pages.values():
            qid = (page.get("pageprops") or {}).get("wikibase_item")
            title = clean_title(page.get("title", ""))
            if qid and title and qid not in qid_to_title:
                qid_to_title[qid] = title
        time.sleep(0.12)
    return qid_to_title


def _claim_entity_ids(claims: dict, prop: str, max_items: int = 3) -> list[str]:
    out = []
    for c in claims.get(prop, []):
        dv = c.get("mainsnak", {}).get("datavalue") or {}
        val = dv.get("value")
        if isinstance(val, dict) and val.get("id"):
            eid = val["id"]
            if eid not in out:
                out.append(eid)
                if len(out) >= max_items:
                    break
    return out


def _extract_year(claims: dict) -> int | None:
    years = []
    for c in claims.get("P577", []):
        dv = c.get("mainsnak", {}).get("datavalue") or {}
        val = dv.get("value")
        if isinstance(val, dict) and isinstance(val.get("time"), str):
            m = re.match(r"^\+?(\d{4})", val["time"])
            if m:
                y = int(m.group(1))
                if 1910 <= y <= 2026:
                    years.append(y)
    return min(years) if years else None


def _extract_minutes(claims: dict) -> int | None:
    for c in claims.get("P2047", []):
        dv = c.get("mainsnak", {}).get("datavalue") or {}
        val = dv.get("value")
        if not isinstance(val, dict) or "amount" not in val:
            continue
        try:
            amt = float(val["amount"])
        except (ValueError, TypeError):
            continue
        unit = str(val.get("unit", ""))
        if unit.endswith("Q7727") or unit == "1":
            mins = round(amt)
        elif unit.endswith("Q25235"):
            mins = round(amt * 60)
        elif unit.endswith("Q11574"):
            mins = round(amt / 60)
        else:
            continue
        if 45 <= mins <= 260:
            return mins
    return None


def fetch_wikidata_entities(qids: list[str]) -> dict[str, dict]:
    entities = {}
    for i in range(0, len(qids), 50):
        batch = qids[i : i + 50]
        params = urllib.parse.urlencode(
            {
                "action": "wbgetentities",
                "format": "json",
                "ids": "|".join(batch),
                "props": "labels|descriptions|claims",
                "languages": "ru",
            }
        )
        data = fetch_json(f"https://www.wikidata.org/w/api.php?{params}")
        entities.update(data.get("entities", {}))
        if (i // 50 + 1) % 8 == 0:
            print(
                f"   Загружено сущностей Wikidata: {min(i + 50, len(qids))}/{len(qids)}", flush=True
            )
        time.sleep(0.15)
    return entities


def fetch_labels_ru(qids: list[str]) -> dict[str, str]:
    labels = {}
    unique = list(dict.fromkeys(qids))
    for i in range(0, len(unique), 50):
        batch = unique[i : i + 50]
        params = urllib.parse.urlencode(
            {
                "action": "wbgetentities",
                "format": "json",
                "ids": "|".join(batch),
                "props": "labels",
                "languages": "ru|en",
            }
        )
        data = fetch_json(f"https://www.wikidata.org/w/api.php?{params}")
        for qid, ent in data.get("entities", {}).items():
            lbls = ent.get("labels") or {}
            ru = (lbls.get("ru") or {}).get("value")
            en = (lbls.get("en") or {}).get("value")
            if ru or en:
                labels[qid] = ru or en
        time.sleep(0.12)
    return labels


def main():
    base_films = json.loads(Path("films.json").read_text(encoding="utf-8"))
    local_films = json.loads(Path("films_kz.json").read_text(encoding="utf-8"))
    by_id = {film["id"]: film for film in base_films + local_films}
    films = list(by_id.values())
    seen_titles = {f["title"].strip().lower() for f in films}
    seen_qids = set()
    for f in films:
        src = str(f.get("source", ""))
        if "/wiki/Q" in src:
            seen_qids.add(src.rsplit("/", 1)[-1])

    target = 1080
    print(
        f"1/4 Стартуем с {len(films)} фильмов из films.json. Цель: {target}+ фильмов.", flush=True
    )

    # Собираем ~2000 страниц фильмов из категорий Русской Википедии
    page_items = []
    seen_pids = set()
    for y in YEARS_TO_SCAN:
        if len(page_items) >= 2100:
            break
        items = fetch_category_pages(y, limit=180)
        for pid, title in items:
            if pid not in seen_pids and clean_title(title).lower() not in seen_titles:
                seen_pids.add(pid)
                page_items.append((pid, title))
        time.sleep(0.12)
    print(f"2/4 Собрано страниц фильмов из Русской Википедии: {len(page_items)}", flush=True)

    qid_to_title = fetch_qids_by_pageids(page_items)
    candidate_qids = [q for q in qid_to_title if q not in seen_qids]
    print(
        f"3/4 Найдено Wikidata QID: {len(candidate_qids)}. Загружаю факты (пачками по 50)...",
        flush=True,
    )

    entities = fetch_wikidata_entities(candidate_qids)

    parsed_raw = []
    aux_qids = set()
    for qid in candidate_qids:
        ent = entities.get(qid)
        if not isinstance(ent, dict) or "missing" in ent:
            continue
        claims = ent.get("claims") or {}
        p31 = set(_claim_entity_ids(claims, "P31", 5))
        if p31 & SKIP_INSTANCE_QIDS:
            continue
        year = _extract_year(claims)
        minutes = _extract_minutes(claims)
        g_ids = _claim_entity_ids(claims, "P136", 3)
        c_ids = _claim_entity_ids(claims, "P495", 2)
        l_ids = _claim_entity_ids(claims, "P364", 2)
        if not year or not minutes or not g_ids or not c_ids or not l_ids:
            continue
        title = qid_to_title.get(qid) or ((ent.get("labels") or {}).get("ru") or {}).get(
            "value", ""
        )
        title = clean_title(title).strip()
        if not title or title.lower() in seen_titles:
            continue
        desc = ((ent.get("descriptions") or {}).get("ru") or {}).get("value", "").strip()
        seen_titles.add(title.lower())
        aux_qids.update(g_ids)
        aux_qids.update(c_ids)
        aux_qids.update(l_ids)
        parsed_raw.append((qid, title, year, minutes, g_ids, c_ids, l_ids, desc))
        if len(films) + len(parsed_raw) >= target:
            break

    print(
        f"4/4 Отобрано {len(parsed_raw)} полных фильмов. Подгружаю названия жанров/стран/языков ({len(aux_qids)})...",
        flush=True,
    )
    aux_labels = fetch_labels_ru(list(aux_qids))

    counter = 1
    for qid, title, year, minutes, g_ids, c_ids, l_ids, desc in parsed_raw:
        genres = list(
            dict.fromkeys(normalize_genre(aux_labels[x]) for x in g_ids if x in aux_labels)
        )
        countries = list(
            dict.fromkeys(normalize_country(aux_labels[x]) for x in c_ids if x in aux_labels)
        )
        languages = list(
            dict.fromkeys(normalize_language(aux_labels[x]) for x in l_ids if x in aux_labels)
        )
        if not genres or not countries or not languages:
            continue
        if desc:
            desc_clean = desc[0].upper() + desc[1:] if len(desc) > 1 else desc
            if not desc_clean.endswith("."):
                desc_clean += "."
        else:
            desc_clean = f"Фильм {year} года ({', '.join(countries)}; {', '.join(genres)})."

        while f"big-{counter:04d}" in by_id:
            counter += 1
        films.append(
            {
                "id": f"big-{counter:04d}",
                "title": title,
                "year": year,
                "minutes": minutes,
                "genres": genres,
                "countries": countries,
                "languages": languages,
                "description": desc_clean,
                "source": f"https://www.wikidata.org/wiki/{qid}",
            }
        )
        counter += 1

    if len(films) < 1000:
        raise RuntimeError(f"Собралось {len(films)} фильмов, а нужно не меньше 1000.")

    Path("films_big.json").write_text(
        json.dumps(films, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Готово! Сохранено {len(films)} фильмов в films_big.json.")


if __name__ == "__main__":
    main()
