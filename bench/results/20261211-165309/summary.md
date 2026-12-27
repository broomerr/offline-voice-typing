# Pipeline comparison

| pipeline | WER clean | WER phrases | WER noisy | WER worst | phantoms | phrases | ASR s |
|---|---|---|---|---|---|---|---|
| baseline-energy-phrase-gain | 0.301 | 0.322 | 0.912 | 1.000 | 0 | 45 | 34.0 |
| energy-speech-gain | 0.276 | 0.322 | 0.898 | 1.000 | 0 | 45 | 33.3 |
| vad-speech-gain | 0.246 | 0.208 | 0.855 | 1.000 | 0 | 46 | 36.4 |
| vad-phrase-min-0.5 | 0.246 | 0.208 | 0.855 | 1.000 | 0 | 46 | 39.2 |
| vad-phrase-min-0.7 | 0.246 | 0.208 | 0.855 | 1.000 | 0 | 46 | 40.9 |
| vad-no-phrase-check | 0.246 | 0.208 | 0.855 | 1.000 | 0 | 46 | 150.3 |
| vad-phrase-gain | 0.233 | 0.192 | 0.846 | 1.083 | 0 | 46 | 211.0 |
