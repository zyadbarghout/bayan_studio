import httpx
import pytest

from bayan import translate


@pytest.fixture
def answers(monkeypatch):
    prompts, queue = [], []
    monkeypatch.setattr(translate.local, "start", lambda report: None)
    monkeypatch.setattr(translate.local, "ask", lambda prompt, words, temperature: (prompts.append(prompt), queue.pop(0))[1])
    return prompts, queue


def test_prompt_carries_context_glossary_and_the_quoted_verse(answers):
    prompts, queue = answers
    queue.append("Fear God, for taqwa is the best provision.")
    result = translate.translate("اتقوا الله فإن التقوى خير زاد", "ar", "en", before="أما بعد", quoted="the best provision is fear of Allah")
    assert result == {"text": "Fear Allah, for taqwa is the best provision.", "by": "Hy-MT2"}
    assert "أما بعد" in prompts[0] and "التقوى = God-consciousness" in prompts[0] and "the best provision is fear of Allah" in prompts[0]


def test_glossary_terms_are_found_with_a_prefix_but_not_inside_longer_words(answers):
    prompts, queue = answers
    queue += ["one", "two"]
    translate.translate("وبالتوكل على الله", "ar", "en")
    translate.translate("في الأزمنة الحديثة", "ar", "en")
    assert "التوكل = reliance on Allah" in prompts[0]
    assert "Hadith" not in prompts[1]


def test_an_untranslated_answer_is_tried_again_and_then_flagged(answers):
    _, queue = answers
    queue += ["هذا نص عربي لم يترجم", "هذا نص عربي لم يترجم"]
    assert "left Arabic untranslated" in translate.translate("هذا نص عربي", "ar", "en")["check"]
    queue += ["هذا نص عربي لم يترجم", "This is Arabic text."]
    assert "check" not in translate.translate("هذا نص عربي", "ar", "en")


def test_deepl_failure_falls_back_to_the_local_model(answers, monkeypatch):
    _, queue = answers
    queue.append("Local answer")

    def refuse(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(translate.httpx, "post", refuse)
    assert translate.translate("نص", "ar", "en", deepl_key="k:fx")["by"] == "Hy-MT2"


def test_address_to_the_audience_is_marked_only_where_it_is_one():
    marked = lambda text: translate._VOCATIVE.sub(r"، يا \1،", text)
    assert marked("الأبوان عباد الله هما للأولاد") == "الأبوان ، يا عباد الله، هما للأولاد"
    assert marked("من عباد الله الصالحين") == "من عباد الله الصالحين"
    assert marked("إن عباد الله الصالحين") == "إن عباد الله الصالحين"
