r"""Transcribe a folder of WAV clips with ONE engine, write JSON {file: text}.

Each engine needs its own Python environment, so gold_labels.py calls this
script once per engine with the right interpreter:
  parakeet  - the app venv (onnx_asr, the app's model)
  whisper   - eval venv (faster-whisper, large-v3-turbo, int8, CPU)
  orukeet   - eval venv (sherpa-onnx transducer, OpenWhispr's model)

    <python> tools\transcribe_engine.py --engine whisper --clips DIR --out F.json
"""
import argparse
import glob
import json
import os
import sys
import wave

import numpy as np

SR = 16000
APP = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EVAL = os.environ.get("EVAL_DIR", os.path.abspath(os.path.join(
    APP, "..", "mobile_flash2_recover", "runtimes", "dictation-eval")))
WHISPER_DIR = os.path.join(EVAL, "models", "faster-whisper-large-v3-turbo")
ORUKEET_DIR = os.environ.get("ORUKEET_DIR", os.path.join(
    os.path.expanduser("~"), ".cache", "openwhispr", "parakeet-models",
    "orukeet-v0.1.0"))


def read_wav(path):
    with wave.open(path) as w:
        assert w.getframerate() == SR and w.getnchannels() == 1
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    return x.astype(np.float32) / 32768.0


def engine_parakeet():
    import onnx_asr
    snaps = sorted(glob.glob(os.path.join(APP, "models", "hub",
                   "models--istupakov--parakeet-tdt-0.6b-v3-onnx",
                   "snapshots", "*")))
    m = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", path=snaps[0],
                            quantization="int8")
    return lambda a: m.recognize(a, sample_rate=SR)


def engine_orukeet():
    import sherpa_onnx
    d = ORUKEET_DIR
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=os.path.join(d, "encoder.int8.onnx"),
        decoder=os.path.join(d, "decoder.int8.onnx"),
        joiner=os.path.join(d, "joiner.int8.onnx"),
        tokens=os.path.join(d, "tokens.txt"),
        num_threads=4, sample_rate=SR, decoding_method="greedy_search",
        model_type="nemo_transducer", provider="cpu")

    def decode(a):
        s = rec.create_stream()
        s.accept_waveform(SR, a)
        rec.decode_stream(s)
        return s.result.text
    return decode


def engine_whisper():
    from faster_whisper import WhisperModel
    m = WhisperModel(WHISPER_DIR, device="cpu", compute_type="int8",
                     local_files_only=True, cpu_threads=4)

    def decode(a):
        # Language auto-detect, as the eval harness' plain 'whisper' engine.
        segs, _info = m.transcribe(a, beam_size=5, vad_filter=False,
                                   condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs).strip()
    return decode


ENGINES = {"parakeet": engine_parakeet, "orukeet": engine_orukeet,
           "whisper": engine_whisper}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True, choices=sorted(ENGINES))
    ap.add_argument("--clips", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    files = sorted(glob.glob(os.path.join(a.clips, "*.wav")))
    decode = ENGINES[a.engine]()
    out = {}
    for f in files:
        out[os.path.basename(f)] = decode(read_wav(f))
        print("%s: %s" % (a.engine, os.path.basename(f)), file=sys.stderr,
              flush=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print("wrote %d texts to %s" % (len(out), a.out))


if __name__ == "__main__":
    main()
