import math
import random
from dataclasses import dataclass
from pathlib import Path

from mido import Message, MetaMessage, MidiFile, MidiTrack, bpm2tempo

BPM = 72
TICKS_PER_BEAT = 480


@dataclass(frozen=True)
class Chord:
    bass: int
    voicing: tuple[int, ...]
    melody: tuple[int, ...]


CHORDS = {
    "Dm9": Chord(38, (53, 60, 64, 69), (62, 64, 65, 69, 70, 72, 73, 74)),
    "Gm9": Chord(43, (53, 58, 62, 69), (62, 65, 67, 69, 70, 72, 74, 75)),
    "Bbmaj7": Chord(46, (53, 57, 62, 65), (62, 65, 67, 69, 70, 72, 74, 77)),
    "A7b9": Chord(45, (55, 58, 61, 64), (61, 64, 67, 69, 70, 73, 74, 76)),
    "Em7b5": Chord(40, (55, 58, 62, 64), (62, 64, 65, 67, 70, 72, 74, 76)),
    "Fmaj9": Chord(41, (57, 60, 64, 67), (60, 64, 65, 67, 69, 72, 74, 76)),
    "C13": Chord(36, (52, 58, 62, 69), (60, 62, 64, 67, 69, 70, 72, 76)),
    "Bdim7": Chord(47, (53, 56, 59, 62), (62, 65, 68, 71, 74, 77, 80, 83)),
}
THEME = ("Dm9", "Gm9", "Bbmaj7", "A7b9", "Dm9", "Em7b5", "Gm9", "A7b9")
BRIDGE = ("Fmaj9", "C13", "Gm9", "C13", "Fmaj9", "Bdim7", "Em7b5", "A7b9")
VARIATION = ("Dm9", "Bbmaj7", "Gm9", "A7b9", "Dm9", "Bdim7", "Em7b5", "A7b9")
SECTIONS = (
    (0, "Introduction", THEME),
    (8, "Saxophone theme", THEME),
    (24, "Plucked-string response", VARIATION),
    (40, "Major bridge", BRIDGE),
    (56, "Piano variation", VARIATION),
    (72, "Theme reprise", THEME),
    (84, "Coda", ("Gm9", "Dm9", "Em7b5", "A7b9", "Dm9", "Dm9")),
)
INSTRUMENTS = (
    ("Acoustic piano", 0, 0, 49),
    ("Nylon plucked strings (oud-inspired)", 1, 24, 80),
    ("Alto saxophone", 2, 65, 64),
    ("Acoustic double bass", 3, 32, 60),
    ("Soft percussion", 9, None, 69),
)


