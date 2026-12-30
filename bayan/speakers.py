"""Who speaks when: NVIDIA Nemotron 3 diarization, as used by noScribe. Optional (`uv sync --extra speakers`)."""

import importlib.util
from pathlib import Path

from . import models


def available() -> bool:
    return all(importlib.util.find_spec(name) for name in ("soundfile", "torch", "transformers"))


def find_speakers(audio: Path, report: models.Report) -> list[tuple[float, float, int]]:
    """(start, end, speaker number) turns in seconds."""
    folder = models.speaker_model(report)
    report("telling speakers apart", 0.0)
    import soundfile
    import torch
    from transformers import AutoModelForAudioFrameClassification, AutoProcessor

    # shortcut: the features of the whole recording are computed in one pass, about 2.5 GB of memory
    # per hour; compute them in chunks as noScribe does if recordings get much longer than two hours.
    processor = AutoProcessor.from_pretrained(folder, local_files_only=True)
    samples, rate = soundfile.read(audio, dtype="float32")
    inputs = processor(samples, sampling_rate=rate)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModelForAudioFrameClassification.from_pretrained(folder, local_files_only=True).to(device).eval()
    inputs = inputs.to(device, dtype=model.dtype)
    with torch.inference_mode():
        logits = model(**inputs).logits
    turns = processor.extract_speaker_dict(logits, inputs["attention_mask"], threshold=0.5)[0]
    return sorted((turn["Start"], turn["End"], int(turn["Speaker"])) for turn in turns)


def label_words(words: list[dict], turns: list[tuple[float, float, int]]) -> None:
    """Give each word the speaker who talks most during it; a word in a gap keeps the previous speaker."""
    names: dict[int, str] = {}
    current, first = None, 0
    for word in words:
        while first < len(turns) and turns[first][1] < word["s"] - 60:
            first += 1
        overlap: dict[int, float] = {}
        for start, end, speaker in turns[first:]:
            if start >= word["e"]:
                break
            overlap[speaker] = overlap.get(speaker, 0) + max(0.0, min(end, word["e"]) - max(start, word["s"]))
        if any(overlap.values()):
            current = max(overlap, key=overlap.get)
        if current is not None:
            word["speaker"] = names.setdefault(current, f"Speaker {len(names) + 1}")
