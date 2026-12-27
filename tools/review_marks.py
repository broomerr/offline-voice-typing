r"""Run the current pipeline over saved mark audio and write a review sheet.

Each row is one phrase the app would send to the recogniser (or a drop), with
its text. Label the rows in the 'label' column (speech / phantom / unsure) to
create ground truth for tools/bench_pipelines.py.

    venv\Scripts\python.exe -X utf8 tools\review_marks.py [--marks logs\marks]
Output: bench/review/<timestamp>.tsv
"""
import argparse
import csv
import datetime
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, APP)
import replay_wav as rw  # noqa: E402
import vad as vad_mod  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--marks", default=os.path.join(APP, "logs", "marks"))
    a = ap.parse_args()
    wavs = sorted(glob.glob(os.path.join(a.marks, "*", "audio.wav")))
    if not wavs:
        raise SystemExit("no mark audio found under %s" % a.marks)
    asr = rw.load_asr()
    vad = vad_mod.SileroVAD(rw.VAD_MODEL)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(APP, "bench", "review", stamp + ".tsv")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    clips_dir = os.path.join(APP, "bench", "review", "clips-" + stamp)
    os.makedirs(clips_dir, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(["mark", "t_start_s", "kind", "dur_s", "peak", "vad_max",
                    "text", "filler", "label", "clip"])
        for wav in wavs:
            vad.reset()
            x = rw.read_wav(wav)
            items = rw.replay(x, vad=vad, asr=asr)
            name = os.path.basename(os.path.dirname(wav))
            for i, it in enumerate(items):
                if it["kind"] == "drop":
                    w.writerow([name, i, "drop", "", "", "", it["why"], "", "", ""])
                else:
                    clip = "%s_%02d.wav" % (name, i)
                    rw.write_wav(os.path.join(clips_dir, clip), it["audio"])
                    w.writerow([name, i, "phrase", "%.2f" % it["dur"],
                                "%.3f" % it["peak"], "%.2f" % it["vad_max"],
                                it["text"] or "", int(it["filler"]), "", clip])
            print("%s: %d items" % (name, len(items)), flush=True)
    print("wrote", out)
    print("clips in", clips_dir)


if __name__ == "__main__":
    main()
