"""Synthetic timing and PCM controls for #227."""

from ambient.tiny_quality import adjust_times, classify

QUIET = bytes(1280)
TONE = b"\xe8\x03" * 640
MODULATED = (TONE + b"\x00\x02" * 640) * 25
GAP = "TINY.INCOMPLETE_TRANSCRIPT"


def word(start, end):
    return {"text": "test", "start": start, "end": end}


def commits(*words):
    return [{"type": "commit", "words": list(words)}]


def test_empty_silence_impulse_and_stationary():
    assert classify(QUIET * 50, 0, [], []) is None
    assert classify(QUIET * 10 + TONE, 0, [], []) is None
    assert classify(TONE * 50, 0, [], []) == "TINY.STATIONARY_SIGNAL"
    assert classify(MODULATED, 0, [], []) == "TINY.EMPTY_TRANSCRIPT"


def test_begin_middle_end_and_lead():
    pcm = QUIET * 7 + MODULATED * 3
    lead = 7 * 640
    words = [word(i + 0.28, i + 2.28) for i in (0, 2, 4)]
    assert classify(pcm, lead, commits(*words), []) is None
    for i in range(3):
        assert classify(pcm, lead, commits(*words[:i], *words[i + 1:]), []) == GAP
    assert classify(MODULATED * 15, 0, commits(word(0, 1)), []) == GAP


def test_partial_is_a_witness_not_a_commit():
    events = commits(word(0, 0.4))
    partial = {"type": "partial", "open": [], "tail": [word(1.5, 1.8)]}
    pcm = TONE * 10 + QUIET * 30 + TONE * 5
    assert classify(pcm, 0, events + [partial], []) is None
    previous = events + [partial, partial]
    assert classify(pcm, 0, previous, []) == GAP
    assert classify(pcm, 0, events, [previous]) == GAP
    assert classify(pcm, 0, commits(word(0, 0.4), word(1.5, 1.8)), [previous]) is None


def test_pause_and_short_reply():
    assert classify(TONE * 8 + QUIET * 90, 0, commits(word(0, 0.32)), []) is None
    pcm = MODULATED + bytes(23680) + MODULATED
    assert classify(pcm, 0, commits(word(0, 2), word(2.74, 4.74)), []) is None


def test_retry_times_are_wav_relative():
    events = commits(word(0.1, 0.82))
    events.append({"type": "eou", "at": 1.32})
    adjust_times(events, 5120, 16000)
    assert events[0]["words"] == [word(0, 0.5)]
    assert events[1]["at"] == 1


def test_silent_witness_and_partition():
    from ambient.tiny_quality import sections

    pcm = MODULATED * 3 + QUIET * 10 + MODULATED * 3
    assert sections(pcm, 0) == [(0, 99200), (99200, 198400)]
    assert sections(MODULATED * 5 + QUIET * 20, 0) == [(0, 172800)]
    assert sections(QUIET * 10 + MODULATED * 2 + QUIET * 5 + MODULATED, 6400) == [(0, 105600)]
    assert classify(TONE * 10 + QUIET * 90, 0, commits(word(0, 0.4)),
                    [commits(word(1.5, 1.8))]) is None
