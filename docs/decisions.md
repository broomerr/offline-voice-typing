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

## D-glossary-2 (2026-12-10): генерация кириллицы, только в лог до продвижения

- Источник: Rev 2, R2.1–R2.4 (`handoffs/2026-12-08_system-architect_brand-and-term-handling.md`).
  Генератор `glossary_gen.py` — порт `artifacts/brand-variants/eval_variants.py` (gen-1, те же таблицы), метод "both" (CMUdict + правила).
- Данные в `glossary_data/` (git-ignored): `cmudict.dict` (sha256 81917843…, BSD-style, `LICENSE.cmudict`),
  `ru_50k.txt`, `uk_50k.txt` (hermitdave/FrequencyWords, код MIT, данные CC BY-SA 4.0 — только локально, не коммитить).
- Гейты: длина ключа ≥5 (аббревиатуры освобождены), `never`, конфликт между записями (ключ отбрасывается у обеих),
  лексикон (ключ — обычная форма ru/uk из списка → отброс, если нет в `heard`), совпадение с ручной формой.
- Активация: `promoted` пуст → только строка `term-gen … (log-only)`, текст не меняется; дата в `promoted` → замена и строка `term:`.
- Измерено (fitting set, `replacements.txt`, canonical + Latin heard): 44 из 56 ручных кириллических форм (порог спеки ≥42).
  Тесты: ключи Victron Energy из R2.5 найдены; записи с `generate=no` ключей не дают.
- Не сделано: кэш по sha256 (генерация при каждом старте, ~0.5 с на CMUdict), склонения (inflect), held-out набор
  (46/51 в спеке) не проверен на этом порте, `glossary --dump` выводит сокращённый набор колонок, без счётчика `log_count`.
- Переключатель: `GLOSSARY_GENERATE=0` в settings.txt.
- Откат: `GLOSSARY_GENERATE=0` или удалить `glossary.tsv`.

## D-engines-1 (2026-12-10): реестр двигателей v1, только чтение

- Источник: `handoffs/2026-12-08_system-architect_engine-registry-language-slb.md`, раздел 1.2–1.3.
- Сделано: `engines.json` (Parakeet `enabled=true`; GigaAM, Nemotron, Canary `enabled=false`), `engines.py`
  (загрузка с проверкой, `installed` по размеру файлов без хэширования, `selectable` с порядком причин
  «нужен отдельный рантайм» → «не установлено» → «не проверено», `language_summary` для подписи «uk ru en +22 · no uk»).
  Ядро пишет в лог строку `engines: default=… selectable=…`.
- Не сделано: выбор двигателя (спец 1.4, строится при втором включённом двигателе), sha256 (null до фиксации человеком).
- Проверка: `tests/test_engines.py` (15 тестов); реальная Parakeet из `models/hub` → selectable=True.
- Откат: удалить строку вызова `_log_engine_registry()` в `dictate.py`; файлы реестра можно удалить.

## D-tray-lang-1 (2026-12-10): галочки языков в трее

- Требование пользователя: EN/RU/UK галочками; языки передаются моделям, которые принимают подсказку языка.
- Сделано: подменю «Languages (cloud only)» в трее; клик переключает язык (`languages.toggle`, последний язык
  снять нельзя), запись в `state/languages.json` (атомарно), ядро читает файл на каждой фразе.
- Ограничение: подсказка уходит только облачной модели (одиночный язык как `language`; несколько — без подсказки,
  ответ проверяется по набору). Локальная Parakeet подсказку не принимает: набор только логируется.
- Проверка: `tests/test_languages.py` (ToggleTests); логика методов трея проверена на заглушке
  (`tray_lang_check.py` в scratchpad, не в репозитории); окна трея не тестировались на рабочем столе.
- Откат: удалить подменю и `ID_LANG` из `dictate_tray.pyw`; файл `state/languages.json` безвреден.
