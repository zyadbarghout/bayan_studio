from bayan.speech import merge, snap_to_pauses, unheard, without_stock_phrases


def word(text, start, end):
    return (f" {text}", start, end, 0.9)


def test_speech_without_words_is_found():
    words = [word("بسم", 1.0, 1.5), word("الله", 1.5, 2.0), word("اشتركوا", 10.0, 36.0)]
    assert unheard([(0.9, 2.1), (4.0, 6.0), (10.0, 36.0)], words) == [(4.0, 6.0), (11.3, 36.0)]
    assert unheard([(1.0, 2.0)], words) == []


def test_long_recited_words_are_left_alone():
    assert unheard([(0.0, 3.8)], [word("الضالين", 0.0, 3.8)]) == []


def test_youtube_phrases_are_removed_and_speech_is_kept():
    words = [word(text, index, index + 1) for index, text in enumerate("الأبوان عباد الله اشتركوا في القناة".split())]
    assert [item[0].strip() for item in without_stock_phrases(words)] == ["الأبوان", "عباد", "الله"]


def test_pauses_are_taken_out_of_words():
    # The pause from 2.0 to 2.8 is inside "ولا", which is spoken after it; the one from 4.0 to 4.6 is after "وفاء".
    words = [word("جميل", 1.0, 2.0), word("ولا", 2.0, 3.2), word("وفاء", 3.2, 4.5), word("ولا", 4.5, 5.0)]
    snapped = snap_to_pauses(words, [(0.0, 2.0), (2.8, 4.0), (4.6, 6.0)])
    assert [(start, end) for _, start, end, _ in snapped] == [(1.0, 2.0), (2.8, 3.2), (3.2, 4.0), (4.6, 5.0)]


def test_words_from_the_second_listen_are_put_in_place_once():
    first, second = [word("قال", 0, 1), word("يوسف", 5, 6)], [word("قال", 1.1, 1.5), word("إني", 2, 3), word("رأيت", 3, 5.2)]
    merged = merge(first, second)
    assert [item[0].strip() for item in merged] == ["قال", "إني", "رأيت", "يوسف"]
    assert all(left[2] <= right[1] for left, right in zip(merged, merged[1:]))
    # A speaker may repeat a word on purpose.
    assert len(merge([word("كلا", 0, 1), word("كلا", 1, 2)], [])) == 2
