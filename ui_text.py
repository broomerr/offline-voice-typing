"""Tray strings in en, ru, uk (phase C, subset: model submenu and details).
Stdlib only. Missing key -> English; bad format -> English template; still
failing -> the key itself. Spec: handoffs/2026-12-09_system-architect_
dictation-tray-rev3.md section 2.5 and 5.4."""

STRINGS = {
    "en": {
        "menu.debug_off": "Off",
        "menu.debug_15": "On for 15 minutes",
        "menu.debug_hold": "On until I turn it off",
        "menu.debug_settings": "Set in settings.txt (DIAG_ENVELOPE=1)",
        "menu.last_ack": "Last command: {action} - {result}",
        "menu.last_ack_none": "No command yet",
        "core.no_model": "model not found - see dictate.log (fetch_model.py)",
        "core.local_fallback": "local model failed to load - using cloud",
        "core.quiet_mic": "microphone too quiet - check the input level",
        "core.working": "... recognizing",
        "core.insert_fail": "could not paste - clipboard busy",
        "core.recog_error": "recognition error",
        "core.idle": "* dictation",
        "core.speak": "* speak",
        "core.fade": "turning off in {s} s - say something",
        "core.no_mic": "no microphone",
        "core.on": "* dictation on",
        "core.off": "dictation off",
        "core.lang": "language: {label}",
        "core.mode_state": "Dictation: {state}",
        "menu.model_details": "Model details…",
        "menu.model_none": "no engine list (engines.json unavailable)",
        "model.not_installed": "not installed",
        "model.needs_runtime": "needs a separate runtime",
        "model.not_tested": "not tested yet",
        "model.details_title": "Model details",
        "model.details_body": "Engine: {id}\nQuantization: {quant}\nRevision: {rev}\n"
                              "Languages: {langs}\nReports language: {report}\n"
                              "Streaming: {streaming}\nStatus: {status}",
    },
    "ru": {
        "menu.debug_off": "Выключить",
        "menu.debug_15": "Включить на 15 минут",
        "menu.debug_hold": "Включить до ручного выключения",
        "menu.debug_settings": "Задано в settings.txt (DIAG_ENVELOPE=1)",
        "menu.last_ack": "Последняя команда: {action} - {result}",
        "menu.last_ack_none": "Команд ещё не было",
        "core.no_model": "модель не найдена - см. dictate.log (fetch_model.py)",
        "core.local_fallback": "локальная модель не загрузилась - работаю через облако",
        "core.quiet_mic": "микрофон слишком тихий - проверьте уровень входа",
        "core.working": "... распознаю",
        "core.insert_fail": "не удалось вставить - буфер занят",
        "core.recog_error": "ошибка распознавания",
        "core.idle": "* диктовка",
        "core.speak": "* говорите",
        "core.fade": "выключаюсь через {s} с - скажите что-нибудь",
        "core.no_mic": "нет микрофона",
        "core.on": "* диктовка включена",
        "core.off": "диктовка выключена",
        "core.lang": "язык: {label}",
        "core.mode_state": "Диктовка: {state}",
        "menu.model_details": "Подробнее о модели…",
        "menu.model_none": "нет списка движков (engines.json недоступен)",
        "model.not_installed": "не установлена",
        "model.needs_runtime": "нужен отдельный рантайм",
        "model.not_tested": "ещё не проверена",
        "model.details_title": "Модель",
        "model.details_body": "Движок: {id}\nКвантование: {quant}\nРевизия: {rev}\n"
                              "Языки: {langs}\nСообщает язык: {report}\n"
                              "Потоковый режим: {streaming}\nСтатус: {status}",
    },
    "uk": {
        "menu.debug_off": "Вимкнути",
        "menu.debug_15": "Увімкнути на 15 хвилин",
        "menu.debug_hold": "Увімкнути до ручного вимкнення",
        "menu.debug_settings": "Задано в settings.txt (DIAG_ENVELOPE=1)",
        "menu.last_ack": "Остання команда: {action} - {result}",
        "menu.last_ack_none": "Команд ще не було",
        "core.no_model": "модель не знайдена - див. dictate.log (fetch_model.py)",
        "core.local_fallback": "локальна модель не завантажилась - працюю через хмару",
        "core.quiet_mic": "тихий мікрофон - перевірте рівень входу",
        "core.working": "... розпізнаю",
        "core.insert_fail": "не вдалося вставити - буфер зайнятий",
        "core.recog_error": "помилка розпізнавання",
        "core.idle": "* диктування",
        "core.speak": "* говорите",
        "core.fade": "вимикаюсь через {s} с - скажіть щось",
        "core.no_mic": "немає мікрофона",
        "core.on": "* диктування увімкнено",
        "core.off": "диктування вимкнено",
        "core.lang": "мова: {label}",
        "core.mode_state": "Диктування: {state}",
        "menu.model_details": "Детальніше про модель…",
        "menu.model_none": "немає списку рушіїв (engines.json недоступний)",
        "model.not_installed": "не встановлено",
        "model.needs_runtime": "потрібен окремий рантайм",
        "model.not_tested": "ще не перевірено",
        "model.details_title": "Модель",
        "model.details_body": "Рушій: {id}\nКвантування: {quant}\nРевізія: {rev}\n"
                              "Мови: {langs}\nПовідомляє мову: {report}\n"
                              "Потоковий режим: {streaming}\nСтатус: {status}",
    },
}
LANGS = ("en", "ru", "uk")
LANGID = {0x0419: "ru", 0x0422: "uk"}       # Windows UI language ids


def detect_lang(setting, langid=None):
    """UI_LANG value -> 'en'|'ru'|'uk'. 'auto' uses the system UI language
    (LANGID); anything else maps to English."""
    value = str(setting or "auto").strip().lower()
    if value in LANGS:
        return value
    if value == "auto":
        return LANGID.get(langid, "en")
    return "en"


def t(lang, key, **kw):
    """Never raises. Falls back to English, then to the key."""
    table = STRINGS.get(lang, {})
    template = table.get(key) or STRINGS["en"].get(key)
    if template is None:
        return key
    try:
        return template.format(**kw) if kw else template
    except Exception:
        fallback = STRINGS["en"].get(key)
        if fallback is None:
            return key
        try:
            return fallback.format(**kw) if kw else fallback
        except Exception:
            return key
