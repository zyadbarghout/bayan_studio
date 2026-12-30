"""Machine translation of ordinary speech. Verses and hadith never come here whole; see references.py.

Free and private by default: Hy-MT2-7B runs on this computer through llama.cpp. With a DeepL key
in Settings, DeepL is used for the languages it knows (it made the fewest serious errors in Bayān's
blind review), and the local model takes over when it fails.
"""

import atexit
import json
import re
import socket
import subprocess
import threading
import time
from functools import cache

import httpx

from . import DATASETS, models
from .languages import LANGUAGES

BLOCK = "[Source Text]"
_ARABIC = re.compile(r"[\u0600-\u06ff]")
# Preachers address the congregation mid-sentence: "Parents, O servants of Allah, are ...". Without
# the vocative particle translators read "Parents, as servants of Allah".
_VOCATIVE = re.compile(
    r"(?<=\s)(?<!من )(?<!في )(?<!على )(?<!إلى )(?<!عن )(?<!مع )(?<!بين )(?<!كل )(?<!إن )(?<!أن )(?<!كان )(?<!يا )(?<!أيها )"
    r"(عباد الله|معاشر المسلمين|معاشر المؤمنين|إخوة الإيمان|إخوة الإسلام)(?=\s|$)(?!\s+ال\S+(?:ين|ون)\b)")


@cache
def glossary(language: str) -> dict[str, str]:
    path = DATASETS / "terminology" / f"islamic-{language}.v1.json"
    if not path.exists():
        return {}
    terms = json.loads(path.read_text(encoding="utf-8"))["terms"]
    return {term["arabic"]: next(value for key, value in term.items() if key != "arabic") for term in terms}


def house_terms(text: str, source: str, language: str) -> str:
    """Translators switch between "God" and "Allah" within one lecture; keep "Allah" where the Arabic has it."""
    if "الله" not in source and "لله" not in source:
        return text
    if language == "en":
        return re.sub(r"(?<!\b[Nn]o )\bGod\b", "Allah", text)
    if language == "de":
        return re.sub(r"(?<!\b[Kk]ein )(?<!\b[Kk]einen )\bGott(es)?\b", lambda found: "Allahs" if found[1] else "Allah", text)
    return text


class LocalTranslator:
    """Hy-MT2 in a llama.cpp server that only this program can reach."""

    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None
        self.url = ""
        self.lock = threading.Lock()
        atexit.register(self.stop)

    def start(self, report: models.Report) -> None:
        with self.lock:
            if self.process and self.process.poll() is None:
                return
            binary, model = models.llama_server(report), models.translator(report)
            report("starting the translator", 0.0)
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            self.url = f"http://127.0.0.1:{port}"
            self.process = subprocess.Popen(
                [str(binary), "-m", str(model), "--host", "127.0.0.1", "--port", str(port), "-c", "4096", "-np", "1", "--no-webui",
                 "--sleep-idle-seconds", "300"],  # give the memory back when nothing is being translated
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(600):
                if self.process.poll() is not None:
                    break
                try:
                    if httpx.get(f"{self.url}/health", timeout=2).status_code == 200:
                        return
                except httpx.TransportError:
                    pass
                time.sleep(0.5)
            self._stop()
            raise RuntimeError("The translation model could not start. It needs about 6 GB of free memory.")

    def _stop(self) -> None:
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None

    def stop(self) -> None:
        with self.lock:
            self._stop()

    def ask(self, prompt: str, words: int, temperature: float) -> str:
        response = httpx.post(f"{self.url}/v1/chat/completions", timeout=600, json={
            "messages": [{"role": "user", "content": prompt}], "temperature": temperature, "top_k": 20, "repeat_penalty": 1.05,
            "max_tokens": max(96, words * 8 + 32), "cache_prompt": True})
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if choice["finish_reason"] == "length":
            raise ValueError("the translation did not end")
        return choice["message"]["content"].strip()


local = LocalTranslator()


def _prompt(text: str, source: str, target: str, before: str, quoted: str) -> str:
    background = [f"Previous sentences: {before}"] if before else []
    if quoted:
        background.append(f"The source text quotes part of this passage. Reuse its wording for the quoted part only: {quoted}")
    # Whole word endings only: "الحديث" (hadith) must not be found in "الحديثة" (modern).
    terms = [f"{arabic} = {term}" for arabic, term in glossary(target).items() if re.search(rf"{arabic}(?!\w)", text)][:8] if source == "ar" else []
    return "\n".join([
        *(["[Background Information]", *background] if background else []),
        *(["[Terminology Reference]", *terms] if terms else []),
        f"Please accurately translate the following text into {LANGUAGES[target].name}. "
        "Only output the translated result without any additional explanation.",
        BLOCK, text])


def _problem(text: str, source_text: str, target: str) -> str | None:
    if not text:
        return "empty"
    if BLOCK in text or "Background Information" in text:
        return "repeated the instructions"
    if not LANGUAGES[target].rtl and len(_ARABIC.findall(text)) > 5:
        return "left Arabic untranslated"
    if len(text) > 12 * len(source_text) + 80:
        return "much longer than the source"
    return None


def _deepl(text: str, source: str, target: str, before: str, key: str) -> str:
    host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
    body = {"text": [text], "source_lang": source.upper(), "target_lang": LANGUAGES[target].deepl}
    if before:
        body["context"] = before
    response = httpx.post(f"https://{host}/v2/translate", json=body, timeout=30, headers={"Authorization": f"DeepL-Auth-Key {key}"})
    response.raise_for_status()
    return response.json()["translations"][0]["text"].strip()


def translate(text: str, source: str, target: str, *, before: str = "", quoted: str = "", deepl_key: str = "",
              report: models.Report = lambda what, fraction: None) -> dict:
    """{"text", "by"} plus "check" when a person should look at the result."""
    spoken = _VOCATIVE.sub(r"، يا \1،", text) if source == "ar" else text
    if deepl_key and LANGUAGES[target].deepl:
        try:
            return {"text": house_terms(_deepl(spoken, source, target, before, deepl_key), text, target), "by": "DeepL"}
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            pass  # no connection, or the monthly quota is used up: the local model takes over
    local.start(report)
    output, problem = "", None
    for temperature in (0.0, 0.4):
        try:
            output = house_terms(local.ask(_prompt(spoken, source, target, before, quoted), len(text.split()), temperature), text, target)
            problem = _problem(output, text, target)
        except ValueError as error:
            problem = str(error)
        if problem is None:
            return {"text": output, "by": "Hy-MT2"}
    return {"text": output, "by": "Hy-MT2", "check": f"The translation may be wrong: {problem}."}
