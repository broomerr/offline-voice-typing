"""Pure audio and text rules used before and after recognition.

No GUI, no keyboard, no globals: everything is passed in, so the rules can
be tested with unittest (tests/test_audio_rules.py).
"""
import re

# Вигуки і слова-паразити, які моделі видають на шумі поруч із мовою.
INTERJECTIONS = {
    "i", "mm", "mm-hmm", "mhm", "hmm", "hm", "uh", "um", "uhm", "ah", "oh",
    "well", "yeah", "yep", "yes", "okay", "ok",
    "э", "эм", "ээ", "ну", "ага", "угу", "мм", "ммм", "хм",
}

_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")


def phrase_gain(peak, ref_peak, target_peak=0.5, max_gain=25.0):
    """Gain before recognition, from the microphone's speech level.

    ref_peak is the running estimate of a real speech peak on this
    microphone, NOT the peak of the phrase itself. Scaling every phrase to
    the same peak lifted quiet noise as much as speech (a 0.15 noise burst
    became 0.5 and the model heard words in it). The gain is capped so the
    loudest sample stays under 0.98 (no clipping).
    """
    ref = max(ref_peak, 1e-3)
    g = min(target_peak / ref, max_gain)
    if peak > 0:
        g = min(g, 0.98 / peak)
    return max(g, 0.1)


def gain_for_phrase(peak, ref_peak, mode="phrase", target_peak=0.5,
                    max_gain=25.0):
    """Gain actually applied before recognition.

    mode "phrase" (default, chosen by tools/bench_pipelines.py): every phrase
    is scaled so its own peak reaches target_peak, capped at max_gain.
    mode "speech": one gain from the microphone's speech level (phrase_gain).
    """
    if mode == "speech":
        return phrase_gain(peak, ref_peak, target_peak, max_gain)
    return min(target_peak / peak, max_gain) if peak > 0 else 1.0


def is_interjection_run(clean):
    """True if the text is made only of interjection words.

    Returns (is_run, n_words). Three or more in a row is never dictation.
    """
    words = _WORD.findall(clean.lower())
    if not words or not all(w in INTERJECTIONS for w in words):
        return False, len(words)
    return True, len(words)


def is_filler(text, dur, peak, peak_ref, fillers, interjections=True):
    """A lone stock phrase on a short or quiet segment is a hallucination.

    Real deliberate 'Дякую' is louder and rarely alone. The loudness test is
    relative to peak_ref so a quiet microphone does not hide real short words.
    """
    clean = text.strip().strip('"«»').lower()
    # Whisper marks non-speech as *breath*, *ahem*, [music], (кашель).
    if re.fullmatch(r"[\*\[\(][^\*\]\)]{1,40}[\*\]\)][\.\s]*", clean):
        return True
    if clean.rstrip(".!…") in ("продолжение следует", "продовження далі",
                               "to be continued", "fortsetzung folgt"):
        return True
    quiet_or_short = dur < 2.0 or peak < 0.55 * peak_ref
    if clean not in fillers:
        if not interjections:
            return False
        is_run, n = is_interjection_run(clean)
        return is_run and (n >= 3 or quiet_or_short)
    return quiet_or_short
