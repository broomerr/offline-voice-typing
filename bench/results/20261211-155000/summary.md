# Pipeline comparison

| pipeline | WER clean | WER noisy | WER worst | phantoms (silence/clicks) | phrases | ASR s |
|---|---|---|---|---|---|---|
| baseline-energy-phrase-gain | 0.301 | 0.840 | 1.000 | 0 | 23 | 33.4 |
| energy-speech-gain | 0.276 | 0.861 | 1.000 | 0 | 23 | 32.6 |
| vad-speech-gain | 0.246 | 0.806 | 1.000 | 0 | 20 | 31.4 |
| vad-phrase-min-0.5 | 0.246 | 0.806 | 1.000 | 0 | 20 | 32.4 |
| vad-phrase-min-0.7 | 0.246 | 0.806 | 1.000 | 0 | 20 | 33.3 |
| vad-no-phrase-check | 0.246 | 0.806 | 1.000 | 0 | 20 | 30.5 |
| vad-phrase-gain | 0.233 | 0.806 | 1.000 | 0 | 20 | 32.9 |
