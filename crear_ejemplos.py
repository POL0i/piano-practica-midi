#!/usr/bin/python3
"""Genera archivos MIDI de práctica iniciales (Deltarune + ejercicios de mano izquierda)."""

from pathlib import Path
import mido

OUT_DIR = Path(__file__).resolve().parent / 'canciones'
OUT_DIR.mkdir(parents=True, exist_ok=True)


def add_note(track, pitch, duration_ticks, velocity=80, start_delay=0):
    track.append(mido.Message('note_on', note=pitch, velocity=velocity, time=start_delay))
    track.append(mido.Message('note_off', note=pitch, velocity=0, time=duration_ticks))


def crear_my_castle_town():
    mid = mido.MidiFile(ticks_per_beat=480)
    tempo = mido.bpm2tempo(108)

    rh = mido.MidiTrack()
    lh = mido.MidiTrack()
    mid.tracks.extend([rh, lh])

    rh.append(mido.MetaMessage('track_name', name='Right Hand', time=0))
    rh.append(mido.MetaMessage('set_tempo', tempo=tempo, time=0))
    rh.append(mido.MetaMessage('time_signature', numerator=3, denominator=4, time=0))

    lh.append(mido.MetaMessage('track_name', name='Left Hand', time=0))

    q = 480   # negra
    h = 960   # blanca
    dq = 720  # negra con puntillo
    e = 240   # corchea

    # Melodía estilo My Castle Town (Sol mayor - compás 3/4, 8 compases de práctica)
    melody = [
        # Compás 1 (G)
        (67, q), (71, q), (74, q),
        # Compás 2 (D/F#)
        (78, h), (74, q),
        # Compás 3 (Em)
        (76, dq), (74, e), (71, q),
        # Compás 4 (Bm)
        (74, h + q),
        # Compás 5 (C)
        (72, q), (71, q), (69, q),
        # Compás 6 (G/B)
        (71, h), (67, q),
        # Compás 7 (Am)
        (69, q), (72, q), (71, q),
        # Compás 8 (D)
        (69, h + q),
    ]
    for pitch, dur in melody:
        add_note(rh, pitch, dur, velocity=88)

    # Mano izquierda: bajo + acorde sencillo en 3/4 (octavas / quintas limpias)
    bass_pattern = [
        # Compás 1: G3 - D4 - B3
        (43, q), (55, q), (59, q),
        # Compás 2: F#3 - D4 - A3
        (42, q), (54, q), (57, q),
        # Compás 3: E3 - B3 - G4
        (40, q), (52, q), (55, q),
        # Compás 4: B2 - F#3 - B3
        (47, q), (54, q), (59, q),
        # Compás 5: C2 - C3 - E3
        (36, q), (48, q), (52, q),
        # Compás 6: B2 - D3 - G3
        (47, q), (50, q), (55, q),
        # Compás 7: A2 - C3 - E3
        (45, q), (48, q), (52, q),
        # Compás 8: D3 - A3 - F#4
        (38, q), (50, q), (54, q),
    ]
    for pitch, dur in bass_pattern:
        add_note(lh, pitch, dur, velocity=72)

    out = OUT_DIR / '01_My_Castle_Town_Practica.mid'
    mid.save(str(out))
    print('Creado:', out)


def crear_ejercicio_izquierda():
    mid = mido.MidiFile(ticks_per_beat=480)
    tempo = mido.bpm2tempo(95)

    rh = mido.MidiTrack()
    lh = mido.MidiTrack()
    mid.tracks.extend([rh, lh])

    rh.append(mido.MetaMessage('track_name', name='Right Hand', time=0))
    rh.append(mido.MetaMessage('set_tempo', tempo=tempo, time=0))
    rh.append(mido.MetaMessage('time_signature', numerator=4, denominator=4, time=0))
    lh.append(mido.MetaMessage('track_name', name='Left Hand', time=0))

    q = 480
    h = 960

    # Mano derecha sencilla en blancas para coordinar con movimiento de mano izquierda
    for pitch in [64, 67, 65, 69, 67, 71, 72, 72]:
        add_note(rh, pitch, h, velocity=85)

    # Mano izquierda: octava + quinta/tríada (4 compases de 4/4)
    lh_seq = [
        # C3 -> C4 -> G3 -> E3
        (48, q), (60, q), (55, q), (52, q),
        # F2 -> F3 -> C3 -> A2
        (41, q), (53, q), (48, q), (45, q),
        # G2 -> G3 -> D3 -> B2
        (43, q), (55, q), (50, q), (47, q),
        # C3 -> G3 -> C4 (blanca)
        (48, q), (55, q), (60, h),
    ]
    for pitch, dur in lh_seq:
        add_note(lh, pitch, dur, velocity=75)

    out = OUT_DIR / '02_Coordinacion_Izquierda_Octavas.mid'
    mid.save(str(out))
    print('Creado:', out)


