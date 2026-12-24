"""Cargador y analizador de archivos MIDI con separación de manos, compases, beats, tonalidad y notación."""

from bisect import bisect_right
from dataclasses import dataclass, field
from typing import List, Tuple
import mido

NOTE_NAMES_EN = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
NOTE_NAMES_ES = ['Do', 'Do#', 'Re', 'Re#', 'Mi', 'Fa', 'Fa#', 'Sol', 'Sol#', 'La', 'La#', 'Si']

MIN_PIANO_NOTE = 36   # C2 (teclado 61 teclas)
MAX_PIANO_NOTE = 96   # C7


def midi_to_name(note: int, spanish: bool = False) -> str:
    octave = (note // 12) - 1
    names = NOTE_NAMES_ES if spanish else NOTE_NAMES_EN
    return f"{names[note % 12]}{octave}"


@dataclass
class NotaEvento:
    pitch: int
    start: float            # segundos
    end: float              # segundos
    hand: str               # 'left' o 'right'
    velocity: int
    measure: int            # compás (1-indexed)
    start_tick: int = 0
    end_tick: int = 0
    start_beat: float = 0.0       # pulsos de negra desde el inicio
    duration_beats: float = 0.25  # duración en negras
    beat_in_measure: float = 0.0  # posición en negras dentro del compás


@dataclass
class SeccionMIDI:
    measure: int
    time: float
    name: str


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
    time_sig_num: int = 4
    time_sig_den: int = 4
    key_signature: str = ''
    ticks_per_beat: int = 480
    sections: List[SeccionMIDI] = field(default_factory=list)
    out_of_range_count: int = 0
    difficulty: str = 'Media'


def _calcular_dificultad(notes: List[NotaEvento], steps: List[PasoPractica], duration: float) -> str:
    if not notes or duration <= 0:
        return 'Fácil'
    nps = len(notes) / max(1.0, duration)
    avg_chord = len(notes) / max(1, len(steps))
    score = nps + (avg_chord - 1.0) * 1.5
    if score < 2.5:
        return 'Fácil'
    if score < 5.0:
        return 'Media'
    if score < 8.0:
        return 'Alta'
    return 'Experto'


def cargar_midi(path: str) -> CancionMIDI:
    mid = mido.MidiFile(path)
    tpb = mid.ticks_per_beat or 480

    default_tempo = 500000  # 120 BPM por defecto
    first_bpm = 120.0
    first_ts_num = 4
    first_ts_den = 4
    key_signature = ''

    tempo_changes: List[Tuple[int, int]] = []
    ts_changes_raw: List[Tuple[int, int, int]] = []
    raw_markers: List[Tuple[int, str]] = []

    events_by_track: List[Tuple[int, str, List[Tuple[int, mido.Message]]]] = []
    for idx, track in enumerate(mid.tracks):
        abs_tick = 0
        tname = ""
        msgs = []
        for msg in track:
            abs_tick += msg.time
            if msg.type == 'track_name':
                tname = msg.name.lower()
            elif msg.type == 'set_tempo':
                tempo_changes.append((abs_tick, msg.tempo))
                if abs_tick == 0:
                    default_tempo = msg.tempo
                    first_bpm = round(mido.tempo2bpm(msg.tempo), 1)
            elif msg.type == 'time_signature':
                ts_changes_raw.append((abs_tick, msg.numerator, msg.denominator))
                if abs_tick == 0:
                    first_ts_num = msg.numerator
                    first_ts_den = msg.denominator
            elif msg.type == 'key_signature' and not key_signature:
                key_signature = str(msg.key).strip()
            elif msg.type == 'marker':
                txt = str(msg.text).strip()
                if txt:
                    raw_markers.append((abs_tick, txt))
            msgs.append((abs_tick, msg))
        events_by_track.append((idx, tname, msgs))

    tempo_changes.sort(key=lambda x: x[0])
    if tempo_changes and first_bpm == 120.0 and default_tempo == 500000:
        first_bpm = round(mido.tempo2bpm(tempo_changes[0][1]), 1)

    ts_map = {}
    for tk, num, den in ts_changes_raw:
        ts_map[tk] = (max(1, int(num)), max(1, int(den)))
    if 0 not in ts_map:
        ts_map[0] = (first_ts_num, first_ts_den)
    ts_changes = sorted((tk, nd[0], nd[1]) for tk, nd in ts_map.items())
    first_ts_num, first_ts_den = ts_changes[0][1], ts_changes[0][2]

    def tick_to_sec(target_tick: int) -> float:
        cur_tick = 0
        cur_sec = 0.0
        cur_tempo = default_tempo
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
            beats_per_measure=first_ts_num,
            total_measures=1,
            measure_times=[(1, 0.0)],
            notes=[],
            steps=[],
            time_sig_num=first_ts_num,
            time_sig_den=first_ts_den,
            key_signature=key_signature,
            ticks_per_beat=tpb,
            sections=[],
            out_of_range_count=0,
            difficulty='Fácil',
        )

    max_end_tick = max(n[1] for n in raw_notes)
    measure_defs: List[Tuple[int, int, int, int]] = []
    cur_tick = 0
    m_num = 1
    for idx_ts, (ts_tick, num, den) in enumerate(ts_changes):
        if idx_ts > 0 and ts_tick > cur_tick:
            cur_tick = ts_tick
        next_ts_tick = ts_changes[idx_ts + 1][0] if idx_ts + 1 < len(ts_changes) else (max_end_tick + 1)
        ticks_per_m = max(1, int(round(tpb * num * (4.0 / den))))
        limit_tick = min(next_ts_tick, max_end_tick + 1)
        while cur_tick < limit_tick:
            measure_defs.append((m_num, cur_tick, num, den))
            cur_tick += ticks_per_m
            m_num += 1
        if cur_tick > max_end_tick:
            break

    if not measure_defs:
        measure_defs.append((1, 0, first_ts_num, first_ts_den))

    measure_start_ticks = [md[1] for md in measure_defs]
    total_measures = measure_defs[-1][0]

    def tick_to_measure_info(tk: int) -> Tuple[int, float]:
        idx_m = max(0, bisect_right(measure_start_ticks, tk) - 1)
        m_number, m_start_tick, _, _ = measure_defs[idx_m]
        beat_in_m = max(0.0, (tk - m_start_tick) / float(tpb))
        return m_number, beat_in_m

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
    out_of_range = 0

    for st, en, pitch, vel, tid, tname in raw_notes:
        s_sec = tick_to_sec(st)
        e_sec = max(s_sec + 0.05, tick_to_sec(en))
        measure, beat_in_m = tick_to_measure_info(st)
        start_beat = st / float(tpb)
        dur_beats = max(0.0625, (en - st) / float(tpb))

        if pitch < MIN_PIANO_NOTE or pitch > MAX_PIANO_NOTE:
            out_of_range += 1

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
            start_tick=st,
            end_tick=en,
            start_beat=start_beat,
            duration_beats=dur_beats,
            beat_in_measure=beat_in_m,
        ))

    notes.sort(key=lambda n: (n.start, n.pitch))
    duration = max(n.end for n in notes)

    measure_times = [(m_number, tick_to_sec(m_tk)) for m_number, m_tk, _, _ in measure_defs]
    measure_times.append((total_measures + 1, max(duration, tick_to_sec(cur_tick))))

    sections: List[SeccionMIDI] = []
    for mk_tick, mk_name in sorted(raw_markers, key=lambda x: x[0]):
        mk_measure, _ = tick_to_measure_info(mk_tick)
        sections.append(SeccionMIDI(measure=mk_measure, time=tick_to_sec(mk_tick), name=mk_name))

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

    difficulty = _calcular_dificultad(notes, steps, duration)

    return CancionMIDI(
        title=path.rsplit('/', 1)[-1],
        duration=duration,
        bpm=first_bpm,
        beats_per_measure=first_ts_num,
        total_measures=total_measures,
        measure_times=measure_times,
        notes=notes,
        steps=steps,
        time_sig_num=first_ts_num,
        time_sig_den=first_ts_den,
        key_signature=key_signature,
        ticks_per_beat=tpb,
        sections=sections,
        out_of_range_count=out_of_range,
        difficulty=difficulty,
    )
