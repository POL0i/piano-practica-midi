"""Renderizador vectorial de partitura (Grand Staff: Clave de Sol y Fa) en Cairo puro."""

from bisect import bisect_left, bisect_right
import math
from typing import Dict, List, Optional, Set, Tuple
import cairo

_STAFF_SYS_CACHE: Dict[str, object] = {'key': None, 'surface': None, 'notes': [], 'geom': None}
_SONG_IDX_CACHE: Dict[int, Tuple[List[float], List[int], Dict[int, float]]] = {}


def _get_song_staff_index(song):
    sid = id(song)
    cached = _SONG_IDX_CACHE.get(sid)
    if cached is not None:
        return cached
    m_times = [mt for m_num, mt in song.measure_times if m_num <= song.total_measures]
    m_map = {m_num: mt for m_num, mt in song.measure_times}
    note_measures = [n.measure for n in song.notes]
    if len(_SONG_IDX_CACHE) > 8:
        _SONG_IDX_CACHE.clear()
    _SONG_IDX_CACHE[sid] = (m_times, note_measures, m_map)
    return m_times, note_measures, m_map

# Mapeo semitono (0..11) -> (paso diatónico 0..6, es_sostenido)
_SEMITONE_TO_DIATONIC = [
    (0, False),  # C
    (0, True),   # C#
    (1, False),  # D
    (1, True),   # D#
    (2, False),  # E
    (3, False),  # F
    (3, True),   # F#
    (4, False),  # G
    (4, True),   # G#
    (5, False),  # A
    (5, True),   # A#
    (6, False),  # B
]

# Líneas de referencia (paso diatónico absoluto = octava * 7 + nota_diatónica)
# C4 (MIDI 60) => (60 // 12) * 7 + 0 = 35
TREBLE_BOTTOM_STEP = 37  # E4 (primera línea Clave de Sol)
TREBLE_TOP_STEP = 45     # F5 (quinta línea Clave de Sol)
BASS_BOTTOM_STEP = 25    # G2 (primera línea Clave de Fa)
BASS_TOP_STEP = 33       # A3 (quinta línea Clave de Fa)


def midi_to_diatonic(pitch: int) -> Tuple[int, bool]:
    octave_block = pitch // 12
    deg, sharp = _SEMITONE_TO_DIATONIC[pitch % 12]
    return octave_block * 7 + deg, sharp


def _step_to_y(step: int, bottom_step: int, bottom_line_y: float, line_sp: float) -> float:
    return bottom_line_y - (step - bottom_step) * (line_sp * 0.5)


def _draw_brace(cr: cairo.Context, x: float, y_top: float, y_bot: float, ink_rgba):
    mid_y = (y_top + y_bot) * 0.5
    h = y_bot - y_top
    bw = max(7.0, min(12.0, h * 0.085))
    cr.save()
    cr.set_source_rgba(*ink_rgba)
    cr.set_line_width(2.0)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    # Mitad superior
    cr.move_to(x + bw * 0.35, y_top)
    cr.curve_to(x - bw * 0.55, y_top + h * 0.08, x + bw * 0.15, mid_y - h * 0.10, x - bw * 0.65, mid_y)
    # Mitad inferior
    cr.curve_to(x + bw * 0.15, mid_y + h * 0.10, x - bw * 0.55, y_bot - h * 0.08, x + bw * 0.35, y_bot)
    cr.stroke()
    cr.restore()


