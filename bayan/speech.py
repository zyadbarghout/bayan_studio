"""Speech recognition with word timings, in a separate process.

Cohere Transcribe 2 for the languages it knows, Whisper for the others.
The process design is noScribe's (github.com/kaixxx/noScribe): memory is freed when it ends, and
stopping a lecture is simply ending the process. The Whisper settings come from both projects.
"""

import multiprocessing
import queue
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

from . import models
from .arabic import normalize

# Fewer than half of Whisper's errors on Arabic sermons, and many times faster on an ordinary graphics chip.
COHERE = {"ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh"}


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


def pieces(speech: list[tuple[float, float]], duration: float, longest: float = 120.0) -> list[tuple[float, float]]:
    """Cut a long recording in its pauses, so that progress can be shown and no word is split."""
    cuts = [0.0]
    for before, after in zip(speech, speech[1:], strict=False):
        if after[1] - cuts[-1] > longest:
            cuts.append((before[1] + after[0]) / 2)
    return list(zip(cuts, [*cuts[1:], duration], strict=True))


def compare(words: list[Word], other: list[Word]) -> list[Word]:
    """Words of two models: what only one of them heard gets a low probability, so that a person checks it."""
    keys, other_keys = ([normalize(word[0]) for word in heard] for heard in (words, other))
    result: list[Word] = []
    for change, first, last, other_first, other_last in SequenceMatcher(None, keys, other_keys, autojunk=False).get_opcodes():
        chosen = other[other_first:other_last] if change == "insert" else words[first:last]
        result += [(text, start, end, 1.0 if change == "equal" else 0.3) for text, start, end, _ in chosen]
    return result


def _speech(samples, pause: int) -> list[tuple[float, float]]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    parts = get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=pause, speech_pad_ms=0))
    return [(part["start"] / 16000, part["end"] / 16000) for part in parts]


def _finish(messages, samples, words: list[Word], speech: list[tuple[float, float]], listen: Callable) -> None:
    """Second listen: models sometimes skip speech. Hear every skipped part again on its own."""
    gaps = unheard(speech, words)
    extra: list[Word] = []
    for number, (start, end) in enumerate(gaps):
        offset = max(0.0, start - 0.2)
        extra += [(text, first + offset, last + offset, probability)
                  for text, first, last, probability in listen(samples[int(offset * 16000):int((end + 0.2) * 16000)])]
        messages.put(("progress", 0.9 + 0.1 * (number + 1) / len(gaps)))
    messages.put(("words", snap_to_pauses(merge(words, extra), _speech(samples, 250))))


def _cohere(messages, audio: str, files: tuple[Path, Path], language: str, terms: str) -> None:
    """The large model's words; the small one listens too, because Cohere's models do not say how sure they are."""
    import transcribe_cpp

    samples = read_wav(audio)
    speech = _speech(samples, 500)

    def decode(backend: str) -> None:
        with transcribe_cpp.Model(files[0], backend=backend) as large, transcribe_cpp.Model(files[1], backend=backend) as small, \
                large.session() as first, small.session() as second:
            def listen(part) -> list[Word]:
                heard = [[(f" {word.text}", word.t0_ms / 1000, word.t1_ms / 1000, 1.0)
                          for word in session.run(part, language=language, timestamps="word").words] for session in (first, second)]
                return compare(*heard)

            words: list[Word] = []
            for start, end in pieces(speech, len(samples) / 16000):
                words += [(text, begin + start, stop + start, probability)
                          for text, begin, stop, probability in listen(samples[int(start * 16000):int(end * 16000)])]
                messages.put(("progress", 0.9 * end * 16000 / len(samples)))
            _finish(messages, samples, words, speech, listen)

    try:
        decode("auto")
    except transcribe_cpp.TranscribeError:
        decode("cpu")  # a graphics driver that is too old, or too little graphics memory


def _whisper(messages, audio: str, model_path: Path, language: str | None, terms: str) -> None:
    import os

    import ctranslate2
    from faster_whisper import WhisperModel

    samples = read_wav(audio)
    # Earlier text is not fed back: in long recordings that makes Whisper loop on one phrase.
    common = {"beam_size": 5, "word_timestamps": True, "condition_on_previous_text": False}

    def decode(device: str) -> None:
        model = WhisperModel(str(model_path), device=device, compute_type="float16" if device == "cuda" else "int8",
                             cpu_threads=min(8, os.cpu_count() or 4))
        # Only the lecture's own names are passed as hints. General religious words made Whisper skip whole passages.
        segments, info = model.transcribe(
            samples, language=language, hotwords=terms or None, hallucination_silence_threshold=1.0,
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 400}, **common)
        messages.put(("language", info.language))

        def clean(words: list[Word]) -> list[Word]:
            return without_stock_phrases(words) if info.language == "ar" else words

        def listen(part) -> list[Word]:
            again, _ = model.transcribe(part, language=info.language, **common)
            return clean([(word.word, word.start, word.end, word.probability) for segment in again for word in segment.words or ()])

        words: list[Word] = []
        for segment in segments:
            words += [(word.word, word.start, word.end, word.probability) for word in segment.words or ()]
            messages.put(("progress", 0.9 * segment.end / max(info.duration, 0.1)))
        _finish(messages, samples, clean(words), _speech(samples, 500), listen)

    device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
    try:
        decode(device)
    except RuntimeError:
        if device == "cpu":
            raise
        decode("cpu")  # missing or incompatible NVIDIA libraries


def _worker(messages, listener: Callable, *arguments) -> None:
    try:
        listener(messages, *arguments)
        messages.put(("done", None))
    except Exception as error:
        messages.put(("error", f"{type(error).__name__}: {error}"))


def transcribe(audio: Path, language: str | None, terms: str, report: models.Report) -> tuple[list[dict], str, str]:
    """Words as {"w": text, "s": start, "e": end, "p": probability}, the spoken language, and the model's name."""
    if language in COHERE:
        listener, files, name = _cohere, models.cohere(report), "Cohere Transcribe 2"
    else:
        listener, files, name = _whisper, models.whisper(report), "Whisper large-v3"
    context = multiprocessing.get_context("spawn")
    messages = context.Queue()
    process = context.Process(target=_worker, args=(messages, listener, str(audio), files, language, terms), daemon=True)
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
                report("listening", done)
                continue
            if kind == "language":
                language = value
            elif kind == "progress":
                done = value
                report("listening", done)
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
                return words, language or "", name
    finally:
        process.terminate()
        process.join()
