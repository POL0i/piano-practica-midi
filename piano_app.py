#!/usr/bin/python3
"""Practicador visual de piano estilo Neón (GTK 3 + Cairo + USB-MIDI) con Biblioteca y Preview."""

import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib, Gdk, GdkPixbuf
import cairo
import mido

from midi_loader import CancionMIDI, cargar_midi, midi_to_name
from pc_synth import PianoSynthPC
from staff_renderer import draw_grand_staff

BASE_DIR = Path(__file__).resolve().parent
CANCIONES_DIR = BASE_DIR / 'canciones'
PORTADAS_DIR = BASE_DIR / 'portadas'

MIN_NOTE = 36   # C2 (teclado 61 teclas PSR-E413)
MAX_NOTE = 96   # C7
BLACK_OFFSETS = {1, 3, 6, 8, 10}

COL_LEFT = (1.00, 0.14, 0.24)    # Rojo neón (Mano Izquierda)
COL_RIGHT = (0.00, 0.88, 1.00)   # Cian eléctrico (Mano Derecha)
COL_HIT = (1.00, 0.82, 0.25)     # Dorado acierto

THEMES = {
    'eclipse': {
        'label': 'Eclipse',
        'left': (0.30, 0.92, 0.96),      # Cian hielo (MI, estilo domos.jpg)
        'right': (1.00, 0.84, 0.32),     # Dorado solar (MD, estilo domos.jpg)
        'hit': (1.00, 0.96, 0.78),
        'ivory': True,
        'laser_line': False,
        'felt': (0.45, 0.06, 0.10),
    },
    'neon': {
        'label': 'Neón',
        'left': COL_LEFT,
        'right': COL_RIGHT,
        'hit': COL_HIT,
        'ivory': False,
        'laser_line': True,
        'felt': (0.36, 0.05, 0.10),
    },
    'estudio': {
        'label': 'Estudio',
        'left': (0.94, 0.42, 0.46),
        'right': (0.35, 0.76, 0.98),
        'hit': (0.98, 0.84, 0.36),
        'ivory': True,
        'laser_line': False,
        'felt': (0.32, 0.06, 0.09),
    },
}


def is_black(note: int) -> bool:
    return (note % 12) in BLACK_OFFSETS


def rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float):
    r = min(r, w / 2.0, h / 2.0)
    if r <= 0:
        cr.rectangle(x, y, w, h)
        return
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def metadata_cancion(nombre_archivo: str) -> Tuple[str, str, str]:
    """Devuelve (imagen, color_acento, descripcion) según la canción."""
    nl = nombre_archivo.lower()
    if 'garden' in nl:
        return 'asgore_dw.png', '#a855f7', 'Melodía emotiva y amplia con acompañamientos armónicos suaves.'
    if 'petal' in nl:
        return 'asgore_dw.png', '#ec4899', 'Tema delicado con arpegios fluidos ideales para coordinación.'
    if 'sunset' in nl:
        return 'asgore_dw.png', '#f97316', 'Atmósfera melancólica con acordes graves y progresiones marcadas.'
    if 'flower' in nl:
        return 'asgore_dw.png', '#a855f7', 'Pieza extensa y expresiva con secciones tranquilas e intensas.'
    if 'weak' in nl:
        return 'asgore.png', '#eab308', 'Arreglo pausado y accesible para practicar lectura en ambas manos.'
    if 'dad' in nl:
        return 'asgore.png', '#f59e0b', 'Tema corto y cálido, excelente para calentar antes de piezas largas.'
    if 'shop' in nl or 'hip_shop' in nl:
        return 'asgore.png', '#f59e0b', 'Ritmo juguetón y alegre de tienda con bajos alternados.'
    if 'raining' in nl:
        return 'sans.gif', '#38bdf8', 'Jazz relajado estilo lo-fi; perfecto para practicar control de tempo.'
    if 'walking' in nl:
        return 'sans.gif', '#38bdf8', 'Melodía serena con mano izquierda estable y frases claras.'
    if 'that day' in nl:
        return 'sans.gif', '#60a5fa', 'Tema nostálgico con cambios suaves entre mano izquierda y derecha.'
    if 'spear' in nl:
        return 'undyne.gif', '#3b82f6', 'Tema de batalla veloz y enérgico; recomendado usar Mano Derecha/Izq.'
    if 'bigshot' in nl:
        return 'Spamton_NEO_battle_idle.gif', '#ec4899', 'Arreglo completo frenético con múltiples pistas y cambios rápidos.'
    if 'violet' in nl:
        return 'kris.png', '#8b5cf6', 'Tema táctico rítmico con patrones repetitivos para mano izquierda.'
    if 'running' in nl:
        return 'kris.png', '#06b6d4', 'Melodía dinámica y constante con movimiento ágil en ambas manos.'
    if 'cyber' in nl:
        return 'kris.png', '#06b6d4', 'Arreglo electrónico vibrante de Cyber Field con varias capas.'
    if any(k in nl for k in ('world revolving', 'circus')):
        return 'Spamton_NEO_battle_idle.gif', '#a855f7', 'Tema caótico de Jevil en compás rápido; un reto divertido.'
    if any(k in nl for k in ('field of hopes', 'scarlet forest', 'before the story', 'legend', 'town', 'home', 'school', 'quiet autumn', 'empty town')):
        return 'kris.png', '#38bdf8', 'Tema clásico de Deltarune Capítulo 1, ideal para practicar melodía y bajos.'
    if any(k in nl for k in ('lancer', 'susie', 'rude buster', 'chaos king', 'chase', 'rouxls', 'checker')):
        return 'undyne.gif', '#ef4444', 'Tema de combate/personaje del Capítulo 1 con ritmo marcado.'
    if any(k in nl for k in ('don\'t forget', 'friendship', 'april', 'hip shop', 'lantern')):
        return 'asgore.png', '#f59e0b', 'Pieza melódica corta o moderada del Capítulo 1, muy disfrutable al piano.'
    return 'kris.png', '#38bdf8', 'Archivo MIDI listo para practicar en 61 teclas.'


@dataclass
class HitEffect:
    x: float
    y: float
    w: float
    color: Tuple[float, float, float]
    sparks: List[Tuple[float, float, float, float]]
    age: float = 0.0
    duration: float = 0.55


APP_CSS = """
window, .background {
    background-color: #05070b;
    color: #e2e8f0;
}
#topbar {
    background-color: #0b0f17;
    border-bottom: 1px solid #1e293b;
    padding: 8px 12px;
}
button, combobox button {
    background-image: none;
    background-color: #161e2e;
    color: #cbd5e1;
    border: 1px solid #283548;
    border-radius: 8px;
    padding: 5px 11px;
    font-weight: 600;
}
button:hover, combobox button:hover {
    background-color: #1f2b40;
    border-color: #38bdf8;
    color: #ffffff;
}
/* Segmentos tipo pill modernos (Modo y Mano) */
#seg_box {
    background-color: #070a10;
    border: 1px solid #1e293b;
    border-radius: 9px;
    padding: 2px;
}
#seg_btn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 4px 10px;
    color: #94a3b8;
    font-weight: 600;
}
#seg_btn:hover {
    color: #f8fafc;
    background-color: #131c2e;
}
#seg_btn:checked {
    background-color: #0e2a47;
    border-color: #38bdf8;
    color: #38bdf8;
}
#seg_btn_left:checked {
    background-color: #3b0d18;
    border-color: #ff243d;
    color: #ff6b7d;
}
#seg_btn_right:checked {
    background-color: #082f49;
    border-color: #00e0ff;
    color: #67e8f9;
}
#play_btn {
    background-color: #0284c7;
    border-color: #38bdf8;
    color: #ffffff;
}
#play_btn:hover {
    background-color: #0ea5e9;
}
#song_pill {
    background-color: #111827;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 5px 12px;
    color: #f8fafc;
}
#song_pill:hover, #song_pill:checked {
    border-color: #38bdf8;
    background-color: #17253b;
}
/* Menús, popovers y controles */
menu, .menu, .context-menu {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    padding: 4px;
}
menuitem {
    background-color: transparent;
    color: #e2e8f0;
    padding: 6px 12px;
    border-radius: 6px;
}
menuitem:hover, menuitem:selected {
    background-color: #1e3a5f;
    color: #38bdf8;
}
popover, popover.background {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 12px;
}
spinbutton, entry {
    background-color: #0b0f17;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 6px;
}
spinbutton button {
    background-color: #161e2e;
    color: #e2e8f0;
    border: none;
    padding: 2px 6px;
}
scale trough {
    background-color: #1e293b;
    border-radius: 4px;
    min-height: 6px;
}
scale highlight {
    background-color: #38bdf8;
    border-radius: 4px;
}
scale slider {
    background-color: #f8fafc;
    border: 2px solid #38bdf8;
    border-radius: 50%;
    min-width: 14px;
    min-height: 14px;
}
/* Biblioteca de Tarjetas + Panel Preview */
#library_view {
    background-color: #060911;
}
#preview_panel {
    background-color: #0b111e;
    border-left: 1px solid #1e293b;
    padding: 18px;
}
#section_title {
    color: #38bdf8;
    font-size: 15px;
    font-weight: 700;
}
#song_card {
    background-color: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 12px;
    padding: 10px;
}
#song_card:hover {
    background-color: #162238;
    border-color: #38bdf8;
}
#song_card_active {
    background-color: #122842;
    border: 2px solid #38bdf8;
    border-radius: 12px;
    padding: 10px;
}
""".encode('utf-8')


