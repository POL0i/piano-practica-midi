"""Cargador y analizador de archivos MIDI con separación de manos, compases y notación."""

from dataclasses import dataclass
from typing import List, Tuple
import mido

NOTE_NAMES_EN = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
NOTE_NAMES_ES = ['Do', 'Do#', 'Re', 'Re#', 'Mi', 'Fa', 'Fa#', 'Sol', 'Sol#', 'La', 'La#', 'Si']


def midi_to_name(note: int, spanish: bool = False) -> str:
    octave = (note // 12) - 1
    names = NOTE_NAMES_ES if spanish else NOTE_NAMES_EN
    return f"{names[note % 12]}{octave}"


@dataclass
class NotaEvento:
    pitch: int
    start: float      # segundos
    end: float        # segundos
    hand: str         # 'left' o 'right'
    velocity: int
    measure: int      # compás (1-indexed)


@dataclass
class PasoPractica:
    time: float
    measure: int
    notes: List[int]
    hands: List[str]


@dataclass
class CancionMIDI:
    title: str
    duration: float
    bpm: float
    beats_per_measure: int
    total_measures: int
    measure_times: List[Tuple[int, float]]  # [(num_compas, tiempo_seg), ...]
    notes: List[NotaEvento]
    steps: List[PasoPractica]


def cargar_midi(path: str) -> CancionMIDI:
    mid = mido.MidiFile(path)
    tpb = mid.ticks_per_beat or 480

    tempo = 500000  # 120 BPM por defecto
    beats_per_measure = 4
    first_bpm = 120.0

    events_by_track: List[Tuple[int, str, List[Tuple[int, mido.Message]]]] = []
    for idx, track in enumerate(mid.tracks):
        abs_tick = 0
        tname = ""
        msgs = []
        for msg in track:
            abs_tick += msg.time
            if msg.type == 'track_name':
                tname = msg.name.lower()
            if msg.type == 'set_tempo' and abs_tick == 0:
                tempo = msg.tempo
                first_bpm = round(mido.tempo2bpm(tempo), 1)
            if msg.type == 'time_signature' and abs_tick == 0:
                beats_per_measure = msg.numerator
            msgs.append((abs_tick, msg))
        events_by_track.append((idx, tname, msgs))

    tempo_changes = []
    for _, _, msgs in events_by_track:
        for t, msg in msgs:
            if msg.type == 'set_tempo':
                tempo_changes.append((t, msg.tempo))
    tempo_changes.sort(key=lambda x: x[0])

    def tick_to_sec(target_tick: int) -> float:
        cur_tick = 0
        cur_sec = 0.0
        cur_tempo = tempo
        for t, new_tempo in tempo_changes:
            if t >= target_tick:
                break
            if t > cur_tick:
                cur_sec += mido.tick2second(t - cur_tick, tpb, cur_tempo)
                cur_tick = t
            cur_tempo = new_tempo
        if target_tick > cur_tick:
            cur_sec += mido.tick2second(target_tick - cur_tick, tpb, cur_tempo)
        return cur_sec

    raw_notes = []
    for track_idx, tname, msgs in events_by_track:
        active = {}
        for abs_tick, msg in msgs:
            ch = getattr(msg, 'channel', 0)
            if ch == 9:
                continue  # Ignorar canal 10 (percusión/batería GM)
            if msg.type == 'note_on' and msg.velocity > 0:
                key = (ch, msg.note)
                if key not in active:
                    active[key] = (abs_tick, msg.velocity)
            elif msg.type == 'note_off' or (msg.type == 'note_on' and msg.velocity == 0):
                key = (ch, msg.note)
                if key in active:
                    st, vel = active.pop(key)
                    if abs_tick > st:
                        raw_notes.append((st, abs_tick, msg.note, vel, track_idx, tname))

    if not raw_notes:
        return CancionMIDI(
            title=path.rsplit('/', 1)[-1],
            duration=0.0,
            bpm=first_bpm,
            beats_per_measure=beats_per_measure,
            total_measures=1,
            measure_times=[(1, 0.0)],
            notes=[],
            steps=[],
        )

    tracks_with_notes = sorted({n[4] for n in raw_notes})
    track_avg_pitch = {
        tid: sum(n[2] for n in raw_notes if n[4] == tid) / sum(1 for n in raw_notes if n[4] == tid)
        for tid in tracks_with_notes
    }

    use_track_split = len(tracks_with_notes) == 2 and abs(
        track_avg_pitch[tracks_with_notes[0]] - track_avg_pitch[tracks_with_notes[1]]
    ) >= 5.0
    lower_track = min(tracks_with_notes, key=lambda tid: track_avg_pitch[tid]) if use_track_split else None

    notes: List[NotaEvento] = []
    ticks_per_measure = tpb * beats_per_measure
    max_measure = 1

    for st, en, pitch, vel, tid, tname in raw_notes:
        s_sec = tick_to_sec(st)
        e_sec = max(s_sec + 0.05, tick_to_sec(en))
        measure = (st // ticks_per_measure) + 1
        max_measure = max(max_measure, measure)

        if 'left' in tname or 'bass' in tname or 'lh' in tname or 'izq' in tname:
            hand = 'left'
        elif 'right' in tname or 'melody' in tname or 'rh' in tname or 'der' in tname:
            hand = 'right'
        elif use_track_split:
            hand = 'left' if tid == lower_track else 'right'
        else:
            hand = 'left' if pitch < 60 else 'right'

        notes.append(NotaEvento(
            pitch=pitch,
            start=s_sec,
            end=e_sec,
            hand=hand,
            velocity=vel,
            measure=measure,
        ))

    notes.sort(key=lambda n: (n.start, n.pitch))
    duration = max(n.end for n in notes)
    measure_times = [(m, tick_to_sec((m - 1) * ticks_per_measure)) for m in range(1, max_measure + 2)]

    # Agrupar notas casi simultáneas (<= 35 ms) en pasos para Modo Práctica
    steps: List[PasoPractica] = []
    for n in notes:
        if steps and abs(n.start - steps[-1].time) <= 0.035:
            if n.pitch not in steps[-1].notes:
                steps[-1].notes.append(n.pitch)
                steps[-1].hands.append(n.hand)
        else:
            steps.append(PasoPractica(
                time=n.start,
                measure=n.measure,
                notes=[n.pitch],
                hands=[n.hand],
            ))

    return CancionMIDI(
        title=path.rsplit('/', 1)[-1],
        duration=duration,
        bpm=first_bpm,
        beats_per_measure=beats_per_measure,
        total_measures=max_measure,
        measure_times=measure_times,
        notes=notes,
        steps=steps,
    )
