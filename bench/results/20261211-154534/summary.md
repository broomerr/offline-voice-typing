# Pipeline comparison

| pipeline | WER mean | WER worst | phantoms (silence clips) | phrases | ASR s |
|---|---|---|---|---|---|
| baseline-energy-phrase-gain | 0.301 | 0.917 | 0 | 17 | 46.4 |
| energy-speech-gain | 0.276 | 0.917 | 0 | 17 | 55.8 |
| vad-speech-gain | 0.246 | 0.917 | 0 | 16 | 25.2 |
| vad-phrase-min-0.5 | 0.246 | 0.917 | 0 | 16 | 26.5 |
| vad-phrase-min-0.7 | 0.246 | 0.917 | 0 | 16 | 28.0 |
| vad-no-phrase-check | 0.246 | 0.917 | 0 | 16 | 31.2 |
| vad-phrase-gain | 0.233 | 0.917 | 0 | 16 | 36.4 |