def _draw_treble_clef(cr: cairo.Context, cx: float, bottom_y: float, line_sp: float, ink_rgba):
    """Dibuja una Clave de Sol estilizada en curvas Bézier."""
    g_y = bottom_y - line_sp  # línea de Sol (2da línea)
    top_y = bottom_y - line_sp * 4.0
    cr.save()
    cr.set_source_rgba(*ink_rgba)
    cr.set_line_width(max(1.5, line_sp * 0.19))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)

    # Espiral inferior sobre la línea de Sol
    cr.move_to(cx + line_sp * 0.15, g_y + line_sp * 0.10)
    cr.curve_to(
        cx - line_sp * 0.65, g_y + line_sp * 0.25,
        cx - line_sp * 0.72, g_y - line_sp * 0.75,
        cx + line_sp * 0.08, g_y - line_sp * 0.75,
    )
    cr.curve_to(
        cx + line_sp * 0.92, g_y - line_sp * 0.75,
        cx + line_sp * 0.95, bottom_y + line_sp * 0.20,
        cx - line_sp * 0.05, bottom_y + line_sp * 0.18,
    )
    cr.curve_to(
        cx - line_sp * 1.02, bottom_y + line_sp * 0.15,
        cx - line_sp * 0.98, top_y + line_sp * 0.95,
        cx + line_sp * 0.28, top_y - line_sp * 0.55,
    )
    # Bucle superior y tallo vertical
    cr.curve_to(
        cx + line_sp * 0.62, top_y - line_sp * 1.15,
        cx - line_sp * 0.15, top_y - line_sp * 1.45,
        cx - line_sp * 0.22, top_y - line_sp * 0.40,
    )
    cr.line_to(cx + line_sp * 0.12, bottom_y + line_sp * 1.25)
    cr.curve_to(
        cx + line_sp * 0.18, bottom_y + line_sp * 1.75,
        cx - line_sp * 0.55, bottom_y + line_sp * 1.85,
        cx - line_sp * 0.52, bottom_y + line_sp * 1.35,
    )
    cr.stroke()

    cr.arc(cx - line_sp * 0.48, bottom_y + line_sp * 1.35, line_sp * 0.22, 0, 2 * math.pi)
    cr.fill()
    cr.restore()


def _draw_bass_clef(cr: cairo.Context, cx: float, bottom_y: float, line_sp: float, ink_rgba):
    """Dibuja una Clave de Fa estilizada en curvas Bézier."""
    f_y = bottom_y - line_sp * 3.0  # línea de Fa (4ta línea)
    cr.save()
    cr.set_source_rgba(*ink_rgba)
    cr.set_line_width(max(1.6, line_sp * 0.22))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)

    # Punto inicial en línea de Fa
    cr.arc(cx - line_sp * 0.45, f_y, line_sp * 0.30, 0, 2 * math.pi)
    cr.fill()

    # Curva en C invertida
    cr.move_to(cx - line_sp * 0.45, f_y)
    cr.curve_to(
        cx - line_sp * 0.50, f_y - line_sp * 1.15,
        cx + line_sp * 0.72, f_y - line_sp * 1.10,
        cx + line_sp * 0.68, f_y + line_sp * 0.10,
    )
    cr.curve_to(
        cx + line_sp * 0.62, f_y + line_sp * 1.35,
        cx - line_sp * 0.10, bottom_y + line_sp * 0.15,
        cx - line_sp * 0.68, bottom_y + line_sp * 0.55,
    )
    cr.stroke()

    # Dos puntos rodeando la línea de Fa
    dot_r = max(1.4, line_sp * 0.17)
    cr.arc(cx + line_sp * 1.10, f_y - line_sp * 0.45, dot_r, 0, 2 * math.pi)
    cr.fill()
    cr.arc(cx + line_sp * 1.10, f_y + line_sp * 0.45, dot_r, 0, 2 * math.pi)
    cr.fill()
    cr.restore()


def _draw_ledger_lines(
    cr: cairo.Context,
    nx: float,
    step: int,
    bottom_step: int,
    top_step: int,
    bottom_y: float,
    line_sp: float,
    rx: float,
    color_rgba,
):
    cr.save()
    cr.set_source_rgba(*color_rgba)
    cr.set_line_width(1.1)
    half_w = rx * 1.65
    if step < bottom_step - 1:
        s = bottom_step - 2
        while s >= step:
            ly = _step_to_y(s, bottom_step, bottom_y, line_sp)
            cr.move_to(nx - half_w, ly)
            cr.line_to(nx + half_w, ly)
            cr.stroke()
            s -= 2
    elif step > top_step + 1:
        s = top_step + 2
        while s <= step:
            ly = _step_to_y(s, bottom_step, bottom_y, line_sp)
            cr.move_to(nx - half_w, ly)
            cr.line_to(nx + half_w, ly)
            cr.stroke()
            s += 2
    cr.restore()


def _draw_notehead(
    cr: cairo.Context,
    nx: float,
    ny: float,
    rx: float,
    ry: float,
    hollow: bool,
    fill_rgba,
    stroke_rgba,
    glow_rgba=None,
):
    if glow_rgba is not None:
        cr.save()
        cr.set_source_rgba(*glow_rgba)
        cr.arc(nx, ny, rx * 1.9, 0, 2 * math.pi)
        cr.fill()
        cr.restore()

    cr.save()
    cr.translate(nx, ny)
    cr.rotate(-0.32)
    cr.scale(rx, ry)
    cr.arc(0.0, 0.0, 1.0, 0, 2 * math.pi)
    cr.restore()

    if hollow:
        cr.set_source_rgba(*stroke_rgba)
        cr.set_line_width(1.8)
        cr.stroke()
    else:
        cr.set_source_rgba(*fill_rgba)
        cr.fill()


