"""
This software has been developed by Mediakind.

Copyright (c) 2026 Mediakind.

COPYRIGHT:
    This file is the property of Mediakind.
    It cannot be copied, used, or modified without obtaining
    an authorization from the authors or a mandated
    member of Mediakind.
    If such an authorization is provided, any modified version or
    copy of the software must contain this header.

 WARRANTIES:
    This software is made available by the authors in the hope
    that it will be useful, but without any warranty.
    Mediakind.com is not liable for any consequence related to the
    use of the provided software.

Minimal WebVTT -> Camb.AI segment conversion for scenario transcripts.
"""
import re
from typing import Dict, List

_TIMING = re.compile(
    r"^\s*((?:\d+:)?\d{2}:\d{2}\.\d{3})\s+-->\s+((?:\d+:)?\d{2}:\d{2}\.\d{3})"
)


def _to_ms(timestamp: str) -> int:
    parts = timestamp.split(":")
    hours = int(parts[0]) if len(parts) == 3 else 0
    minutes = int(parts[-2])
    seconds = float(parts[-1])
    return round(((hours * 60 + minutes) * 60 + seconds) * 1000)


def vtt_to_segments(text: str, speaker: str = "Speaker 1") -> List[Dict]:
    """Convert WebVTT cues to ``{start, end, text, speaker}`` segments (ms).

    Blocks without a timing line (header, NOTE, STYLE) are skipped, as are cue
    identifiers and cues with no text. Multi-line cue text is joined with a space.
    """
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    segments: List[Dict] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line for line in block.split("\n") if line.strip()]
        for index, line in enumerate(lines):
            match = _TIMING.match(line)
            if not match:
                continue
            body = " ".join(part.strip() for part in lines[index + 1:])
            if body:
                segments.append({
                    "start": _to_ms(match[1]),
                    "end": _to_ms(match[2]),
                    "text": body,
                    "speaker": speaker,
                })
            break
    return segments
