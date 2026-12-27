"""Silero VAD (ONNX, v5) - probability of speech per 512-sample chunk at 16 kHz.

Pure module (no GUI, no keyboard hooks) so tests can drive it directly.
The model file is models/silero/silero_vad.onnx; the app never downloads it
by itself (same rule as the recognition model).

Silero v5 expects 64 samples of left context before each 512-sample chunk
and carries a recurrent state tensor between calls; both are kept here.
"""
from pathlib import Path

import numpy as np

CHUNK = 512          # samples per decision at 16 kHz (32 ms)
CONTEXT = 64         # samples of left context the v5 model needs
SR = 16000


class SileroVAD:
    def __init__(self, path, threads=1):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(
            str(Path(path)), sess_options=so,
            providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self):
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._ctx = np.zeros((1, CONTEXT), dtype=np.float32)

    def prob(self, chunk):
        """Speech probability (0..1) for exactly CHUNK float samples in -1..1."""
        x = np.asarray(chunk, dtype=np.float32).reshape(1, CHUNK)
        frame = np.concatenate([self._ctx, x], axis=1)
        out, self._state = self._sess.run(
            None, {"input": frame, "state": self._state,
                   "sr": np.array(SR, dtype=np.int64)})
        self._ctx = frame[:, -CONTEXT:]
        return float(out.reshape(-1)[0])