def _draw_flags(cr: cairo.Context, sx: float, sy_tip: float, stem_up: bool, count: int, line_sp: float, color_rgba):
    cr.save()
    cr.set_source_rgba(*color_rgba)
    cr.set_line_width(1.7)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    dir_y = 1.0 if stem_up else -1.0
    for i in range(count):
        fy = sy_tip + dir_y * (i * line_sp * 0.58)
        cr.move_to(sx, fy)
        cr.curve_to(
            sx + line_sp * 0.75, fy + dir_y * line_sp * 0.35,
            sx + line_sp * 0.85, fy + dir_y * line_sp * 1.10,
            sx + line_sp * 0.25, fy + dir_y * line_sp * 1.45,
        )
        cr.stroke()
    cr.restore()


def draw_grand_staff(
    cr: cairo.Context,
    x: float,
    y: float,
    w: float,
    h: float,
    song,
    visual_time: float,
    hand_filter: str,
    target_notes: Set[int],
    pressed_notes: Dict[int, Tuple[float, float, float]],
    theme: dict,
    staff_style: str = 'parchment',
    loop_enabled: bool = False,
    loop_start_bar: int = 1,
    loop_end_bar: int = 4,
    bars_per_system: int = 4,
):
    """Dibuja el panel Grand Staff usando caché ImageSurface por sistema de 4 compases."""
    iw, ih = int(round(w)), int(round(h))
    if iw < 120 or ih < 80:
        return

    is_parchment = (staff_style == 'parchment')
    if is_parchment:
        staff_line_rgba = (0.20, 0.17, 0.14, 0.68)
        ink_rgba = (0.10, 0.09, 0.08, 0.94)
        muted_rgba = (0.38, 0.34, 0.29, 0.70)
        bar_num_rgba = (0.42, 0.36, 0.28, 0.85)
        playhead_core = (0.88, 0.56, 0.14, 0.95)
        playhead_glow = (0.96, 0.68, 0.20)
    else:
        staff_line_rgba = (0.62, 0.72, 0.86, 0.30)
        ink_rgba = (0.90, 0.94, 0.98, 0.92)
        muted_rgba = (0.55, 0.63, 0.75, 0.55)
        bar_num_rgba = (0.65, 0.75, 0.88, 0.75)
        playhead_core = (0.25, 0.88, 1.00, 0.95)
        playhead_glow = (0.20, 0.82, 1.00)

    # Determinar bloque de 4 compases actual con bisect O(log M)
    if song and song.notes:
        m_times, note_measures, measure_time_map = _get_song_staff_index(song)
        pos_m = bisect_right(m_times, visual_time + 1e-4)
        m_cur = max(1, min(song.total_measures, pos_m if pos_m > 0 else 1))
        blk_start = ((m_cur - 1) // bars_per_system) * bars_per_system + 1
        blk_end = min(song.total_measures, blk_start + bars_per_system - 1)
    else:
        m_times, note_measures, measure_time_map = [], [], {}
        m_cur = 1
        blk_start = 1
        blk_end = 1

    cache_key = (
        id(song) if song else 0,
        blk_start,
        blk_end,
        iw,
        ih,
        hand_filter,
        staff_style,
        theme['left'],
        theme['right'],
        loop_enabled,
        loop_start_bar if loop_enabled else 0,
        loop_end_bar if loop_enabled else 0,
        bars_per_system,
    )

    if _STAFF_SYS_CACHE['key'] != cache_key:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, iw, ih)
        scr = cairo.Context(surf)

        if is_parchment:
            bg = cairo.LinearGradient(0, 0, 0, ih)
            bg.add_color_stop_rgb(0.0, 0.965, 0.945, 0.895)
            bg.add_color_stop_rgb(1.0, 0.925, 0.895, 0.825)
        else:
            bg = cairo.LinearGradient(0, 0, 0, ih)
            bg.add_color_stop_rgb(0.0, 0.032, 0.048, 0.082)
            bg.add_color_stop_rgb(1.0, 0.048, 0.070, 0.115)
        scr.set_source(bg)
        scr.rectangle(0, 0, iw, ih)
        scr.fill()

        top_sh = cairo.LinearGradient(0, 0, 0, 10.0)
        top_sh.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.34 if is_parchment else 0.55)
        top_sh.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.00)
        scr.set_source(top_sh)
        scr.rectangle(0, 0, iw, 10.0)
        scr.fill()

        line_sp = max(6.5, min(11.0, ih / 19.5))
        staff_h = line_sp * 4.0
        gap_h = line_sp * 4.6
        total_sys_h = staff_h * 2.0 + gap_h
        sys_top_y = (ih - total_sys_h) * 0.52
        treble_top_y = sys_top_y
        treble_bot_y = treble_top_y + staff_h
        bass_top_y = treble_bot_y + gap_h
        bass_bot_y = bass_top_y + staff_h

        left_margin = 32.0
        right_margin = iw - 24.0
        header_w = 68.0
        music_x0 = left_margin + header_w
        music_w = max(80.0, right_margin - music_x0)

        scr.set_source_rgba(*staff_line_rgba)
        scr.set_line_width(1.0)
        for base_y in (treble_top_y, bass_top_y):
            for i in range(5):
                ly = base_y + i * line_sp
                scr.move_to(left_margin, ly)
                scr.line_to(right_margin, ly)
                scr.stroke()

        scr.set_source_rgba(*ink_rgba)
        scr.set_line_width(1.8)
        scr.move_to(left_margin, treble_top_y)
        scr.line_to(left_margin, bass_bot_y)
        scr.stroke()

        _draw_brace(scr, left_margin - 6.0, treble_top_y, bass_bot_y, ink_rgba)
        _draw_treble_clef(scr, left_margin + 20.0, treble_bot_y, line_sp, ink_rgba)
        _draw_bass_clef(scr, left_margin + 19.0, bass_bot_y, line_sp, ink_rgba)

        cached_notes = []
        bar_w = music_w / float(bars_per_system)
        rx = line_sp * 0.58
        ry = line_sp * 0.43

        if not song or not song.notes:
            scr.select_font_face('Serif', cairo.FONT_SLANT_ITALIC, cairo.FONT_WEIGHT_NORMAL)
            scr.set_font_size(14.0)
            scr.set_source_rgba(*muted_rgba)
            scr.move_to(music_x0 + 20.0, (treble_bot_y + bass_top_y) * 0.5 + 5.0)
            scr.show_text('Carga un archivo MIDI para ver la partitura sincronizada')
        else:
            scr.select_font_face('Serif', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            scr.set_font_size(line_sp * 1.85)
            scr.set_source_rgba(*ink_rgba)
            ts_x = left_margin + 44.0
            for base_y in (treble_top_y, bass_top_y):
                num_s = str(song.time_sig_num)
                den_s = str(song.time_sig_den)
                en = scr.text_extents(num_s)
                ed = scr.text_extents(den_s)
                scr.move_to(ts_x - en.width * 0.5, base_y + line_sp * 1.85)
                scr.show_text(num_s)
                scr.move_to(ts_x - ed.width * 0.5, base_y + line_sp * 3.85)
                scr.show_text(den_s)

            vis_bars = max(1, blk_end - blk_start + 1)
            for i in range(vis_bars):
                m_num = blk_start + i
                bx0 = music_x0 + i * bar_w
                bx1 = bx0 + bar_w

                if loop_enabled and loop_start_bar <= m_num <= loop_end_bar:
                    scr.set_source_rgba(0.98, 0.78, 0.20, 0.14 if is_parchment else 0.12)
                    scr.rectangle(bx0, treble_top_y - 6.0, bar_w, (bass_bot_y - treble_top_y) + 12.0)
                    scr.fill()
                    scr.set_source_rgba(0.96, 0.72, 0.14, 0.85)
                    scr.set_line_width(2.0)
                    scr.move_to(bx0, treble_top_y - 6.0)
                    scr.line_to(bx1, treble_top_y - 6.0)
                    scr.stroke()

                scr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                scr.set_font_size(9.5)
                scr.set_source_rgba(*bar_num_rgba)
                scr.move_to(bx0 + 4.0, treble_top_y - 10.0)
                scr.show_text(str(m_num))

                scr.set_source_rgba(*ink_rgba)
                is_final_bar = (m_num == song.total_measures)
                scr.set_line_width(2.4 if is_final_bar else 1.1)
                scr.move_to(bx1, treble_top_y)
                scr.line_to(bx1, bass_bot_y)
                scr.stroke()
                if is_final_bar:
                    scr.set_line_width(1.0)
                    scr.move_to(bx1 - 4.5, treble_top_y)
                    scr.line_to(bx1 - 4.5, bass_bot_y)
                    scr.stroke()

            beats_per_bar = max(0.5, song.time_sig_num * (4.0 / max(1, song.time_sig_den)))
            i0 = bisect_left(note_measures, blk_start)
            i1 = bisect_right(note_measures, blk_end)
            vis_notes = song.notes[i0:i1]

            groups: List[List] = []
            for n in vis_notes:
                placed = False
                for g in reversed(groups):
                    ref = g[0]
                    if ref.measure == n.measure and ref.hand == n.hand and abs(ref.start - n.start) <= 0.035:
                        g.append(n)
                        placed = True
                        break
                    if n.start - ref.start > 0.05:
                        break
                if not placed:
                    groups.append([n])

            stem_len = line_sp * 3.15
            col_l = theme['left']
            col_r = theme['right']

            for g in groups:
                g.sort(key=lambda item: item.pitch)
                ref = g[0]
                bar_idx = ref.measure - blk_start
                bx0 = music_x0 + bar_idx * bar_w
                inner_pad = min(22.0, bar_w * 0.11)
                usable_bar_w = max(20.0, bar_w - inner_pad * 1.65)
                beat_frac = max(0.0, min(0.96, ref.beat_in_measure / beats_per_bar))
                nx_base = bx0 + inner_pad + beat_frac * usable_bar_w

                is_treble = (ref.hand == 'right')
                b_step = TREBLE_BOTTOM_STEP if is_treble else BASS_BOTTOM_STEP
                t_step = TREBLE_TOP_STEP if is_treble else BASS_TOP_STEP
                b_y = treble_bot_y if is_treble else bass_bot_y
                mid_step = b_step + 4

                activo = (hand_filter == 'both' or ref.hand == hand_filter)
                hand_rgb = col_l if ref.hand == 'left' else col_r

                steps_info = []
                for n in g:
                    st, sharp = midi_to_diatonic(n.pitch)
                    ny = _step_to_y(st, b_step, b_y, line_sp)
                    steps_info.append((n, st, sharp, ny))

                avg_step = sum(s[1] for s in steps_info) / float(len(steps_info))
                stem_up = (avg_step < mid_step)

                dur_b = max(n.duration_beats for n in g)
                is_whole = dur_b >= 3.25
                is_hollow = dur_b >= 1.50
                flag_count = 0 if dur_b >= 0.75 else (1 if dur_b >= 0.35 else 2)

                if not is_whole:
                    y_low = max(s[3] for s in steps_info)
                    y_high = min(s[3] for s in steps_info)
                    sx = nx_base + rx * 0.88 if stem_up else nx_base - rx * 0.88
                    sy_start = y_low if stem_up else y_high
                    sy_tip = (y_high - stem_len) if stem_up else (y_low + stem_len)

                    if is_parchment:
                        stem_rgba = (*ink_rgba[:3], 0.85 if activo else 0.25)
                    else:
                        stem_rgba = (*hand_rgb, 0.88 if activo else 0.22)
                    scr.set_source_rgba(*stem_rgba)
                    scr.set_line_width(1.35)
                    scr.move_to(sx, sy_start)
                    scr.line_to(sx, sy_tip)
                    scr.stroke()

                    if flag_count > 0:
                        _draw_flags(scr, sx, sy_tip, stem_up, flag_count, line_sp, stem_rgba)

                prev_step = None
                for n, st, sharp, ny in steps_info:
                    offset_x = 0.0
                    if prev_step is not None and abs(st - prev_step) <= 1:
                        offset_x = (rx * 1.85) if stem_up else (-rx * 1.85)
                    prev_step = st
                    nx = nx_base + offset_x

                    _draw_ledger_lines(scr, nx, st, b_step, t_step, b_y, line_sp, rx, staff_line_rgba)

                    if is_parchment:
                        if activo:
                            fill_rgba = (
                                ink_rgba[0] * 0.72 + hand_rgb[0] * 0.28,
                                ink_rgba[1] * 0.72 + hand_rgb[1] * 0.28,
                                ink_rgba[2] * 0.72 + hand_rgb[2] * 0.28,
                                0.96,
                            )
                        else:
                            fill_rgba = (0.45, 0.42, 0.38, 0.28)
                    else:
                        fill_rgba = (*hand_rgb, 0.92 if activo else 0.22)

                    if sharp:
                        scr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                        scr.set_font_size(line_sp * 1.35)
                        scr.set_source_rgba(*fill_rgba)
                        scr.move_to(nx - rx * 2.55, ny + line_sp * 0.42)
                        scr.show_text('♯')

                    _draw_notehead(scr, nx, ny, rx, ry, is_hollow, fill_rgba, fill_rgba, None)
                    cached_notes.append((n, nx, ny, is_hollow, activo, hand_rgb))

        _STAFF_SYS_CACHE['key'] = cache_key
        _STAFF_SYS_CACHE['surface'] = surf
        _STAFF_SYS_CACHE['notes'] = cached_notes
        _STAFF_SYS_CACHE['geom'] = (music_x0, bar_w, treble_top_y, bass_bot_y, rx, ry)

    cr.save()
    cr.rectangle(x, y, iw, ih)
    cr.clip()

    # Blit instantáneo del sistema cacheado
    cr.set_source_surface(_STAFF_SYS_CACHE['surface'], x, y)
    cr.paint()

    music_x0, bar_w, treble_top_y, bass_bot_y, rx, ry = _STAFF_SYS_CACHE['geom']
    col_hit = theme['hit']

    # Sobredibujar solo las notas activas / objetivo / pulsadas en el instante actual
    for n, nx, ny, is_hollow, activo, hand_rgb in _STAFF_SYS_CACHE['notes']:
        is_now = (n.start - 0.04 <= visual_time <= n.end + 0.03)
        is_tgt = (n.pitch in target_notes and abs(n.start - visual_time) <= 0.12)
        is_pressed = (n.pitch in pressed_notes and is_now)
        if not (is_pressed or is_tgt or (is_now and activo)):
            continue
        if is_pressed or is_tgt:
            fill_rgba = (*col_hit, 1.0) if not is_parchment else (0.85, 0.48, 0.08, 1.0)
            glow_rgba = (*playhead_glow, 0.34)
        else:
            fill_rgba = (*hand_rgb, 1.0)
            glow_rgba = (*hand_rgb, 0.28)
        _draw_notehead(cr, x + nx, y + ny, rx, ry, is_hollow, fill_rgba, fill_rgba, glow_rgba)

    # Cursor luminoso vertical (Playhead) sincronizado con visual_time
    if song and song.notes and blk_start <= m_cur <= blk_end:
        t0 = measure_time_map.get(m_cur, 0.0)
        t1 = measure_time_map.get(m_cur + 1, song.duration)
        bar_dur = max(0.05, t1 - t0)
        frac_bar = max(0.0, min(1.0, (visual_time - t0) / bar_dur))

        bar_idx = m_cur - blk_start
        bx0 = x + music_x0 + bar_idx * bar_w
        inner_pad = min(22.0, bar_w * 0.11)
        usable_bar_w = max(20.0, bar_w - inner_pad * 1.65)
        px = bx0 + inner_pad + frac_bar * usable_bar_w

        py_top = y + treble_top_y - 16.0
        py_bot = y + bass_bot_y + 16.0

        glow_w = 18.0
        pg = cairo.LinearGradient(px - glow_w, 0, px + glow_w, 0)
        pg.add_color_stop_rgba(0.0, *playhead_glow, 0.00)
        pg.add_color_stop_rgba(0.5, *playhead_glow, 0.34)
        pg.add_color_stop_rgba(1.0, *playhead_glow, 0.00)
        cr.set_source(pg)
        cr.rectangle(px - glow_w, py_top, glow_w * 2.0, py_bot - py_top)
        cr.fill()

        cr.set_source_rgba(*playhead_core)
        cr.set_line_width(2.0)
        cr.move_to(px, py_top)
        cr.line_to(px, py_bot)
        cr.stroke()

        for dy_end in (py_top, py_bot):
            cr.new_path()
            cr.move_to(px, dy_end - 4.0)
            cr.line_to(px + 3.5, dy_end)
            cr.line_to(px, dy_end + 4.0)
            cr.line_to(px - 3.5, dy_end)
            cr.close_path()
            cr.set_source_rgba(*playhead_core)
            cr.fill()

    cr.restore()
