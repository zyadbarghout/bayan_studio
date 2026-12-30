"""Speechmatics is replaced by answers written after its API reference (docs.speechmatics.com/openapi/batch.yaml)."""

import json
from functools import partial

import httpx
import pytest

from bayan import pipeline, settings, speech, speechmatics

RESULTS = [
    {"type": "word", "start_time": 0.55, "end_time": 1.2, "alternatives": [{"content": "قال", "confidence": 0.95, "language": "ar", "speaker": "S1"}]},
    {"type": "word", "start_time": 1.3, "end_time": 1.8, "alternatives": [{"content": "نعم", "confidence": 0.31, "language": "ar", "speaker": "UU"}]},
    {"type": "punctuation", "start_time": 1.8, "end_time": 1.8, "attaches_to": "previous", "alternatives": [{"content": "،", "confidence": 1.0}]},
    {"type": "word", "start_time": 2.0, "end_time": 2.4, "alternatives": [{"content": "لا", "confidence": 0.9, "language": "ar", "speaker": "S2"}]},
]


@pytest.fixture
def service(monkeypatch):
    """The requests it received, and the states a job goes through."""
    requests, states = [], ["running", "offline", "offline", "done"]

    def answer(request):
        requests.append(request)
        request.read()
        if request.headers["authorization"] != "Bearer good":
            return httpx.Response(401, json={"code": 401, "error": "Permission Denied"})
        if request.method == "POST":
            return httpx.Response(201, json={"id": "job1"})
        if request.url.path.endswith("/transcript"):
            return httpx.Response(200, json={"format": "2.9", "results": RESULTS})
        state = states.pop(0) if request.method == "GET" else "deleted"
        if state == "offline":
            raise httpx.ConnectError("no internet")
        return httpx.Response(200, json={"job": {"id": "job1", "status": state}})

    monkeypatch.setattr(speechmatics.httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(speechmatics.time, "sleep", lambda seconds: None)
    return requests, states


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "audio.wav"
    path.write_bytes(b"RIFF" + bytes(200_000))
    return path


def test_a_recording_becomes_words_and_nothing_stays_there(service, audio):
    requests, _ = service
    steps = []
    words, language = speechmatics.transcribe(audio, "good", None, "ابن القيم، صحيح البخاري", True, lambda what, done: steps.append((what, done)))
    assert language == "ar"
    assert words == [{"w": "قال", "s": 0.55, "e": 1.2, "p": 0.95, "speaker": "Speaker 1"}, {"w": "نعم،", "s": 1.3, "e": 1.8, "p": 0.31, "speaker": "Speaker 1"},
                     {"w": "لا", "s": 2.0, "e": 2.4, "p": 0.9, "speaker": "Speaker 2"}]
    sent = requests[0].content
    assert audio.read_bytes() in sent
    config = json.loads(sent.split(b'name="config"')[1].split(b"\r\n\r\n")[1].split(b"\r\n")[0])
    assert config == {"type": "transcription", "transcription_config": {
        "model": "enhanced", "language": "auto", "diarization": "speaker", "additional_vocab": [{"content": "ابن القيم"}, {"content": "صحيح البخاري"}]}}
    assert 0 < max(done for what, done in steps if what.startswith("sending")) <= 1
    assert (requests[-1].method, requests[-1].url.path, requests[-1].url.params["force"]) == ("DELETE", "/v2/jobs/job1", "true")


def test_a_stopped_lecture_is_deleted_there(service, audio):
    def report(what, done):
        if what.startswith("listening"):
            raise pipeline.Stopped

    with pytest.raises(pipeline.Stopped):
        speechmatics.transcribe(audio, "good", "ar", "", False, report)
    assert service[0][-1].method == "DELETE"


@pytest.mark.parametrize(("key", "states", "reason"), [("bad", [], "did not accept the key"), ("good", ["rejected"], "could not process the recording")])
def test_this_computer_takes_over_and_says_why(service, audio, monkeypatch, key, states, reason):
    service[1][:] = states
    monkeypatch.setattr(settings, "load", lambda: {"speechmatics_key": key})
    monkeypatch.setattr(speech, "transcribe", lambda audio, language, terms, report: ([{"w": "نعم"}], language, "Cohere Transcribe 2"))
    lecture = {"engine": "speechmatics", "source": "ar", "terms": "", "speakers": False}
    words, _, heard_by = pipeline.listen(lecture, audio, lambda what, done: None)
    assert words == [{"w": "نعم"}] and heard_by.startswith("Cohere Transcribe 2, because Speechmatics") and reason in heard_by
