#!/usr/bin/env python3
"""Step 6 CLI: 100% programmatic citation/PII/role QA gate & formatted 5-sheet Excel exporter.

Usage:
  python3 verify_and_export.py --work-dir ./work --output ./matching_v2.xlsx
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

PII_RE = re.compile(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\+7[\s\-()]*\d{3})")

STATUS_ORDER = {"Прямое подтверждение": 1, "Технологический кандидат": 2, "НИОКР-задел": 3}
STATUS_FILLS = {
    "Прямое подтверждение": PatternFill("solid", fgColor="D9EAD3"),
    "Технологический кандидат": PatternFill("solid", fgColor="FFF2CC"),
    "НИОКР-задел": PatternFill("solid", fgColor="CFE2F3"),
    "Нет подтверждённых": PatternFill("solid", fgColor="F4CCCC"),
}
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Calibri", size=10)
THIN_BORDER = Border(
    left=Side(style="thin", color="D9D9D9"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)


def style_sheet(ws, col_widths: dict[int, int]) -> None:
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[1].height = 28
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = BODY_FONT
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            cell.border = THIN_BORDER
    for idx, width in col_widths.items():
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = width


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify citations/PII/roles and export Excel workbook.")
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any QA errors are found")
    args = parser.parse_args()

    work: Path = args.work_dir
    dossiers = {d["entity_key"]: d for d in json.loads((work / "dossiers.json").read_text(encoding="utf-8"))}
    quote_index = json.loads((work / "raw_quote_index.json").read_text(encoding="utf-8"))
    tasks_raw = {t["id"]: t for t in json.loads((work / "tasks_clean.json").read_text(encoding="utf-8"))}
    tasks_dec = {t["id"]: t for t in json.loads((work / "tasks_decomposed.json").read_text(encoding="utf-8"))}
    profiles = {}
    for pfile in sorted(work.glob("profiles_chunk_*.json")):
        for p in json.loads(pfile.read_text(encoding="utf-8")):
            profiles[p["entity_key"]] = p

    judged = []
    for jfile in sorted(work.glob("judged_chunk_*.json")):
        judged.extend(json.loads(jfile.read_text(encoding="utf-8")))
    judged.sort(key=lambda x: x["task_id"])

    qa_errors, qa_downgrades = [], []
    verified_comp, verified_uni, summary_rows, gap_rows = [], [], [], []
    status_counts, evidence_counts = Counter(), Counter()

    for entry in judged:
        tid = entry["task_id"]
        tr, td = tasks_raw[tid], tasks_dec[tid]
        valid_matches = []
        for m in entry.get("matches") or []:
            ekey = m["entity_key"]
            if ekey not in dossiers:
                qa_errors.append(f"Task {tid}: unknown entity_key {ekey}")
                continue
            d, p = dossiers[ekey], profiles[ekey]
            refs = m.get("source_refs") or []
            quotes = []
            for ref in refs:
                if ref not in quote_index:
                    qa_errors.append(f"Task {tid} {ekey}: hallucinated source_ref {ref}")
                else:
                    q = quote_index[ref]
                    if PII_RE.search(q):
                        qa_errors.append(f"Task {tid} {ekey}: PII detected in quote {ref}")
                    quotes.append(f"[{ref}] {q}")
            if not quotes:
                qa_errors.append(f"Task {tid} {ekey}: zero valid source_refs")
                continue

            m_status = m["match_status"]
            if m_status == "Прямое подтверждение" and (p.get("is_okved_only") or p.get("primary_role") == "trade_only"):
                qa_downgrades.append(f"Task {tid} {ekey}: downgraded from Прямое подтверждение")
                m_status = "Технологический кандидат"
            if d["entity_kind"] in ("university_unit", "university_general") and m_status == "Технологический кандидат":
                m_status = "НИОКР-задел"

            status_counts[m_status] += 1
            evidence_counts[m["evidence_strength"]] += 1
            pair = {
                "task_id": tid,
                "task_name": tr["name"],
                "industry": tr["industry"],
                "customer": tr["customer"],
                "match_status": m_status,
                "evidence_strength": m["evidence_strength"],
                "entity_key": ekey,
                "entity_kind": d["entity_kind"],
                "entity_name": d["name"],
                "country": d["country"],
                "region": d["region"],
                "okved_main": d["okved_main_text"],
                "source_refs": "; ".join(refs),
                "quotes": " | ".join(quotes),
                "why_match": m.get("why_match") or "",
                "what_is_unknown": m.get("what_is_unknown") or td.get("critical_unknowns") or "",
            }
            valid_matches.append(pair)
            (verified_comp if d["entity_kind"] == "company" else verified_uni).append(pair)

        valid_matches.sort(key=lambda x: (STATUS_ORDER.get(x["match_status"], 9), x["entity_name"]))
        best = valid_matches[0]["match_status"] if valid_matches else "Нет подтверждённых"
        summary_rows.append({
            "task_id": tid,
            "task_name": tr["name"],
            "industry": tr["industry"],
            "customer": tr["customer"],
            "task_role": td["task_role"],
            "target_object": td["target_object"],
            "required_processes": ", ".join(td["required_processes"]),
            "best_status": best,
            "companies_count": sum(1 for m in valid_matches if m["entity_kind"] == "company"),
            "uni_count": sum(1 for m in valid_matches if m["entity_kind"] != "company"),
            "top_candidates": "; ".join(f"{m['entity_name']} [{m['match_status']}]" for m in valid_matches[:3]) or "—",
            "critical_unknowns": td["critical_unknowns"],
            "gap_note": entry.get("gap_note") or "",
        })
        if not valid_matches or best == "НИОКР-задел":
            gap_rows.append({
                "task_id": tid,
                "task_name": tr["name"],
                "industry": tr["industry"],
                "target_object": td["target_object"],
                "required_processes": ", ".join(td["required_processes"]),
                "best_status": best,
                "gap_note": entry.get("gap_note") or "Нет подтверждённого производственного исполнителя в базе",
            })

    # Anti-template guard (Step 5 must be real LLM engineering judgment, not a Python f-string loop)
    all_pairs = verified_comp + verified_uni
    if len(all_pairs) >= 10:
        prefix_counts = Counter(
            " ".join(str(p.get("why_match") or "").strip().lower().split()[:5])
            for p in all_pairs
            if str(p.get("why_match") or "").strip()
        )
        if prefix_counts:
            top_prefix, top_cnt = prefix_counts.most_common(1)[0]
            share = top_cnt / len(all_pairs)
            if share > 0.30:
                qa_errors.append(
                    f"TEMPLATED_WHY_MATCH: {top_cnt}/{len(all_pairs)} ({share:.0%}) pairs share identical 5-word prefix "
                    f"'{top_prefix}' — Step 5 must use LLM pairwise engineering judgment, not a template script."
                )

    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Сводный список"
    ws1.append([
        "Задача №", "Задача (исходная)", "Отрасль заказчика (контекст)", "Заказчик",
        "Тип задачи", "Объект (очищенный)", "Требуемые техпроцессы",
        "Лучший статус", "Компаний", "Вузов/НИИ", "Топ-3 кандидата",
        "Что уточнить у исполнителя", "Пробел в базе"
    ])
    for r in summary_rows:
        ws1.append([
            r["task_id"], r["task_name"], r["industry"], r["customer"],
            r["task_role"], r["target_object"], r["required_processes"],
            r["best_status"], r["companies_count"], r["uni_count"], r["top_candidates"],
            r["critical_unknowns"], r["gap_note"]
        ])
        if r["best_status"] in STATUS_FILLS:
            ws1.cell(row=ws1.max_row, column=8).fill = STATUS_FILLS[r["best_status"]]
    style_sheet(ws1, {1: 10, 2: 38, 3: 20, 4: 22, 5: 22, 6: 30, 7: 28, 8: 24, 9: 10, 10: 10, 11: 42, 12: 34, 13: 32})

    ws2 = wb.create_sheet("Задачи × компании")
    ws2.append([
        "Задача №", "Задача", "Отрасль заказчика", "Заказчик",
        "Статус соответствия", "Сила доказательства",
        "Компания", "Страна / Регион", "Основной ОКВЭД",
        "Обоснование инженерной связи", "Не подтверждено (уточнить)",
        "ID доказательств", "Дословные цитаты из базы"
    ])
    for p in verified_comp:
        geo = f"{p['country']}" + (f", {p['region']}" if p["region"] else "")
        ws2.append([
            p["task_id"], p["task_name"], p["industry"], p["customer"],
            p["match_status"], p["evidence_strength"],
            p["entity_name"], geo, p["okved_main"],
            p["why_match"], p["what_is_unknown"], p["source_refs"], p["quotes"]
        ])
        if p["match_status"] in STATUS_FILLS:
            ws2.cell(row=ws2.max_row, column=5).fill = STATUS_FILLS[p["match_status"]]
    style_sheet(ws2, {1: 10, 2: 34, 3: 18, 4: 20, 5: 24, 6: 26, 7: 30, 8: 18, 9: 26, 10: 36, 11: 36, 12: 20, 13: 48})

    ws3 = wb.create_sheet("Задачи × вузы и НИИ")
    ws3.append([
        "Задача №", "Задача", "Отрасль заказчика", "Заказчик",
        "Статус соответствия", "Сила доказательства",
        "Вуз / Подразделение", "Тип сущности", "Страна / Регион",
        "Обоснование научной/тех. связи", "Не подтверждено (уточнить)",
        "ID доказательств", "Дословные цитаты из базы"
    ])
    for p in verified_uni:
        geo = f"{p['country']}" + (f", {p['region']}" if p["region"] else "")
        ws3.append([
            p["task_id"], p["task_name"], p["industry"], p["customer"],
            p["match_status"], p["evidence_strength"],
            p["entity_name"], p["entity_kind"], geo,
            p["why_match"], p["what_is_unknown"], p["source_refs"], p["quotes"]
        ])
        if p["match_status"] in STATUS_FILLS:
            ws3.cell(row=ws3.max_row, column=5).fill = STATUS_FILLS[p["match_status"]]
    style_sheet(ws3, {1: 10, 2: 34, 3: 18, 4: 20, 5: 22, 6: 26, 7: 34, 8: 18, 9: 18, 10: 36, 11: 36, 12: 22, 13: 48})

    ws4 = wb.create_sheet("Дефицит компетенций")
    ws4.append(["Задача №", "Задача", "Отрасль заказчика", "Объект", "Требуемые техпроцессы", "Текущий статус", "Чего не хватает в базе"])
    for g in gap_rows:
        ws4.append([g["task_id"], g["task_name"], g["industry"], g["target_object"], g["required_processes"], g["best_status"], g["gap_note"]])
    style_sheet(ws4, {1: 10, 2: 38, 3: 20, 4: 30, 5: 30, 6: 22, 7: 44})

    ws5 = wb.create_sheet("Методика v2 и QA")
    for k, v in [
        ("Параметр", "Значение"),
        ("Дата расчёта", date.today().isoformat()),
        ("Исполнителей в базе", str(len(dossiers))),
        ("Дословных цитат в индексе", str(len(quote_index))),
        ("Задач обработано", str(len(judged))),
        ("Всего подтверждённых пар", str(len(verified_comp) + len(verified_uni))),
        ("Компании / Вузы и НИИ", f"{len(verified_comp)} / {len(verified_uni)}"),
        ("Статусы", json.dumps(dict(status_counts), ensure_ascii=False)),
        ("QA ошибки (цитаты/ПДн)", str(len(qa_errors))),
        ("QA понижения (Evidence Gate)", str(len(qa_downgrades))),
    ]:
        ws5.append([k, v])
    style_sheet(ws5, {1: 36, 2: 80})

    args.output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.output)
    for err in qa_errors[:10]:
        print(f"QA_ERROR: {err}", file=sys.stderr)
    print(f"QA_ERRORS={len(qa_errors)} QA_DOWNGRADES={len(qa_downgrades)} PAIRS={len(verified_comp)+len(verified_uni)} OUTPUT={args.output}")
    if args.strict and qa_errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
