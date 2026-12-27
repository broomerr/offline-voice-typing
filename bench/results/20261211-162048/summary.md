# Pipeline comparison

| pipeline | WER clean | WER phrases | WER noisy | WER worst | phantoms | phrases | ASR s |
|---|---|---|---|---|---|---|---|
| baseline-energy-phrase-gain | 0.301 | 0.270 | 0.907 | 1.000 | 0 | 45 | 65.8 |
| energy-speech-gain | 0.276 | 0.270 | 0.892 | 1.000 | 0 | 45 | 62.6 |
| vad-speech-gain | 0.246 | 0.109 | 0.851 | 1.000 | 0 | 46 | 70.1 |
| vad-phrase-min-0.5 | 0.246 | 0.109 | 0.851 | 1.000 | 0 | 46 | 99.2 |
| vad-phrase-min-0.7 | 0.246 | 0.109 | 0.851 | 1.000 | 0 | 46 | 78.2 |
| vad-no-phrase-check | 0.246 | 0.109 | 0.851 | 1.000 | 0 | 46 | 65.8 |
| vad-phrase-gain | 0.233 | 0.092 | 0.842 | 1.083 | 0 | 46 | 89.9 |
