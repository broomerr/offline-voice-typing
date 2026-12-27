"""Compare pipeline variants on the same audio corpus.

Every variant runs the same clips through segmenter -> gain -> Parakeet ->
hallucination filter (tools/replay_wav.py), and is scored on:
  * WER on speech clips with known reference text (lower is better);
  * phantom outputs on clips that contain no speech (should be 0);
  * phrases sent to the recogniser (fewer is cheaper, not better by itself).

Usage (from the app folder):
    venv\\Scripts\\python.exe -X utf8 tools\\bench_pipelines.py
    venv\\Scripts\\python.exe -X utf8 tools\\bench_pipelines.py --only vad-speech-gain
    venv\\Scripts\\python.exe -X utf8 tools\\bench_pipelines.py --corpus-dir D:\\clips

Results: bench/results/<timestamp>/{summary.md, results.tsv}.

Corpus:
  * speech: every 'parakeet' row of compare-round*/results.tsv under
    REF_CLIPS (default ../mobile_flash2_recover/artifacts/dictation-eval),
    with its reference text;
  * silence and noise: generated here with fixed seeds, so they are the same
    on every machine.
Add a clip by putting a WAV plus its reference text into a manifest (see
load_corpus), then rerun: every variant is measured on the same set.
"""
import argparse
import csv
import datetime
import glob
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import replay_wav as rw  # noqa: E402
import vad as vad_mod  # noqa: E402

DEFAULT_REF = os.path.abspath(os.path.join(
    APP, "..", "mobile_flash2_recover", "artifacts", "dictation-eval"))

# Each variant is a configuration of the pipeline. "current" mirrors the app.
PIPELINES = {
    "baseline-energy-phrase-gain": dict(  # the app before this session
        vad=False, gain_mode="phrase", interjections=False, phrase_min=None),
    "energy-speech-gain": dict(
        vad=False, gain_mode="speech", interjections=True, phrase_min=None),
    "vad-speech-gain": dict(              # speech-level gain (not the default)
        vad=True, gain_mode="speech", interjections=True, phrase_min=0.6),
    "vad-phrase-min-0.5": dict(
        vad=True, gain_mode="speech", interjections=True, phrase_min=0.5),
    "vad-phrase-min-0.7": dict(
        vad=True, gain_mode="speech", interjections=True, phrase_min=0.7),
    "vad-no-phrase-check": dict(
        vad=True, gain_mode="speech", interjections=True, phrase_min=0.0),
    "vad-phrase-gain": dict(              # app default (selected)
        vad=True, gain_mode="phrase", interjections=True, phrase_min=0.6),
}


def speech_corpus(ref_dir):
    """[(name, wav path, reference text)] from the round results tables."""
    out = []
    for tsv in sorted(glob.glob(os.path.join(ref_dir, "compare-round*",
                                             "results.tsv"))):
        rnd = os.path.basename(os.path.dirname(tsv))
        with open(tsv, encoding="utf-8") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                if row["engine"] != "parakeet":
                    continue
                hits = glob.glob(os.path.join(os.path.dirname(tsv), "audio",
                                              "*" + row["item"] + ".wav"))
                if hits:
                    out.append(("%s/%s" % (rnd, row["item"]), hits[0],
                                row["ref_text"]))
    return out


def silence_corpus(sr=16000):
    """Clips with no speech: they must produce no text. Fixed seeds."""
    rng = np.random.default_rng(7)
    out = [("silence/zeros-8s", np.zeros(sr * 8, np.float32))]
    for level in (0.005, 0.013, 0.03):
        x = (rng.standard_normal(sr * 8) * level).astype(np.float32)
        out.append(("silence/white-%.3f" % level, x))
    # Low hum plus noise: what a quiet room with a PC fan sounds like.
    t = np.arange(sr * 8) / float(sr)
    hum = 0.01 * np.sin(2 * np.pi * 50 * t)
    out.append(("silence/hum-50hz", (hum + rng.standard_normal(sr * 8) * 0.005)
                .astype(np.float32)))
    return out


