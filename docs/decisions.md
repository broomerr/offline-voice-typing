# Решения

## D-glossary-1 (2026-12-10): глоссарий v2, слой 1 — только ручные формы

- Источник: `handoffs/2026-12-08_system-architect_brand-and-term-handling.md`, Rev 2, R2.3–R2.4.
- Сделано: `glossary.py`, `glossary.tsv` (личный, в `.gitignore`), `glossary.example.tsv`.
  Активны строки `state=approved` и `scope` в (`dictation`, `both`). `heard`-формы заменяются сразу;
  `never` блокирует замену по этой записи. Применяется после `replacements.txt`.
- Не сделано (следующие коммиты): генерация кириллицы (R2.1), лог-режим `term-gen`,
  `glossary --dump`, продвижение (R2.4), CMUdict и лексикон (открытые вопросы 8–9 не ответлены).
- Ограничение: сопоставление регистронезависимое, без фолдинга кириллицы (R2.2 — с генератором).
- Проверка: `venv\Scripts\python.exe -I -m unittest discover -s tests -v` (11 тестов, PASS).
  Поведение приложения без `glossary.tsv` не меняется.
- Откат: удалить вызов `glossary.apply` в `fix_terms` или удалить `glossary.tsv`.
