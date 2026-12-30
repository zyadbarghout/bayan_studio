from bayan.speech import compare, merge, pieces, snap_to_pauses, unheard, without_stock_phrases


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


def test_long_recordings_are_cut_in_their_pauses():
    speech = [(0.0, 50.0), (52.0, 100.0), (101.0, 130.0), (134.0, 400.0)]
    assert pieces(speech, 410.0) == [(0.0, 100.5), (100.5, 132.0), (132.0, 410.0)]  # speech without a pause stays whole
    assert pieces([], 5.0) == [(0.0, 5.0)]


def test_what_only_one_model_heard_is_marked_for_checking():
    large = [word("خير", 0, 1), word("أمن", 1, 2), word("أسس", 2, 3), word("شأنه", 6, 7)]
    small = [word("خير،", 0, 1), word("أم", 1, 1.4), word("من", 1.4, 2), word("أسس", 2, 3), word("في", 4, 5), word("شأنه", 6, 7)]
    assert [(text.strip(), probability) for text, _, _, probability in compare(large, small)] == [
        ("خير", 1.0), ("أمن", 0.3), ("أسس", 1.0), ("في", 0.3), ("شأنه", 1.0)]
