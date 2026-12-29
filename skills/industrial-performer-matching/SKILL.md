---
name: industrial-performer-matching
description: Engineering-first, evidence-bound matching of industrial/R&D customer tasks against an executor database (companies, universities, labs, NIOKR/RID). Use when matching task registries (XLSX/JSON) to potential performers, evaluating matching quality, or auditing performer shortlists without lexical noise or hallucinated capabilities.
---

# Industrial Performer Matching (Methodology v2)

This skill enforces a **6-step hybrid agentic protocol** for matching industrial, import-substitution, and R&D tasks against a database of companies, universities, and research institutes.

**Core principle:** Do **NOT** replace engineering reasoning with a flat TF-IDF / stemmer / n-gram script. Use deterministic Python for data hygiene, PII stripping (152-FZ), candidate shortlisting, and strict citation verification; use LLM reasoning for engineering decomposition of tasks, executor capability profiling, and pairwise verification.

## Mandatory Stop-Rules (Never Violate)

1. **Never match on customer industry or brand/country.** If a feed mill ("Мука и комбикорм") needs a stainless steel pellet-press die ("Матрица пресс-гранулятора Van Aarsen"), the customer's industry and foreign OEM brand are context only, NEVER matching evidence.
2. **Never invent or overclaim production capabilities.** A patent (RID) or wholesale trade OKVED (`46.x`/`47.x`) does NOT prove serial manufacturing capacity. Missing data (dimensions, tolerances, steel grade, machine park) is marked as **"Не подтверждено (уточнить)"**, never guessed.
3. **Zero C-level padding.** If no executor genuinely fits the task, return `matches: []` ("Подтверждённых исполнителей не найдено") and record the missing capability in `gap_note` (sheet "Дефицит компетенций").
4. **100% verbatim citation binding.** Every kept match MUST cite 1 to 3 exact `source_ref` IDs from the executor's dossier. `scripts/verify_and_export.py` hard-rejects any hallucinated `source_ref` or PII leak.
5. **152-FZ / Privacy barrier before LLM reasoning.** Run `scripts/prepare_dossiers.py` BEFORE passing any executor or task data to an LLM. Contacts, phones, emails, INN, financials, and supervisor personal names are stripped programmatically.
6. **NO Python/template shortcuts on Steps 2, 3, or 5.** It is STRICTLY FORBIDDEN to generate `profiles_chunk_*.json`, `tasks_decomposed.json`, or `judged_chunk_*.json` via a deterministic Python rule script, numeric threshold, or templated `why_match` f-strings (e.g., `"Профиль подтверждает релевантный производственный/инжиниринговый передел: ..."`). Every shortlisted pair MUST be reviewed by actual LLM reasoning in batches (use parallel subagents for large registries). `scripts/verify_and_export.py --strict` enforces an automatic **anti-template guard** and fails if >30% of `why_match` values share the same boilerplate prefix.

## 6-Step Execution Workflow

All scripts live in `scripts/` relative to this `SKILL.md`. Read `references/methodology.md` and `references/process_taxonomy.yaml` before Step 2.

### Step 1: Clean Data & Build Verbatim Quote Index (Deterministic Python)

Run `scripts/prepare_dossiers.py` on the input snapshot directory (or XLSX + JSON inputs):

```bash
python3 scripts/prepare_dossiers.py \
  --data-dir <path_to_snapshots> \
  --work-dir <work_dir> \
  --chunks 4
```

Outputs in `<work_dir>`:
- `dossiers.json` (cleaned companies, university units, and `university_general` for NIOKR/RID without `unit_id`)
- `dossiers_chunk_0..N.json` (compact chunks for parallel profiling)
- `tasks_clean.json` (tasks with separated object, industry, model, manufacturer, comment)
- `raw_quote_index.json` (`source_ref -> verbatim original text`)

### Step 2: Profile Executors by Role & Tech Processes (Agent Reasoning, Batched)

Read `references/process_taxonomy.yaml`. For each `dossiers_chunk_i.json` (25–70 executors per batch; parallelize across subagents when available), produce `profiles_chunk_i.json`:

