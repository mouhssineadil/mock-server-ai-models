"""Tests for the WebVTT -> Camb.AI segment converter."""
from vtt import vtt_to_segments


def test_converts_cues_to_ms_segments():
    text = (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:01.500\nHello\n\n"
        "00:00:01.500 --> 00:01:02.250\nWorld\n"
    )

    assert vtt_to_segments(text) == [
        {"start": 0, "end": 1500, "text": "Hello", "speaker": "Speaker 1"},
        {"start": 1500, "end": 62250, "text": "World", "speaker": "Speaker 1"},
    ]


def test_ignores_cue_ids_and_note_blocks_and_joins_lines():
    text = (
        "WEBVTT\n\n"
        "NOTE this is a comment\nspanning lines\n\n"
        "cue-1\n00:00:01.000 --> 00:00:02.000\nfirst line\nsecond line\n"
    )

    assert vtt_to_segments(text) == [
        {"start": 1000, "end": 2000, "text": "first line second line", "speaker": "Speaker 1"},
    ]


def test_handles_bom_crlf_short_timestamps_and_settings():
    text = "﻿WEBVTT\r\n\r\n00:01.000 --> 00:02.000 align:start line:0\r\nBonjour\r\n"

    assert vtt_to_segments(text) == [
        {"start": 1000, "end": 2000, "text": "Bonjour", "speaker": "Speaker 1"},
    ]


def test_hours_are_supported():
    text = "WEBVTT\n\n01:00:00.000 --> 01:00:00.001\nlate\n"

    assert vtt_to_segments(text)[0]["start"] == 3_600_000
    assert vtt_to_segments(text)[0]["end"] == 3_600_001


def test_cue_without_text_is_skipped_and_no_cues_gives_empty_list():
    assert vtt_to_segments("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n\n") == []
    assert vtt_to_segments("not a vtt at all") == []
