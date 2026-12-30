"""Speech recognition with word timings, in a separate process.

The process design is noScribe's (github.com/kaixxx/noScribe): memory is freed when it ends, and
stopping a lecture is simply ending the process. The decoding settings come from both projects.
"""

import multiprocessing
import queue
from collections.abc import Callable
from pathlib import Path

from .arabic import normalize


def read_wav(path: str):
    """Samples of our own 16 kHz mono WAV. faster-whisper's loader breaks with PyAV releases newer than it."""
    import wave

    import numpy

    with wave.open(path) as audio:
        return numpy.frombuffer(audio.readframes(audio.getnframes()), numpy.int16).astype(numpy.float32) / 32768


Word = tuple[str, float, float, float]  # text, start, end, probability

# Whisper learned these from YouTube subtitles and writes them over speech it could not follow.
_STOCK_PHRASES = [normalize(phrase).split() for phrase in (
    "لا تنسوا الاشتراك في القناة", "اشتركوا في القناة", "اشترك في القناة", "ترجمة نانسي قنقر", "شكرا للمشاهدة", "شكرا على المشاهدة")]


def without_stock_phrases(words: list[Word]) -> list[Word]:
    keys = [normalize(word[0]) for word in words]
    kept, index = [], 0
    while index < len(words):
        phrase = next((phrase for phrase in _STOCK_PHRASES if keys[index:index + len(phrase)] == phrase), None)
        if phrase is None:
            kept.append(words[index])
        index += len(phrase or [0])
    return kept


def unheard(speech: list[tuple[float, float]], words: list[Word], shortest: float = 1.2) -> list[tuple[float, float]]:
    """Stretches of speech that have no words."""
    gaps = []
    # A single "word" of many seconds usually hides skipped speech.
    heard = sorted((start - 0.3, (end if end - start <= 4 else start + 1) + 0.3) for _, start, end, _ in words)
    for start, end in speech:
        for first, last in heard:
            if last <= start:
                continue
            if first >= end:
                break
            if first - start >= shortest:
                gaps.append((start, first))
            start = max(start, last)
        if end - start >= shortest:
            gaps.append((start, end))
    return gaps


def merge(words: list[Word], extra: list[Word]) -> list[Word]:
    """Add words from a second listen, without repeating a word at the seam."""
    result: list[Word] = []
    for word in sorted([*words, *extra], key=lambda word: word[1]):
        previous = result[-1] if result else None
        if previous and (word in extra) != (previous in extra) and normalize(word[0]) == normalize(previous[0]):
            continue
        if previous and previous[2] > word[1]:
            result[-1] = (previous[0], previous[1], max(previous[1] + 0.01, word[1]), previous[3])
        result.append(word)
    return result


def snap_to_pauses(words: list[Word], speech: list[tuple[float, float]]) -> list[Word]:
    """Whisper hides a pause inside the word beside it. Captions are cut at pauses, so take them out again."""
    pauses = [(before[1], after[0]) for before, after in zip(speech, speech[1:], strict=False)]
    result, number = [], 0
    for text, start, end, probability in words:
        while number < len(pauses) and pauses[number][1] <= start:
            number += 1
        for quiet, loud in pauses[number:]:
            if quiet >= end:
                break
            if quiet - start < end - loud:
                start = max(start, min(loud, end - 0.05))  # the word is spoken after the pause
            else:
                end = max(start + 0.05, quiet)
                break
        result.append((text, start, end, probability))
    return result


def _decode(messages, audio: str, model_path: str, language: str | None, hotwords: str, device: str) -> None:
    import os

    from faster_whisper import WhisperModel
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    model = WhisperModel(model_path, device=device, compute_type="float16" if device == "cuda" else "int8",
                         cpu_threads=min(8, os.cpu_count() or 4))
    samples = read_wav(audio)
    # Earlier text is not fed back: in long recordings that makes Whisper loop on one phrase.
    common = {"beam_size": 5, "word_timestamps": True, "condition_on_previous_text": False}
    segments, info = model.transcribe(
        samples, language=language, hotwords=hotwords or None, hallucination_silence_threshold=1.0,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 400}, **common)
    messages.put(("language", info.language))
    words: list[Word] = []
    for segment in segments:
        words += [(word.word, word.start, word.end, word.probability) for word in segment.words or ()]
        messages.put(("progress", 0.9 * segment.end / max(info.duration, 0.1)))

    # Second listen: Whisper sometimes skips speech. Hear every skipped part again on its own.
    if info.language == "ar":
        words = without_stock_phrases(words)
    def speech(pause: int) -> list[tuple[float, float]]:
        parts = get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=pause, speech_pad_ms=0))
        return [(part["start"] / 16000, part["end"] / 16000) for part in parts]

    gaps = unheard(speech(500), words)
    extra: list[Word] = []
    for number, (start, end) in enumerate(gaps):
        offset = max(0.0, start - 0.2)
        again, _ = model.transcribe(samples[int(offset * 16000):int((end + 0.2) * 16000)], language=info.language, **common)
        found = [(word.word, word.start + offset, word.end + offset, word.probability) for segment in again for word in segment.words or ()]
        extra += without_stock_phrases(found) if info.language == "ar" else found
        messages.put(("progress", 0.9 + 0.1 * (number + 1) / len(gaps)))
    messages.put(("words", snap_to_pauses(merge(words, extra), speech(250))))


def _worker(messages, *arguments) -> None:
    try:
        import ctranslate2

        device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
        try:
            _decode(messages, *arguments, device)
        except RuntimeError:
            if device == "cpu":
                raise
            _decode(messages, *arguments, "cpu")  # missing or incompatible NVIDIA libraries
        messages.put(("done", None))
    except Exception as error:
        messages.put(("error", f"{type(error).__name__}: {error}"))


def transcribe(audio: Path, model: Path, language: str | None, terms: str, progress: Callable[[float], None]) -> tuple[list[dict], str]:
    """Words as {"w": text, "s": start, "e": end, "p": probability}, and the spoken language."""
    context = multiprocessing.get_context("spawn")
    messages = context.Queue()
    # Only the lecture's own names are passed as hints. General religious words made Whisper skip whole passages.
    process = context.Process(target=_worker, args=(messages, str(audio), str(model), language, terms), daemon=True)
    process.start()
    words: list[dict] = []
    done = 0.0
    try:
        while True:
            try:
                kind, value = messages.get(timeout=1)
            except queue.Empty:
                if not process.is_alive() and messages.empty():
                    raise RuntimeError("Speech recognition stopped unexpectedly. This usually means the computer ran out of memory.") from None
                progress(done)
                continue
            if kind == "language":
                language = value
            elif kind == "progress":
                done = value
                progress(done)
            elif kind == "words":
                for text, start, end, probability in value:
                    if words and not text.startswith(" ") and language not in ("zh", "ja", "th"):
                        # A continuation of the previous word, or its punctuation.
                        words[-1].update(w=words[-1]["w"] + text, e=round(end, 2), p=round(min(words[-1]["p"], probability), 2))
                    elif text.strip():
                        words.append({"w": text.strip(), "s": round(start, 2), "e": round(end, 2), "p": round(probability, 2)})
            elif kind == "error":
                raise RuntimeError(f"Speech recognition failed. {value}")
            else:
                return words, language or ""
    finally:
        process.terminate()
        process.join()