```json
{
  "entity_key": "org:236",
  "primary_role": "manufacturing",
  "secondary_roles": ["engineering_prototype"],
  "tech_processes": ["cnc_machining", "industrial_machinery_assembly"],
  "is_okved_only": false,
  "summary": "1 concise sentence strictly from the dossier."
}
```

Allowed `primary_role` values: `manufacturing`, `engineering_prototype`, `rnd_lab`, `software_automation`, `trade_only`, `agro_food_producer`, `other_non_industrial`.
Allowed `tech_processes`: strictly from `references/process_taxonomy.yaml` (1 to 6 tags).

*Caching tip:* `profiles_chunk_*.json` depends only on the executor database and can be reused across multiple customer task registries.

### Step 3: Engineering Decomposition of Tasks (Agent Reasoning, Batched)

Read `tasks_clean.json` and produce `tasks_decomposed.json` (1 object per task):

```json
{
  "id": 20,
  "task_role": "spare_part_manufacturing",
  "target_object": "кольцевая матрица пресс-гранулятора",
  "required_processes": ["cnc_machining", "press_extrusion_dies", "heat_treatment_hardening"],
  "desired_executor_roles": ["manufacturing", "engineering_prototype"],
  "critical_unknowns": "Наличие станка под габарит 750x600x325, глубокое сверление Ø3,2 мм, вакуумная закалка, марка стали по чертежу."
}
```

- **Critical bridge:** Translate the physical part/equipment into the **manufacturing/engineering processes** required to produce or test it.
- Strip brand names, countries, customer names, and customer industry from `target_object`.

### Step 4: Role-Aware High-Recall Shortlisting (Deterministic Python)

```bash
python3 scripts/shortlist_candidates.py \
  --work-dir <work_dir> \
  --chunks 4 \
  --top-companies 9 \
  --top-universities 4
```

Produces `shortlist_chunk_0..N.json` (~10–15 candidates per task with their top 6 verbatim evidence quotes). Role mismatches (e.g., wholesale trade or VR software for metalworking parts) are penalized automatically.

### Step 5: Pairwise Engineering Verification (Agent Judge, Batched)

For each `shortlist_chunk_i.json` (parallelize across subagents when available), inspect each task and its 10–15 shortlisted candidates with verbatim quotes and write `judged_chunk_i.json`:

```json
{
  "task_id": 20,
  "status_summary": "Найдены кандидаты",
  "gap_note": "",
  "matches": [
    {
      "entity_key": "org:236",
      "match_status": "Технологический кандидат",
      "evidence_strength": "Заявлено в компетенциях",
      "source_refs": ["org:236#c1"],
      "why_match": "Высокоточная мехобработка и машиностроение соответствуют переделу изготовления крупногабаритной детали.",
      "what_is_unknown": "Не подтверждены глубокое сверление Ø3,2 мм, габарит 750x600x325 и термообработка по чертежу."
    }
  ]
}
```

Assign statuses strictly per `references/methodology.md`:
- `Прямое подтверждение` (direct verified product/unit/service match; NEVER for `is_okved_only` or `trade_only`)
- `Технологический кандидат` (verified manufacturing/engineering process profile; requires drawing/spec verification)
- `НИОКР-задел` (university unit, lab, or R&D/RID background for cooperation, coatings, testing, or reverse engineering)
- Omit weak/noisy candidates; return `matches: []` + `gap_note` if none fit.

### Step 6: Programmatic QA Gate & Excel Export (Deterministic Python)

```bash
python3 scripts/verify_and_export.py \
  --work-dir <work_dir> \
  --output <path_to_output.xlsx>
```

The script enforces:
1. 100% `source_ref` existence in `raw_quote_index.json` (zero hallucinated citations).
2. Zero PII (emails/phones) in exported quotes.
3. Hard Evidence Gate (auto-downgrades any `Прямое подтверждение` on `okved_only` or `trade_only`).
4. Exports a formatted 5-sheet workbook: `Сводный список`, `Задачи × компании`, `Задачи × вузы и НИИ`, `Дефицит компетенций`, `Методика v2 и QA`.

**Done criteria:** `verify_and_export.py` exits with `0` QA errors, and a spot-check of 5–10 tasks confirms zero industry/lexical false positives.