def crear_cancion(nombre_archivo, bpm, num, den, rh_notes, lh_notes):
    mid = mido.MidiFile(ticks_per_beat=480)
    rh = mido.MidiTrack()
    lh = mido.MidiTrack()
    mid.tracks.extend([rh, lh])

    rh.append(mido.MetaMessage('track_name', name='Right Hand', time=0))
    rh.append(mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(bpm), time=0))
    rh.append(mido.MetaMessage('time_signature', numerator=num, denominator=den, time=0))
    lh.append(mido.MetaMessage('track_name', name='Left Hand', time=0))

    for pitch, dur in rh_notes:
        add_note(rh, pitch, dur, velocity=86)
    for pitch, dur in lh_notes:
        add_note(lh, pitch, dur, velocity=72)

    out = OUT_DIR / nombre_archivo
    mid.save(str(out))
    print('Creado:', out)


def crear_nuevas_canciones():
    q = 480
    h = 960
    e = 240
    dq = 720

    # 3. It's Raining Somewhere Else (Undertale) - 96 BPM, 4/4, Dm/F lo-fi jazz
    crear_cancion(
        '03_Its_Raining_Somewhere_Else_Undertale.mid', 96, 4, 4,
        rh_notes=[
            (69, q), (74, q), (74, q), (72, q),
            (74, h), (74, q), (69, q),
            (67, q), (74, q), (74, q), (72, q),
            (67, q), (65, q), (62, q), (64, q),
            (65, h), (67, q), (69, q),
            (69, q), (65, q), (62, h),
        ],
        lh_notes=[
            (46, h), (53, h),
            (45, h), (52, h),
            (43, h), (50, h),
            (41, h), (48, h),
            (46, h), (53, h),
            (38, h), (45, h),
        ],
    )

    # 4. Shop (Undertale) - 135 BPM, 4/4, Ab mayor / Fm (juguetón y accesible)
    crear_cancion(
        '04_Shop_Undertale.mid', 135, 4, 4,
        rh_notes=[
            (68, q), (72, q), (75, q), (72, q),
            (73, h), (72, h),
            (70, q), (68, q), (67, q), (68, q),
            (72, h), (67, h),
            (68, q), (72, q), (75, q), (77, q),
            (75, h), (73, h),
            (72, q), (70, q), (68, q), (67, q),
            (68, h + h),
        ],
        lh_notes=[
            (44, q), (56, q), (51, q), (56, q),
            (49, q), (61, q), (56, q), (61, q),
            (46, q), (58, q), (53, q), (58, q),
            (43, q), (55, q), (51, q), (55, q),
            (44, q), (56, q), (51, q), (56, q),
            (49, q), (61, q), (56, q), (61, q),
            (43, q), (55, q), (51, q), (55, q),
            (44, h), (56, h),
        ],
    )

    # 5. Mad Mew Mew (Undertale) - 120 BPM, 4/4, G# menor (ritmo enérgico)
    crear_cancion(
        '05_Mad_Mew_Mew_Undertale.mid', 120, 4, 4,
        rh_notes=[
            (68, e), (71, e), (75, q), (73, e), (71, e), (70, q),
            (68, e), (71, e), (75, q), (76, q), (75, q),
            (73, e), (75, e), (73, e), (71, e), (70, q), (68, q),
            (71, q), (70, q), (68, h),
        ],
        lh_notes=[
            (44, q), (56, q), (44, q), (56, q),
            (44, q), (56, q), (47, q), (59, q),
            (49, q), (61, q), (46, q), (58, q),
            (47, q), (54, q), (44, h),
        ],
    )

    # 6. Petal Dance (Deltarune) - 135 BPM, 4/4, C menor / Eb mayor
    crear_cancion(
        '06_Petal_Dance_Deltarune.mid', 135, 4, 4,
        rh_notes=[
            (72, dq), (74, e), (75, q), (74, q),
            (72, h), (67, h),
            (70, dq), (72, e), (74, q), (70, q),
            (72, h + h),
            (75, dq), (77, e), (79, q), (77, q),
            (75, h), (74, h),
            (72, q), (74, q), (75, q), (74, q),
            (72, h + h),
        ],
        lh_notes=[
            (48, q), (55, q), (60, q), (55, q),
            (43, q), (50, q), (55, q), (50, q),
            (46, q), (53, q), (58, q), (53, q),
            (48, q), (55, q), (60, h),
            (51, q), (58, q), (63, q), (58, q),
            (46, q), (53, q), (58, q), (53, q),
            (44, q), (51, q), (56, q), (51, q),
            (48, h), (60, h),
        ],
    )

    # 7. Who Might You Be? (Deltarune) - 120 BPM, 4/4
    crear_cancion(
        '07_Who_Might_You_Be_Deltarune.mid', 120, 4, 4,
        rh_notes=[
            (67, q), (72, q), (71, q), (69, q),
            (67, h), (64, h),
            (65, q), (69, q), (67, q), (65, q),
            (64, h + h),
            (67, q), (72, q), (74, q), (72, q),
            (71, h), (69, h),
            (67, q), (69, q), (71, q), (74, q),
            (72, h + h),
        ],
        lh_notes=[
            (48, q), (55, q), (52, q), (55, q),
            (48, q), (55, q), (52, q), (55, q),
            (41, q), (48, q), (45, q), (48, q),
            (48, q), (55, q), (52, h),
            (48, q), (55, q), (52, q), (55, q),
            (43, q), (50, q), (47, q), (50, q),
            (43, q), (50, q), (47, q), (50, q),
            (48, h), (60, h),
        ],
    )


if __name__ == '__main__':
    crear_my_castle_town()
    crear_ejercicio_izquierda()
    crear_nuevas_canciones()
