from word_list import WordList


def test_keeps_valid_words():
    wl = WordList(["apple", "app", "banana"])
    assert wl.get_words() == ["apple", "app", "banana"]


def test_rejects_words_with_spaces():
    wl = WordList(["apple", "two words", "app"])
    assert wl.get_words() == ["apple", "app"]


def test_deduplicates():
    wl = WordList(["apple", "apple", "app"])
    assert wl.word_count() == 2


# Uncomment these. Work out what the expected value should be.
#
# def test_rejects_the_empty_string():
#     wl = WordList(["apple", "", "app"])
#     assert wl.get_words() == ????
#
#
# def test_a_word_does_not_contain_itself():
#     wl = WordList(["apple"])
#     assert wl.contains_as_substring("apple", "apple") is ????