def write_composition(destination: Path, duration_seconds: int, seed: int) -> list[dict]:
    """Write a five-part MIDI arrangement and return its section map."""
    rng = random.Random(seed)
    end_beat = duration_seconds * BPM / 60
    end_tick = round(end_beat * TICKS_PER_BEAT)
    bar_count = math.ceil(end_beat / 4)
    sections: dict[int, tuple[int, str, tuple[str, ...]]] = {}
    for row in SECTIONS:
        bar_idx = min(bar_count - 1, math.floor(bar_count * row[0] / 90))
        if bar_idx not in sections:
            sections[bar_idx] = row
    sections[0] = SECTIONS[0]

    song = MidiFile(ticks_per_beat=TICKS_PER_BEAT)
    conductor = MidiTrack([
        MetaMessage("track_name", name="Bosphorus Sessions"),
        MetaMessage("set_tempo", tempo=bpm2tempo(BPM)),
        MetaMessage("time_signature", numerator=4, denominator=4),
        MetaMessage("key_signature", key="Dm"),
    ])
    song.tracks.append(conductor)
    events: dict[int, list[tuple[int, Message]]] = {channel: [] for _, channel, _, _ in INSTRUMENTS}

    def note(channel: int, pitch: int, beat: float, length: float, velocity: int) -> None:
        start = max(0, round((beat + rng.uniform(-0.019, 0.019)) * TICKS_PER_BEAT))
        finish = min(end_tick, start + round(length * TICKS_PER_BEAT))
        if finish > start:
            clamped_velocity = max(1, min(127, velocity + rng.randint(-4, 4)))
            events[channel].extend((
                (start, Message("note_on", channel=channel, note=pitch, velocity=clamped_velocity)),
                (finish, Message("note_off", channel=channel, note=pitch, velocity=0)),
            ))

    section_start = last_marker = 0
    section_map = []
    for bar in range(bar_count):
        beat = bar * 4
        if bar in sections:
            section, name, progression = sections[bar]
            section_start = bar
            tick = beat * TICKS_PER_BEAT
            conductor.append(MetaMessage("marker", text=name, time=tick - last_marker))
            last_marker = tick
            section_map.append({"name": name, "start_seconds": round(beat * 60 / BPM, 3)})

        phrase_bar = bar - section_start
        chord = CHORDS[progression[phrase_bar % len(progression)]]
        last_bar = bar == bar_count - 1
        if last_bar:
            chord = CHORDS["Dm9"]
        sparse = section in (0, 84)
        voicing = chord.voicing
        if sparse:
            for index, pitch in enumerate(voicing):
                note(0, pitch, beat + index * (0.38 if not last_bar else 0.04), 2.6, 54 + index * 2)
        else:
            for offset, length in ((0.07, 1.18), (2.65 if bar % 2 else 1.67, 1.03)):
                for index, pitch in enumerate(voicing):
                    note(0, pitch, beat + offset + index * 0.028, length, 50 - index)

        note(3, chord.bass, beat + 0.04, 2.45 if last_bar else 1.48, 63 if not sparse else 52)
        if not last_bar:
            note(3, chord.bass + 7, beat + 2.05, 1.18, 49)
            if not sparse and bar % 4 in (1, 3):
                next_chord = CHORDS[progression[(phrase_bar + 1) % len(progression)]]
                note(3, next_chord.bass + (1 if bar % 4 == 1 else -1), beat + 3.58, 0.34, 48)

        if not sparse and not last_bar:
            note(9, 42, beat + 0.66, 0.17, 35)
            note(9, 44, beat + 2.67, 0.16, 38)
            if bar % 2 == 0:
                note(9, 37, beat + 3.03, 0.19, 32)

        if last_bar:
            note(1, 62, beat + 0.33, 1.55, 50)
            continue

        lead = {0: 1, 8: 2, 24: 1, 40: 2, 56: 0, 72: 2, 84: 1}[section]
        phrase = (
            ((0.30, 1.12, 3), (1.65, 0.32, 4), (2.02, 1.22, 5)),
            ((0.05, 0.62, 2), (0.73, 0.38, 1), (1.70, 1.46, 0)),
            ((0.70, 0.29, 2), (1.02, 0.59, 3), (1.67, 0.30, 4), (2.03, 1.12, 5)),
            ((0.04, 0.46, 4), (0.70, 0.26, 6), (1.01, 1.48, 7), (2.74, 0.85, 3)),
        )[phrase_bar % 4]
        if chord == CHORDS["A7b9"]:
            # A–Bb–C#–D emphasizes the augmented second before resolving to D minor.
            phrase = ((0.06, 0.47, 3), (0.68, 0.29, 4), (1.02, 0.55, 5), (1.68, 0.95, 6), (2.83, 0.6, 5))
        if sparse:
            phrase = phrase[::2]

        for index, (offset, length, degree) in enumerate(phrase):
            pitch = chord.melody[degree]
            if index == 0 and phrase_bar % 8 == 6:
                pitch = chord.melody[rng.choice((0, 1, 2, 3))]
            if lead == 0:
                pitch += 12
            note(lead, pitch, beat + offset, length * (0.74 if lead == 1 else 1), 61 + index * 3)

        if section in (8, 40, 72) and phrase_bar % 2 == 0:
            note(1, chord.voicing[2], beat + 1.67, 0.4, 49)
            note(1, chord.voicing[3], beat + 3.55, 0.33, 47)
        if section in (24, 56) and phrase_bar % 4 == 3:
            note(2, chord.melody[1], beat + 2.63, 1.05, 53)

    conductor.append(MetaMessage("end_of_track", time=end_tick - last_marker))
    for name, channel, program, pan in INSTRUMENTS:
        track = MidiTrack([MetaMessage("track_name", name=name)])
        if program is not None:
            track.append(Message("program_change", channel=channel, program=program))
        track.append(Message("control_change", channel=channel, control=10, value=pan))
        track.append(Message("control_change", channel=channel, control=91, value=30 if channel == 2 else 18))
        previous_tick = 0
        for tick, message in sorted(events[channel], key=lambda event: (event[0], event[1].type != "note_off")):
            track.append(message.copy(time=tick - previous_tick))
            previous_tick = tick
        track.append(MetaMessage("end_of_track", time=end_tick - previous_tick))
        song.tracks.append(track)
    song.save(destination)
    return section_map
