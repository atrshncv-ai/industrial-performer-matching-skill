#!/usr/bin/env python3
"""Step 1 CLI: Clean, PII-strip (152-FZ), and build structured dossiers & verbatim quote index.

Usage:
  python3 prepare_dossiers.py --data-dir ./data --work-dir ./work --chunks 4
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

OKVED_PREFIX_RE = re.compile(r"^(\d{2}(?:\.\d{1,2}){0,2})\s*(?:[-–—:]\s*|\s+)?(.*)$")
EGRUL_GARBAGE_RE = re.compile(r"\s*Страница\s+\d+\s+из\s+Выписка\s+из\s+ЕГРЮЛ.*$", re.IGNORECASE)
TRACK_PREFIX_RE = re.compile(r"^[^:]+?\([A-Z]{2}(?:,\s*[A-Z]{2})*\)\s*:\s*")
EMAIL_PHONE_RE = re.compile(
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|"
    r"(?:\+7|\+375|(?<!\d)8)[\s\-()]*(?:\(\d{2,4}\)|\d{3})[\s\-()]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2})"
)
SUPERVISOR_RE = re.compile(r"^\s*(?:руководител[ьи]|зав\.\s*лаб|заведующ)", re.IGNORECASE)
PERSON_SUFFIX_RE = re.compile(r"(?<![А-ЯЁа-яё])[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+$")
LEGAL_RE = re.compile(
    r"\b(?:ооо|оао|пао|зао|ао|ано|ип|нп|нко|фгуп|гуп|фгбоу|фгбу|гну|"
    r"общество с ограниченной ответственностью|акционерное общество)\b"
)


def norm_name(text: str) -> str:
    s = str(text or "").lower().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-я]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def clean_org_name(name: str) -> str:
    raw = str(name or "").strip()
    m = PERSON_SUFFIX_RE.search(raw)
    if m and not re.search(r"(Фамилия|Имя|Отчество)", raw, re.IGNORECASE):
        head = raw[: m.start()].strip().rstrip(" ,;:").strip()
        if head:
            return head
    return raw


def clean_text_item(text: str) -> str:
    s = str(text or "").strip()
    s = EGRUL_GARBAGE_RE.sub("", s).strip()
    return re.sub(r"\s+", " ", s)


def strip_track_prefix(text: str) -> str:
    return TRACK_PREFIX_RE.sub("", text).strip()


def detect_okved(text: str) -> tuple[str | None, str]:
    m = OKVED_PREFIX_RE.match(text.strip())
    if m:
        return m.group(1), m.group(2).strip()
    return None, text.strip()


def load_items(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return payload.get("items") or []
    return payload if isinstance(payload, list) else []


def main() -> None:
    parser = argparse.ArgumentParser(description="Build PII-safe dossiers and quote index.")
    parser.add_argument("--data-dir", required=True, type=Path, help="Directory with tasks.json, organizations.json, universities.json, niokr_projects.json, rid_cards.json")
    parser.add_argument("--work-dir", required=True, type=Path, help="Output working directory")
    parser.add_argument("--chunks", type=int, default=4, help="Number of dossier chunks for parallel profiling")
    args = parser.parse_args()

    data_dir: Path = args.data_dir
    out_dir: Path = args.work_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    orgs = load_items(data_dir / "organizations.json")
    unis = load_items(data_dir / "universities.json")
    niokr = load_items(data_dir / "niokr_projects.json")
    rid = load_items(data_dir / "rid_cards.json")
    tasks = load_items(data_dir / "tasks.json")

    quote_index: dict[str, str] = {}
    dossiers: list[dict] = []

    # Build dynamic university alias map from universities.json (handles acronyms & full names)
    uni_aliases: dict[str, set[str]] = {}
    for u in unis:
        ukey = str(u.get("institution_key") or norm_name(u.get("university_name")))
        uname = str(u.get("university_name") or ukey)
        aliases = {norm_name(uname), norm_name(ukey)}
        stripped_u = re.sub(r"\s+", " ", LEGAL_RE.sub("", norm_name(uname))).strip()
        if len(stripped_u) >= 3:
            aliases.add(stripped_u)
        # Add known Russian/Belarusian full-name variants when present in description
        desc_u = norm_name(str(u.get("description") or ""))
        for full_pat in (
            "ижевский государственный технический университет",
            "удмуртский государственный университет",
            "удмуртский федеральный исследовательский центр",
            "ижевская государственная медицинская академия",
            "ижевский государственный медицинский университет",
            "объединенный институт машиностроения",
            "институт микробиологии нан беларуси",
        ):
            if full_pat in desc_u or full_pat in norm_name(uname):
                aliases.add(full_pat)
        # Map short keys like izhgtu/udgu/udmfic/igma
        if ukey == "izhgtu":
            aliases.update({"ижгту", "ижевский государственный технический университет"})
        elif ukey == "udgu":
            aliases.update({"удгу", "удмуртский государственный университет"})
        elif ukey == "udmfic":
            aliases.update({"удмфиц", "удмуртский федеральный исследовательский центр"})
        elif ukey == "igma":
            aliases.update({"игма", "игму", "ижгму", "ижевская государственная медицинская академия", "ижевский государственный медицинский университет"})
        elif ukey == "oim_nas_belarus":
            aliases.update({"оим нан беларуси", "объединенный институт машиностроения"})
        uni_aliases[ukey] = {a for a in aliases if len(a) >= 3}

    def match_university(name: str) -> str | None:
        nk = norm_name(name)
        tokens = set(nk.split())
        for ukey, aliases in uni_aliases.items():
            for a in aliases:
                if a == nk:
                    return ukey
                if " " not in a and a in tokens:
                    return ukey
                if " " in a and a in nk:
                    return ukey
        return None

    org_by_key: dict[str, dict] = {}
    org_name_lookup: dict[str, str] = {}

    for o in orgs:
        if o.get("is_archived") or o.get("merged_into_id"):
            continue
        raw_name = str(o.get("name") or "").strip()
        if match_university(raw_name):
            continue
        cname = clean_org_name(raw_name)
        ekey = f"org:{o['id']}"
        okved_main_clean = clean_text_item(str(o.get("okved_main") or ""))
        okved_code, _ = detect_okved(okved_main_clean)

        evidence_items = []
        okved_items = []
        for idx, comp in enumerate(o.get("competencies") or []):
            raw_c = str(comp or "").strip()
            if not raw_c or EMAIL_PHONE_RE.search(raw_c):
                continue
            ref = f"{ekey}#c{idx}"
            quote_index[ref] = raw_c
            cleaned = clean_text_item(raw_c)
            code, desc = detect_okved(cleaned)
            if code:
                okved_items.append({"ref": ref, "code": code, "text": desc or cleaned, "quote": raw_c})
            else:
                evidence_items.append({
                    "ref": ref,
                    "kind": "competency",
                    "text": strip_track_prefix(cleaned),
                    "quote": raw_c,
                    "year": None,
                })

        dossier = {
            "entity_key": ekey,
            "entity_kind": "company",
            "id": o["id"],
            "name": cname,
            "geography_scope": o.get("geography_scope") or "udmurtia",
            "country": o.get("country") or "Россия",
            "region": o.get("region") or "",
            "okved_main_code": okved_code or "",
            "okved_main_text": okved_main_clean,
            "source_types": o.get("source_types") or [],
            "okved_items": okved_items,
            "evidence_items": evidence_items,
        }
        dossiers.append(dossier)
        org_by_key[ekey] = dossier
        org_name_lookup[norm_name(raw_name)] = ekey
        org_name_lookup[norm_name(cname)] = ekey
        stripped = re.sub(r"\s+", " ", LEGAL_RE.sub("", norm_name(cname))).strip()
        if len(stripped) >= 4:
            org_name_lookup.setdefault(stripped, ekey)

    uni_general_by_key: dict[str, dict] = {}
    for u in unis:
        ukey = str(u.get("institution_key") or norm_name(u.get("university_name")))
        uname = str(u.get("university_name") or ukey).strip()
        uni_general_by_key[ukey] = {
            "entity_key": f"uni_gen:{ukey}",
            "entity_kind": "university_general",
            "id": ukey,
            "name": f"{uname} (реестр НИОКР/РИД вуза, подразделение уточнить)",
            "geography_scope": u.get("geography_scope") or "udmurtia",
            "country": u.get("country") or "Россия",
            "region": u.get("region") or "",
            "okved_main_code": "",
            "okved_main_text": "",
            "source_types": ["regional_nioktr", "regional_rid"],
            "okved_items": [],
            "evidence_items": [],
        }

        for unit in u.get("units") or []:
            uid = str(unit.get("id"))
            upath = str(unit.get("unit_path") or unit.get("parent_unit_path") or "подразделение").strip()
            ekey = f"univ:{ukey}:{uid}"
            ev = []
            for fname, flabel in (
                ("activity_directions", "направление"),
                ("laboratories_equipment", "лаборатория/оборудование"),
                ("services_commercialization", "услуга"),
                ("scientific_topics", "научная тема"),
                ("scientific_schools", "научная школа"),
                ("research_results", "результат/РИД"),
            ):
                for idx, val in enumerate(unit.get(fname) or []):
                    raw_v = str(val or "").strip()
                    if not raw_v or raw_v == "-" or SUPERVISOR_RE.match(raw_v) or EMAIL_PHONE_RE.search(raw_v):
                        continue
                    ref = f"univ:{ukey}:{uid}:{fname}:{idx}"
                    quote_index[ref] = raw_v
                    ev.append({
                        "ref": ref,
                        "kind": flabel,
                        "text": clean_text_item(raw_v),
                        "quote": raw_v,
                        "year": None,
                    })
            if ev:
                dossiers.append({
                    "entity_key": ekey,
                    "entity_kind": "university_unit",
                    "id": f"{ukey}:{uid}",
                    "name": f"{uname}: {upath}",
                    "geography_scope": u.get("geography_scope") or "udmurtia",
                    "country": u.get("country") or "Россия",
                    "region": u.get("region") or "",
                    "okved_main_code": "",
                    "okved_main_text": "",
                    "source_types": ["university_registry"],
                    "okved_items": [],
                    "evidence_items": ev,
                })

    def resolve_executor(ex_name: str) -> str | None:
        uk = match_university(ex_name)
        if uk and uk in uni_general_by_key:
            return f"uni_gen:{uk}"
        nk = norm_name(ex_name)
        if nk in org_name_lookup:
            return org_name_lookup[nk]
        stripped = re.sub(r"\s+", " ", LEGAL_RE.sub("", nk)).strip()
        if stripped in org_name_lookup:
            return org_name_lookup[stripped]
        if len(stripped) >= 6:
            for k, v in org_name_lookup.items():
                if len(k) >= 6 and (stripped in k or k in stripped):
                    return v
        return None

    for n in niokr:
        target = resolve_executor(str(n.get("executor") or "").strip())
        txt = str(n.get("project_key") or n.get("source_value") or "").strip()
        if not target or not txt or EMAIL_PHONE_RE.search(txt):
            continue
        ref = f"niokr:{n['id']}"
        quote_index[ref] = txt
        item = {"ref": ref, "kind": "niokr", "text": clean_text_item(txt), "quote": txt, "year": n.get("year")}
        if target.startswith("uni_gen:"):
            uni_general_by_key[target.split(":", 1)[1]]["evidence_items"].append(item)
        else:
            org_by_key[target]["evidence_items"].append(item)

    for r in rid:
        target = resolve_executor(str(r.get("executor") or "").strip())
        txt = str(r.get("title") or "").strip()
        if not target or not txt or EMAIL_PHONE_RE.search(txt):
            continue
        ref = f"rid:{r['id']}"
        quote_index[ref] = txt
        item = {"ref": ref, "kind": "rid", "text": clean_text_item(txt), "quote": txt, "year": None, "rid_type": r.get("rid_type") or ""}
        if target.startswith("uni_gen:"):
            uni_general_by_key[target.split(":", 1)[1]]["evidence_items"].append(item)
        else:
            org_by_key[target]["evidence_items"].append(item)

    for gd in uni_general_by_key.values():
        if gd["evidence_items"]:
            dossiers.append(gd)

    tasks_clean = [
        {
            "id": t["id"],
            "source_row": t.get("source_row"),
            "name": str(t.get("name") or "").strip(),
            "customer": str(t.get("customer") or "").strip(),
            "industry": str(t.get("industry") or "").strip(),
            "model": str(t.get("model") or "").strip(),
            "equipment_type": str(t.get("equipment_type") or "").strip(),
            "parent_equipment": str(t.get("parent_equipment") or "").strip(),
            "manufacturer": str(t.get("manufacturer") or "").strip(),
            "country": str(t.get("country") or "").strip(),
            "comment": str(t.get("comment") or "").strip(),
        }
        for t in tasks
    ]

    (out_dir / "dossiers.json").write_text(json.dumps(dossiers, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "tasks_clean.json").write_text(json.dumps(tasks_clean, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "raw_quote_index.json").write_text(json.dumps(quote_index, ensure_ascii=False, indent=1), encoding="utf-8")

    # Compact chunks for parallel LLM profiling
    compact = [
        {
            "entity_key": d["entity_key"],
            "entity_kind": d["entity_kind"],
            "name": d["name"],
            "country": d["country"],
            "okved_main": d["okved_main_text"][:140],
            "okveds": [f"{o['code']} {o['text'][:100]}" for o in d["okved_items"][:5]],
            "evidence_count": len(d["evidence_items"]),
            "evidence_sample": [f"[{e['kind']}] {e['text'][:160]}" for e in d["evidence_items"][:40]],
        }
        for d in dossiers
    ]
    n_chunks = max(1, args.chunks)
    chunk_size = (len(compact) + n_chunks - 1) // n_chunks
    for i in range(n_chunks):
        ch = compact[i * chunk_size : (i + 1) * chunk_size]
        (out_dir / f"dossiers_chunk_{i}.json").write_text(json.dumps(ch, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"OK: dossiers={len(dossiers)}, quotes={len(quote_index)}, tasks={len(tasks_clean)}, chunks={n_chunks}")


if __name__ == "__main__":
    main()
