"""Lectures on disk (one folder each, plain JSON) and the queue that processes them."""

import json
import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import DATA
from .pipeline import Stopped, process

log = logging.getLogger("bayan")


class Lectures:
    def __init__(self) -> None:
        self.folder = DATA / "lectures"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()  # guards every read and change of a lecture
        self.changed = threading.Condition(self.lock)
        self.stopping: set[str] = set()
        self.all: dict[str, dict] = {}
        for path in self.folder.glob("*/lecture.json"):
            lecture = json.loads(path.read_text(encoding="utf-8"))
            if lecture["status"] == "working":  # the program was closed; finished steps are kept
                lecture["status"] = "waiting"
            self.all[lecture["id"]] = lecture

    def path(self, lecture_id: str) -> Path:
        return self.folder / lecture_id

    def save(self, lecture: dict) -> None:
        with self.lock:
            if lecture["id"] not in self.all:
                return  # deleted meanwhile
            path = self.path(lecture["id"]) / "lecture.json"
            part = path.with_suffix(".part")
            part.write_text(json.dumps(lecture, ensure_ascii=False), encoding="utf-8")
            part.replace(path)

    def add(self, **fields) -> dict:
        lecture = {"id": uuid.uuid4().hex[:12], "created": time.time(), "status": "waiting", "step": "", "progress": 0.0, "error": "",
                   "file": "", "video_languages": [], "segments": [], **fields}
        with self.lock:
            self.path(lecture["id"]).mkdir()
            self.all[lecture["id"]] = lecture
            self.save(lecture)
            self.changed.notify()
        return lecture

    def queue(self, lecture: dict) -> None:
        with self.lock:
            self.stopping.discard(lecture["id"])
            if lecture["status"] != "working":
                lecture.update(status="waiting", error="", step="", progress=0.0, queued=time.time())
            self.save(lecture)
            self.changed.notify()

    def stop(self, lecture: dict) -> None:
        with self.lock:
            if lecture["status"] == "working":
                self.stopping.add(lecture["id"])
            elif lecture["status"] == "waiting":
                lecture["status"] = "stopped"
                self.save(lecture)

    def delete(self, lecture: dict) -> None:
        with self.lock:
            self.stop(lecture)
            self.all.pop(lecture["id"], None)
        if lecture["status"] != "working":  # otherwise the worker removes it once its files are closed
            shutil.rmtree(self.path(lecture["id"]), ignore_errors=True)

    def run(self) -> None:
        """Process waiting lectures one at a time, for ever."""
        while True:
            with self.lock:
                while not (waiting := [item for item in self.all.values() if item["status"] == "waiting"]):
                    self.changed.wait()
                lecture = min(waiting, key=lambda item: item.get("queued", item["created"]))
                lecture["status"] = "working"
            try:
                process(self, lecture)
                outcome = {"status": "ready", "step": "", "error": ""}
            except Stopped:
                outcome = {"status": "stopped", "step": ""}
            except Exception as error:
                log.exception("Lecture %s failed", lecture["id"])
                outcome = {"status": "failed", "error": str(error) or type(error).__name__}
            with self.lock:
                self.stopping.discard(lecture["id"])
                # A language or video may have been asked for while the last step was finishing.
                if outcome["status"] == "ready" and lecture.pop("again", False):
                    outcome["status"] = "waiting"
                lecture.update(outcome, progress=0.0)
                self.save(lecture)
                deleted = lecture["id"] not in self.all
            if deleted:
                shutil.rmtree(self.path(lecture["id"]), ignore_errors=True)
