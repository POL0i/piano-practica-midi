#!/usr/bin/python3
"""Extrae notas MIDI leyendo píxeles Magenta (MI) y Cian (MD) de tutoriales tipo Sheet Music Boss."""

import sys
from pathlib import Path
import cv2
import numpy as np
import mido

BLACK_OFFSETS = {1, 3, 6, 8, 10}
MIN_MIDI = 21   # A0 (88 teclas)
MAX_MIDI = 108  # C8


def build_key_sample_points(width: int):
    """Devuelve lista de (midi_note, is_black, x_center, y_sample) para 88 teclas."""
    white_notes = [n for n in range(MIN_MIDI, MAX_MIDI + 1) if (n % 12) not in BLACK_OFFSETS]
    ww = width / len(white_notes)  # 52 teclas blancas
    white_x = {n: (i + 0.5) * ww for i, n in enumerate(white_notes)}

    points = []
    for n in range(MIN_MIDI, MAX_MIDI + 1):
        if (n % 12) not in BLACK_OFFSETS:
            points.append((n, False, int(round(white_x[n])), 500))
        else:
            # Tecla negra está entre n-1 y n+1
            bx = (white_x[n - 1] + white_x[n + 1]) / 2.0
            points.append((n, True, int(round(bx)), 500))
    return points


def classify_pixel(bgr):
    """Devuelve (hand, intensity) o (None, 0)."""
    b, g, r = int(bgr[0]), int(bgr[1]), int(bgr[2])
    if b > 190 and r > 175 and (b - g) > 85 and (r - g) > 85:
        return 'left', b + r - 2 * g
    if b > 200 and g > 165 and (b - r) > 95:
        return 'right', b + g - 2 * r
    return None, 0


def extract_midi_from_video(video_path: str, out_midi_path: str, bpm: float = 120.0, num: int = 3, den: int = 4):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"No se pudo abrir {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    pts = build_key_sample_points(width)

    active = {}  # note -> (start_sec, hand)
    events = []  # (start_sec, end_sec, pitch, hand)

    frame_idx = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        t = frame_idx / fps
        frame_idx += 1

        # Verificar que el teclado esté visible (fila y=692 debe tener brillo alto)
        if frame[692, :, :].mean() < 80:
            for note, (st, hnd) in list(active.items()):
                if t - st >= 0.07:
                    events.append((st, t, note, hnd))
                del active[note]
            continue

        frame_hits = {}
        for note, is_blk, cx, cy in pts:
            patch = frame[cy - 1:cy + 2, max(0, cx - 1):min(width, cx + 2)]
            mean_bgr = patch.mean(axis=(0, 1))
            hand, score = classify_pixel(mean_bgr)
            if hand is not None:
                frame_hits[note] = (hand, score)

        # Suprimir sangrado lateral entre semitonos adyacentes (ej. tecla blanca sangrando a negra vecina)
        filtered_hits = {}
        for note, (hand, score) in frame_hits.items():
            prev_hit = frame_hits.get(note - 1)
            next_hit = frame_hits.get(note + 1)
            if (prev_hit and prev_hit[0] == hand and prev_hit[1] > score * 1.15) or \
               (next_hit and next_hit[0] == hand and next_hit[1] > score * 1.15):
                continue
            filtered_hits[note] = hand

        for note, _, _, _ in pts:
            hand = filtered_hits.get(note)
            if hand is not None:
                if note not in active:
                    active[note] = (t, hand)
            else:
                if note in active:
                    st, hnd = active.pop(note)
                    if t - st >= 0.07:
                        events.append((st, t, note, hnd))

    cap.release()

    if not events:
        raise RuntimeError("No se detectaron notas en el video.")

    # Recortar silencio de la intro para que la primera nota empiece en t=0.0
    t0 = min(e[0] for e in events)
    tpb = 480
    tempo = mido.bpm2tempo(bpm)

    mid = mido.MidiFile(ticks_per_beat=tpb)
    rh = mido.MidiTrack()
    lh = mido.MidiTrack()
    mid.tracks.extend([rh, lh])

    rh.append(mido.MetaMessage('track_name', name='Right Hand', time=0))
    rh.append(mido.MetaMessage('set_tempo', tempo=tempo, time=0))
    rh.append(mido.MetaMessage('time_signature', numerator=num, denominator=den, time=0))
    lh.append(mido.MetaMessage('track_name', name='Left Hand', time=0))

    def to_ticks(sec):
        return max(0, int(round(mido.second2tick(sec, tpb, tempo))))

    rh_msgs = []
    lh_msgs = []
    for st, en, pitch, hand in events:
        # Ajustar al rango de 61 teclas (C2=36 a C7=96)
        while pitch < 36:
            pitch += 12
        while pitch > 96:
            pitch -= 12
        st_tick = to_ticks(st - t0)
        en_tick = max(st_tick + 30, to_ticks(en - t0))
        target = lh_msgs if hand == 'left' else rh_msgs
        target.append((st_tick, 1, pitch, 78 if hand == 'left' else 88))
        target.append((en_tick, 0, pitch, 0))

    for msgs, track in [(rh_msgs, rh), (lh_msgs, lh)]:
        msgs.sort(key=lambda x: (x[0], x[1]))
        prev = 0
        for tick, kind, pitch, vel in msgs:
            delta = tick - prev
            prev = tick
            if kind == 1:
                track.append(mido.Message('note_on', note=pitch, velocity=vel, time=delta))
            else:
                track.append(mido.Message('note_off', note=pitch, velocity=0, time=delta))

    Path(out_midi_path).parent.mkdir(parents=True, exist_ok=True)
    mid.save(out_midi_path)
    print(f"Extraído: {len(events)} notas ({len(rh_msgs)//2} MD, {len(lh_msgs)//2} MI) -> {out_midi_path}")


if __name__ == '__main__':
    vid = sys.argv[1] if len(sys.argv) > 1 else '/tmp/who_might_you_be.mp4'
    out = sys.argv[2] if len(sys.argv) > 2 else '/home/denis/Documentos/Piano-Practica/canciones/08_Who_Might_You_Be_SheetMusicBoss.mid'
    extract_midi_from_video(vid, out)