def click_corpus(sr=16000):
    """Speech-free clips with short clicks (keyboard, mouse, tapping)."""
    rng = np.random.default_rng(11)
    x = (rng.standard_normal(sr * 8) * 0.004).astype(np.float32)
    for at in np.linspace(0.5, 7.5, 12):
        i = int(at * sr)
        x[i:i + 160] += (rng.standard_normal(160) * 0.15).astype(np.float32)
    return [("clicks/keyboard-8s", x)]


def add_noise(x, snr_db, seed=5):
    """Speech plus white noise at the given signal-to-noise ratio."""
    rng = np.random.default_rng(seed)
    sig = float(np.sqrt(np.mean(x.astype(np.float64) ** 2))) or 1e-6
    noise = rng.standard_normal(len(x)) * sig / (10 ** (snr_db / 20.0))
    return np.clip(x + noise, -1.0, 1.0).astype(np.float32)


def labeled_corpus(labeled_tsv):
    """Phrases from a labelled review sheet (see tools/review_marks.py and
    the gold notes). Returns (speech, phantom): speech = [(name, path, gold)],
    phantom = [(name, path)] - must produce no text."""
    speech, phantom = [], []
    clips_dir = os.path.join(os.path.dirname(labeled_tsv), "clips-" +
                             os.path.basename(labeled_tsv).split(".")[0])
    if not os.path.isfile(labeled_tsv):
        return speech, phantom
    with open(labeled_tsv, encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="	"):
            clip = row.get("clip", "")
            if not clip:
                continue
            path = os.path.join(clips_dir, clip)
            if not os.path.isfile(path):
                continue
            name = "review/" + clip[:-4]
            if row["label"] == "speech" and row["gold"].strip():
                speech.append((name, path, row["gold"]))
            elif row["label"] == "phantom":
                phantom.append((name, path))
    return speech, phantom


REVIEW_TSV = os.path.join(APP, "bench", "review", "20261211-160322.labeled.tsv")


def load_corpus(ref_dir, noisy_snr=10.0, noisy_max=4, review_tsv=REVIEW_TSV):
    """Returns (speech, silence): speech = [(name, samples, ref, group)],
    silence = [(name, samples)]. Groups:
      clean  - reference clips (whole recordings, known text);
      noisy  - the first reference clips with white noise at noisy_snr dB;
      phrase - phrases from the labelled mark review (gold text, real room);
      noisy-phrase - those phrases with the same added noise;
    silence = generated silence/clicks + phantom phrases from the review."""
    clean = speech_corpus(ref_dir)
    speech = [(n, rw.read_wav(p), ref, "clean") for n, p, ref in clean]
    for n, p, ref in clean[:noisy_max]:
        x = rw.read_wav(p)
        speech.append(("%s+noise%ddB" % (n, noisy_snr),
                       add_noise(x, noisy_snr), ref, "noisy"))
    phrases, phantoms = labeled_corpus(review_tsv)
    for n, p, gold in phrases:
        x = rw.read_wav(p)
        speech.append((n, x, gold, "phrase"))
        speech.append(("%s+noise%ddB" % (n, noisy_snr),
                       add_noise(x, noisy_snr), gold, "noisy-phrase"))
    silence = silence_corpus() + click_corpus()
    silence += [("phantom/" + n[len("review/"):], rw.read_wav(p))
                for n, p in phantoms]
    return speech, silence


