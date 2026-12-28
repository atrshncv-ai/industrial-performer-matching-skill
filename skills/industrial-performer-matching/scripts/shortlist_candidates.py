#!/usr/bin/env python3
"""Step 4 CLI: Build role-aware high-recall candidate shortlists per task.

Usage:
  python3 shortlist_candidates.py --work-dir ./work --chunks 4 --top-companies 9 --top-universities 4
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

STOP = frozenset(
    "для или при под над без про из от до на по со во как что это его ее их тип вид узел блок часть элемент".split()
)


def stems(text: str) -> set[str]:
    words = re.findall(r"[а-яёa-z0-9]+", str(text or "").lower().replace("ё", "е"))
    out = set()
    for w in words:
        if len(w) < 4 or w.isdigit() or w in STOP:
            continue
        out.add(w[:6] if len(w) > 6 else w[:5] if len(w) > 5 else w)
    return out


def pick_best_evidence(dossier: dict, obj_stems: set[str], max_items: int = 6) -> list[dict]:
    scored = []
    for item in dossier.get("evidence_items") or []:
        hit = len(obj_stems & stems(item.get("text") or ""))
        kind_bonus = 1 if item.get("kind") in ("niokr", "rid", "услуга", "лаборатория/оборудование", "результат/РИД") else 0
        scored.append((hit * 10 + kind_bonus, item))
    scored.sort(key=lambda x: (-x[0], x[1]["ref"]))
    chosen = [
        {"ref": it["ref"], "kind": it["kind"], "year": it.get("year"), "quote": it["quote"][:300]}
        for _, it in scored[:max_items]
    ]
    if len(chosen) < 3 and dossier.get("okved_items"):
        for ok in dossier["okved_items"][:2]:
            chosen.append({"ref": ok["ref"], "kind": "okved", "year": None, "quote": ok["quote"][:240]})
    return chosen


def main() -> None:
    parser = argparse.ArgumentParser(description="Build top-K role-aware shortlists for each task.")
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--chunks", type=int, default=4)
    parser.add_argument("--top-companies", type=int, default=9)
    parser.add_argument("--top-universities", type=int, default=4)
    args = parser.parse_args()

    work: Path = args.work_dir
    dossiers = {d["entity_key"]: d for d in json.loads((work / "dossiers.json").read_text(encoding="utf-8"))}
    profiles = {}
    for pfile in sorted(work.glob("profiles_chunk_*.json")):
        for p in json.loads(pfile.read_text(encoding="utf-8")):
            profiles[p["entity_key"]] = p

    tasks_raw = {t["id"]: t for t in json.loads((work / "tasks_clean.json").read_text(encoding="utf-8"))}
    tasks_dec = json.loads((work / "tasks_decomposed.json").read_text(encoding="utf-8"))

    assert len(profiles) == len(dossiers), f"profiles {len(profiles)} != dossiers {len(dossiers)}"
    assert len(tasks_dec) == len(tasks_raw), f"tasks_dec {len(tasks_dec)} != tasks_raw {len(tasks_raw)}"

    shortlists = []
    for td in sorted(tasks_dec, key=lambda x: x["id"]):
        tr = tasks_raw[td["id"]]
        req_procs = set(td.get("required_processes") or [])
        desired_roles = set(td.get("desired_executor_roles") or [])
        obj_stems = stems(td.get("target_object") or "")

        scored_companies, scored_unis = [], []
        for ekey, d in dossiers.items():
            p = profiles[ekey]
            exec_procs = set(p.get("tech_processes") or [])
            prole = p.get("primary_role") or "other_non_industrial"
            sroles = set(p.get("secondary_roles") or [])

            proc_inter = req_procs & exec_procs
            all_ev_text = " ".join(it.get("text") or "" for it in (d.get("evidence_items") or []))
            obj_hits = len(obj_stems & stems(all_ev_text))
            if not proc_inter and obj_hits == 0:
                continue

            score = len(proc_inter) * 3.5 + min(obj_hits, 4) * 1.2
            if req_procs and exec_procs:
                score += 1.5 * (len(proc_inter) / len(req_procs))
            if prole in desired_roles:
                score += 2.0
            elif sroles & desired_roles:
                score += 0.8
            elif prole in ("trade_only", "agro_food_producer", "other_non_industrial"):
                score -= 4.5
            elif prole == "software_automation" and "software_automation" not in desired_roles:
                score -= 3.0
            if p.get("is_okved_only"):
                score -= 1.2
            if score <= 0.5:
                continue

            entry = {
                "entity_key": ekey,
                "entity_kind": d["entity_kind"],
                "name": d["name"],
                "country": d["country"],
                "region": d["region"],
                "primary_role": prole,
                "is_okved_only": bool(p.get("is_okved_only")),
                "okved_main": d["okved_main_text"][:140],
                "matched_processes": sorted(proc_inter),
                "summary": p.get("summary") or "",
                "shortlist_score": round(score, 2),
                "evidence": pick_best_evidence(d, obj_stems, max_items=6),
            }
            (scored_companies if d["entity_kind"] == "company" else scored_unis).append(entry)

        scored_companies.sort(key=lambda x: (-x["shortlist_score"], x["name"]))
        scored_unis.sort(key=lambda x: (-x["shortlist_score"], x["name"]))
        chosen = sorted(
            scored_companies[: args.top_companies] + scored_unis[: args.top_universities],
            key=lambda x: (-x["shortlist_score"], x["name"]),
        )
        shortlists.append({
            "task_id": td["id"],
            "name": tr["name"],
            "industry_excluded": tr["industry"],
            "equipment_type": tr["equipment_type"],
            "comment": tr["comment"],
            "task_role": td["task_role"],
            "target_object": td["target_object"],
            "required_processes": td["required_processes"],
            "desired_executor_roles": td["desired_executor_roles"],
            "critical_unknowns": td["critical_unknowns"],
            "candidates": chosen,
        })

    (work / "shortlists_all.json").write_text(json.dumps(shortlists, ensure_ascii=False, indent=1), encoding="utf-8")
    n_chunks = max(1, args.chunks)
    chunk_size = (len(shortlists) + n_chunks - 1) // n_chunks
    for i in range(n_chunks):
        ch = shortlists[i * chunk_size : (i + 1) * chunk_size]
        (work / f"shortlist_chunk_{i}.json").write_text(json.dumps(ch, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"OK: tasks={len(shortlists)}, chunks={n_chunks}, avg_cands={sum(len(t['candidates']) for t in shortlists)/max(len(shortlists),1):.1f}")


if __name__ == "__main__":
    main()
