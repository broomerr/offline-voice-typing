"""Tray strings in en, ru, uk (phase C, subset: model submenu and details).
Stdlib only. Missing key -> English; bad format -> English template; still
failing -> the key itself. Spec: handoffs/2026-12-09_system-architect_
dictation-tray-rev3.md section 2.5 and 5.4."""

STRINGS = {
    "en": {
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
