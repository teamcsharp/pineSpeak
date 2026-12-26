from pinespeak.store import Store

def test_recording_titles_are_derived_distinct_and_bounded():
    first = Store.recording_title("  Plan the garden.\n Buy tomatoes and herbs for spring next week.", "000496", "a")
    second = Store.recording_title("  Plan the garden.\n Buy tomatoes and herbs for spring next week.", "001962", "b")
    assert first.startswith("Plan the garden. Buy tomatoes and herbs for")
    assert first.endswith(" \u00b7 496")
    assert second.endswith(" \u00b7 1962")
    assert first != second
    assert "\n" not in first
    assert Store.recording_title("", "000007", "c") == "Recording \u00b7 7"
    assert len(Store.recording_title("word " * 1000, "42", "d")) < 80

def test_recording_title_uses_edited_words_and_preserves_source():
    row = {"id":"abc", "session_id":"000005", "machine_text":"old words",
           "edited_text":"My updated note", "favorite":0, "metadata":"{}"}
    result = Store.decode(row)
    assert result["title"] == "My updated note \u00b7 5"
    assert result["machine_text"] == "old words"
    assert row["metadata"] == "{}"
