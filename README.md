# Industrial Performer Matching Skill (Methodology v2)

Универсальный скилл для ИИ-агентов (Antigravity, DSH, Claude Code, Codex) для смыслового, доказательного мэтчинга промышленных и НИОКР-задач на базу исполнителей (компании, вузы, НИИ, НИОКР/РИД).

## Что решает

- Убирает лексический шум (совпадения по отрасли заказчика, служебным словам, торговым ОКВЭД 46.x/47.x).
- Строит инженерный мост «изделие заказчика -> требуемые технологические переделы -> профиль исполнителя».
- Заменяет шкалу `A/B/C` на 4 честных статуса: **Прямое подтверждение**, **Технологический кандидат**, **НИОКР-задел**, **Нет подтверждённых** (лист дефицита компетенций).
- Обеспечивает 100% программную проверку дословных цитат (`source_ref`), ролевых ограничений и требований 152-ФЗ.

## Структура

- `skills/industrial-performer-matching/SKILL.md`: пошаговый 6-шаговый протокол и стоп-правила для агента.
- `skills/industrial-performer-matching/references/methodology.md`: статусы, Evidence Gate и 152-ФЗ.
- `skills/industrial-performer-matching/references/process_taxonomy.yaml`: контролируемый словарь из 30 промышленных/НИОКР-процессов.
- `skills/industrial-performer-matching/references/evaluation_rubric.md`: протокол оценки качества (золотой эталон 35 задач, Precision@3, Recall@10, Abstention Accuracy).
- `skills/industrial-performer-matching/scripts/`: CLI-скрипты (`prepare_dossiers.py`, `shortlist_candidates.py`, `verify_and_export.py`).

## Установка в агентский харнесс

- **Antigravity / DSH / Claude Code / Codex:** скопировать папку `skills/industrial-performer-matching/` в каталог скиллов харнесса (например, `~/.agents/skills/` или `~/.gemini/config/skills/`).
- Требования Python: Python 3.10+, `openpyxl`.