class PianoPracticaApp(Gtk.Window):
    def __init__(self):
        super().__init__(title='Piano Neón · Practicador MIDI')
        self.set_default_size(1280, 780)
        self.connect('destroy', self.al_cerrar)
        self.connect('key-press-event', self.on_key_press)

        css_prov = Gtk.CssProvider()
        css_prov.load_from_data(APP_CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css_prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.song: Optional[CancionMIDI] = None
        self.current_song_path: Optional[str] = None
        self.preview_song: Optional[CancionMIDI] = None
        self.preview_song_path: Optional[str] = None

        self.mode = 'practica'       # 'practica' | 'normal' | 'demo'
        self.hand_filter = 'both'    # 'both' | 'left' | 'right'
        self.spanish_names = False
        self.playing = False
        self.speed = 1.0

        self.current_time = 0.0
        self.visual_time = 0.0
        self.step_idx = 0
        self.loop_enabled = False
        self.loop_start_bar = 1
        self.loop_end_bar = 4

        self.midi_in = None
        self.midi_out = None
        self.midi_port_name = 'Sin teclado'
        self.pressed_notes: Dict[int, Tuple[float, float, float]] = {}
        self.step_satisfied_notes: Set[int] = set()
        self.wrong_flash_notes: Dict[int, float] = {}
        self.active_out_notes: Set[int] = set()
        self.pc_synth = PianoSynthPC()
        self.use_pc_audio = False
        self.key_rects: Dict[int, tuple] = {}
        self.hit_effects: List[HitEffect] = []

        self.streak = 0
        self.normal_max_streak = 0
        self.normal_hit_notes: Set[int] = set()
        self.waiting_first_note = False
        self.show_score_banner = False
        self.final_score_pct = 0.0
        self.final_hits = 0
        self.final_total = 0
        self._thumb_cache: Dict[Tuple[str, int], Optional[GdkPixbuf.Pixbuf]] = {}
        self._song_meta_cache: Dict[str, CancionMIDI] = {}
        self._card_buttons: Dict[str, Gtk.Button] = {}
        self._active_card_path: Optional[str] = None
        self._timeline_drag_mode: Optional[str] = None
        self._timeline_select_anchor_bar: int = 1
        self._syncing_loop_spins: bool = False
        self.theme_id: str = 'eclipse'
        self.show_concert_hud: bool = True
        self.show_staff: bool = True
        self.staff_style: str = 'parchment'  # 'parchment' | 'dark'
        self.roll_opacity: float = 1.0       # 1.0 | 0.4 | 0.0
        self._bg_cache: Optional[cairo.ImageSurface] = None
        self._bg_cache_key: Tuple[str, int, int] = ('', 0, 0)

        self._construir_ui()
        self.refrescar_midi()
        self._cargar_inicial()

        self.last_tick = GLib.get_monotonic_time()
        self.last_midi_check = 0
        GLib.timeout_add(16, self.on_frame)

    def _construir_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        topbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        topbar.set_name('topbar')
        root.pack_start(topbar, False, False, 0)

        # Botón de canción actual -> abre la Biblioteca de Tarjetas + Preview
        self.btn_library = Gtk.ToggleButton(label='🎵 Canciones ▾')
        self.btn_library.set_name('song_pill')
        self.btn_library.set_tooltip_text('Abrir biblioteca visual de canciones')
        self.btn_library.connect('toggled', self.on_toggle_library)
        topbar.pack_start(self.btn_library, False, False, 0)

        btn_open = Gtk.Button(label='📂')
        btn_open.set_tooltip_text('Abrir otro archivo .mid')
        btn_open.connect('clicked', self.on_open_midi)
        topbar.pack_start(btn_open, False, False, 0)

        self.btn_play = Gtk.Button(label='▶ Iniciar')
        self.btn_play.set_name('play_btn')
        self.btn_play.connect('clicked', self.on_toggle_play)
        topbar.pack_start(self.btn_play, False, False, 4)

        btn_reset = Gtk.Button(label='⏮')
        btn_reset.set_tooltip_text('Reiniciar canción')
        btn_reset.connect('clicked', lambda *_: self.reiniciar_cancion())
        topbar.pack_start(btn_reset, False, False, 0)

        # Selector segmentado moderno para MODO (sin ComboBox básico)
        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        mode_box.set_name('seg_box')
        self.mode_btns: Dict[str, Gtk.RadioButton] = {}
        prev_m = None
        for mid_id, label in [('practica', 'Práctica'), ('normal', 'Normal'), ('demo', 'Demo')]:
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_m, label)
            rb.set_mode(False)
            rb.set_name('seg_btn')
            if prev_m is None:
                prev_m = rb
                rb.set_active(True)
            rb.connect('toggled', self.on_mode_btn_toggled, mid_id)
            mode_box.pack_start(rb, False, False, 0)
            self.mode_btns[mid_id] = rb
        topbar.pack_start(mode_box, False, False, 4)

        # Selector segmentado moderno para MANO (sin ComboBox básico)
        hand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        hand_box.set_name('seg_box')
        self.hand_btns: Dict[str, Gtk.RadioButton] = {}
        prev_h = None
        for hid, label, css_name in [
            ('both', 'Ambas', 'seg_btn'),
            ('left', 'Izq', 'seg_btn_left'),
            ('right', 'Der', 'seg_btn_right'),
        ]:
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_h, label)
            rb.set_mode(False)
            rb.set_name(css_name)
            if prev_h is None:
                prev_h = rb
                rb.set_active(True)
            rb.connect('toggled', self.on_hand_btn_toggled, hid)
            hand_box.pack_start(rb, False, False, 0)
            self.hand_btns[hid] = rb
        topbar.pack_start(hand_box, False, False, 0)

        self.btn_staff = Gtk.ToggleButton(label='🎼 Partitura')
        self.btn_staff.set_name('seg_btn')
        self.btn_staff.set_active(self.show_staff)
        self.btn_staff.set_tooltip_text('Mostrar u ocultar partitura sincronizada (atajo: P)')
        self.btn_staff.connect('toggled', self.on_staff_toggled)
        topbar.pack_start(self.btn_staff, False, False, 2)

        # Popover único de Ajustes
        btn_opts = Gtk.MenuButton(label='⚙ Ajustes')
        popover = Gtk.Popover()
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        pop_box.set_margin_top(14)
        pop_box.set_margin_bottom(14)
        pop_box.set_margin_start(16)
        pop_box.set_margin_end(16)

        row_spd = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_spd.pack_start(Gtk.Label(label='Velocidad %:'), False, False, 0)
        self.scale_speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 25, 120, 5)
        self.scale_speed.set_value(100)
        self.scale_speed.set_size_request(155, -1)
        self.scale_speed.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_speed.connect('value-changed', self.on_speed_changed)
        row_spd.pack_start(self.scale_speed, True, True, 0)
        pop_box.pack_start(row_spd, False, False, 0)

        row_loop = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.chk_loop = Gtk.CheckButton(label='Bucle compases:')
        self.chk_loop.connect('toggled', self.on_loop_toggled)
        row_loop.pack_start(self.chk_loop, False, False, 0)
        self.spin_start = Gtk.SpinButton.new_with_range(1, 200, 1)
        self.spin_start.set_value(1)
        self.spin_start.connect('value-changed', self.on_loop_range_changed)
        row_loop.pack_start(self.spin_start, False, False, 0)
        row_loop.pack_start(Gtk.Label(label='a'), False, False, 0)
        self.spin_end = Gtk.SpinButton.new_with_range(1, 200, 1)
        self.spin_end.set_value(4)
        self.spin_end.connect('value-changed', self.on_loop_range_changed)
        row_loop.pack_start(self.spin_end, False, False, 0)
        pop_box.pack_start(row_loop, False, False, 0)

        # Notación segmentada en Ajustes
        row_not = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_not.pack_start(Gtk.Label(label='Notación:'), False, False, 0)
        not_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        not_box.set_name('seg_box')
        rb_en = Gtk.RadioButton.new_with_label_from_widget(None, 'C D E')
        rb_en.set_mode(False)
        rb_en.set_name('seg_btn')
        rb_en.set_active(True)
        rb_en.connect('toggled', lambda b: self._set_notation(False) if b.get_active() else None)
        rb_es = Gtk.RadioButton.new_with_label_from_widget(rb_en, 'Do Re Mi')
        rb_es.set_mode(False)
        rb_es.set_name('seg_btn')
        rb_es.connect('toggled', lambda b: self._set_notation(True) if b.get_active() else None)
        not_box.pack_start(rb_en, False, False, 0)
        not_box.pack_start(rb_es, False, False, 0)
        row_not.pack_start(not_box, False, False, 0)

        self.chk_pc_audio = Gtk.CheckButton(label='🔊 Audio PC')
        self.chk_pc_audio.connect('toggled', self.on_pc_audio_toggled)
        row_not.pack_end(self.chk_pc_audio, False, False, 0)
        pop_box.pack_start(row_not, False, False, 0)

        # Selector de Tema visual + HUD Concierto
        row_theme = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_theme.pack_start(Gtk.Label(label='Tema:'), False, False, 0)
        theme_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        theme_box.set_name('seg_box')
        self.theme_btns: Dict[str, Gtk.RadioButton] = {}
        prev_t = None
        for tid in ('eclipse', 'neon', 'estudio'):
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_t, THEMES[tid]['label'])
            rb.set_mode(False)
            rb.set_name('seg_btn')
            if prev_t is None:
                prev_t = rb
            if tid == self.theme_id:
                rb.set_active(True)
            rb.connect('toggled', self.on_theme_btn_toggled, tid)
            theme_box.pack_start(rb, False, False, 0)
            self.theme_btns[tid] = rb
        row_theme.pack_start(theme_box, False, False, 0)
        pop_box.pack_start(row_theme, False, False, 0)

        self.chk_hud = Gtk.CheckButton(label='✨ Mostrar HUD concierto (título y compases)')
        self.chk_hud.set_active(self.show_concert_hud)
        self.chk_hud.connect('toggled', self.on_hud_toggled)
        pop_box.pack_start(self.chk_hud, False, False, 0)

        # Estilo de Partitura (Pergamino / Oscura)
        row_staff = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_staff.pack_start(Gtk.Label(label='Partitura:'), False, False, 0)
        staff_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        staff_box.set_name('seg_box')
        self.staff_style_btns: Dict[str, Gtk.RadioButton] = {}
        prev_st = None
        for sid, slabel in (('parchment', 'Pergamino'), ('dark', 'Oscura')):
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_st, slabel)
            rb.set_mode(False)
            rb.set_name('seg_btn')
            if prev_st is None:
                prev_st = rb
            if sid == self.staff_style:
                rb.set_active(True)
            rb.connect('toggled', self.on_staff_style_toggled, sid)
            staff_box.pack_start(rb, False, False, 0)
            self.staff_style_btns[sid] = rb
        row_staff.pack_start(staff_box, False, False, 0)
        pop_box.pack_start(row_staff, False, False, 0)

        # Opacidad del Piano Roll (puente progresivo hacia lectura pura)
        row_op = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_op.pack_start(Gtk.Label(label='Notas cayendo:'), False, False, 0)
        op_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        op_box.set_name('seg_box')
        prev_op = None
        for op_val, op_lbl in ((1.0, '100%'), (0.4, '40%'), (0.0, '0%')):
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_op, op_lbl)
            rb.set_mode(False)
            rb.set_name('seg_btn')
            if prev_op is None:
                prev_op = rb
            if abs(op_val - self.roll_opacity) < 0.01:
                rb.set_active(True)
            rb.connect('toggled', self.on_roll_opacity_toggled, op_val)
            op_box.pack_start(rb, False, False, 0)
        row_op.pack_start(op_box, False, False, 0)
        pop_box.pack_start(row_op, False, False, 0)

        row_midi = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.midi_lbl = Gtk.Label()
        row_midi.pack_start(self.midi_lbl, True, True, 0)
        btn_midi = Gtk.Button(label='🎹 Refrescar MIDI')
        btn_midi.connect('clicked', lambda *_: self.refrescar_midi())
        row_midi.pack_end(btn_midi, False, False, 0)
        pop_box.pack_start(row_midi, False, False, 0)

        pop_box.show_all()
        popover.add(pop_box)
        btn_opts.set_popover(popover)
        topbar.pack_start(btn_opts, False, False, 0)

        self.info_lbl = Gtk.Label()
        self.info_lbl.set_halign(Gtk.Align.END)
        topbar.pack_end(self.info_lbl, True, True, 6)

        # Stack principal: Vista Piano Neón vs Biblioteca Visual con Preview
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(220)
        root.pack_start(self.stack, True, True, 0)

        piano_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.timeline = Gtk.DrawingArea()
        self.timeline.set_size_request(-1, 38)
        self.timeline.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.timeline.set_tooltip_text(
            'Clic/arrastrar: mover posición · Shift+arrastrar o clic derecho: crear bucle [A–B] · Arrastra manijas A/B'
        )
        self.timeline.connect('draw', self.on_draw_timeline)
        self.timeline.connect('button-press-event', self.on_timeline_press)
        self.timeline.connect('motion-notify-event', self.on_timeline_motion)
        self.timeline.connect('button-release-event', self.on_timeline_release)
        piano_page.pack_start(self.timeline, False, False, 0)

        self.canvas = Gtk.DrawingArea()
        self.canvas.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.canvas.connect('draw', self.on_draw)
        self.canvas.connect('button-press-event', self.on_canvas_press)
        self.canvas.connect('button-release-event', self.on_canvas_release)
        piano_page.pack_start(self.canvas, True, True, 0)

        self.stack.add_named(piano_page, 'piano')

        # Vista Biblioteca: Izquierda = Tarjetas por sección | Derecha = Preview completo del MIDI
        lib_paned = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        lib_paned.set_name('library_view')

        lib_scroll = Gtk.ScrolledWindow()
        lib_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.lib_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self.lib_box.set_margin_top(16)
        self.lib_box.set_margin_bottom(24)
        self.lib_box.set_margin_start(20)
        self.lib_box.set_margin_end(16)
        lib_scroll.add(self.lib_box)
        lib_paned.pack_start(lib_scroll, True, True, 0)

        # Panel lateral de Previsualización de MIDI
        preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        preview_box.set_name('preview_panel')
        preview_box.set_size_request(380, -1)

        self.prev_img = Gtk.Image()
        self.prev_img.set_size_request(110, 110)
        preview_box.pack_start(self.prev_img, False, False, 0)

        self.prev_title = Gtk.Label(xalign=0.5)
        self.prev_title.set_line_wrap(True)
        self.prev_title.set_justify(Gtk.Justification.CENTER)
        preview_box.pack_start(self.prev_title, False, False, 0)

        self.prev_desc = Gtk.Label(xalign=0.5)
        self.prev_desc.set_line_wrap(True)
        self.prev_desc.set_max_width_chars(38)
        self.prev_desc.set_justify(Gtk.Justification.CENTER)
        preview_box.pack_start(self.prev_desc, False, False, 0)

        self.prev_stats = Gtk.Label(xalign=0.5)
        preview_box.pack_start(self.prev_stats, False, False, 0)

        lbl_roll = Gtk.Label(xalign=0)
        lbl_roll.set_markup('<span foreground="#94a3b8" size="9500" weight="bold">PREVISUALIZACIÓN DEL MIDI COMPLETO (MI Rojo · MD Cian)</span>')
        preview_box.pack_start(lbl_roll, False, False, 0)

        self.prev_canvas = Gtk.DrawingArea()
        self.prev_canvas.set_size_request(340, 190)
        self.prev_canvas.connect('draw', self.on_draw_preview)
        preview_box.pack_start(self.prev_canvas, True, True, 0)

        prev_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_prev_play = Gtk.Button(label='▶ Cargar y Practicar')
        btn_prev_play.set_name('play_btn')
        btn_prev_play.connect('clicked', self._cargar_desde_preview)
        prev_actions.pack_start(btn_prev_play, True, True, 0)

        btn_prev_demo = Gtk.Button(label='🔊 Escuchar Demo')
        btn_prev_demo.connect('clicked', self._escuchar_desde_preview)
        prev_actions.pack_start(btn_prev_demo, True, True, 0)
        preview_box.pack_end(prev_actions, False, False, 0)

        lib_paned.pack_end(preview_box, False, False, 0)
        self.stack.add_named(lib_paned, 'biblioteca')

    def _cargar_portada_pixbuf(self, filename: str, max_sz: int = 64) -> Optional[GdkPixbuf.Pixbuf]:
        key = (filename, max_sz)
        if key in self._thumb_cache:
            return self._thumb_cache[key]
        ruta = PORTADAS_DIR / filename
        pb = None
        if ruta.is_file():
            try:
                raw = GdkPixbuf.Pixbuf.new_from_file(str(ruta))
                w, h = raw.get_width(), raw.get_height()
                scale = min(float(max_sz) / max(1, w), float(max_sz) / max(1, h))
                nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
                pb = raw.scale_simple(nw, nh, GdkPixbuf.InterpType.NEAREST)
            except Exception:
                pb = None
        self._thumb_cache[key] = pb
        return pb

    def _obtener_midi_cacheado(self, path: str) -> CancionMIDI:
        if path not in self._song_meta_cache:
            self._song_meta_cache[path] = cargar_midi(path)
        return self._song_meta_cache[path]

    def _poblar_biblioteca(self):
        for child in self.lib_box.get_children():
            self.lib_box.remove(child)
        self._card_buttons.clear()
        self._active_card_path = None

        secciones = [
            ('✨ Nuevos MIDIs (Descargas de hoy)', CANCIONES_DIR / 'nuevos_deltarune'),
            ('📖 Capítulo 1 (Deltarune)', CANCIONES_DIR / 'capitulo_1'),
            ('🎹 Biblioteca Principal', CANCIONES_DIR),
            ('★ Arreglos Completos (VGMusic)', CANCIONES_DIR / 'completas'),
        ]

        for titulo_sec, carpeta in secciones:
            if not carpeta.is_dir():
                continue
            archivos = sorted(carpeta.glob('*.mid'))
            if not archivos:
                continue

            lbl_sec = Gtk.Label(xalign=0)
            lbl_sec.set_name('section_title')
            lbl_sec.set_markup(f'<span size="13500" weight="bold">{GLib.markup_escape_text(titulo_sec)}</span>')
            self.lib_box.pack_start(lbl_sec, False, False, 0)

            flow = Gtk.FlowBox()
            flow.set_valign(Gtk.Align.START)
            flow.set_max_children_per_line(3)
            flow.set_min_children_per_line(1)
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_column_spacing(10)
            flow.set_row_spacing(10)

            for p in archivos:
                btn = self._crear_tarjeta_cancion(p)
                rp = str(p)
                self._card_buttons[rp] = btn
                if btn.get_name() == 'song_card_active':
                    self._active_card_path = rp
                flow.add(btn)

            self.lib_box.pack_start(flow, False, False, 0)

        self.lib_box.show_all()

    def _crear_tarjeta_cancion(self, path: Path) -> Gtk.Button:
        btn = Gtk.Button()
        es_sel = (self.preview_song_path == str(path)) or (not self.preview_song_path and self.current_song_path == str(path))
        btn.set_name('song_card_active' if es_sel else 'song_card')
        btn.set_size_request(255, 96)
        btn.connect('clicked', lambda *_, rp=str(path): self._mostrar_preview(rp))

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn.add(row)

        img_name, accent, desc = metadata_cancion(path.name)
        pb = self._cargar_portada_pixbuf(img_name, 62)
        if pb is not None:
            img = Gtk.Image.new_from_pixbuf(pb)
            img.set_size_request(62, 62)
            row.pack_start(img, False, False, 0)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        info.set_valign(Gtk.Align.CENTER)
        titulo = path.stem.replace('_', ' ')
        lbl_t = Gtk.Label(xalign=0)
        lbl_t.set_line_wrap(True)
        lbl_t.set_max_width_chars(20)
        lbl_t.set_markup(f'<span foreground="#f8fafc" weight="bold" size="10500">{GLib.markup_escape_text(titulo)}</span>')
        info.pack_start(lbl_t, False, False, 0)

        lbl_d = Gtk.Label(xalign=0)
        lbl_d.set_line_wrap(True)
        lbl_d.set_max_width_chars(24)
        lbl_d.set_markup(f'<span foreground="#94a3b8" size="8500">{GLib.markup_escape_text(desc[:58])}</span>')
        info.pack_start(lbl_d, False, False, 0)

        midi_obj = self._obtener_midi_cacheado(str(path))
        mins = int(midi_obj.duration // 60)
        secs = int(midi_obj.duration % 60)
        lbl_s = Gtk.Label(xalign=0)
        lbl_s.set_markup(
            f'<span foreground="{accent}" size="8800" weight="bold">'
            f'{mins}:{secs:02d} · {midi_obj.total_measures} comp. · {GLib.markup_escape_text(midi_obj.difficulty)}</span>'
        )
        info.pack_start(lbl_s, False, False, 0)

        row.pack_start(info, True, True, 0)
        return btn

    def _mostrar_preview(self, ruta: str):
        self.preview_song_path = ruta
        self.preview_song = self._obtener_midi_cacheado(ruta)
        p = Path(ruta)
        img_name, accent, desc = metadata_cancion(p.name)
        pb = self._cargar_portada_pixbuf(img_name, 108)
        if pb is not None:
            self.prev_img.set_from_pixbuf(pb)

        titulo = p.stem.replace('_', ' ')
        self.prev_title.set_markup(f'<span foreground="#f8fafc" size="14500" weight="bold">{GLib.markup_escape_text(titulo)}</span>')
        self.prev_desc.set_markup(f'<span foreground="#cbd5e1" size="10500">{GLib.markup_escape_text(desc)}</span>')

        c = self.preview_song
        mi = sum(1 for n in c.notes if n.hand == 'left')
        md = sum(1 for n in c.notes if n.hand == 'right')
        mins = int(c.duration // 60)
        secs = int(c.duration % 60)
        key_txt = f'  ·  🎼 {GLib.markup_escape_text(c.key_signature)}' if c.key_signature else ''
        compas_txt = f'{c.time_sig_num}/{c.time_sig_den}'
        oor_txt = (
            f'\n<span foreground="#f59e0b" size="9000">⚠ {c.out_of_range_count} notas fuera del rango 61 teclas (C2–C7)</span>'
            if c.out_of_range_count > 0 else ''
        )
        self.prev_stats.set_markup(
            f'<span foreground="{accent}" size="10000" weight="bold">'
            f'⏱ {mins}:{secs:02d}  ·  ♩ {c.bpm:.0f} BPM  ·  {compas_txt}{key_txt}\n'
            f'{c.total_measures} compases  ·  Nivel: {GLib.markup_escape_text(c.difficulty)}\n'
            f'🔴 MI: {mi} notas   ·   🔵 MD: {md} notas</span>{oor_txt}'
        )

        if self._active_card_path and self._active_card_path in self._card_buttons:
            self._card_buttons[self._active_card_path].set_name('song_card')
        if ruta in self._card_buttons:
            self._card_buttons[ruta].set_name('song_card_active')
        self._active_card_path = ruta
        self.prev_canvas.queue_draw()

    def on_draw_preview(self, widget, cr: cairo.Context):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()

        rounded_rect(cr, 0, 0, w, h, 8.0)
        cr.set_source_rgb(0.02, 0.03, 0.05)
        cr.fill_preserve()
        cr.set_source_rgb(0.12, 0.16, 0.24)
        cr.set_line_width(1.0)
        cr.stroke()

        c = self.preview_song
        if not c or not c.notes or c.duration <= 0:
            return

        pad = 8.0
        uw = w - 2 * pad
        uh = h - 2 * pad
        min_p = min(n.pitch for n in c.notes)
        max_p = max(n.pitch for n in c.notes)
        span = max(12, max_p - min_p + 2)

        for n in c.notes:
            x0 = pad + (n.start / c.duration) * uw
            x1 = pad + (n.end / c.duration) * uw
            bw = max(2.0, x1 - x0)
            y = pad + uh - ((n.pitch - min_p + 1) / span) * uh
            if n.hand == 'left':
                cr.set_source_rgba(*COL_LEFT, 0.85)
            else:
                cr.set_source_rgba(*COL_RIGHT, 0.85)
            cr.rectangle(x0, y - 1.5, bw, 3.0)
            cr.fill()

    def _cargar_desde_preview(self, *_):
        if self.preview_song_path:
            self.cargar_archivo(self.preview_song_path)
            self.btn_library.set_active(False)
            self.stack.set_visible_child_name('piano')

    def _escuchar_desde_preview(self, *_):
        if self.preview_song_path:
            self.cargar_archivo(self.preview_song_path)
            self.mode_btns['demo'].set_active(True)
            self.btn_library.set_active(False)
            self.stack.set_visible_child_name('piano')
            if not self.playing:
                self.on_toggle_play()

    def on_toggle_library(self, btn):
        if btn.get_active():
            if not self._card_buttons:
                self._poblar_biblioteca()
            if self.current_song_path and not self.preview_song_path:
                self._mostrar_preview(self.current_song_path)
            self.stack.set_visible_child_name('biblioteca')
        else:
            self.stack.set_visible_child_name('piano')

    def _cargar_inicial(self):
        nuevos_dir = CANCIONES_DIR / 'nuevos_deltarune'
        mids = sorted(nuevos_dir.glob('*.mid')) if nuevos_dir.is_dir() else []
        if not mids and CANCIONES_DIR.is_dir():
            mids = sorted(CANCIONES_DIR.glob('*.mid')) or sorted(CANCIONES_DIR.rglob('*.mid'))
        if mids:
            self.cargar_archivo(str(mids[0]))
            self._mostrar_preview(str(mids[0]))
            return
        self.actualizar_info()

    def cargar_archivo(self, path: str):
        self.detener_notas_salida()
        self.current_song_path = path
        self.song = self._obtener_midi_cacheado(path)
        titulo_corto = Path(path).stem.replace('_', ' ')
        if len(titulo_corto) > 22:
            titulo_corto = titulo_corto[:20] + '…'
        self.btn_library.set_label(f'🎵 {titulo_corto} ▾')
        self._syncing_loop_spins = True
        self.spin_start.set_range(1, max(1, self.song.total_measures))
        self.spin_end.set_range(1, max(1, self.song.total_measures))
        self.spin_start.set_value(1)
        self.spin_end.set_value(min(4, max(1, self.song.total_measures)))
        self.loop_start_bar = 1
        self.loop_end_bar = min(4, max(1, self.song.total_measures))
        self._syncing_loop_spins = False
        self.reiniciar_cancion()

    def refrescar_midi(self):
        for port in (self.midi_in, self.midi_out):
            if port is not None:
                try:
                    port.close()
                except Exception:
                    pass
        self.midi_in = None
        self.midi_out = None

        try:
            in_names = mido.get_input_names()
            out_names = mido.get_output_names()
            elegido_in = next((n for n in in_names if 'through' not in n.lower()), None)
            if elegido_in:
                self.midi_in = mido.open_input(elegido_in)
                self.midi_port_name = f'🎹 {elegido_in.split(":")[0]}'
            else:
                self.midi_port_name = 'Sin teclado MIDI'

            elegido_out = next((n for n in out_names if 'through' not in n.lower()), None)
            if elegido_out:
                self.midi_out = mido.open_output(elegido_out)
                self._forzar_voz_piano_yamaha()
        except Exception as e:
            self.midi_port_name = f'Error MIDI: {e}'

        if self.midi_out is None and hasattr(self, 'chk_pc_audio'):
            self.chk_pc_audio.set_active(True)

        self.midi_lbl.set_markup(f'<b>{GLib.markup_escape_text(self.midi_port_name)}</b>')

    def _forzar_voz_piano_yamaha(self):
        if self.midi_out is None:
            return
        try:
            for ch in range(16):
                if ch == 9:
                    continue
                self.midi_out.send(mido.Message('control_change', channel=ch, control=0, value=0))
                self.midi_out.send(mido.Message('control_change', channel=ch, control=32, value=0))
                self.midi_out.send(mido.Message('program_change', channel=ch, program=0))
        except Exception:
            pass

    def _spawn_hit_effect(self, pitch: int, color: Tuple[float, float, float]):
        if pitch not in self.key_rects:
            return
        kx, ky, kw, _ = self.key_rects[pitch]
        sparks = []
        for _ in range(16):
            dx = random.uniform(-kw * 0.45, kw * 0.45)
            vx = random.uniform(-45.0, 45.0)
            vy = random.uniform(-240.0, -70.0)
            sz = random.uniform(1.8, 3.8)
            sparks.append((dx, vx, vy, sz))
        self.hit_effects.append(HitEffect(x=kx + kw / 2.0, y=ky, w=kw, color=color, sparks=sparks))

    def _procesar_nota_pulsada(self, pitch: int):
        col_default = self._theme_col('right') if pitch >= 60 else self._theme_col('left')
        self.pressed_notes[pitch] = col_default
        if not self.song or not self.playing:
            return

        if self.mode == 'normal' and self.waiting_first_note:
            self.waiting_first_note = False

        if self.mode == 'practica' and self.step_idx < len(self.song.steps):
            paso = self.song.steps[self.step_idx]
            req = self._step_requerido(paso)
            if pitch in req:
                self.step_satisfied_notes.add(pitch)
                hand = next((h for n, h in zip(paso.notes, paso.hands) if n == pitch), 'right')
                col = self._theme_col('left') if hand == 'left' else self._theme_col('right')
                self.pressed_notes[pitch] = col
                self._spawn_hit_effect(pitch, col)
            else:
                self.wrong_flash_notes[pitch] = 0.25
        elif self.mode == 'normal':
            matched = False
            for idx, n in enumerate(self.song.notes):
                if idx in self.normal_hit_notes:
                    continue
                if self.hand_filter != 'both' and n.hand != self.hand_filter:
                    continue
                if n.pitch == pitch and abs(n.start - self.current_time) <= 0.30:
                    self.normal_hit_notes.add(idx)
                    self.streak += 1
                    self.normal_max_streak = max(self.normal_max_streak, self.streak)
                    col = self._theme_col('left') if n.hand == 'left' else self._theme_col('right')
                    self.pressed_notes[pitch] = col
                    self._spawn_hit_effect(pitch, col)
                    matched = True
                    break
            if not matched:
                self.streak = 0
                self.wrong_flash_notes[pitch] = 0.20

    def leer_midi_entrante(self):
        if self.midi_in is None:
            return
        try:
            for msg in self.midi_in.iter_pending():
                if msg.type == 'note_on' and msg.velocity > 0:
                    self._procesar_nota_pulsada(msg.note)
                elif msg.type == 'note_off' or (msg.type == 'note_on' and msg.velocity == 0):
                    self.pressed_notes.pop(msg.note, None)
        except Exception:
            pass

    def _step_requerido(self, step) -> Set[int]:
        if self.hand_filter == 'both':
            return {n for n in step.notes if MIN_NOTE <= n <= MAX_NOTE}
        return {
            n for n, h in zip(step.notes, step.hands)
            if h == self.hand_filter and MIN_NOTE <= n <= MAX_NOTE
        }

    def _avanzar_si_no_hay_notas_de_mano(self):
        if not self.song:
            return
        while self.step_idx < len(self.song.steps):
            req = self._step_requerido(self.song.steps[self.step_idx])
            if req:
                if self.loop_enabled and self.song.steps[self.step_idx].measure > self.loop_end_bar:
                    self._saltar_a_compas(self.loop_start_bar)
                break
            self.step_idx += 1
        if self.step_idx < len(self.song.steps):
            self.current_time = self.song.steps[self.step_idx].time

    def _saltar_a_compas(self, bar: int):
        if not self.song:
            return
        self.step_satisfied_notes.clear()
        self.normal_hit_notes.clear()
        for idx, st in enumerate(self.song.steps):
            if st.measure >= bar:
                self.step_idx = idx
                self.current_time = st.time
                self.visual_time = max(0.0, st.time - 0.35)
                return
        self.step_idx = 0
        self.current_time = 0.0
        self.visual_time = 0.0

    def reiniciar_cancion(self):
        self.detener_notas_salida()
        self.playing = False
        self.waiting_first_note = False
        self.show_score_banner = False
        self.btn_play.set_label('▶ Iniciar')
        self.step_idx = 0
        self.current_time = 0.0
        self.visual_time = 0.0
        self.pressed_notes.clear()
        self.step_satisfied_notes.clear()
        self.normal_hit_notes.clear()
        self.hit_effects.clear()
        self.streak = 0
        self.normal_max_streak = 0
        if self.loop_enabled:
            self._saltar_a_compas(self.loop_start_bar)
        self._avanzar_si_no_hay_notas_de_mano()
        self.visual_time = self.current_time
        self.actualizar_info()
        self.canvas.queue_draw()
        self.timeline.queue_draw()

    def detener_notas_salida(self):
        if self.midi_out is not None:
            for note in list(self.active_out_notes):
                try:
                    self.midi_out.send(mido.Message('note_off', note=note, velocity=0))
                except Exception:
                    pass
        self.active_out_notes.clear()
        self.pc_synth.all_notes_off()

    def on_frame(self):
        now = GLib.get_monotonic_time()
        dt = min(0.05, (now - self.last_tick) / 1_000_000.0)
        self.last_tick = now

        if not self.playing and self.midi_in is None and (now - self.last_midi_check) > 2_000_000:
            self.last_midi_check = now
            try:
                in_names = mido.get_input_names()
                if any('through' not in n.lower() for n in in_names):
                    self.refrescar_midi()
            except Exception:
                pass

        for e in self.hit_effects:
            e.age += dt
        self.hit_effects = [e for e in self.hit_effects if e.age < e.duration]

        for p in list(self.wrong_flash_notes.keys()):
            self.wrong_flash_notes[p] -= dt
            if self.wrong_flash_notes[p] <= 0:
                del self.wrong_flash_notes[p]

        self.leer_midi_entrante()

        if self.song and self.mode == 'practica':
            diff = self.current_time - self.visual_time
            if abs(diff) > 0.001:
                self.visual_time += diff * min(1.0, dt * 14.0)
            else:
                self.visual_time = self.current_time

        if self.song and self.playing:
            if self.mode == 'practica':
                self._avanzar_si_no_hay_notas_de_mano()
                if self.step_idx < len(self.song.steps):
                    paso = self.song.steps[self.step_idx]
                    req = self._step_requerido(paso)
                    if req.issubset(self.step_satisfied_notes):
                        self.step_satisfied_notes.clear()
                        self.step_idx += 1
                        self._avanzar_si_no_hay_notas_de_mano()
                        if self.step_idx >= len(self.song.steps):
                            if self.loop_enabled:
                                self._saltar_a_compas(self.loop_start_bar)
                            else:
                                self.current_time = self.song.duration + 0.4
                                self.playing = False
                                self.btn_play.set_label('▶ Iniciar')
                else:
                    if not self.loop_enabled:
                        self.current_time = self.song.duration + 0.4
                        self.playing = False
                        self.btn_play.set_label('▶ Iniciar')
            elif self.mode == 'normal' and self.waiting_first_note:
                # Esperar a que el usuario toque la primera tecla para arrancar con él
                self.visual_time = self.current_time
            else:
                prev_t = self.current_time
                self.current_time += dt * self.speed
                self.visual_time = self.current_time

                # En Modo Demo suena la canción automáticamente; en Modo Normal NO reproduce música por ti
                if self.mode == 'demo':
                    audio_off = 0.025 if (self.use_pc_audio or self.midi_out is None) else 0.0
                    a_prev = prev_t + audio_off
                    a_curr = self.current_time + audio_off
                    for n in self.song.notes:
                        if a_prev <= n.start < a_curr:
                            if self.hand_filter == 'both' or n.hand == self.hand_filter:
                                if self.midi_out is not None:
                                    try:
                                        self.midi_out.send(mido.Message('note_on', channel=0, note=n.pitch, velocity=n.velocity))
                                        self.active_out_notes.add(n.pitch)
                                    except Exception:
                                        pass
                                if self.use_pc_audio or self.midi_out is None:
                                    self.pc_synth.note_on(n.pitch, n.velocity)
                        if prev_t <= n.start < self.current_time:
                            if self.hand_filter == 'both' or n.hand == self.hand_filter:
                                col = self._theme_col('left') if n.hand == 'left' else self._theme_col('right')
                                self.pressed_notes[n.pitch] = col
                                self._spawn_hit_effect(n.pitch, col)
                        if prev_t <= n.end < self.current_time:
                            self.pressed_notes.pop(n.pitch, None)
                        if a_prev <= n.end < a_curr:
                            if self.use_pc_audio or self.midi_out is None:
                                self.pc_synth.note_off(n.pitch)
                            if n.pitch in self.active_out_notes and self.midi_out is not None:
                                try:
                                    self.midi_out.send(mido.Message('note_off', channel=0, note=n.pitch, velocity=0))
                                    self.active_out_notes.discard(n.pitch)
                                except Exception:
                                    pass

                if self.loop_enabled:
                    end_sec = next(
                        (s.time for s in self.song.steps if s.measure > self.loop_end_bar),
                        self.song.duration + 0.3,
                    )
                    if self.current_time >= end_sec:
                        self.detener_notas_salida()
                        if self.mode == 'demo':
                            self.pressed_notes.clear()
                        self._saltar_a_compas(self.loop_start_bar)
                elif self.current_time >= self.song.duration + 0.5:
                    self.detener_notas_salida()
                    if self.mode == 'demo':
                        self.pressed_notes.clear()
                    self.playing = False
                    self.btn_play.set_label('▶ Iniciar')
                    if self.mode == 'normal':
                        total_exp = sum(
                            1 for n in self.song.notes
                            if MIN_NOTE <= n.pitch <= MAX_NOTE
                            and (self.hand_filter == 'both' or n.hand == self.hand_filter)
                        )
                        self.final_total = max(1, total_exp)
                        self.final_hits = len(self.normal_hit_notes)
                        self.final_score_pct = min(100.0, (self.final_hits / self.final_total) * 100.0)
                        self.show_score_banner = True

        self.actualizar_info()
        if self.stack.get_visible_child_name() == 'piano':
            self.canvas.queue_draw()
            self.timeline.queue_draw()
        return True

    def actualizar_info(self):
        if not self.song:
            self.info_lbl.set_text('Sin canción')
            return
        if self.mode == 'practica':
            if self.step_idx < len(self.song.steps):
                paso = self.song.steps[self.step_idx]
                req = sorted(self._step_requerido(paso))
                partes = []
                for n in req:
                    nombre = midi_to_name(n, self.spanish_names)
                    if n in self.step_satisfied_notes:
                        partes.append(f'<span foreground="#38bdf8">✓ {nombre}</span>')
                    else:
                        partes.append(f'<span foreground="#fbbf24"><b>{nombre}</b></span>')
                self.info_lbl.set_markup(
                    f'<span size="14500">Compás {paso.measure}/{self.song.total_measures} · {" + ".join(partes)}</span>'
                )
            else:
                self.info_lbl.set_markup('<span size="14500" foreground="#38bdf8"><b>🎉 ¡Completada!</b></span>')
        elif self.mode == 'normal' and self.waiting_first_note:
            self.info_lbl.set_markup(
                '<span size="14000" foreground="#fbbf24"><b>🎹 Toca cualquier nota para empezar...</b></span>'
            )
        elif self.mode == 'normal' and self.show_score_banner:
            self.info_lbl.set_markup(
                f'<span size="14500" foreground="#38bdf8"><b>🏆 Precisión: {self.final_score_pct:.1f}%</b> · {self.final_hits}/{self.final_total}</span>'
            )
        else:
            self.info_lbl.set_markup(
                f'<span size="13500">{self.current_time:.1f}s / {self.song.duration:.1f}s · {int(self.speed*100)}% · Racha: <b>{self.streak}</b></span>'
            )

    def _theme_col(self, key: str) -> Tuple[float, float, float]:
        return THEMES.get(self.theme_id, THEMES['eclipse'])[key]

    def on_theme_btn_toggled(self, btn, theme_id: str):
        if not btn.get_active():
            return
        self.theme_id = theme_id
        self._bg_cache = None
        self._bg_cache_key = ('', 0, 0)
        self.canvas.queue_draw()
        self.timeline.queue_draw()

    def on_hud_toggled(self, chk):
        self.show_concert_hud = chk.get_active()
        self.canvas.queue_draw()

    def on_staff_toggled(self, btn):
        self.show_staff = btn.get_active()
        self._bg_cache = None
        self._bg_cache_key = ('', 0, 0)
        self.canvas.queue_draw()

    def on_staff_style_toggled(self, btn, style_id: str):
        if not btn.get_active():
            return
        self.staff_style = style_id
        self.canvas.queue_draw()

    def on_roll_opacity_toggled(self, btn, opacity: float):
        if not btn.get_active():
            return
        self.roll_opacity = opacity
        self.canvas.queue_draw()

    def _ensure_bg_cache(self, w: int, roll_h: int) -> cairo.ImageSurface:
        key = (self.theme_id, w, roll_h)
        if self._bg_cache is not None and self._bg_cache_key == key:
            return self._bg_cache

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, w), max(1, roll_h))
        cr = cairo.Context(surf)

        if self.theme_id == 'eclipse':
            # Cielo nocturno con brillo cálido en el horizonte
            sky = cairo.LinearGradient(0, 0, 0, roll_h)
            sky.add_color_stop_rgb(0.00, 0.020, 0.038, 0.082)
            sky.add_color_stop_rgb(0.42, 0.055, 0.090, 0.155)
            sky.add_color_stop_rgb(0.74, 0.135, 0.145, 0.185)
            sky.add_color_stop_rgb(1.00, 0.205, 0.155, 0.125)
            cr.set_source(sky)
            cr.rectangle(0, 0, w, roll_h)
            cr.fill()

            # Estrellas deterministas
            rng = random.Random(2026)
            for _ in range(110):
                sx = rng.uniform(0, w)
                sy = rng.uniform(0, roll_h * 0.68)
                sr = rng.uniform(0.55, 1.55)
                sa = rng.uniform(0.18, 0.72) * (1.0 - (sy / max(1.0, roll_h * 0.75)))
                cr.set_source_rgba(0.92, 0.96, 1.0, max(0.05, sa))
                cr.arc(sx, sy, sr, 0, 2 * math.pi)
                cr.fill()

            # Eclipse solar central
            cx = w * 0.50
            cy = roll_h * 0.34
            er = max(26.0, min(w * 0.075, roll_h * 0.23))

            outer = cairo.RadialGradient(cx, cy, er * 0.75, cx, cy, er * 3.6)
            outer.add_color_stop_rgba(0.00, 1.00, 0.78, 0.32, 0.62)
            outer.add_color_stop_rgba(0.28, 0.98, 0.58, 0.18, 0.30)
            outer.add_color_stop_rgba(0.65, 0.85, 0.40, 0.12, 0.08)
            outer.add_color_stop_rgba(1.00, 0.00, 0.00, 0.00, 0.00)
            cr.set_source(outer)
            cr.arc(cx, cy, er * 3.6, 0, 2 * math.pi)
            cr.fill()

            # Corona brillante desplazada levemente a la derecha
            flare_x = cx + er * 0.13
            corona = cairo.RadialGradient(flare_x, cy, er * 0.72, flare_x, cy, er * 1.48)
            corona.add_color_stop_rgba(0.00, 1.00, 0.98, 0.86, 0.95)
            corona.add_color_stop_rgba(0.55, 1.00, 0.82, 0.34, 0.88)
            corona.add_color_stop_rgba(1.00, 1.00, 0.60, 0.15, 0.00)
            cr.set_source(corona)
            cr.arc(flare_x, cy, er * 1.48, 0, 2 * math.pi)
            cr.fill()

            # Disco oscuro de la luna
            cr.set_source_rgb(0.022, 0.025, 0.036)
            cr.arc(cx, cy, er, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgba(1.0, 0.90, 0.55, 0.45)
            cr.set_line_width(1.4)
            cr.arc(cx, cy, er + 0.5, -math.pi * 0.55, math.pi * 0.55)
            cr.stroke()

            # Cordillera lejana con cumbres nevadas
            def draw_ridge(seed: int, base_y: float, amp: float, steps: int, fill_top, fill_bot, snow: bool = False):
                rr = random.Random(seed)
                pts = []
                for i in range(steps + 1):
                    px = (i / float(steps)) * w
                    dist_c = abs((px / max(1.0, w)) - 0.5) * 2.0
                    valley = 0.45 + 0.55 * (dist_c ** 1.15)
                    n1 = math.sin(i * 0.72 + seed) * 0.45 + math.sin(i * 1.9 + seed * 2) * 0.35
                    jitter = rr.uniform(-0.22, 0.28)
                    py = base_y - max(0.0, (0.55 + n1 + jitter)) * amp * valley
                    pts.append((px, min(roll_h, max(roll_h * 0.25, py))))

                cr.new_path()
                cr.move_to(0, roll_h)
                for px, py in pts:
                    cr.line_to(px, py)
                cr.line_to(w, roll_h)
                cr.close_path()
                mg = cairo.LinearGradient(0, base_y - amp, 0, roll_h)
                mg.add_color_stop_rgb(0.0, *fill_top)
                mg.add_color_stop_rgb(1.0, *fill_bot)
                cr.set_source(mg)
                cr.fill()

                if snow:
                    cr.set_source_rgba(0.86, 0.91, 0.97, 0.32)
                    for i in range(1, len(pts) - 1):
                        px, py = pts[i]
                        if py < pts[i - 1][1] and py < pts[i + 1][1]:
                            lx = (px + pts[i - 1][0]) * 0.5
                            ly = (py + pts[i - 1][1]) * 0.5 + 6.0
                            rx = (px + pts[i + 1][0]) * 0.5
                            ry = (py + pts[i + 1][1]) * 0.5 + 8.0
                            cr.new_path()
                            cr.move_to(px, py)
                            cr.line_to(lx, ly)
                            cr.line_to(px, py + 14.0)
                            cr.line_to(rx, ry)
                            cr.close_path()
                            cr.fill()

            draw_ridge(11, roll_h * 0.80, roll_h * 0.30, 34, (0.28, 0.35, 0.46), (0.11, 0.15, 0.23), snow=True)
            draw_ridge(23, roll_h * 0.88, roll_h * 0.20, 28, (0.11, 0.15, 0.24), (0.05, 0.08, 0.13), snow=False)
            draw_ridge(37, roll_h * 0.96, roll_h * 0.11, 48, (0.04, 0.06, 0.10), (0.02, 0.03, 0.05), snow=False)

            # Viñeta sutil superior para legibilidad del HUD
            vig = cairo.LinearGradient(0, 0, 0, roll_h * 0.32)
            vig.add_color_stop_rgba(0.0, 0.01, 0.02, 0.05, 0.55)
            vig.add_color_stop_rgba(1.0, 0.01, 0.02, 0.05, 0.00)
            cr.set_source(vig)
            cr.rectangle(0, 0, w, roll_h * 0.32)
            cr.fill()

        elif self.theme_id == 'neon':
            bg = cairo.LinearGradient(0, 0, 0, roll_h)
            bg.add_color_stop_rgb(0.0, 0.012, 0.018, 0.032)
            bg.add_color_stop_rgb(1.0, 0.025, 0.042, 0.075)
            cr.set_source(bg)
            cr.rectangle(0, 0, w, roll_h)
            cr.fill()
        else:
            bg = cairo.LinearGradient(0, 0, 0, roll_h)
            bg.add_color_stop_rgb(0.0, 0.045, 0.060, 0.090)
            bg.add_color_stop_rgb(1.0, 0.068, 0.088, 0.125)
            cr.set_source(bg)
            cr.rectangle(0, 0, w, roll_h)
            cr.fill()

        self._bg_cache = surf
        self._bg_cache_key = key
        return surf

    def _draw_concert_hud(self, cr: cairo.Context, w: float, roll_h: float):
        if not self.show_concert_hud or not self.song or roll_h < 150:
            return
        c = self.song
        pad_x = 24.0
        top_y = 26.0

        # Esquina superior izquierda: Tempo/Compás + Título Serif + Tonalidad
        sub_top = f'♩ {c.bpm:.0f} BPM  ·  {c.time_sig_num}/{c.time_sig_den}'
        if self.speed != 1.0:
            sub_top += f'  ·  {int(self.speed * 100)}%'
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(10.5)
        cr.set_source_rgba(0.84, 0.88, 0.94, 0.72)
        cr.move_to(pad_x, top_y)
        cr.show_text(sub_top.upper())

        titulo = Path(self.current_song_path).stem.replace('_', ' ') if self.current_song_path else c.title
        if len(titulo) > 32:
            titulo = titulo[:30] + '…'
        cr.select_font_face('Serif', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(25.0)
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.65)
        cr.move_to(pad_x + 1.5, top_y + 29.5)
        cr.show_text(titulo.upper())
        cr.set_source_rgba(0.97, 0.96, 0.93, 0.96)
        cr.move_to(pad_x, top_y + 28.0)
        cr.show_text(titulo.upper())

        sub_bot = f'Tonalidad {c.key_signature}  ·  Nivel {c.difficulty}' if c.key_signature else f'Nivel {c.difficulty}  ·  61 teclas (C2–C7)'
        cr.select_font_face('Serif', cairo.FONT_SLANT_ITALIC, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(13.5)
        cr.set_source_rgba(0.82, 0.87, 0.94, 0.84)
        cr.move_to(pad_x, top_y + 48.0)
        cr.show_text(sub_bot)

        # Esquina superior derecha: Compases + Sección/Modo
        m_cur = self._time_to_measure(self.visual_time)
        if self.loop_enabled:
            m_label = f'BUCLE COMPASES  {self.loop_start_bar} – {self.loop_end_bar}'
        else:
            blk_start = ((m_cur - 1) // 4) * 4 + 1
            blk_end = min(c.total_measures, blk_start + 3)
            m_label = f'COMPASES  {blk_start} – {blk_end}  /  {c.total_measures}'

        sec_name = ''
        for sec in c.sections:
            if sec.time <= self.visual_time + 0.05:
                sec_name = sec.name
            else:
                break
        if not sec_name:
            sec_name = {'practica': 'Modo Práctica', 'normal': 'Modo Normal', 'demo': 'Modo Demo'}.get(self.mode, 'Práctica')

        hand_lbl = {'both': 'Ambas manos', 'left': 'Mano Izquierda', 'right': 'Mano Derecha'}.get(self.hand_filter, '')

        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(10.5)
        e_m = cr.text_extents(m_label)
        cr.set_source_rgba(0.98, 0.84, 0.42, 0.88) if self.loop_enabled else cr.set_source_rgba(0.84, 0.88, 0.94, 0.72)
        cr.move_to(w - pad_x - e_m.width, top_y)
        cr.show_text(m_label)

        cr.select_font_face('Serif', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(22.0)
        e_s = cr.text_extents(sec_name)
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.65)
        cr.move_to(w - pad_x - e_s.width + 1.5, top_y + 27.5)
        cr.show_text(sec_name)
        cr.set_source_rgba(0.97, 0.96, 0.93, 0.95)
        cr.move_to(w - pad_x - e_s.width, top_y + 26.0)
        cr.show_text(sec_name)

        cr.select_font_face('Serif', cairo.FONT_SLANT_ITALIC, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(13.0)
        e_h = cr.text_extents(hand_lbl)
        cr.set_source_rgba(0.82, 0.87, 0.94, 0.80)
        cr.move_to(w - pad_x - e_h.width, top_y + 46.0)
        cr.show_text(hand_lbl)

    def on_draw(self, widget, cr: cairo.Context):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()

        if self.show_staff and h >= 420:
            staff_h = max(165, int(h * 0.34))
            piano_h = max(112, int(h * 0.21))
            roll_h = max(120, h - piano_h - staff_h)
        else:
            staff_h = 0
            piano_h = max(140, int(h * 0.25))
            roll_h = max(1, h - piano_h)
        theme = THEMES.get(self.theme_id, THEMES['eclipse'])

        bg_surf = self._ensure_bg_cache(w, roll_h)
        cr.set_source_surface(bg_surf, 0, 0)
        cr.paint()

        cr.set_source_rgb(0.03, 0.035, 0.045)
        cr.rectangle(0, roll_h, w, piano_h)
        cr.fill()

        white_notes = [n for n in range(MIN_NOTE, MAX_NOTE + 1) if not is_black(n)]
        white_w = w / len(white_notes)
        self.key_rects.clear()

        x_map = {}
        for idx, n in enumerate(white_notes):
            x = idx * white_w
            x_map[n] = (x, white_w)
            self.key_rects[n] = (x, roll_h, white_w, piano_h)

        black_w = white_w * 0.62
        black_h = piano_h * 0.62
        for n in range(MIN_NOTE, MAX_NOTE + 1):
            if is_black(n):
                prev_x, _ = x_map.get(n - 1, (0, white_w))
                bx = prev_x + white_w - black_w / 2.0
                self.key_rects[n] = (bx, roll_h, black_w, black_h)

        cr.set_line_width(1.0)
        for n in white_notes:
            if n % 12 == 0:
                x, _ = x_map[n]
                cr.set_source_rgba(1, 1, 1, 0.045)
                cr.move_to(x, 0)
                cr.line_to(x, roll_h)
                cr.stroke()

        lookahead = 3.0
        px_per_sec = roll_h / lookahead
        t_view = self.visual_time

        if self.song:
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(10)
            for m_num, m_time in self.song.measure_times:
                if t_view - 0.1 <= m_time <= t_view + lookahead:
                    y_m = roll_h - (m_time - t_view) * px_per_sec
                    cr.set_source_rgba(1, 1, 1, 0.06)
                    cr.set_line_width(1.0)
                    cr.move_to(0, y_m)
                    cr.line_to(w, y_m)
                    cr.stroke()
                    cr.set_source_rgba(1, 1, 1, 0.22)
                    cr.move_to(8, y_m - 4)
                    cr.show_text(f'{m_num}')

        target_notes: Set[int] = set()
        if self.song:
            if self.mode == 'practica' and self.step_idx < len(self.song.steps):
                target_notes = self._step_requerido(self.song.steps[self.step_idx])

            visibles = [
                n for n in self.song.notes
                if n.end >= t_view - 0.15 and n.start <= t_view + lookahead and n.pitch in self.key_rects
            ]
            by_pitch: Dict[int, list] = {}
            for n in visibles:
                by_pitch.setdefault(n.pitch, []).append(n)

            geom = {}
            for pitch, pnotes in by_pitch.items():
                pnotes.sort(key=lambda x: x.start)
                for idx_p, n in enumerate(pnotes):
                    yb = roll_h - (n.start - t_view) * px_per_sec
                    yt = roll_h - (n.end - t_view) * px_per_sec
                    desired_top = min(yt, yb - 20.0)
                    if idx_p + 1 < len(pnotes):
                        next_n = pnotes[idx_p + 1]
                        next_yb = roll_h - (next_n.start - t_view) * px_per_sec
                        if next_n.start > n.start + 0.02:
                            desired_top = max(desired_top, next_yb + 5.0)
                    if yb - desired_top < 8.0:
                        desired_top = yb - 8.0
                    overlaps_prev = idx_p > 0 and pnotes[idx_p - 1].end > n.start + 0.02
                    geom[id(n)] = (desired_top, yb, overlaps_prev)

            visibles.sort(key=lambda x: (-(x.end - x.start), x.start))
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)

            for n in visibles:
                kx, _, kw, _ = self.key_rects[n.pitch]
                y_top, y_bottom, overlaps_prev = geom[id(n)]
                bar_h = max(8.0, y_bottom - y_top)
                inset = 4.5 if overlaps_prev else 2.5
                bx = kx + inset
                bw = max(8.0, kw - 2.0 * inset)

                activo = (self.hand_filter == 'both' or n.hand == self.hand_filter)
                is_target = (
                    self.mode == 'practica'
                    and n.pitch in target_notes
                    and abs(n.start - self.current_time) <= 0.04
                )
                already_hit = is_target and (n.pitch in self.step_satisfied_notes)

                if self.roll_opacity <= 0.01:
                    continue
                r_c, g_c, b_c = theme['hit'] if already_hit else (theme['left'] if n.hand == 'left' else theme['right'])
                alpha = (0.92 if activo else 0.16) * self.roll_opacity

                if activo:
                    rounded_rect(cr, bx - 2.5, y_top - 2.5, bw + 5.0, bar_h + 5.0, 8.0)
                    cr.set_source_rgba(r_c, g_c, b_c, 0.22 * self.roll_opacity)
                    cr.fill()

                rounded_rect(cr, bx, y_top, bw, bar_h, 6.0)
                grad = cairo.LinearGradient(bx, y_top, bx + bw, y_top)
                grad.add_color_stop_rgba(0.0, r_c, g_c, b_c, alpha * 0.90)
                grad.add_color_stop_rgba(0.5, min(1.0, r_c + 0.25), min(1.0, g_c + 0.25), min(1.0, b_c + 0.25), alpha * 0.65)
                grad.add_color_stop_rgba(1.0, r_c * 0.85, g_c * 0.85, b_c * 0.85, alpha * 0.95)
                cr.set_source(grad)
                cr.fill_preserve()

                if is_target and not already_hit:
                    cr.set_source_rgba(1.0, 0.96, 0.70, self.roll_opacity)
                    cr.set_line_width(2.4)
                else:
                    cr.set_source_rgba(min(1.0, r_c + 0.45), min(1.0, g_c + 0.45), min(1.0, b_c + 0.45), (0.95 if activo else 0.25) * self.roll_opacity)
                    cr.set_line_width(1.6)
                cr.stroke()

                if activo and self.roll_opacity >= 0.35 and bw >= 10 and bar_h >= 16:
                    label = midi_to_name(n.pitch, self.spanish_names)
                    if already_hit:
                        label = f'✓{label}'
                    font_sz = 14.5 if len(label) <= 2 else (12.0 if len(label) == 3 else 10.5)
                    if bar_h < 22:
                        font_sz = min(font_sz, bar_h * 0.65)
                    cr.set_font_size(font_sz)
                    ext = cr.text_extents(label)
                    tx = bx + (bw - ext.width) / 2.0
                    ty = min(y_bottom - 4.0, y_top + bar_h / 2.0 + ext.height / 2.0)
                    cr.set_source_rgba(0.0, 0.0, 0.0, 0.85)
                    cr.move_to(tx + 1.0, ty + 1.0)
                    cr.show_text(label)
                    cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                    cr.move_to(tx, ty)
                    cr.show_text(label)

        self._draw_concert_hud(cr, w, roll_h)

        if theme['laser_line']:
            edge = cairo.LinearGradient(0, roll_h - 14, 0, roll_h)
            edge.add_color_stop_rgba(0.0, 0.0, 0.65, 1.0, 0.0)
            edge.add_color_stop_rgba(1.0, 0.15, 0.75, 1.0, 0.45)
            cr.set_source(edge)
            cr.rectangle(0, roll_h - 14, w, 14)
            cr.fill()

            cr.set_source_rgba(0.45, 0.88, 1.0, 0.9)
            cr.set_line_width(2.0)
            cr.move_to(0, roll_h)
            cr.line_to(w, roll_h)
            cr.stroke()

        for ef in self.hit_effects:
            p = ef.age / ef.duration
            inv = 1.0 - p
            r_c, g_c, b_c = ef.color

            beam_h = 140.0 * (0.35 + 0.65 * p)
            beam = cairo.LinearGradient(ef.x, ef.y, ef.x, ef.y - beam_h)
            beam.add_color_stop_rgba(0.0, r_c, g_c, b_c, inv * 0.55)
            beam.add_color_stop_rgba(1.0, r_c, g_c, b_c, 0.0)
            cr.set_source(beam)
            cr.rectangle(ef.x - ef.w * 0.42, ef.y - beam_h, ef.w * 0.84, beam_h)
            cr.fill()

            cr.set_source_rgba(1.0, 0.98, 0.90, inv * 0.90)
            cr.arc(ef.x, ef.y - 2, ef.w * 0.35 * inv, 0, 2 * math.pi)
            cr.fill()

            for dx, vx, vy, sz in ef.sparks:
                sx = ef.x + dx + vx * ef.age
                sy = ef.y + vy * ef.age + 120.0 * (ef.age ** 2)
                cr.set_source_rgba(min(1.0, r_c + 0.3), min(1.0, g_c + 0.3), min(1.0, b_c + 0.3), inv * 0.95)
                cr.arc(sx, sy, sz * inv, 0, 2 * math.pi)
                cr.fill()

        # Franja superior de fieltro carmesí (estilo piano acústico)
        felt_h = 5.0
        fr, fg, fb = theme['felt']
        fgrad = cairo.LinearGradient(0, roll_h, 0, roll_h + felt_h)
        fgrad.add_color_stop_rgb(0.0, fr * 0.65, fg * 0.65, fb * 0.65)
        fgrad.add_color_stop_rgb(0.55, fr, fg, fb)
        fgrad.add_color_stop_rgb(1.0, fr * 0.45, fg * 0.45, fb * 0.45)
        cr.set_source(fgrad)
        cr.rectangle(0, roll_h, w, felt_h)
        cr.fill()

        # Teclas blancas 3D con bisel inferior y hundimiento al pulsar
        key_top_y = roll_h + felt_h
        for n in white_notes:
            kx, ky, kw, kh = self.key_rects[n]
            kh_vis = max(20.0, kh - felt_h)
            pressed = n in self.pressed_notes
            dy = 2.5 if pressed else 0.0

            if n in self.wrong_flash_notes:
                cr.set_source_rgb(0.95, 0.25, 0.25)
            elif pressed:
                rc, gc, bc = self.pressed_notes[n]
                kgrad = cairo.LinearGradient(kx, key_top_y + dy, kx, key_top_y + kh_vis)
                kgrad.add_color_stop_rgb(0.0, rc * 0.85, gc * 0.85, bc * 0.85)
                kgrad.add_color_stop_rgb(0.45, min(1.0, rc + 0.22), min(1.0, gc + 0.22), min(1.0, bc + 0.22))
                kgrad.add_color_stop_rgb(1.0, min(1.0, rc + 0.38), min(1.0, gc + 0.38), min(1.0, bc + 0.38))
                cr.set_source(kgrad)
            elif n in target_notes and n in self.step_satisfied_notes:
                cr.set_source_rgb(*theme['hit'])
            elif n in target_notes:
                cr.set_source_rgb(0.68, 0.92, 1.00) if not theme['ivory'] else cr.set_source_rgb(1.00, 0.91, 0.62)
            else:
                key_grad = cairo.LinearGradient(kx, key_top_y, kx, key_top_y + kh_vis)
                if theme['ivory']:
                    key_grad.add_color_stop_rgb(0.00, 0.84, 0.82, 0.78)
                    key_grad.add_color_stop_rgb(0.08, 0.96, 0.94, 0.90)
                    key_grad.add_color_stop_rgb(0.90, 0.91, 0.88, 0.83)
                    key_grad.add_color_stop_rgb(1.00, 0.78, 0.75, 0.70)
                else:
                    key_grad.add_color_stop_rgb(0.00, 0.84, 0.88, 0.93)
                    key_grad.add_color_stop_rgb(0.10, 0.97, 0.98, 1.00)
                    key_grad.add_color_stop_rgb(0.92, 0.87, 0.90, 0.94)
                    key_grad.add_color_stop_rgb(1.00, 0.76, 0.80, 0.86)
                cr.set_source(key_grad)

            rounded_rect(cr, kx + 0.6, key_top_y + dy, kw - 1.4, kh_vis - dy - (0.0 if pressed else 2.5), 3.0)
            cr.fill_preserve()
            cr.set_source_rgb(0.10, 0.11, 0.14)
            cr.set_line_width(1.0)
            cr.stroke()

            if not pressed:
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.22)
                cr.rectangle(kx + 1.0, key_top_y + kh_vis - 3.0, kw - 2.2, 3.0)
                cr.fill()

            cr.set_source_rgb(0.08, 0.09, 0.12 if n in target_notes or n % 12 == 0 else 0.36)
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(12.0 if n % 12 == 0 or n in target_notes else 11.0)
            txt = midi_to_name(n, self.spanish_names)
            ext = cr.text_extents(txt)
            cr.move_to(kx + (kw - ext.width) / 2.0, key_top_y + kh_vis - 10 + (1.5 if pressed else 0.0))
            cr.show_text(txt)

        # Sombra proyectada por el fieltro carmesí sobre las teclas
        fshad = cairo.LinearGradient(0, key_top_y, 0, key_top_y + 9.0)
        fshad.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.45)
        fshad.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.00)
        cr.set_source(fshad)
        cr.rectangle(0, key_top_y, w, 9.0)
        cr.fill()

        # Teclas negras 3D con bisel superior y sombra proyectada
        for n in range(MIN_NOTE, MAX_NOTE + 1):
            if not is_black(n):
                continue
            kx, ky, kw, kh = self.key_rects[n]
            kh_vis = max(16.0, kh - felt_h)
            pressed = n in self.pressed_notes
            dy = 2.0 if pressed else 0.0

            # Sombra proyectada sobre las teclas blancas
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.32 if not pressed else 0.16)
            rounded_rect(cr, kx + 2.5, key_top_y + 3.0, kw, kh_vis + 2.0, 3.0)
            cr.fill()

            if n in self.wrong_flash_notes:
                cr.set_source_rgb(0.90, 0.18, 0.18)
            elif pressed:
                rc, gc, bc = self.pressed_notes[n]
                bgrad = cairo.LinearGradient(kx, key_top_y + dy, kx, key_top_y + kh_vis)
                bgrad.add_color_stop_rgb(0.0, rc * 0.75, gc * 0.75, bc * 0.75)
                bgrad.add_color_stop_rgb(1.0, rc, gc, bc)
                cr.set_source(bgrad)
            elif n in target_notes and n in self.step_satisfied_notes:
                cr.set_source_rgb(*theme['hit'])
            elif n in target_notes:
                cr.set_source_rgb(0.22, 0.78, 0.96) if not theme['ivory'] else cr.set_source_rgb(0.96, 0.78, 0.28)
            else:
                bgrad = cairo.LinearGradient(kx, key_top_y, kx, key_top_y + kh_vis)
                bgrad.add_color_stop_rgb(0.00, 0.22, 0.24, 0.29)
                bgrad.add_color_stop_rgb(0.78, 0.06, 0.07, 0.10)
                bgrad.add_color_stop_rgb(0.92, 0.16, 0.18, 0.22)
                bgrad.add_color_stop_rgb(1.00, 0.04, 0.05, 0.07)
                cr.set_source(bgrad)
            rounded_rect(cr, kx, key_top_y + dy, kw, kh_vis - dy, 3.0)
            cr.fill_preserve()
            cr.set_source_rgb(0.02, 0.03, 0.05)
            cr.set_line_width(1.0)
            cr.stroke()

            # Bisel superior satinado
            if not pressed and n not in self.wrong_flash_notes:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
                rounded_rect(cr, kx + 2.2, key_top_y + 2.0, max(2.0, kw - 4.4), max(4.0, kh_vis - 14.0), 2.0)
                cr.fill()

            btxt = midi_to_name(n, self.spanish_names)[:-1]
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(9.5)
            bext = cr.text_extents(btxt)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.92 if n in target_notes or pressed else 0.55)
            cr.move_to(kx + (kw - bext.width) / 2.0, key_top_y + kh_vis - 8 + (1.0 if pressed else 0.0))
            cr.show_text(btxt)

        # Panel colapsable de Partitura sincronizada (Clave de Sol y Fa)
        if staff_h > 0:
            draw_grand_staff(
                cr=cr,
                x=0.0,
                y=float(roll_h + piano_h),
                w=float(w),
                h=float(staff_h),
                song=self.song,
                visual_time=self.visual_time,
                hand_filter=self.hand_filter,
                target_notes=target_notes,
                pressed_notes=self.pressed_notes,
                theme=theme,
                staff_style=self.staff_style,
                loop_enabled=self.loop_enabled,
                loop_start_bar=self.loop_start_bar,
                loop_end_bar=self.loop_end_bar,
                bars_per_system=4,
            )

        # Banner de porcentaje final motivacional en Modo Normal
        if self.mode == 'normal' and self.show_score_banner:
            bw_c, bh_c = 440.0, 175.0
            bx_c = (w - bw_c) / 2.0
            by_c = (roll_h - bh_c) / 2.0
            rounded_rect(cr, bx_c, by_c, bw_c, bh_c, 16.0)
            cr.set_source_rgba(0.05, 0.08, 0.14, 0.94)
            cr.fill_preserve()
            cr.set_source_rgba(0.22, 0.74, 0.97, 0.95)
            cr.set_line_width(2.5)
            cr.stroke()

            pct = self.final_score_pct
            if pct >= 90.0:
                rango_txt = '🏆 ¡EXCELENTE!'
                col_pct = (0.20, 0.92, 0.65)
            elif pct >= 70.0:
                rango_txt = '⭐ ¡MUY BIEN!'
                col_pct = (0.22, 0.78, 1.00)
            elif pct >= 45.0:
                rango_txt = '🔥 ¡BUEN INTENTO!'
                col_pct = (0.98, 0.75, 0.15)
            else:
                rango_txt = '💪 ¡SIGUE PRACTICANDO!'
                col_pct = (1.00, 0.42, 0.48)

            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(20)
            e1 = cr.text_extents(rango_txt)
            cr.set_source_rgb(*col_pct)
            cr.move_to(bx_c + (bw_c - e1.width) / 2.0, by_c + 42)
            cr.show_text(rango_txt)

            pct_str = f'{pct:.1f}%'
            cr.set_font_size(46)
            e2 = cr.text_extents(pct_str)
            cr.set_source_rgb(1.0, 1.0, 1.0)
            cr.move_to(bx_c + (bw_c - e2.width) / 2.0, by_c + 100)
            cr.show_text(pct_str)

            det = f'Aciertos: {self.final_hits} / {self.final_total}   ·   Racha máx: {self.normal_max_streak}'
            cr.set_font_size(14)
            e3 = cr.text_extents(det)
            cr.set_source_rgb(0.80, 0.86, 0.94)
            cr.move_to(bx_c + (bw_c - e3.width) / 2.0, by_c + 134)
            cr.show_text(det)

            tip_r = 'Pulsa ⏮ Reiniciar para mejorar tu récord'
            cr.set_font_size(11.5)
            e4 = cr.text_extents(tip_r)
            cr.set_source_rgb(0.58, 0.64, 0.74)
            cr.move_to(bx_c + (bw_c - e4.width) / 2.0, by_c + 158)
            cr.show_text(tip_r)

    def _measure_to_time(self, bar: int) -> float:
        if not self.song or not self.song.measure_times:
            return 0.0
        for m_num, m_t in self.song.measure_times:
            if m_num >= bar:
                return min(self.song.duration, max(0.0, m_t))
        return self.song.duration

    def _time_to_measure(self, t: float) -> int:
        if not self.song or not self.song.measure_times:
            return 1
        res = 1
        for m_num, m_t in self.song.measure_times:
            if m_num > self.song.total_measures:
                break
            if m_t <= t + 1e-4:
                res = m_num
            else:
                break
        return max(1, min(self.song.total_measures, res))

    def _sync_loop_ui(self):
        self._syncing_loop_spins = True
        self.spin_start.set_value(self.loop_start_bar)
        self.spin_end.set_value(self.loop_end_bar)
        if self.chk_loop.get_active() != self.loop_enabled:
            self.chk_loop.set_active(self.loop_enabled)
        self._syncing_loop_spins = False
        self.timeline.queue_draw()

    def _saltar_a_tiempo(self, target_t: float):
        if not self.song:
            return
        t = max(0.0, min(self.song.duration, target_t))
        self.detener_notas_salida()
        self.step_satisfied_notes.clear()
        self.normal_hit_notes.clear()
        self.pressed_notes.clear()
        self.show_score_banner = False

        idx_found = len(self.song.steps)
        for idx, st in enumerate(self.song.steps):
            if st.time >= t - 0.02:
                idx_found = idx
                break
        self.step_idx = idx_found
        if self.mode == 'practica' and self.step_idx < len(self.song.steps):
            self._avanzar_si_no_hay_notas_de_mano()
            self.visual_time = self.current_time
        else:
            self.current_time = t
            self.visual_time = t
        self.actualizar_info()
        self.canvas.queue_draw()
        self.timeline.queue_draw()

    def _timeline_x_to_time(self, x: float, w: float) -> float:
        if not self.song or self.song.duration <= 0:
            return 0.0
        pad_x = 12.0
        uw = max(1.0, w - 2.0 * pad_x)
        frac = max(0.0, min(1.0, (x - pad_x) / uw))
        return frac * self.song.duration

    def on_draw_timeline(self, widget, cr: cairo.Context):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()

        cr.set_source_rgb(0.028, 0.043, 0.075)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        cr.set_source_rgb(0.118, 0.161, 0.231)
        cr.set_line_width(1.0)
        cr.move_to(0, h - 0.5)
        cr.line_to(w, h - 0.5)
        cr.stroke()

        pad_x = 12.0
        uw = max(1.0, w - 2.0 * pad_x)
        bar_y, bar_h = 6.0, h - 12.0

        rounded_rect(cr, pad_x, bar_y, uw, bar_h, 6.0)
        cr.set_source_rgb(0.055, 0.082, 0.135)
        cr.fill_preserve()
        cr.set_source_rgba(0.20, 0.28, 0.40, 0.65)
        cr.set_line_width(1.0)
        cr.stroke()

        c = self.song
        if not c or c.duration <= 0:
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(11)
            cr.set_source_rgba(0.58, 0.64, 0.74, 0.8)
            cr.move_to(pad_x + 10, bar_y + bar_h * 0.68)
            cr.show_text('Sin canción cargada')
            return

        stride = max(1, len(c.notes) // 360)
        for n in c.notes[::stride]:
            nx = pad_x + (n.start / c.duration) * uw
            if n.hand == 'left':
                cr.set_source_rgba(*self._theme_col('left'), 0.30)
                cr.rectangle(nx, bar_y + bar_h * 0.55, 2.0, bar_h * 0.35)
            else:
                cr.set_source_rgba(*self._theme_col('right'), 0.30)
                cr.rectangle(nx, bar_y + bar_h * 0.12, 2.0, bar_h * 0.35)
            cr.fill()

        total_m = max(1, c.total_measures)
        max_labels = max(1, int(uw // 42))
        step_m = max(1, int(math.ceil(total_m / max_labels)))
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(9.5)
        for m_num, m_t in c.measure_times:
            if m_num > total_m:
                break
            mx = pad_x + (m_t / c.duration) * uw
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.10)
            cr.set_line_width(1.0)
            cr.move_to(mx, bar_y + 1)
            cr.line_to(mx, bar_y + bar_h - 1)
            cr.stroke()
            if (m_num - 1) % step_m == 0:
                cr.set_source_rgba(0.70, 0.78, 0.88, 0.55)
                cr.move_to(mx + 3, bar_y + bar_h - 4)
                cr.show_text(str(m_num))

        prog_x = pad_x + max(0.0, min(1.0, self.visual_time / c.duration)) * uw
        rounded_rect(cr, pad_x, bar_y, max(2.0, prog_x - pad_x), bar_h, 6.0)
        cr.set_source_rgba(0.02, 0.72, 0.96, 0.16)
        cr.fill()

        if self.loop_enabled:
            t_a = self._measure_to_time(self.loop_start_bar)
            t_b = self._measure_to_time(self.loop_end_bar + 1)
            x_a = pad_x + (t_a / c.duration) * uw
            x_b = max(x_a + 12.0, pad_x + (t_b / c.duration) * uw)

            cr.set_source_rgba(0.98, 0.78, 0.20, 0.22)
            cr.rectangle(x_a, bar_y, x_b - x_a, bar_h)
            cr.fill()

            cr.set_source_rgba(0.98, 0.80, 0.24, 0.92)
            cr.set_line_width(2.0)
            cr.move_to(x_a, bar_y + 1)
            cr.line_to(x_b, bar_y + 1)
            cr.move_to(x_a, bar_y + bar_h - 1)
            cr.line_to(x_b, bar_y + bar_h - 1)
            cr.stroke()

            for hx, tag in ((x_a, 'A'), (x_b, 'B')):
                rounded_rect(cr, hx - 7.0, bar_y + 2.0, 14.0, bar_h - 4.0, 4.0)
                cr.set_source_rgb(0.98, 0.78, 0.20)
                cr.fill()
                cr.set_source_rgb(0.05, 0.07, 0.11)
                cr.set_font_size(9.5)
                ext = cr.text_extents(tag)
                cr.move_to(hx - ext.width / 2.0, bar_y + bar_h / 2.0 + ext.height / 2.0)
                cr.show_text(tag)

        cr.set_source_rgba(0.22, 0.88, 1.0, 0.98)
        cr.set_line_width(2.2)
        cr.move_to(prog_x, bar_y - 2)
        cr.line_to(prog_x, bar_y + bar_h + 2)
        cr.stroke()

        cr.new_path()
        cr.move_to(prog_x, bar_y + 2)
        cr.line_to(prog_x - 4.5, bar_y - 3.5)
        cr.line_to(prog_x + 4.5, bar_y - 3.5)
        cr.close_path()
        cr.set_source_rgb(0.45, 0.93, 1.0)
        cr.fill()

    def on_timeline_press(self, widget, event):
        if not self.song or self.song.duration <= 0:
            return False
        w = widget.get_allocated_width()
        pad_x = 12.0
        uw = max(1.0, w - 2.0 * pad_x)

        if self.loop_enabled and event.button == 1 and not (event.state & Gdk.ModifierType.SHIFT_MASK):
            x_a = pad_x + (self._measure_to_time(self.loop_start_bar) / self.song.duration) * uw
            x_b = pad_x + (self._measure_to_time(self.loop_end_bar + 1) / self.song.duration) * uw
            if abs(event.x - x_a) <= 10.0:
                self._timeline_drag_mode = 'loop_a'
                return True
            if abs(event.x - x_b) <= 10.0:
                self._timeline_drag_mode = 'loop_b'
                return True

        t = self._timeline_x_to_time(event.x, w)
        if event.button == 3 or (event.state & Gdk.ModifierType.SHIFT_MASK):
            bar = self._time_to_measure(t)
            self._timeline_drag_mode = 'loop_select'
            self._timeline_select_anchor_bar = bar
            self.loop_enabled = True
            self.loop_start_bar = bar
            self.loop_end_bar = bar
            self._sync_loop_ui()
            return True

        self._timeline_drag_mode = 'seek'
        self._saltar_a_tiempo(t)
        return True

    def on_timeline_motion(self, widget, event):
        if not self._timeline_drag_mode or not self.song or self.song.duration <= 0:
            return False
        w = widget.get_allocated_width()
        t = self._timeline_x_to_time(event.x, w)
        bar = self._time_to_measure(t)

        if self._timeline_drag_mode == 'seek':
            self._saltar_a_tiempo(t)
        elif self._timeline_drag_mode == 'loop_a':
            self.loop_start_bar = max(1, min(bar, self.loop_end_bar))
            self._sync_loop_ui()
        elif self._timeline_drag_mode == 'loop_b':
            self.loop_end_bar = min(self.song.total_measures, max(bar, self.loop_start_bar))
            self._sync_loop_ui()
        elif self._timeline_drag_mode == 'loop_select':
            self.loop_start_bar = min(self._timeline_select_anchor_bar, bar)
            self.loop_end_bar = max(self._timeline_select_anchor_bar, bar)
            self._sync_loop_ui()
        return True

    def on_timeline_release(self, widget, event):
        self._timeline_drag_mode = None
        return True

    def _nota_en_punto(self, x: float, y: float) -> Optional[int]:
        for n in range(MIN_NOTE, MAX_NOTE + 1):
            if is_black(n):
                kx, ky, kw, kh = self.key_rects[n]
                if kx <= x <= kx + kw and ky <= y <= ky + kh:
                    return n
        for n in range(MIN_NOTE, MAX_NOTE + 1):
            if not is_black(n):
                kx, ky, kw, kh = self.key_rects[n]
                if kx <= x <= kx + kw and ky <= y <= ky + kh:
                    return n
        return None

    def on_canvas_press(self, widget, event):
        n = self._nota_en_punto(event.x, event.y)
        if n is not None:
            self._procesar_nota_pulsada(n)
            if self.use_pc_audio:
                self.pc_synth.note_on(n, 85)
            self.canvas.queue_draw()

    def on_canvas_release(self, widget, event):
        for n in list(self.pressed_notes.keys()):
            if self.use_pc_audio:
                self.pc_synth.note_off(n)
        self.pressed_notes.clear()
        self.canvas.queue_draw()

    def on_key_press(self, widget, event):
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Entry, Gtk.SpinButton)):
            return False

        kv = event.keyval
        if kv in (Gdk.KEY_b, Gdk.KEY_B):
            self.btn_library.set_active(not self.btn_library.get_active())
            return True

        if self.stack.get_visible_child_name() != 'piano':
            return False

        if kv == Gdk.KEY_space:
            self.on_toggle_play()
            return True
        if kv in (Gdk.KEY_r, Gdk.KEY_R):
            self.reiniciar_cancion()
            return True
        if kv in (Gdk.KEY_l, Gdk.KEY_L):
            self.chk_loop.set_active(not self.chk_loop.get_active())
            return True
        if kv in (Gdk.KEY_Left, Gdk.KEY_Right) and self.song:
            salto = 4 if (event.state & Gdk.ModifierType.SHIFT_MASK) else 1
            compas_actual = self._time_to_measure(self.current_time)
            destino = compas_actual - salto if kv == Gdk.KEY_Left else compas_actual + salto
            destino = max(1, min(self.song.total_measures, destino))
            self._saltar_a_tiempo(self._measure_to_time(destino))
            return True
        if kv in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.scale_speed.set_value(min(120, self.scale_speed.get_value() + 5))
            return True
        if kv in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.scale_speed.set_value(max(25, self.scale_speed.get_value() - 5))
            return True
        if kv == Gdk.KEY_1:
            self.mode_btns['practica'].set_active(True)
            return True
        if kv == Gdk.KEY_2:
            self.mode_btns['normal'].set_active(True)
            return True
        if kv == Gdk.KEY_3:
            self.mode_btns['demo'].set_active(True)
            return True
        if kv in (Gdk.KEY_t, Gdk.KEY_T):
            orden = ('eclipse', 'neon', 'estudio')
            nxt = orden[(orden.index(self.theme_id) + 1) % len(orden)]
            self.theme_btns[nxt].set_active(True)
            return True
        if kv in (Gdk.KEY_h, Gdk.KEY_H):
            self.chk_hud.set_active(not self.chk_hud.get_active())
            return True
        if kv in (Gdk.KEY_p, Gdk.KEY_P):
            self.btn_staff.set_active(not self.btn_staff.get_active())
            return True
        if kv in (Gdk.KEY_g, Gdk.KEY_G):
            nxt_st = 'dark' if self.staff_style == 'parchment' else 'parchment'
            self.staff_style_btns[nxt_st].set_active(True)
            return True
        return False

    def on_toggle_play(self, *_):
        self.playing = not self.playing
        self.btn_play.set_label('⏸ Pausar' if self.playing else '▶ Iniciar')
        if self.playing:
            self.show_score_banner = False
            if self.mode == 'normal' and self.current_time <= 0.05:
                self.waiting_first_note = True
                self.normal_hit_notes.clear()
                self.streak = 0
                self.normal_max_streak = 0
            if self.mode == 'demo':
                self._forzar_voz_piano_yamaha()
        else:
            self.waiting_first_note = False
            self.detener_notas_salida()
            if self.mode == 'demo':
                self.pressed_notes.clear()

    def on_pc_audio_toggled(self, chk):
        self.use_pc_audio = chk.get_active()
        if not self.use_pc_audio:
            self.pc_synth.all_notes_off()

    def on_mode_btn_toggled(self, btn, mode_id: str):
        if not btn.get_active():
            return
        self.mode = mode_id
        self.waiting_first_note = False
        self.show_score_banner = False
        self.step_satisfied_notes.clear()
        self.normal_hit_notes.clear()
        self.pressed_notes.clear()
        self.detener_notas_salida()
        self.actualizar_info()

    def on_hand_btn_toggled(self, btn, hand_id: str):
        if not btn.get_active():
            return
        self.hand_filter = hand_id
        self.step_satisfied_notes.clear()
        self._avanzar_si_no_hay_notas_de_mano()
        self.visual_time = self.current_time
        self.actualizar_info()

    def _set_notation(self, spanish: bool):
        self.spanish_names = spanish
        self.actualizar_info()
        self.canvas.queue_draw()
        self.timeline.queue_draw()

    def on_speed_changed(self, scale):
        self.speed = scale.get_value() / 100.0

    def on_loop_toggled(self, chk):
        if self._syncing_loop_spins:
            return
        self.loop_enabled = chk.get_active()
        self.on_loop_range_changed()
        self.timeline.queue_draw()

    def on_loop_range_changed(self, *_):
        if self._syncing_loop_spins:
            return
        a = int(self.spin_start.get_value())
        b = int(self.spin_end.get_value())
        self.loop_start_bar = min(a, b)
        self.loop_end_bar = max(a, b)
        self.timeline.queue_draw()

    def on_open_midi(self, *_):
        dialog = Gtk.FileChooserDialog(
            title='Seleccionar archivo MIDI',
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        filtro = Gtk.FileFilter()
        filtro.set_name('Archivos MIDI (*.mid, *.midi)')
        filtro.add_pattern('*.mid')
        filtro.add_pattern('*.midi')
        dialog.add_filter(filtro)
        if CANCIONES_DIR.is_dir():
            dialog.set_current_folder(str(CANCIONES_DIR))
        if dialog.run() == Gtk.ResponseType.OK:
            self.cargar_archivo(dialog.get_filename())
            self.btn_library.set_active(False)
            self.stack.set_visible_child_name('piano')
        dialog.destroy()

    def al_cerrar(self, *_):
        self.detener_notas_salida()
        self.pc_synth.stop()
        for port in (self.midi_in, self.midi_out):
            if port is not None:
                try:
                    port.close()
                except Exception:
                    pass
        Gtk.main_quit()


if __name__ == '__main__':
    PianoPracticaApp().show_all()
    Gtk.main()
