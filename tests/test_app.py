"""A lecture from upload to subtitled video. Only the speech and translation models are replaced."""

import subprocess
import time

import imageio_ffmpeg
import pytest
from fastapi.testclient import TestClient

from bayan import pipeline, references, settings, speech, speechmatics
from bayan.server import app

SPOKEN = "قال ربنا سبحانه إن مع العسر يسرا فاصبروا يا عباد الله"


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "درس الصبر.mkv"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:d=8", "-f", "lavfi", "-i", "sine=d=8",
                    "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)
    return path


@pytest.fixture
def client(monkeypatch):
    def transcribe(audio, language, terms, report):
        assert len(speech.read_wav(str(audio))) == pytest.approx(6 * 16000, rel=0.02)  # 8 s from 0:02
        report("listening", 0.5)
        return [{"w": word, "s": index * 0.5, "e": index * 0.5 + 0.4, "p": 0.9} for index, word in enumerate(SPOKEN.split())], "ar", "test"

    monkeypatch.setattr(speech, "transcribe", transcribe)
    monkeypatch.setattr(references, "hadith", lambda report: None)
    monkeypatch.setattr(pipeline, "translate", lambda text, source, target, **_: {"text": f"[{target}] {text}", "by": "test"})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


def wait(client, lecture_id, status="ready"):
    for _ in range(300):
        lecture = client.get(f"/api/lectures/{lecture_id}").json()
        if lecture["status"] in (status, "failed"):
            assert lecture["status"] == status, lecture["error"]
            return lecture
        time.sleep(0.1)
    raise AssertionError(f"still {lecture['status']}: {lecture['step']}")


def test_a_lecture_from_upload_to_subtitled_video(client, video):
    lecture_id = client.post("/api/lectures", json={"languages": ["en"], "start": 2}).json()["id"]
    assert client.put(f"/api/lectures/{lecture_id}/file", params={"name": video.name}, content=video.read_bytes()).status_code == 200
    lecture = wait(client, lecture_id)
    assert lecture["title"] == "درس الصبر"
    before, verse, after = lecture["segments"]
    assert before["start"] == 2.0  # times count from the start of the recording, not of the chosen part
    assert verse["ref"]["reference"] in ("94:5", "94:6") and "hardship" in verse["translations"]["en"]["text"]
    assert verse["translations"]["en"]["by"].startswith("QuranEnc")
    assert after["translations"]["en"]["text"].startswith("[en]")

    url = f"/api/lectures/{lecture_id}"
    media = client.get(f"{url}/media", headers={"Range": "bytes=0-99"})
    assert (media.status_code, media.headers["content-type"]) == (206, "video/mp4")  # MKV was made playable, and seeking works

    edited = client.patch(f"{url}/segments/2", json={"text": "نص جديد", "reviewed": True}).json()
    assert edited["reviewed"] and "changed" in edited["translations"]["en"]["check"]
    assert client.post(f"{url}/segments/2/translate").json()["translations"]["en"] == {"text": "[en] نص جديد", "by": "test"}
    assert client.patch(f"{url}/segments/2", json={"end": 0}).status_code == 422
    rejected = client.post(f"{url}/segments/1/quotation/reject").json()
    assert rejected["text"] == "إن مع العسر يسرا" and rejected["translations"]["en"]["by"] == "test"
    accepted = client.post(f"{url}/segments/1/quotation/accept").json()
    assert accepted["text"] == verse["text"] and "hardship" in accepted["translations"]["en"]["text"]

    client.post(f"{url}/languages", json={"language": "it"})
    lecture = wait(client, lecture_id)
    assert "no reviewed Quran translation" in lecture["segments"][1]["translations"]["it"]["check"]
    client.post(f"{url}/videos", json={"language": "en"})
    assert wait(client, lecture_id)["videos"] == ["en"]
    assert b"ftyp" in client.get(f"{url}/export/mp4", params={"language": "en"}).content[:32]
    subtitles = client.get(f"{url}/export/srt", params={"language": "en"})
    assert "(Quran 94:" in subtitles.text and "attachment" in subtitles.headers["content-disposition"]

    client.delete(url)
    assert client.get(url).status_code == 404 and not app.state.lectures.path(lecture_id).exists()


def test_a_file_without_sound_explains_itself(client):
    lecture_id = client.post("/api/lectures", json={"languages": []}).json()["id"]
    client.put(f"/api/lectures/{lecture_id}/file", params={"name": "notes.mp4"}, content=b"this is not a video")
    assert "could not be read" in wait_failed(client, lecture_id)["error"]


def wait_failed(client, lecture_id):
    return wait(client, lecture_id, "failed")


def test_other_websites_are_refused(client):
    assert client.get("/api/lectures", headers={"Origin": "https://example.com"}).status_code == 403
    assert client.get("/api/lectures", headers={"Host": "attacker.example"}).status_code == 403
    assert client.get("/api/lectures", headers={"Origin": "http://127.0.0.1"}).status_code == 200


@pytest.mark.parametrize("bad", [{"languages": ["xx"]}, {"languages": ["en"], "url": "file:///etc/passwd"}, {"languages": ["en"], "start": 60, "end": 30}])
def test_bad_requests_are_refused(client, bad):
    assert client.post("/api/lectures", json=bad).status_code == 422


def test_saved_keys_are_never_sent_back_and_do_not_replace_each_other(client, monkeypatch):
    def check_key(key):
        if key != "secret-speech":
            raise speechmatics.Unavailable("did not accept the key")

    monkeypatch.setattr(speechmatics, "check_key", check_key)
    online = {"languages": [], "engine": "speechmatics", "url": "https://example.com/video"}
    assert "Settings" in client.post("/api/lectures", json=online).json()["detail"]
    assert client.put("/api/settings", json={"deepl_key": "secret:fx"}).json()["deepl"] is True
    refused = client.put("/api/settings", json={"speechmatics_key": "typing mistake"})
    assert refused.status_code == 422
    refused = client.put("/api/settings", json={"speechmatics_key": "mistake"})
    assert refused.status_code == 422 and "did not accept the key" in refused.json()["detail"]
    options = client.put("/api/settings", json={"speechmatics_key": " secret-speech "}).json()
    assert options["speechmatics"] and options["deepl"] and settings.load()["speechmatics_key"] == "secret-speech"
    assert "secret" not in client.get("/api/options").text
    options = client.put("/api/settings", json={"deepl_key": "", "speechmatics_key": ""}).json()
    assert not options["speechmatics"] and not options["deepl"]