def run_variant(cfg, asr, vad_model, speech, silence):
    """Run one pipeline over the corpus. Returns (rows, summary dict)."""
    rows = []
    vad = vad_model if cfg["vad"] else None
    if vad is not None and cfg["phrase_min"] is not None:
        overrides = dict(vad_phrase_min=cfg["phrase_min"])
    else:
        overrides = {}
    for name, x, ref, group in speech:
        if vad is not None:
            vad.reset()
        t0 = time.time()
        items = rw.replay(x, vad=vad, asr=asr, seg_overrides=overrides,
                          gain_mode=cfg["gain_mode"],
                          interjections=cfg["interjections"])
        hyp = " ".join(i["text"] for i in items if i["kind"] == "phrase"
                       and i["text"] and not i["filler"])
        n = sum(1 for i in items if i["kind"] == "phrase")
        rows.append(dict(clip=name, kind="speech", group=group, ref=ref,
                         hyp=hyp,
                         wer=rw.wer(ref, hyp), phrases=n,
                         secs=round(time.time() - t0, 2)))
    for name, x in silence:
        if vad is not None:
            vad.reset()
        items = rw.replay(x, vad=vad, asr=asr, seg_overrides=overrides,
                          gain_mode=cfg["gain_mode"],
                          interjections=cfg["interjections"])
        texts = [i["text"] for i in items if i["kind"] == "phrase"
                 and i["text"] and not i["filler"]]
        n = sum(1 for i in items if i["kind"] == "phrase")
        rows.append(dict(clip=name, kind="silence", group="silence", ref="",
                         hyp=" | ".join(texts),
                         wer=None, phrases=n,
                         secs=0.0))
    sp = [r["wer"] for r in rows if r["kind"] == "speech"]
    clean = [r["wer"] for r in rows if r.get("group") == "clean"]
    noisy = [r["wer"] for r in rows if r.get("group") in ("noisy",
                                                         "noisy-phrase")]
    phrase = [r["wer"] for r in rows if r.get("group") == "phrase"]
    summary = dict(
        wer_mean=sum(sp) / len(sp) if sp else None,
        wer_worst=max(sp) if sp else None,
        wer_clean=sum(clean) / len(clean) if clean else None,
        wer_noisy=sum(noisy) / len(noisy) if noisy else None,
        wer_phrase=sum(phrase) / len(phrase) if phrase else None,
        phantoms=sum(1 for r in rows if r["kind"] == "silence" and r["hyp"]),
        phrases=sum(r["phrases"] for r in rows),
        asr_secs=round(sum(r["secs"] for r in rows), 1),
    )
    return rows, summary


def write_report(out_dir, results):
    os.makedirs(out_dir, exist_ok=True)
    tsv = os.path.join(out_dir, "results.tsv")
    with open(tsv, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(["pipeline", "clip", "kind", "group", "wer", "phrases", "secs",
                    "ref", "hyp"])
        for pname, rows, _s in results:
            for r in rows:
                w.writerow([pname, r["clip"], r["kind"], r.get("group", ""),
                            "" if r["wer"] is None else "%.3f" % r["wer"],
                            r["phrases"], r["secs"], r["ref"], r["hyp"]])
    f = lambda v: "-" if v is None else "%.3f" % v  # noqa: E731
    lines = ["# Pipeline comparison", "",
             "| pipeline | WER clean | WER phrases | WER noisy | WER worst | phantoms | phrases | ASR s |",
             "|---|---|---|---|---|---|---|---|"]
    for pname, _rows, s in results:
        lines.append("| %s | %s | %s | %s | %s | %d | %d | %s |" % (
            pname, f(s["wer_clean"]), f(s["wer_phrase"]), f(s["wer_noisy"]),
            f(s["wer_worst"]), s["phantoms"], s["phrases"], s["asr_secs"]))
    md = os.path.join(out_dir, "summary.md")
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return md, tsv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus-dir", default=os.environ.get("REF_CLIPS",
                                                           DEFAULT_REF))
    ap.add_argument("--only", action="append", default=None,
                    help="variant name (repeatable); default: all")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    names = a.only or list(PIPELINES)
    for n in names:
        if n not in PIPELINES:
            raise SystemExit("unknown variant %r; have: %s"
                             % (n, ", ".join(PIPELINES)))
    speech, silence = load_corpus(a.corpus_dir)
    print("corpus: %d speech clips (%d noisy), %d silence/click/phantom clips"
          % (len(speech), sum(1 for s in speech if "noisy" in s[3]),
             len(silence)))
    asr = rw.load_asr()
    vad_model = vad_mod.SileroVAD(rw.VAD_MODEL)
    results = []
    for n in names:
        rows, s = run_variant(PIPELINES[n], asr, vad_model, speech, silence)
        results.append((n, rows, s))
        print("%-30s WER clean %s noisy %s  phantoms %d  phrases %d" % (
            n, "-" if s["wer_clean"] is None else "%.3f" % s["wer_clean"],
            "-" if s["wer_noisy"] is None else "%.3f" % s["wer_noisy"],
            s["phantoms"], s["phrases"]))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = a.out or os.path.join(APP, "bench", "results", stamp)
    md, tsv = write_report(out, results)
    print("wrote", md)
    print("wrote", tsv)


if __name__ == "__main__":
    main()
