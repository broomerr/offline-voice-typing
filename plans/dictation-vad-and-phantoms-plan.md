# Dictation VAD and phantoms: plan and retrospective

Status: stages 1-8 done. Stage 9 (real recordings, live run, alternative VAD)
is the plan going forward. Current state and open issues are in
`dictation-progress.md`. This file records what was done, why, and what the
evidence was, so the next agent does not repeat it.

Goal from the user: fewer phantom words (text typed from noise or silence)
while real speech, in Russian, Ukrainian and English, is still recognised
correctly. The pipeline must adapt to changes in input level and noise.

## Stage 1: engine comparison (2026-12-09, eval harness)

- Input: an earlier agent's report comparing Whisper large-v3-turbo, Parakeet,
  Orukeet and OpenWhispr. Part of it was a misreading (E1 read twice); the
  first E1 attempt was excluded.
- Reference clips: R1, R2 (Russian), U1, U2 (Ukrainian), E1, E2 (English), M1.
  Round 1 at input level 94, round 2 at about 55.
- Results (WER, n=7): round 1 parakeet 0.141, orukeet 0.141, whisper 0.116;
  round 2 parakeet 0.341, orukeet 0.392, whisper 0.469 (0.248 with language rescoring).
- Whisper's language auto-detect failed on English and Ukrainian. Rescoring
  (decode each candidate language, keep the best average log-probability) fixed
  E2 and U2 but produced a hallucination on U1 ("Дякую за перегляд!"). Not used in the app.
- Whisper pads every clip to 30 s, so it costs about 9 s on this CPU even for
  3 s clips. Not usable for live dictation.
- Capture paths (MME 16k and 44.1k, WASAPI default and auto-convert) gave
  identical signals within 0.1 dB. Capture is not the quality gap.
- No NVIDIA GPU. Intel iGPU options (whisper.cpp Vulkan, OpenVINO) not tried.
- Output: `artifacts\dictation-eval\RESULTS-2026-12-09.md`.

## Stage 2: term replacements

- `replacements.txt` applies word-boundary, case-insensitive replacements after
  recognition, longest pattern first.
- Added "Victron Energy" mishearings from the 2026-12-09 reference recording
  (`электрон энергии`, `электронной энергии`, `электрон энерджи`, `electron energy`).
  Checked with a re-implemented matcher. **These rules are no longer in the file** (open issue 1).

## Stage 3: audit of the mark (ctrl+alt+b) audio buffer

- The user asked whether a buffer exists so that a mark saves the audio from
  before the press. It already did: a 15-second ring buffer in memory, written
  on mark. The after-mark (`MARK_AFTER`, 10 s) also existed.
- Added `MARK_BEFORE` (default 15, range 5-120) so a late-noticed error can be
  captured. Memory cost about 32 KB per second.

## Stage 4: phantom filters (first pass)

- Phantoms seen: "I Mm-hmm Well Yeah Yeah" (not spoken, decoded from noise).
- Archived phrases showed the cause: quiet noise (peak 0.15-0.2, RMS 0.013)
  is lifted by the per-phrase gain to peak 0.5 before recognition.
- Added `INTERJECTIONS` (English and Ukrainian/Russian filler words). Three or
  more in a row are dropped at any loudness; one or two only on quiet or short
  phrases. Added "дякую за перегляд" to the known phantoms.
- Limit: this is a text rule. It cannot stop a noise burst that the model turns
  into real-looking words.

## Stage 5: gain analysis

- Per-phrase gain lifts noise as much as speech. Proposed: gain from the
  microphone's running speech level (`phrase_gain` in `audio_rules.py`), with
  a clipping guard.
- Finding (on archived phrases): a shared reference still gives quiet phrases
  more gain than loud ones (4.2x against 2x). Level alone cannot separate quiet
  noise from quiet speech. A speech/no-speech decision is needed, which led to stage 6.

## Stage 6: Silero VAD and segmenter refactor

