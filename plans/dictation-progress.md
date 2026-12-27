# Dictation: progress and current state

Last updated: 2026-12-11. Read this first. The retrospective with every stage
and the reasoning is in `dictation-vad-and-phantoms-plan.md`.

## Where things are

| What | Where |
|---|---|
| App (code, settings, tests, tools) | `C:\projects\offline-voice-typing` |
| Eval harness and round results (2026-12-09) | `C:\projects\mobile_flash2_recover\scripts\dictation-eval\`, `artifacts\dictation-eval\`, `artifacts\dictation-eval\RESULTS-2026-12-09.md` |
| Eval runtime (Whisper large-v3-turbo, faster-whisper) | `C:\projects\mobile_flash2_recover\runtimes\dictation-eval\` (own venv) |
| Orukeet model (sherpa-onnx) | `%USERPROFILE%\.cache\openwhispr\parakeet-models\orukeet-v0.1.0\` |
| Parakeet (app model) | `models\hub\models--istupakov--parakeet-tdt-0.6b-v3-onnx\` (git-ignored) |
| Silero VAD model | `models\silero\silero_vad.onnx` (git-ignored, 2.2 MB) |
| Benchmark results | `bench\results\<stamp>\summary.md`, `results.tsv` |
| Labelled review sheet | `bench\review\20261211-160322.labeled.tsv` (same rows in `20261211-155048.tsv`) |
| Review phrase clips | `bench\review\clips-20261211-160322\` |
| Plan and retrospective | `plans\dictation-vad-and-phantoms-plan.md` |

Note: `bench\` is untracked in git (not yet committed or ignored). Decide
whether results belong in git.

## Current app state (what runs now)

Pipeline per phrase: microphone -> segmenter (Silero VAD, energy gate as
fallback) -> per-phrase gain -> Parakeet (local) -> hallucination filter
(FILLERS, interjection rule) -> term replacements -> paste.

Settings that matter (all in `settings.txt`, defaults in `dictate.py`):

- `ENGINE=local`, `LOCAL_MODEL=nemo-parakeet-tdt-0.6b-v3`, `LOCAL_THREADS=8`
- `VAD=1`, `VAD_ON=0.5`, `VAD_OFF=0.35`, `VAD_PHRASE_MIN=0.6`
- `GAIN_MODE=phrase` (`speech` = one gain from the mic's speech level, not chosen)
- `TARGET_PEAK=0.5`, `MAX_GAIN=25`
- `MARK_BEFORE=15` (seconds of audio saved before ctrl+alt+b), `MARK_AFTER=10`
- `MIN_PEAK`, `PEAK_SNR`, `MIN_VOICED`, `MIN_PHRASE` (energy-side gates, still used)

Mark (ctrl+alt+b) writes `logs\marks\<time>\` with `audio.wav` (pre-mark ring
buffer, MARK_BEFORE) and `audio_after.wav` (MARK_AFTER); `state.json` and
`stacks.txt` always. Audio only when dictation is ON.

## Benchmark result (chosen pipeline)

Run `bench\results\20261211-165309\summary.md` (latest, after label corrections), 45 speech clips (17 noisy)
+ 7 silence/click/phantom clips. Lower WER is better.

| pipeline | clean | phrases | noisy | worst | phantoms |
|---|---|---|---|---|---|
| baseline (energy gate, per-phrase gain, no interjection rule) | 0.301 | 0.322 | 0.912 | 1.000 | 0 |
| energy gate, speech-level gain | 0.276 | 0.322 | 0.898 | 1.000 | 0 |
| VAD, speech-level gain | 0.246 | 0.208 | 0.855 | 1.000 | 0 |
| VAD phrase check 0.5 / 0.7 / off | 0.246 | 0.208 | 0.855 | 1.000 | 0 |
| **VAD, per-phrase gain (selected, app default)** | **0.233** | **0.192** | **0.846** | 1.083 | 0 |

The phrases column rose after the label corrections because two whispered
clips were added (`23-36-19_00`, `_01`); both are hard for every engine.

Selected because it is best on every WER measure. The margin over
speech-level gain is 1-2 clips. VAD over the energy gate is the clear win.
Phantoms: 0 in every variant, but the corpus cannot separate them (see open issues).

## Gold labels (review sheet)

- 15 phrase clips, transcribed by Parakeet, Whisper large-v3-turbo and Orukeet.
- Gold text: reference sentence where the phrase matches one, else user
  note, else engine agreement. Source per row is in the `gold_source` column.
- 14 speech with gold, 1 phantom (`2026-12-09_13-46-45_01`: room noise and
  clamps only, confirmed by user). The two whispered clips (`23-36-19_00`,
  `_01`) were unsure and are now speech with the user's text.
- `13-46-45_00` gold is only "Програма розпізнає українську мову." (user confirmed).
- Known engine failures: all three hear "узкую" for "русскую"
  (`13-50-22`), and Parakeet outputs Russian for the Ukrainian clip (`13-50-49`).

## Tests and tools

Run from the app folder (fast tests first, model tests take ~30 s):

```
venv\Scripts\python.exe -X utf8 -I -m unittest discover -s tests -v
venv\Scripts\python.exe -X utf8 tools\bench_pipelines.py          # ~7 min, all variants
venv\Scripts\python.exe -X utf8 tools\replay_wav.py clip.wav --ref "text"
venv\Scripts\python.exe -X utf8 tools\review_marks.py              # review sheet + phrase clips
venv\Scripts\python.exe -m pyflakes dictate.py vad.py segmenter.py audio_rules.py tools tests
```

Engines for gold labels (`tools\transcribe_engine.py --engine parakeet|whisper|orukeet`):
parakeet in the app venv; whisper and orukeet in the eval runtime venv
(`EVAL_DIR` / `ORUKEET_DIR` env vars override the paths).

Last full run: 104 tests OK.

## Open issues (priority order)

1. **Victron replacement rules are missing from `replacements.txt`.** The four
   rules added on 2026-12-09 (`электрон энергии`, `электронной энергии`,
   `электрон энерджи`, `electron energy` -> `Victron Energy`) are not in the file,
   and git shows no change to it. Cause unknown; check whether the file was
   reverted, and re-add if needed. The glossary (`glossary.py`) may cover this
   instead; verify before re-adding.
2. **Phantom coverage is weak.** The only phantom clip is 0.77 s, so the
   segmenter drops it as too short before the VAD runs. No synthetic condition
   produced a phantom in any variant. The phrase check (`VAD_PHRASE_MIN`) has
   never been triggered by the corpus.
3. **The live dictation loop is not run-tested.** `dictate.py` was refactored
   (segmenter moved to `segmenter.py`, gain and filter to `audio_rules.py`).
   Only pyflakes and the unit tests cover it. Run dictation once and check
   `logs\tray.log` for `VAD: Silero ready`, `drop:` lines, and the `phrase ... gain=` lines.
4. **Ukrainian is recognised as Russian** by Parakeet in some clips. Parakeet
   has no language input. Options untested: language detection before
   choosing a model, or Whisper for Ukrainian (it had its own failures).
5. **Realistic recordings are missing.** Noise and clicks in the corpus are
   synthetic. Need a real session: English and Russian sentences, room noise,
   keyboard typing, dictation ON, marked with ctrl+alt+b.
6. **The phantom from the user's session** ("I Mm-hmm Well Yeah Yeah") is not in
   the saved audio. Reproduce it with dictation ON and mark it, then send the folder name.
7. **Other VADs not tried** (only Silero). webrtcvad, TEN VAD or a small
   classifier are candidates if Silero's noise rejection proves weak.
8. **`bench\` is untracked**, and `settings.txt` has uncommitted changes from
   before this work (`MIN_PEAK=0`, `MIN_VOICED=0`) that were not made in this
   session. Do not commit those without checking.
9. Not committed: nothing from this work is committed. Commit only when asked.

## Next steps for the next agent

1. Resolve open issue 1 (check `replacements.txt` and `glossary.py`).
2. Ask the user for a real recording session (issue 5) and for the phantom mark (issue 6).
3. Run the live app once (issue 3). Fix anything the run shows before tuning.
4. With real labelled clips, re-run `bench_pipelines.py`. Only then decide
   `VAD_PHRASE_MIN` and whether the phantom rules need changing.
5. Try one alternative VAD (issue 7) on the same bench, if the phantom coverage is fixed first.
