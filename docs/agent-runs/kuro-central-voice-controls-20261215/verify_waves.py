"""Verify recorded audio and compare the two silent inserts. No model or network."""
import hashlib
import json
from pathlib import Path
import sys
import wave
import numpy as np

root = Path(sys.argv[1])
record = json.loads((root / "measurements.json").read_bytes())
comparisons = {}
for voice, cases in record["cases"].items():
    data = {}
    for case, row in cases.items():
        path = root / (voice + "-" + case + ".wav")
        assert hashlib.sha256(path.read_bytes()).hexdigest() == row["wav"]["sha256"]
        with wave.open(str(path)) as w:
            rate = w.getframerate()
            assert rate == 32000 and w.getnchannels() == 1 and w.getsampwidth() == 2
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64)
            assert len(pcm) == w.getnframes() == row["wav"]["frames"]
            assert np.any(pcm) and not np.any(pcm[-row["receipt"]["tail_frames"]:])
            data[case] = pcm
    base, pause = data["base"], data["pause"]
    step = cases["pause"]["receipt"]["tail_frames"] - cases["base"]["receipt"]["tail_frames"]
    assert len(pause) - len(base) == step * 2
    nonzero = np.flatnonzero(base)
    offset = nonzero[np.argmax(np.diff(nonzero))+1]
    assert not np.any(pause[offset:offset+step]) and not np.any(pause[-step:])
    aligned = np.r_[pause[:offset], pause[offset+step:-step]]
    def compare(a,b):
        return dict(differing_samples=int(np.count_nonzero(a-b)), max_abs=int(np.max(abs(a-b))),
                    correlation=float(np.corrcoef(a,b)[0,1]))
    comparisons[voice] = dict(wavs=len(data), extra_frames_per_gap=step,
        second_onset_frame=int(offset), repeated_vs_first=compare(base,data["repeat"]),
        aligned_pause_vs_first=compare(base,aligned), aligned_pause_vs_repeat=compare(data["repeat"],aligned))
print(json.dumps(comparisons, indent=2))
