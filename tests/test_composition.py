from collections import Counter

import pytest
from mido import MidiFile, bpm2tempo

from ai_media_factory.composition import write_composition


def test_five_minute_score_has_sections_and_varied_instrument_parts(tmp_path):
    path = tmp_path / "composition.mid"
    sections = write_composition(path, 300, seed=42)
    score = MidiFile(path)
    assert score.length == pytest.approx(300, abs=0.002)
    assert next(message.tempo for message in score.tracks[0] if message.type == "set_tempo") == bpm2tempo(72)
    assert [message.text for message in score.tracks[0] if message.type == "marker"] == [
        section["name"] for section in sections
    ]
    assert len(sections) == 7
    assert sections[0]["name"] == "Introduction"
    assert sections[-1]["name"] == "Coda"

    programs = []
    for track in score.tracks[1:]:
        programs.extend(message.program for message in track if message.type == "program_change")
        notes = [message for message in track if message.type == "note_on"]
        assert len(notes) >= 40
        assert len({message.velocity for message in notes}) > 5
        assert len({message.note for message in notes}) >= 3
    assert programs == [0, 24, 65, 32]
    assert {message.channel for message in score.tracks[-1] if message.type == "note_on"} == {9}

    tick = 0
    offsets = Counter()
    for message in score.tracks[3]:
        tick += message.time
        if message.type == "note_on":
            offsets[tick % score.ticks_per_beat] += 1
    assert len(offsets) > 40


def test_score_is_repeatable_for_the_same_seed(tmp_path):
    first, second, different = (tmp_path / f"{name}.mid" for name in ("first", "second", "different"))
    write_composition(first, 12, seed=7)
    write_composition(second, 12, seed=7)
    write_composition(different, 12, seed=8)
    assert first.read_bytes() == second.read_bytes()
    assert first.read_bytes() != different.read_bytes()