- Existing VAD was an energy gate with a running noise floor (`rms > floor * 3.5`).
- Added Silero VAD v5 (ONNX, `vad.py`, model in `models\silero\`). Silero
  needs 512-sample chunks with 64 samples of context and a state tensor; both are handled.
- Moved the segmenter into `segmenter.py` (pure, testable). Decisions per
  512-sample chunk, with hysteresis (open at p >= 0.5, keep at p >= 0.35).
  Phrase checks: too short, too quiet vs floor, too little voiced time, and no
  chunk reaching `VAD_PHRASE_MIN` (0.6).
- Evidence: on archived phrases, phantom outputs ("Yeah", "Mm.", "Okay.") had
  mean VAD probability 0.04-0.14; real speech 0.2-0.8. Synthetic noise gave no
  phrases in either mode.
- Reference clips: VAD mean WER 0.233 against 0.235 for the energy gate on
  round 1; round 2 0.262 against 0.322 (both with the new gain).

## Stage 7: replay tool and automated tests

- `tools/replay_wav.py` runs a WAV through segmenter, gain, Parakeet and the
  filter (no keyboard or microphone). Used by the tests and the benchmark.
- Tests (unittest, no pytest installed): `test_audio_rules.py` (rules),
  `test_segmenter.py` (scripted fake VAD), `test_models.py` (real Silero and
  Parakeet; skips if files are missing), `test_bench.py` (structure).
- Test design lesson: a steady tone never clears the peak-to-floor gate, which is
  correct. Speech in tests is a noise burst after silence.
- Last run: 104 tests OK.

## Stage 8: benchmark, gold labels, and the selection

- `tools/bench_pipelines.py` runs the same corpus through seven named pipelines.
  Corpus: reference clips, noisy copies (10 dB), labelled review phrases and
  their noisy copies, synthetic silence, hum and clicks, and the phantom phrase.
- `tools/review_marks.py` runs the current pipeline over saved mark audio and
  writes one clip per phrase, for labelling.
- `tools/transcribe_engine.py` transcribes clips with one engine (Parakeet, Whisper
  turbo, Orukeet). Each engine needs its own venv; see the progress file.
- Gold labels: 14 speech phrases with gold (two whispered clips added after user notes), 1 phantom (confirmed by user). Latest bench: `bench\results\20261211-165309`. Sources in the
  `gold_source` column. Engine consensus was wrong for two clips (`13-50-22`,
  `13-50-49`); reference sentences and user notes fixed those.
- Selected: VAD + per-phrase gain + interjection rule + phrase check at 0.6.
  Table and reasoning in `dictation-progress.md`. The app's default `GAIN_MODE`
  was changed back to `phrase`.
- Why not the others: speech-level gain was 1-2 clips worse on every WER
  measure; VAD phrase-check values changed nothing in this corpus.

## Decisions and their reasons (quick reference)

| Decision | Reason | Evidence to revisit |
|---|---|---|
| Silero VAD as the voice gate | Energy gate cannot separate quiet speech from quiet noise | Phrase WER 0.270 -> 0.109 |
| Per-phrase gain | Best WER in the benchmark | 0.233 vs 0.246 clean, 1-2 clips |
| Interjection rule (3+ words dropped anywhere) | Non-speech runs of filler words | Only phantom evidence is one clip |
| `VAD_PHRASE_MIN = 0.6` | Keeps phrases with no speech peak out | Not triggered by any corpus clip |
| Ring buffer 15 s, configurable | Errors are noticed late | User feedback |
| Whisper not in the live app | 9 s fixed cost per clip on this CPU | Round 2 timing |
| Rescoring not used | Hallucinated on U1 | Round 2 result |

## Stage 9: next steps (plan)

Entry conditions: the open issues in `dictation-progress.md`.

1. **Restore or confirm the Victron rules** (issue 1). Check `glossary.py` first.
   Add a benchmark case for "Victron Energy" so it is tested, not assumed.
2. **Live run**: start the app, dictate, check the log for the lines listed in
   the progress file. Fix errors before tuning.
3. **Real recordings**: ask the user for a session of English and Russian
   sentences, room noise, keyboard typing, and marks. Add the clips with gold
   text to `bench`. Gold must come from reference sentences or user notes.
4. **Phantom case**: get the user's phantom mark with its audio. Add it as a
   phantom clip. Check that it is caught by the VAD path (not only by length).
5. **Language**: test a language hint or detection for Ukrainian, since
   Parakeet outputs Russian for it. Measure on the labelled clips.
6. **Alternative VAD**: only after step 4. Candidates: webrtcvad, TEN VAD, or
   Silero with different thresholds. Run the same bench and compare phantoms,
   not only WER.
7. **Decide `VAD_PHRASE_MIN`** and the interjection rule on the new data.
   Change defaults only with a bench result that shows the change.
8. Commit only when the user asks. Decide whether `bench\results` goes to git
   or stays local.

## Working rules used in this work

- Test every change on the same bench; keep the table in `summary.md`.
- Gold labels must say where they came from. Engine agreement alone was wrong twice.
- Do not change the live app's default without a bench result that shows it.
- Use `python -X utf8` on Windows for Cyrillic output; `-I` disables the
  `PYTHON*` environment variables, so pass `-X utf8` separately.
- Keep CRLF line endings in `dictate.py` and `settings.txt`; splice with bytes
  or Python, not with partial edits, to avoid mixed endings.
