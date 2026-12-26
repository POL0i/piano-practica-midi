#!/usr/bin/python3
"""Practicador visual de piano estilo Neón (GTK 3 + Cairo + USB-MIDI) con Biblioteca y Preview."""

from bisect import bisect_left, bisect_right
import math
import random
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib, Gdk, GdkPixbuf
import cairo
import mido

from midi_loader import CancionMIDI, cargar_midi, midi_to_name
from pc_synth import crear_sintetizador_pc, listar_soundfonts
from progress_store import ProgressStore, SettingsStore
from staff_renderer import draw_grand_staff

BASE_DIR = Path(__file__).resolve().parent
CANCIONES_DIR = BASE_DIR / 'canciones'
PORTADAS_DIR = BASE_DIR / 'portadas'

MIN_NOTE = 36   # C2 (teclado 61 teclas PSR-E413)
MAX_NOTE = 96   # C7
BLACK_OFFSETS = {1, 3, 6, 8, 10}

# Mapa QWERTY de 2 octavas para Modo Teclado PC (semitono relativo a C3=48)
QWERTY_PIANO_MAP: Dict[int, Tuple[int, str]] = {
    # Octava inferior (C3..B3)
    Gdk.KEY_z: (0, 'Z'), Gdk.KEY_s: (1, 'S'), Gdk.KEY_x: (2, 'X'),
    Gdk.KEY_d: (3, 'D'), Gdk.KEY_c: (4, 'C'), Gdk.KEY_v: (5, 'V'),
    Gdk.KEY_g: (6, 'G'), Gdk.KEY_b: (7, 'B'), Gdk.KEY_h: (8, 'H'),
    Gdk.KEY_n: (9, 'N'), Gdk.KEY_j: (10, 'J'), Gdk.KEY_m: (11, 'M'),
    # Octava superior (C4..E5)
    Gdk.KEY_q: (12, 'Q'), Gdk.KEY_2: (13, '2'), Gdk.KEY_w: (14, 'W'),
    Gdk.KEY_3: (15, '3'), Gdk.KEY_e: (16, 'E'), Gdk.KEY_r: (17, 'R'),
    Gdk.KEY_5: (18, '5'), Gdk.KEY_t: (19, 'T'), Gdk.KEY_6: (20, '6'),
    Gdk.KEY_y: (21, 'Y'), Gdk.KEY_7: (22, '7'), Gdk.KEY_u: (23, 'U'),
    Gdk.KEY_i: (24, 'I'), Gdk.KEY_9: (25, '9'), Gdk.KEY_o: (26, 'O'),
    Gdk.KEY_0: (27, '0'), Gdk.KEY_p: (28, 'P'),
}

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


def _uty_track_num(nombre_archivo: str) -> Optional[int]:
    m = re.match(r'^(\d{3})\s', nombre_archivo)
    return int(m.group(1)) if m else None


def _uty_zone_info(track_num: int) -> Tuple[str, str, str, str]:
    """Devuelve (zone_id, titulo_zona, portada, color_acento) para Undertale Yellow."""
    if track_num <= 7:
        return 'uty_intro', 'Intro y Ruinas (Yellow)', 'uty_yellow.png', '#facc15'
    if track_num <= 16:
        return 'uty_dark_ruins', 'Dark Ruins · Dalv', 'uty_ruins.png', '#a855f7'
    if track_num <= 33:
        return 'uty_snowdin', 'Snowdin · Martlet', 'uty_snowdin.png', '#38bdf8'
    if track_num <= 49:
        return 'uty_dunes', 'The Dunes · Oasis y Minas', 'uty_dunes.png', '#f97316'
    if track_num <= 68:
        return 'uty_wildeast', 'The Wild East · Starlo', 'uty_dunes.png', '#fb923c'
    if track_num <= 80:
        return 'uty_ketsukane', 'Mansión Ketsukane · Ceroba y Kanako', 'uty_ceroba.png', '#f472b6'
    if track_num <= 96:
        return 'uty_steamworks', 'Steamworks · Axis', 'uty_steamworks.png', '#2dd4bf'
    if track_num <= 113:
        return 'uty_flowey', 'New Home · Flowey y Especímenes', 'uty_boss.png', '#fb7185'
    if track_num <= 124:
        return 'uty_pacifist', 'Final Pacifista · Ceroba y Créditos', 'uty_ceroba.png', '#fbbf24'
    return 'uty_genocide', 'Ruta Genocida · Zenith y Epílogo', 'uty_boss.png', '#ef4444'


def metadata_cancion(nombre_archivo: str, carpeta_id: str = '') -> Tuple[str, str, str]:
    """Devuelve (imagen, color_acento, descripcion) según la canción y categoría."""
    nl = nombre_archivo.lower()

    if carpeta_id == 'undertale_yellow' or _uty_track_num(nombre_archivo) is not None:
        tnum = _uty_track_num(nombre_archivo) or 1
        _, ztitle, zimg, zcol = _uty_zone_info(tnum)
        return zimg, zcol, f'Undertale Yellow · #{tnum:03d} · {ztitle}.'

    if carpeta_id == 'cristiana':
        if 'cuan_bello' in nl or 'cuan bello' in nl:
            return 'cristiana.png', '#fbbf24', 'Alabanza de Marcos Witt en Re mayor (D); arpegios suaves y coro expresivo.'
        if 'dios_de_pactos' in nl or 'dios de pactos' in nl:
            return 'cristiana.png', '#fbbf24', 'Adoración en La mayor con modulación al puente; ideal para acordes sostenidos.'
        if 'escucharte' in nl:
            return 'cristiana.png', '#fbbf24', 'Balada cristiana en Sol mayor con coro modulado a La mayor.'
        if 'hosanna' in nl:
            return 'cristiana.png', '#fbbf24', 'Alabanza accesible en La menor con melodía clara y bajos en redondas/blancas.'
        return 'cristiana.png', '#fbbf24', 'Canción cristiana arreglada para piano.'

    if carpeta_id == 'undertale':
        if 'abandoned' in nl:
            return 'undertale_classic.png', '#a855f7', 'Tema atmosférico y nostálgico de Undertale, ideal para control suave.'
        if 'enemy approaching' in nl:
            return 'undyne.gif', '#ef4444', 'Tema clásico de encuentro en Undertale con ritmo vivo y bajos marcados.'
        if 'fallen down' in nl:
            return 'undertale_classic.png', '#ec4899', 'Melodía tierna y minimalista de Toriel en las Ruinas; perfecta para empezar.'
        if 'ghost fight' in nl:
            return 'sans.gif', '#a855f7', 'Tema swing alegre y juguetón de Napstablook con síncopas divertidas.'
        if 'verses sans' in nl or 'song that might play' in nl:
            return 'sans.gif', '#38bdf8', 'Tema enérgico estilo Sans; ideal para practicar velocidad en mano derecha.'
        if 'strongerer' in nl or 'stronger monsters' in nl:
            return 'undyne.gif', '#f97316', 'Variación intensa de combate en Undertale con acordes marcados.'
        if 'home' in nl:
            return 'undertale_classic.png', '#fbbf24', 'Tema cálido de Hogar en las Ruinas; arpegios suaves y relajantes.'
        return 'undertale_classic.png', '#ef4444', 'Tema clásico de Undertale para piano.'

    if 'bigshot' in nl:
        return 'Spamton_NEO_battle_idle.gif', '#ec4899', 'Arreglo completo frenético con múltiples pistas y cambios rápidos.'
    if 'spear' in nl:
        return 'undyne.gif', '#3b82f6', 'Tema de batalla veloz y enérgico; recomendado usar Mano Derecha/Izq.'
    if 'raining' in nl:
        return 'sans.gif', '#38bdf8', 'Jazz relajado estilo lo-fi; perfecto para practicar control de tempo.'
    if 'cyber' in nl:
        return 'deltarune_plus.png', '#06b6d4', 'Arreglo electrónico vibrante de Cyber Field con varias capas.'
    if 'walking' in nl:
        return 'sans.gif', '#38bdf8', 'Melodía serena con mano izquierda estable y frases claras.'
    if 'that day' in nl:
        return 'sans.gif', '#60a5fa', 'Tema nostálgico con cambios suaves entre mano izquierda y derecha.'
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
    if 'violet' in nl:
        return 'deltarune_plus.png', '#8b5cf6', 'Tema táctico rítmico con patrones repetitivos para mano izquierda.'
    if 'running' in nl:
        return 'deltarune_plus.png', '#06b6d4', 'Melodía dinámica y constante con movimiento ágil en ambas manos.'
    if any(k in nl for k in ('world revolving', 'circus')):
        return 'Spamton_NEO_battle_idle.gif', '#a855f7', 'Tema caótico de Jevil en compás rápido; un reto divertido.'
    if any(k in nl for k in ('lancer', 'susie', 'rude buster', 'chaos king', 'chase', 'rouxls', 'checker')):
        return 'undyne.gif', '#ef4444', 'Tema de combate/personaje del Capítulo 1 con ritmo marcado.'
    if any(k in nl for k in ('don\'t forget', 'friendship', 'april', 'hip shop', 'lantern')):
        return 'asgore.png', '#f59e0b', 'Pieza melódica corta o moderada del Capítulo 1, muy disfrutable al piano.'
    if carpeta_id == 'completas':
        return 'completas_gold.png', '#fbbf24', 'Arreglo completo para piano en 61 teclas.'
    if carpeta_id == 'nuevos_deltarune':
        return 'deltarune_plus.png', '#ec4899', 'Tema de Deltarune (Cap. 2–5) listo para practicar.'
    if carpeta_id == 'capitulo_1':
        return 'deltarune_ch1.png', '#38bdf8', 'Tema clásico de Deltarune Capítulo 1, ideal para melodía y bajos.'
    return 'deltarune_ch1.png', '#38bdf8', 'Archivo MIDI listo para practicar en 61 teclas.'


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
#pc_mode_pill {
    background-color: #111827;
    border: 1px solid #334155;
    border-radius: 999px;
    padding: 4px 11px;
    color: #94a3b8;
    font-weight: 700;
}
#pc_mode_pill:hover {
    border-color: #38bdf8;
    color: #f8fafc;
}
#pc_mode_pill:checked {
    background-color: #1e293b;
    border-color: #fbbf24;
    color: #fde68a;
}
#pc_mode_pill.midi-ok {
    border-color: #10b981;
    color: #6ee7b7;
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
paned > separator {
    background-color: #1e293b;
    min-width: 5px;
    min-height: 5px;
}
paned > separator:hover, paned > separator:active {
    background-color: #38bdf8;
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
#cat_pill {
    background-color: #0f172a;
    color: #cbd5e1;
    border: 1px solid #1e293b;
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
}
#cat_pill:hover {
    background-color: #162238;
    border-color: #38bdf8;
    color: #f8fafc;
}
#cat_pill:checked {
    background-color: #152b47;
    border-color: #38bdf8;
    color: #38bdf8;
}
#sec_toggle_btn {
    background-color: #0b1220;
    color: #e2e8f0;
    border: 1px solid #1e293b;
    border-radius: 9px;
    padding: 7px 12px;
}
#sec_toggle_btn:hover {
    background-color: #132036;
    border-color: #38bdf8;
}
#fav_btn {
    background-color: #111827;
    color: #94a3b8;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 5px 10px;
    font-size: 14px;
}
#fav_btn:hover {
    border-color: #fbbf24;
    color: #fde68a;
}
#fav_btn.is-fav {
    background-color: #29200e;
    border-color: #fbbf24;
    color: #fbbf24;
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
/* Panel lateral deslizable de Ajustes */
#settings_drawer {
    background-color: #0b111e;
    border-left: 1px solid #1e293b;
}
#drawer_header {
    background-color: #0f172a;
    border-bottom: 1px solid #1e293b;
    padding: 10px 14px;
}
#drawer_title {
    color: #f8fafc;
    font-size: 14px;
    font-weight: 700;
}
#drawer_close_btn {
    background-color: transparent;
    color: #94a3b8;
    border: none;
    border-radius: 6px;
    padding: 2px 8px;
    font-weight: 700;
}
#drawer_close_btn:hover {
    background-color: #1e293b;
    color: #f8fafc;
}
#drawer_tabs {
    background-color: #080d18;
    border-bottom: 1px solid #1e293b;
    padding: 6px 10px;
}
#drawer_tabs button {
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 600;
}
#drawer_tabs button:hover {
    background-color: #131d31;
    color: #e2e8f0;
}
#drawer_tabs button:checked {
    background-color: #152b47;
    color: #38bdf8;
    border-color: #38bdf8;
}
#drawer_section {
    background-color: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 10px;
    padding: 11px 12px;
}
#drawer_sec_lbl {
    color: #38bdf8;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.5px;
}
#drawer_badge {
    background-color: #12233b;
    color: #7dd3fc;
    border: 1px solid #1e3a5f;
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 11px;
    font-weight: 600;
}
combobox button.combo {
    background-color: #161e2e;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 4px 8px;
}
combobox button.combo:hover {
    border-color: #38bdf8;
}
""".encode('utf-8')


class PianoPracticaApp(Gtk.Window):
    def __init__(self):
        super().__init__(title='Piano Neón · Practicador MIDI')
        self.set_default_size(1280, 780)
        self.connect('destroy', self.al_cerrar)
        self.connect('key-press-event', self.on_key_press)
        self.connect('key-release-event', self.on_key_release)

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
        self.pc_synth = crear_sintetizador_pc()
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
        self.settings = SettingsStore()
        self.theme_id: str = str(self.settings.get('theme_id', 'eclipse'))
        if self.theme_id not in THEMES:
            self.theme_id = 'eclipse'
        self.show_concert_hud: bool = bool(self.settings.get('show_concert_hud', True))
        self.show_staff: bool = bool(self.settings.get('show_staff', True))
        self.staff_style: str = str(self.settings.get('staff_style', 'parchment'))
        if self.staff_style not in ('parchment', 'dark'):
            self.staff_style = 'parchment'
        self.roll_opacity: float = float(self.settings.get('roll_opacity', 1.0))
        self.roll_lookahead: float = max(1.5, min(5.0, float(self.settings.get('roll_lookahead', 3.0))))
        self.auto_fit_range: bool = bool(self.settings.get('auto_fit_range', False))
        self.vertical_mode: bool = bool(self.settings.get('vertical_mode', False))
        self.stream_clean_mode: bool = False
        self._is_portrait_win: bool = False
        self._syncing_zoom_ui: bool = False
        self.spanish_names = bool(self.settings.get('spanish_names', False))
        saved_spd = max(25, min(120, int(self.settings.get('speed_pct', 100))))
        self.speed = saved_spd / 100.0
        self._bg_cache: Optional[cairo.ImageSurface] = None
        self._bg_cache_key: Tuple[str, int, int] = ('', 0, 0)
        self._kb_cache: Optional[cairo.ImageSurface] = None
        self._kb_cache_key: Tuple = ()
        self._note_starts: List[float] = []
        self._max_note_dur: float = 1.0
        self.piano_ratio: float = max(0.13, min(0.45, float(self.settings.get('piano_ratio', 0.21))))
        self.staff_ratio: float = max(0.16, min(0.55, float(self.settings.get('staff_ratio', 0.34))))
        self.lib_preview_width: int = max(260, min(640, int(self.settings.get('lib_preview_width', 380))))
        self._canvas_hover_split: Optional[str] = None
        self._canvas_drag_split: Optional[str] = None
        self._last_layout: Tuple[int, int, int] = (240, 140, 200)
        self._lib_paned_init: bool = False
        self._lib_paned_syncing: bool = False
        self._lib_save_timer_id: int = 0
        self.pc_keyboard_mode: bool = False
        self.pc_octave_shift: int = 0
        self._qwerty_held: Dict[int, int] = {}
        self._mouse_note: Optional[int] = None
        self._key_press_anim: Dict[int, float] = {}
        self._key_press_color: Dict[int, Tuple[float, float, float]] = {}
        self._anim_clock: float = 0.0
        self._viz_bars: List[float] = [0.0] * 16
        self._timeline_hover_x: Optional[float] = None
        self.progress = ProgressStore()
        self.session_bar_errors: Dict[int, int] = {}
        self._library_dirty: bool = False
        self._lib_diff_filter: str = 'all'
        self._lib_category: str = str(self.settings.get('lib_category', 'all'))
        self._lib_sort: str = str(self.settings.get('lib_sort', 'default'))
        raw_favs = self.settings.get('favorite_songs', [])
        self._favorites: Set[str] = set(raw_favs) if isinstance(raw_favs, list) else set()
        self._lib_expanded: Set[str] = {'undertale', 'cristiana', 'nuevos_deltarune', 'completas'}
        self._cat_btns: Dict[str, Gtk.RadioButton] = {}
        self.ghost_hand: bool = bool(self.settings.get('ghost_hand', True))
        self.auto_ramp: bool = bool(self.settings.get('auto_ramp', False))
        self.metronome_enabled: bool = bool(self.settings.get('metronome_enabled', False))
        self.sustain_down: bool = False
        self.sustained_notes: Set[int] = set()
        self.show_shortcuts_overlay: bool = False
        self.countin_remaining: float = 0.0
        self.countin_beat_dur: float = 0.5
        self.countin_total_beats: int = 4
        self.countin_last_beat: int = -1
        self._last_metro_beat: int = -1
        self.timing_feedback: Optional[Tuple[str, Tuple[float, float, float], float]] = None
        self.toast_msg: Optional[Tuple[str, Tuple[float, float, float], float]] = None
        self.is_new_record: bool = False
        self._ghost_note_timers: Dict[int, float] = {}

        # Audio avanzado (SoundFont .sf2, volumen y reverb)
        self.sf2_path: str = str(self.settings.get('sf2_path', ''))
        self.audio_volume: int = max(0, min(150, int(self.settings.get('audio_volume', 100))))
        self.reverb_pct: int = max(0, min(100, int(self.settings.get('reverb_pct', 28))))
        self.pc_synth.set_volume(self.audio_volume / 100.0)
        self.pc_synth.set_reverb(self.reverb_pct / 100.0)
        if self.sf2_path and self.sf2_path != '__none__':
            p_sf2 = Path(self.sf2_path)
            if p_sf2.is_file():
                self.pc_synth.load_soundfont(p_sf2)
            else:
                self.sf2_path = ''
        if self.sf2_path == '':
            sf2s = listar_soundfonts()
            if sf2s and self.pc_synth.load_soundfont(sf2s[0]):
                self.sf2_path = str(sf2s[0])

        # Cachés anti-microcortes y sondeo MIDI en hilo secundario
        self._last_info_markup: str = ''
        self._last_tl_draw_t: float = -1.0
        self._text_ext_cache: Dict[Tuple[str, int], Tuple[float, float]] = {}
        self._syncing_sf2_combo: bool = False
        self._sf2_combo_paths: List[str] = []
        self._midi_poll_stop = threading.Event()
        self._midi_poll_pending: bool = False

        self._construir_ui()
        self.refrescar_midi()
        self._cargar_inicial()

        self._midi_poll_thread = threading.Thread(target=self._midi_hotplug_loop, daemon=True)
        self._midi_poll_thread.start()

        self.last_tick = GLib.get_monotonic_time()
        GLib.timeout_add(16, self.on_frame)

    def _construir_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        topbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        topbar.set_name('topbar')
        self.topbar = topbar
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

        # Botón para abrir/cerrar el Panel Lateral de Ajustes (3 pestañas + lector .sf2)
        self.btn_opts = Gtk.ToggleButton(label='⚙ Ajustes')
        self.btn_opts.set_name('seg_btn')
        self.btn_opts.set_tooltip_text('Abrir o cerrar el panel lateral de ajustes')
        self.btn_opts.connect('toggled', self.on_toggle_settings_drawer)
        topbar.pack_start(self.btn_opts, False, False, 0)

        btn_help = Gtk.Button(label='?')
        btn_help.set_tooltip_text('Ver atajos de teclado (? o F1)')
        btn_help.connect('clicked', lambda *_: self._toggle_shortcuts_overlay())
        topbar.pack_start(btn_help, False, False, 0)

        self.btn_pc_mode = Gtk.ToggleButton(label='💻 Modo PC')
        self.btn_pc_mode.set_name('pc_mode_pill')
        self.btn_pc_mode.set_tooltip_text('Activa el teclado QWERTY de 2 octavas (atajo: K · Octava: [ / ]) y glissando con ratón')
        self.btn_pc_mode.connect('toggled', self.on_pc_mode_toggled)
        topbar.pack_start(self.btn_pc_mode, False, False, 2)

        self.info_lbl = Gtk.Label()
        self.info_lbl.set_halign(Gtk.Align.END)
        topbar.pack_end(self.info_lbl, True, True, 6)

        # Cuerpo principal: Stack (Piano / Biblioteca) + Panel lateral deslizable de Ajustes
        main_body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        root.pack_start(main_body, True, True, 0)

        # Stack principal: Vista Piano Neón vs Biblioteca Visual con Preview
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(220)
        main_body.pack_start(self.stack, True, True, 0)

        self.settings_revealer = self._construir_drawer_ajustes()
        main_body.pack_end(self.settings_revealer, False, False, 0)

        piano_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.timeline = Gtk.DrawingArea()
        self.timeline.set_size_request(-1, 38)
        self.timeline.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.timeline.set_tooltip_text(
            'Clic/arrastrar: mover posición · Shift+arrastrar o clic derecho: crear bucle [A–B] · Arrastra manijas A/B'
        )
        self.timeline.connect('draw', self.on_draw_timeline)
        self.timeline.connect('button-press-event', self.on_timeline_press)
        self.timeline.connect('motion-notify-event', self.on_timeline_motion)
        self.timeline.connect('button-release-event', self.on_timeline_release)
        self.timeline.connect('leave-notify-event', self.on_timeline_leave)
        piano_page.pack_start(self.timeline, False, False, 0)

        self.canvas = Gtk.DrawingArea()
        self.canvas.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.SCROLL_MASK
        )
        self.canvas.connect('draw', self.on_draw)
        self.canvas.connect('scroll-event', self.on_canvas_scroll)
        self.canvas.connect('button-press-event', self.on_canvas_press)
        self.canvas.connect('motion-notify-event', self.on_canvas_motion)
        self.canvas.connect('button-release-event', self.on_canvas_release)
        self.canvas.connect('leave-notify-event', self.on_canvas_leave)
        piano_page.pack_start(self.canvas, True, True, 0)

        self.stack.add_named(piano_page, 'piano')

        # Vista Biblioteca redimensionable (Gtk.Paned): Tarjetas | Preview completo del MIDI
        self.lib_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.lib_paned.set_name('library_view')
        self.lib_paned.set_wide_handle(True)
        self.lib_paned.connect('size-allocate', self._on_lib_paned_allocate)
        self.lib_paned.connect('notify::position', self._on_lib_paned_pos_changed)

        lib_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        filter_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        filter_bar.set_margin_top(12)
        filter_bar.set_margin_bottom(4)
        filter_bar.set_margin_start(20)
        filter_bar.set_margin_end(16)
        self.lib_search = Gtk.SearchEntry()
        self.lib_search.set_placeholder_text('🔍 Buscar por título, zona o juego... (atajo: /)')
        self.lib_search.connect('search-changed', lambda *_: self._poblar_biblioteca())
        filter_bar.pack_start(self.lib_search, True, True, 0)

        self.cmb_lib_sort = Gtk.ComboBoxText()
        for sid, slbl in (
            ('default', 'Orden: # / A–Z'),
            ('duration', 'Orden: Duración'),
            ('difficulty', 'Orden: Dificultad'),
            ('record', 'Orden: Récord'),
        ):
            self.cmb_lib_sort.append(sid, slbl)
        self.cmb_lib_sort.set_active_id(self._lib_sort)
        self.cmb_lib_sort.connect('changed', self._on_lib_sort_changed)
        filter_bar.pack_start(self.cmb_lib_sort, False, False, 0)

        diff_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        diff_box.set_name('seg_box')
        prev_d = None
        for did, dlabel in (('all', 'Todas'), ('Fácil', 'Fácil'), ('Media', 'Media'), ('Alta', 'Alta'), ('Experto', 'Experto')):
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_d, dlabel)
            rb.set_mode(False)
            rb.set_name('seg_btn')
            if prev_d is None:
                prev_d = rb
                rb.set_active(True)
            rb.connect('toggled', self._on_lib_diff_toggled, did)
            diff_box.pack_start(rb, False, False, 0)
        filter_bar.pack_end(diff_box, False, False, 0)
        lib_left.pack_start(filter_bar, False, False, 0)

        # Barra horizontal de categorías (chips con contador en vivo)
        cat_scroll = Gtk.ScrolledWindow()
        cat_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.cat_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.cat_bar.set_margin_top(4)
        self.cat_bar.set_margin_bottom(6)
        self.cat_bar.set_margin_start(20)
        self.cat_bar.set_margin_end(16)
        prev_cat = None
        self._cat_btns = {}
        for cid, clbl in self._categorias_biblioteca():
            rb = Gtk.RadioButton.new_with_label_from_widget(prev_cat, clbl)
            rb.set_mode(False)
            rb.set_name('cat_pill')
            if prev_cat is None:
                prev_cat = rb
            if cid == self._lib_category:
                rb.set_active(True)
            rb.connect('toggled', self._on_lib_cat_toggled, cid)
            self.cat_bar.pack_start(rb, False, False, 0)
            self._cat_btns[cid] = rb
        cat_scroll.add(self.cat_bar)
        lib_left.pack_start(cat_scroll, False, False, 0)

        lib_scroll = Gtk.ScrolledWindow()
        lib_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.lib_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.lib_box.set_margin_top(8)
        self.lib_box.set_margin_bottom(24)
        self.lib_box.set_margin_start(20)
        self.lib_box.set_margin_end(16)
        lib_scroll.add(self.lib_box)
        lib_left.pack_start(lib_scroll, True, True, 0)
        lib_left.set_size_request(320, -1)
        self.lib_paned.pack1(lib_left, True, False)

        # Panel lateral de Previsualización de MIDI
        preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        preview_box.set_name('preview_panel')
        preview_box.set_size_request(260, -1)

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

        btn_prev_demo = Gtk.Button(label='🔊 Demo')
        btn_prev_demo.set_tooltip_text('Cargar y escuchar en Modo Demo')
        btn_prev_demo.connect('clicked', self._escuchar_desde_preview)
        prev_actions.pack_start(btn_prev_demo, False, False, 0)

        self.btn_prev_fav = Gtk.Button(label='☆')
        self.btn_prev_fav.set_name('fav_btn')
        self.btn_prev_fav.set_tooltip_text('Agregar o quitar de Favoritas')
        self.btn_prev_fav.connect('clicked', self._toggle_preview_favorite)
        prev_actions.pack_start(self.btn_prev_fav, False, False, 0)
        preview_box.pack_end(prev_actions, False, False, 0)

        self.lib_paned.pack2(preview_box, False, False)
        self.stack.add_named(self.lib_paned, 'biblioteca')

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

    def _definicion_secciones(self) -> List[Tuple[str, str, Path, str]]:
        """Devuelve [(cat_id, titulo, carpeta, color_acento), ...]."""
        return [
            ('undertale_yellow', '🌻 Undertale Yellow', CANCIONES_DIR / 'undertale_yellow', '#facc15'),
            ('undertale', '💀 Undertale', CANCIONES_DIR / 'undertale', '#ef4444'),
            ('capitulo_1', '📖 Deltarune · Capítulo 1', CANCIONES_DIR / 'capitulo_1', '#38bdf8'),
            ('nuevos_deltarune', '✨ Deltarune · Cap. 2–5 / Nuevos', CANCIONES_DIR / 'nuevos_deltarune', '#ec4899'),
            ('completas', '★ Arreglos Completos', CANCIONES_DIR / 'completas', '#fbbf24'),
            ('cristiana', '✝ Música Cristiana', CANCIONES_DIR / 'cristiana', '#fbbf24'),
        ]

    def _categorias_biblioteca(self) -> List[Tuple[str, str]]:
        cats = [('all', '🌐 Todas'), ('fav', '⭐ Favoritas')]
        for cid, titulo, carpeta, _ in self._definicion_secciones():
            if carpeta.is_dir():
                cats.append((cid, titulo))
        return cats

    def _actualizar_etiquetas_categorias(self):
        if not self._cat_btns:
            return
        total = 0
        counts: Dict[str, int] = {}
        all_names: Set[str] = set()
        for cid, _, carpeta, _ in self._definicion_secciones():
            cnt = 0
            if carpeta.is_dir():
                for p in carpeta.glob('*.mid'):
                    cnt += 1
                    all_names.add(p.name)
            counts[cid] = cnt
            total += cnt
        counts['all'] = total
        counts['fav'] = sum(1 for fn in self._favorites if fn in all_names)
        labels = {
            'all': '🌐 Todas',
            'fav': '⭐ Favoritas',
            'undertale_yellow': '🌻 UTY',
            'undertale': '💀 Undertale',
            'capitulo_1': '📖 Deltarune Ch.1',
            'nuevos_deltarune': '✨ Deltarune +',
            'completas': '★ Completas',
            'cristiana': '✝ Cristiana',
        }
        for cid, btn in self._cat_btns.items():
            base = labels.get(cid, cid)
            btn.set_label(f'{base} ({counts.get(cid, 0)})')

    def _carpeta_id_de_path(self, path: Path) -> str:
        parent_name = path.parent.name
        if parent_name in ('undertale_yellow', 'undertale', 'capitulo_1', 'nuevos_deltarune', 'completas', 'cristiana'):
            return parent_name
        return ''

    def _ordenar_archivos(self, archivos: List[Path]) -> List[Path]:
        diff_rank = {'Fácil': 0, 'Media': 1, 'Alta': 2, 'Experto': 3}
        if self._lib_sort == 'duration':
            return sorted(archivos, key=lambda p: (self._obtener_midi_cacheado(str(p)).duration, p.name.lower()))
        if self._lib_sort == 'difficulty':
            return sorted(
                archivos,
                key=lambda p: (diff_rank.get(self._obtener_midi_cacheado(str(p)).difficulty, 9), p.name.lower()),
            )
        if self._lib_sort == 'record':
            return sorted(
                archivos,
                key=lambda p: (-float((self.progress.obtener_mejor(p.name) or {}).get('best_pct', -1.0)), p.name.lower()),
            )
        return sorted(archivos, key=lambda p: p.name.lower())

    def _agregar_bloque_colapsable(
        self,
        group_key: str,
        titulo: str,
        accent: str,
        archivos: List[Path],
        carpeta_id: str,
        expanded: bool,
        parse_cards: bool = True,
    ):
        arrow = '▾' if expanded else '▸'
        btn_hdr = Gtk.Button()
        btn_hdr.set_name('sec_toggle_btn')
        btn_hdr.connect('clicked', self._on_toggle_section, group_key)
        hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_h = Gtk.Label(xalign=0)
        lbl_h.set_markup(
            f'<span foreground="{accent}" size="11800" weight="bold">{arrow}  {GLib.markup_escape_text(titulo)}</span>'
        )
        hdr_row.pack_start(lbl_h, True, True, 0)
        lbl_cnt = Gtk.Label(xalign=1)
        lbl_cnt.set_markup(f'<span foreground="#94a3b8" size="9600" weight="bold">{len(archivos)} temas</span>')
        hdr_row.pack_end(lbl_cnt, False, False, 0)
        btn_hdr.add(hdr_row)
        self.lib_box.pack_start(btn_hdr, False, False, 0)

        if not expanded:
            return

        flow = Gtk.FlowBox()
        flow.set_valign(Gtk.Align.START)
        flow.set_max_children_per_line(3)
        flow.set_min_children_per_line(1)
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_column_spacing(10)
        flow.set_row_spacing(10)

        for p in archivos:
            btn = self._crear_tarjeta_cancion(p, carpeta_id=carpeta_id, parse_meta=parse_cards)
            rp = str(p)
            self._card_buttons[rp] = btn
            if btn.get_name() == 'song_card_active':
                self._active_card_path = rp
            flow.add(btn)

        self.lib_box.pack_start(flow, False, False, 0)

    def _poblar_biblioteca(self):
        for child in self.lib_box.get_children():
            self.lib_box.remove(child)
        self._card_buttons.clear()
        self._active_card_path = None
        self._actualizar_etiquetas_categorias()

        query = self.lib_search.get_text().strip().lower() if hasattr(self, 'lib_search') else ''
        filtering = bool(query) or (self._lib_diff_filter != 'all')
        total_mostradas = 0

        # Recolectar archivos por categoría
        secciones = self._definicion_secciones()
        if self._lib_category == 'fav':
            fav_items: List[Tuple[Path, str]] = []
            for cid, _, carpeta, _ in secciones:
                if not carpeta.is_dir():
                    continue
                for p_cand in sorted(carpeta.glob('*.mid')):
                    if p_cand.name not in self._favorites:
                        continue
                    if query:
                        _, _, desc_c = metadata_cancion(p_cand.name, cid)
                        if query not in f'{p_cand.stem.replace("_", " ")} {desc_c}'.lower():
                            continue
                    if self._lib_diff_filter != 'all' and self._obtener_midi_cacheado(str(p_cand)).difficulty != self._lib_diff_filter:
                        continue
                    fav_items.append((p_cand, cid))
            total_mostradas = len(fav_items)
            if fav_items:
                ordered_paths = self._ordenar_archivos([x[0] for x in fav_items])
                cid_map = {x[0]: x[1] for x in fav_items}
                self._agregar_bloque_colapsable(
                    '__fav__', '⭐ Favoritas', '#fbbf24', ordered_paths, '', expanded=True
                )
        else:
            for cid, titulo_sec, carpeta, sec_accent in secciones:
                if self._lib_category != 'all' and cid != self._lib_category:
                    continue
                if not carpeta.is_dir():
                    continue
                archivos_raw = sorted(carpeta.glob('*.mid'))
                archivos: List[Path] = []
                for p_cand in archivos_raw:
                    if query:
                        _, _, desc_c = metadata_cancion(p_cand.name, cid)
                        hay = f'{p_cand.stem.replace("_", " ")} {desc_c} {titulo_sec}'.lower()
                        if query not in hay:
                            continue
                    if self._lib_diff_filter != 'all':
                        if self._obtener_midi_cacheado(str(p_cand)).difficulty != self._lib_diff_filter:
                            continue
                    archivos.append(p_cand)
                if not archivos:
                    continue
                total_mostradas += len(archivos)

                # Sub-zonas inteligentes para Undertale Yellow (135 temas -> bloques cómodos de 11–20)
                if cid == 'undertale_yellow' and self._lib_sort == 'default' and (self._lib_category == 'undertale_yellow' or filtering):
                    zonas: Dict[str, Tuple[str, str, List[Path]]] = {}
                    for p in archivos:
                        tnum = _uty_track_num(p.name) or 1
                        zid, ztitle, _, zcol = _uty_zone_info(tnum)
                        if zid not in zonas:
                            zonas[zid] = (ztitle, zcol, [])
                        zonas[zid][2].append(p)
                    for zid, (ztitle, zcol, zfiles) in zonas.items():
                        exp = filtering or (zid in self._lib_expanded) or (len(zonas) <= 2)
                        self._agregar_bloque_colapsable(zid, f'🌻 {ztitle}', zcol, zfiles, cid, expanded=exp)
                else:
                    if self._lib_sort != 'default' and not filtering and self._lib_category == 'all' and cid == 'undertale_yellow':
                        exp = cid in self._lib_expanded
                    else:
                        exp = filtering or (self._lib_category == cid) or (cid in self._lib_expanded)
                    ord_files = self._ordenar_archivos(archivos) if (exp or self._lib_sort != 'default') else archivos
                    self._agregar_bloque_colapsable(cid, titulo_sec, sec_accent, ord_files, cid, expanded=exp)

        if total_mostradas == 0:
            msg = 'Aún no tienes canciones en Favoritas. Pulsa ☆ en la vista previa.' if self._lib_category == 'fav' and not filtering else 'Sin canciones que coincidan con el filtro actual.'
            lbl_empty = Gtk.Label(xalign=0.5)
            lbl_empty.set_margin_top(36)
            lbl_empty.set_markup(f'<span foreground="#94a3b8" size="12000">{GLib.markup_escape_text(msg)}</span>')
            self.lib_box.pack_start(lbl_empty, False, False, 0)

        self.lib_box.show_all()

    def _on_toggle_section(self, _btn, group_key: str):
        if group_key in self._lib_expanded:
            self._lib_expanded.discard(group_key)
        else:
            self._lib_expanded.add(group_key)
        self._poblar_biblioteca()

    def _on_lib_cat_toggled(self, btn, cat_id: str):
        if not btn.get_active():
            return
        self._lib_category = cat_id
        if cat_id == 'undertale_yellow':
            self._lib_expanded.add('uty_intro')
            self._lib_expanded.add('uty_dark_ruins')
        self.settings.update(lib_category=cat_id)
        self._poblar_biblioteca()

    def _on_lib_sort_changed(self, combo):
        sid = combo.get_active_id() or 'default'
        if sid == self._lib_sort:
            return
        self._lib_sort = sid
        self.settings.update(lib_sort=sid)
        self._poblar_biblioteca()

    def _on_lib_diff_toggled(self, btn, diff_id: str):
        if not btn.get_active():
            return
        self._lib_diff_filter = diff_id
        self._poblar_biblioteca()

    def _toggle_preview_favorite(self, _btn=None):
        if not self.preview_song_path:
            return
        fname = Path(self.preview_song_path).name
        if fname in self._favorites:
            self._favorites.discard(fname)
            self._show_toast('☆ Quitada de Favoritas', (0.75, 0.82, 0.92))
        else:
            self._favorites.add(fname)
            self._show_toast('⭐ Agregada a Favoritas', (0.98, 0.80, 0.24))
        self.settings.update(favorite_songs=sorted(self._favorites))
        self._sync_fav_btn()
        self._poblar_biblioteca()

    def _sync_fav_btn(self):
        if not hasattr(self, 'btn_prev_fav'):
            return
        fname = Path(self.preview_song_path).name if self.preview_song_path else ''
        is_fav = fname in self._favorites
        ctx = self.btn_prev_fav.get_style_context()
        if is_fav:
            self.btn_prev_fav.set_label('★')
            ctx.add_class('is-fav')
        else:
            self.btn_prev_fav.set_label('☆')
            ctx.remove_class('is-fav')

    def _toggle_shortcuts_overlay(self):
        self.show_shortcuts_overlay = not self.show_shortcuts_overlay
        self.canvas.queue_draw()

    def _crear_tarjeta_cancion(self, path: Path, carpeta_id: str = '', parse_meta: bool = True) -> Gtk.Button:
        btn = Gtk.Button()
        es_sel = (self.preview_song_path == str(path)) or (not self.preview_song_path and self.current_song_path == str(path))
        btn.set_name('song_card_active' if es_sel else 'song_card')
        btn.set_size_request(255, 96)
        btn.connect('clicked', lambda *_, rp=str(path): self._mostrar_preview(rp))

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn.add(row)

        cid = carpeta_id or self._carpeta_id_de_path(path)
        img_name, accent, desc = metadata_cancion(path.name, cid)
        pb = self._cargar_portada_pixbuf(img_name, 62)
        if pb is not None:
            img = Gtk.Image.new_from_pixbuf(pb)
            img.set_size_request(62, 62)
            row.pack_start(img, False, False, 0)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        info.set_valign(Gtk.Align.CENTER)
        titulo = path.stem.replace('_', ' ')
        fav_prefix = '★ ' if path.name in self._favorites else ''
        lbl_t = Gtk.Label(xalign=0)
        lbl_t.set_line_wrap(True)
        lbl_t.set_max_width_chars(21)
        lbl_t.set_markup(
            f'<span foreground="#f8fafc" weight="bold" size="10200">{GLib.markup_escape_text(fav_prefix + titulo)}</span>'
        )
        info.pack_start(lbl_t, False, False, 0)

        lbl_d = Gtk.Label(xalign=0)
        lbl_d.set_line_wrap(True)
        lbl_d.set_max_width_chars(24)
        lbl_d.set_markup(f'<span foreground="#94a3b8" size="8500">{GLib.markup_escape_text(desc[:56])}</span>')
        info.pack_start(lbl_d, False, False, 0)

        lbl_s = Gtk.Label(xalign=0)
        rec = self.progress.obtener_mejor(path.name)
        rec_txt = f' · 🏆 {rec["best_pct"]:.0f}%' if rec else ''
        if parse_meta or (str(path) in self._song_meta_cache):
            midi_obj = self._obtener_midi_cacheado(str(path))
            mins = int(midi_obj.duration // 60)
            secs = int(midi_obj.duration % 60)
            stats_txt = f'{mins}:{secs:02d} · {midi_obj.total_measures} comp. · {midi_obj.difficulty}{rec_txt}'
        else:
            stats_txt = f'MIDI listo{rec_txt}'
        lbl_s.set_markup(
            f'<span foreground="{accent}" size="8800" weight="bold">{GLib.markup_escape_text(stats_txt)}</span>'
        )
        info.pack_start(lbl_s, False, False, 0)

        row.pack_start(info, True, True, 0)
        return btn

    def _mostrar_preview(self, ruta: str):
        self.preview_song_path = ruta
        self.preview_song = self._obtener_midi_cacheado(ruta)
        p = Path(ruta)
        cid = self._carpeta_id_de_path(p)
        img_name, accent, desc = metadata_cancion(p.name, cid)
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
        rec = self.progress.obtener_mejor(p.name)
        rec_line = (
            f'\n<span foreground="#34d399" size="9500" weight="bold">'
            f'🏆 Récord: {rec["best_pct"]:.1f}%  ·  Racha: {rec["best_streak"]}  ·  Vel: {rec["best_speed"]}%</span>'
            if rec else ''
        )
        self.prev_stats.set_markup(
            f'<span foreground="{accent}" size="10000" weight="bold">'
            f'⏱ {mins}:{secs:02d}  ·  ♩ {c.bpm:.0f} BPM  ·  {compas_txt}{key_txt}\n'
            f'{c.total_measures} compases  ·  Nivel: {GLib.markup_escape_text(c.difficulty)}\n'
            f'🔴 MI: {mi} notas   ·   🔵 MD: {md} notas</span>{rec_line}{oor_txt}'
        )

        self._sync_fav_btn()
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

    def _crear_seccion_drawer(self, titulo: str) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.set_name('drawer_section')
        lbl = Gtk.Label(label=titulo.upper())
        lbl.set_name('drawer_sec_lbl')
        lbl.set_halign(Gtk.Align.START)
        card.pack_start(lbl, False, False, 0)
        return card

    def _construir_drawer_ajustes(self) -> Gtk.Revealer:
        rev = Gtk.Revealer()
        rev.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        rev.set_transition_duration(200)
        rev.set_reveal_child(False)

        drawer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        drawer.set_name('settings_drawer')
        drawer.set_size_request(356, -1)

        # Cabecera del panel lateral
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr.set_name('drawer_header')
        lbl_t = Gtk.Label(label='⚙ Ajustes')
        lbl_t.set_name('drawer_title')
        lbl_t.set_halign(Gtk.Align.START)
        hdr.pack_start(lbl_t, True, True, 0)
        btn_close = Gtk.Button(label='✕')
        btn_close.set_name('drawer_close_btn')
        btn_close.set_tooltip_text('Cerrar panel de ajustes (Esc)')
        btn_close.connect('clicked', lambda *_: self.btn_opts.set_active(False))
        hdr.pack_end(btn_close, False, False, 0)
        drawer.pack_start(hdr, False, False, 0)

        # Stack de 3 pestañas: Audio, Visual, Práctica
        self.settings_stack = Gtk.Stack()
        self.settings_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.settings_stack.set_transition_duration(160)

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.settings_stack)
        switcher.set_name('drawer_tabs')
        switcher.set_homogeneous(True)
        drawer.pack_start(switcher, False, False, 0)
        drawer.pack_start(self.settings_stack, True, True, 0)

        def wrap_scroll(content_box: Gtk.Box) -> Gtk.ScrolledWindow:
            content_box.set_margin_top(12)
            content_box.set_margin_bottom(14)
            content_box.set_margin_start(12)
            content_box.set_margin_end(12)
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.add(content_box)
            return sc

        # ── PESTAÑA 1: AUDIO Y MIDI ──
        tab_audio = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        sec_motor = self._crear_seccion_drawer('Motor de audio PC')
        self.lbl_audio_engine = Gtk.Label(label=f'⚡ {self.pc_synth.backend_name}')
        self.lbl_audio_engine.set_name('drawer_badge')
        self.lbl_audio_engine.set_halign(Gtk.Align.FILL)
        self.lbl_audio_engine.set_xalign(0.0)
        self.lbl_audio_engine.set_ellipsize(3)
        sec_motor.pack_start(self.lbl_audio_engine, False, False, 0)

        self.chk_pc_audio = Gtk.CheckButton(label='🔊 Reproducir audio por altavoces del PC')
        self.chk_pc_audio.set_tooltip_text(f'Motor activo: {self.pc_synth.backend_name}')
        self.chk_pc_audio.connect('toggled', self.on_pc_audio_toggled)
        sec_motor.pack_start(self.chk_pc_audio, False, False, 0)

        # Selector SoundFont (.sf2)
        lbl_sf2 = Gtk.Label(label='Instrumento SoundFont (.sf2):')
        lbl_sf2.set_halign(Gtk.Align.START)
        sec_motor.pack_start(lbl_sf2, False, False, 0)

        self.cmb_sf2 = Gtk.ComboBoxText()
        self.cmb_sf2.connect('changed', self.on_sf2_combo_changed)
        sec_motor.pack_start(self.cmb_sf2, False, False, 0)

        row_sf2_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_imp_sf2 = Gtk.Button(label='📂 Importar .sf2')
        btn_imp_sf2.set_tooltip_text('Cargar un archivo SoundFont (.sf2) de piano realista desde tu PC')
        btn_imp_sf2.connect('clicked', self.on_import_sf2)
        row_sf2_btns.pack_start(btn_imp_sf2, True, True, 0)
        btn_ref_sf2 = Gtk.Button(label='↻')
        btn_ref_sf2.set_tooltip_text('Volver a buscar archivos .sf2 en soundfonts/ y el sistema')
        btn_ref_sf2.connect('clicked', lambda *_: self._refrescar_lista_sf2())
        row_sf2_btns.pack_start(btn_ref_sf2, False, False, 0)
        sec_motor.pack_start(row_sf2_btns, False, False, 0)

        # Volumen maestro
        row_vol = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_vol.pack_start(Gtk.Label(label='Volumen:'), False, False, 0)
        self.scale_volume = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 5)
        self.scale_volume.set_value(self.audio_volume)
        self.scale_volume.set_digits(0)
        self.scale_volume.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_volume.connect('value-changed', self.on_volume_changed)
        row_vol.pack_start(self.scale_volume, True, True, 0)
        sec_motor.pack_start(row_vol, False, False, 0)

        # Reverb de sala
        row_rev = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_rev.pack_start(Gtk.Label(label='Reverb:'), False, False, 0)
        self.scale_reverb = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 2)
        self.scale_reverb.set_value(self.reverb_pct)
        self.scale_reverb.set_digits(0)
        self.scale_reverb.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_reverb.connect('value-changed', self.on_reverb_changed)
        row_rev.pack_start(self.scale_reverb, True, True, 0)
        sec_motor.pack_start(row_rev, False, False, 0)
        tab_audio.pack_start(sec_motor, False, False, 0)

        sec_midi = self._crear_seccion_drawer('Teclado USB-MIDI')
        self.midi_lbl = Gtk.Label()
        self.midi_lbl.set_halign(Gtk.Align.START)
        self.midi_lbl.set_line_wrap(True)
        sec_midi.pack_start(self.midi_lbl, False, False, 0)
        btn_midi = Gtk.Button(label='🎹 Refrescar dispositivos MIDI')
        btn_midi.connect('clicked', lambda *_: self.refrescar_midi())
        sec_midi.pack_start(btn_midi, False, False, 0)
        tab_audio.pack_start(sec_midi, False, False, 0)

        self.settings_stack.add_titled(wrap_scroll(tab_audio), 'audio', '🔊 Audio')

        # ── PESTAÑA 2: VISUAL Y ESCENARIO ──
        tab_vis = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        sec_tema = self._crear_seccion_drawer('Escenario y tema')
        theme_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        theme_box.set_name('seg_box')
        theme_box.set_homogeneous(True)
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
            theme_box.pack_start(rb, True, True, 0)
            self.theme_btns[tid] = rb
        sec_tema.pack_start(theme_box, False, False, 0)

        self.chk_hud = Gtk.CheckButton(label='✨ Mostrar HUD concierto (título y compases)')
        self.chk_hud.set_active(self.show_concert_hud)
        self.chk_hud.connect('toggled', self.on_hud_toggled)
        sec_tema.pack_start(self.chk_hud, False, False, 0)
        tab_vis.pack_start(sec_tema, False, False, 0)

        sec_lect = self._crear_seccion_drawer('Partitura y lectura')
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
        row_staff.pack_end(staff_box, False, False, 0)
        sec_lect.pack_start(row_staff, False, False, 0)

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
        row_op.pack_end(op_box, False, False, 0)
        sec_lect.pack_start(row_op, False, False, 0)

        row_not = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_not.pack_start(Gtk.Label(label='Notación:'), False, False, 0)
        not_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        not_box.set_name('seg_box')
        rb_en = Gtk.RadioButton.new_with_label_from_widget(None, 'C D E')
        rb_en.set_mode(False)
        rb_en.set_name('seg_btn')
        rb_en.set_active(not self.spanish_names)
        rb_en.connect('toggled', lambda b: self._set_notation(False) if b.get_active() else None)
        rb_es = Gtk.RadioButton.new_with_label_from_widget(rb_en, 'Do Re Mi')
        rb_es.set_mode(False)
        rb_es.set_name('seg_btn')
        rb_es.set_active(self.spanish_names)
        rb_es.connect('toggled', lambda b: self._set_notation(True) if b.get_active() else None)
        not_box.pack_start(rb_en, False, False, 0)
        not_box.pack_start(rb_es, False, False, 0)
        row_not.pack_end(not_box, False, False, 0)
        sec_lect.pack_start(row_not, False, False, 0)
        tab_vis.pack_start(sec_lect, False, False, 0)

        sec_zoom = self._crear_seccion_drawer('Zoom y encuadre')
        row_lk = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_lk.pack_start(Gtk.Label(label='Caída (seg):'), False, False, 0)
        self.scale_lookahead = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1.5, 5.0, 0.25)
        self.scale_lookahead.set_value(self.roll_lookahead)
        self.scale_lookahead.set_digits(2)
        self.scale_lookahead.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_lookahead.set_tooltip_text(
            'Menos segundos = notas más altas y legibles en pasajes rápidos (atajo: Ctrl + Rueda sobre el piano)'
        )
        self.scale_lookahead.connect('value-changed', self.on_lookahead_changed)
        row_lk.pack_start(self.scale_lookahead, True, True, 0)
        sec_zoom.pack_start(row_lk, False, False, 0)

        self.chk_auto_fit = Gtk.CheckButton(label='🔭 Ajustar teclado al rango de la canción')
        self.chk_auto_fit.set_tooltip_text(
            'Muestra solo las octavas que usa la pieza actual para ensanchar teclas y nombres de notas'
        )
        self.chk_auto_fit.set_active(self.auto_fit_range)
        self.chk_auto_fit.connect('toggled', self.on_auto_fit_toggled)
        sec_zoom.pack_start(self.chk_auto_fit, False, False, 0)
        tab_vis.pack_start(sec_zoom, False, False, 0)

        sec_vert = self._crear_seccion_drawer('Modo Vertical y Stream 9:16')
        self.chk_vertical = Gtk.CheckButton(label='📱 Modo Vertical (teclado lateral · V)')
        self.chk_vertical.set_tooltip_text(
            'Coloca el teclado en el borde izquierdo (de graves abajo a agudos arriba) y las notas fluyen de derecha a izquierda'
        )
        self.chk_vertical.set_active(self.vertical_mode)
        self.chk_vertical.connect('toggled', self.on_vertical_mode_toggled)
        sec_vert.pack_start(self.chk_vertical, False, False, 0)

        self.chk_stream_clean = Gtk.CheckButton(label='🎬 Modo Stream limpio (ocultar barras · H)')
        self.chk_stream_clean.set_tooltip_text(
            'Oculta la barra superior y la línea de tiempo para grabar o transmitir limpio (pulsa H o Esc para volver)'
        )
        self.chk_stream_clean.set_active(False)
        self.chk_stream_clean.connect('toggled', self.on_stream_clean_toggled)
        sec_vert.pack_start(self.chk_stream_clean, False, False, 0)

        self.btn_aspect_916 = Gtk.Button(label='📐 Ventana 9:16 (540×960)')
        self.btn_aspect_916.set_tooltip_text('Cambia la ventana entre formato vertical 9:16 para Shorts/Stream y horizontal 16:9')
        self.btn_aspect_916.connect('clicked', self.on_toggle_aspect_916)
        sec_vert.pack_start(self.btn_aspect_916, False, False, 0)
        tab_vis.pack_start(sec_vert, False, False, 0)

        sec_lay = self._crear_seccion_drawer('Distribución de paneles')
        btn_reset_layout = Gtk.Button(label='↕ Restablecer tamaños de paneles')
        btn_reset_layout.set_tooltip_text('Restaura las alturas del Piano Roll, teclado y partitura, y el ancho de la biblioteca')
        btn_reset_layout.connect('clicked', self.on_reset_layout)
        sec_lay.pack_start(btn_reset_layout, False, False, 0)
        tab_vis.pack_start(sec_lay, False, False, 0)

        self.settings_stack.add_titled(wrap_scroll(tab_vis), 'visual', '🎨 Visual')

        # ── PESTAÑA 3: PRÁCTICA Y ESTUDIO ──
        tab_prac = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        sec_tempo = self._crear_seccion_drawer('Tempo y bucle')
        row_spd = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_spd.pack_start(Gtk.Label(label='Velocidad %:'), False, False, 0)
        self.scale_speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 25, 120, 5)
        self.scale_speed.set_value(int(round(self.speed * 100)))
        self.scale_speed.set_digits(0)
        self.scale_speed.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_speed.connect('value-changed', self.on_speed_changed)
        row_spd.pack_start(self.scale_speed, True, True, 0)
        sec_tempo.pack_start(row_spd, False, False, 0)

        self.chk_loop = Gtk.CheckButton(label='🔁 Activar bucle entre compases')
        self.chk_loop.connect('toggled', self.on_loop_toggled)
        sec_tempo.pack_start(self.chk_loop, False, False, 0)

        row_loop = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row_loop.pack_start(Gtk.Label(label='Desde:'), False, False, 0)
        self.spin_start = Gtk.SpinButton.new_with_range(1, 200, 1)
        self.spin_start.set_value(1)
        self.spin_start.connect('value-changed', self.on_loop_range_changed)
        row_loop.pack_start(self.spin_start, True, True, 0)
        row_loop.pack_start(Gtk.Label(label='hasta'), False, False, 0)
        self.spin_end = Gtk.SpinButton.new_with_range(1, 200, 1)
        self.spin_end.set_value(4)
        self.spin_end.connect('value-changed', self.on_loop_range_changed)
        row_loop.pack_start(self.spin_end, True, True, 0)
        sec_tempo.pack_start(row_loop, False, False, 0)
        tab_prac.pack_start(sec_tempo, False, False, 0)

        sec_tutor = self._crear_seccion_drawer('Tutor inteligente')
        self.chk_metronome = Gtk.CheckButton(label='⏱ Metrónomo y cuenta atrás (M)')
        self.chk_metronome.set_active(self.metronome_enabled)
        self.chk_metronome.connect('toggled', self.on_metronome_toggled)
        sec_tutor.pack_start(self.chk_metronome, False, False, 0)

        self.chk_ghost = Gtk.CheckButton(label='👻 Mano fantasma (otra mano · F)')
        self.chk_ghost.set_active(self.ghost_hand)
        self.chk_ghost.connect('toggled', self.on_ghost_hand_toggled)
        sec_tutor.pack_start(self.chk_ghost, False, False, 0)

        self.chk_auto_ramp = Gtk.CheckButton(label='📈 Auto-acelerar bucle (+5% si ≥95%)')
        self.chk_auto_ramp.set_active(self.auto_ramp)
        self.chk_auto_ramp.connect('toggled', self.on_auto_ramp_toggled)
        sec_tutor.pack_start(self.chk_auto_ramp, False, False, 0)

        btn_hard_loop = Gtk.Button(label='🎯 Bucle en compases difíciles (D)')
        btn_hard_loop.set_tooltip_text('Crea un bucle automático sobre los 3 compases con más fallos')
        btn_hard_loop.connect('clicked', self.on_loop_hardest_bars)
        sec_tutor.pack_start(btn_hard_loop, False, False, 0)
        tab_prac.pack_start(sec_tutor, False, False, 0)

        self.settings_stack.add_titled(wrap_scroll(tab_prac), 'practica', '🎯 Práctica')

        self._refrescar_lista_sf2()
        rev.add(drawer)
        return rev

    def on_toggle_settings_drawer(self, btn):
        self.settings_revealer.set_reveal_child(btn.get_active())

    def _refrescar_lista_sf2(self):
        self._syncing_sf2_combo = True
        try:
            self.cmb_sf2.remove_all()
            self._sf2_combo_paths = ['__none__']
            self.cmb_sf2.append_text('🎹 Sintetizador integrado (Rust)')
            extra = self.sf2_path if (self.sf2_path and self.sf2_path != '__none__') else None
            sf2s = listar_soundfonts(extra_path=extra)
            active_idx = 0
            for sf in sf2s:
                s_str = str(sf)
                self._sf2_combo_paths.append(s_str)
                self.cmb_sf2.append_text(f'🎼 {sf.stem}')
                if self.sf2_path and str(Path(self.sf2_path)) == s_str:
                    active_idx = len(self._sf2_combo_paths) - 1
            self.cmb_sf2.set_active(active_idx)
        finally:
            self._syncing_sf2_combo = False
        self._actualizar_badge_audio()

    def _actualizar_badge_audio(self):
        if hasattr(self, 'lbl_audio_engine'):
            self.lbl_audio_engine.set_text(f'⚡ {self.pc_synth.backend_name}')
        if hasattr(self, 'chk_pc_audio'):
            self.chk_pc_audio.set_tooltip_text(f'Motor activo: {self.pc_synth.backend_name}')

    def on_sf2_combo_changed(self, combo):
        if self._syncing_sf2_combo:
            return
        idx = combo.get_active()
        if idx < 0 or idx >= len(self._sf2_combo_paths):
            return
        target = self._sf2_combo_paths[idx]
        if target == '__none__':
            self.pc_synth.unload_soundfont()
            self.sf2_path = '__none__'
            self._actualizar_badge_audio()
            self._guardar_preferencias()
            self._show_toast('🎹 Sintetizador integrado Rust activo', (0.35, 0.85, 1.0))
        else:
            ok = self.pc_synth.load_soundfont(Path(target))
            if ok:
                self.sf2_path = target
                self._actualizar_badge_audio()
                self._guardar_preferencias()
                self._show_toast(f'🎼 SoundFont cargado: {Path(target).stem}', (0.20, 0.94, 0.65))
            else:
                self._show_toast('⚠ No se pudo cargar ese archivo .sf2 (requiere motor Rust)', (1.0, 0.55, 0.25))
                self._refrescar_lista_sf2()

    def on_import_sf2(self, _btn):
        dlg = Gtk.FileChooserDialog(
            title='Seleccionar archivo SoundFont (.sf2)',
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN, Gtk.ResponseType.OK,
        )
        flt = Gtk.FileFilter()
        flt.set_name('SoundFont (*.sf2)')
        flt.add_pattern('*.sf2')
        flt.add_pattern('*.SF2')
        dlg.add_filter(flt)
        resp = dlg.run()
        chosen = dlg.get_filename() if resp == Gtk.ResponseType.OK else None
        dlg.destroy()
        if not chosen:
            return
        p_sf2 = Path(chosen)
        if self.pc_synth.load_soundfont(p_sf2):
            self.sf2_path = str(p_sf2)
            self._refrescar_lista_sf2()
            self._guardar_preferencias()
            self._show_toast(f'🎼 SoundFont cargado: {p_sf2.stem}', (0.20, 0.94, 0.65))
        else:
            self._show_toast('⚠ Error al cargar .sf2 (verifica que ./build.sh esté compilado)', (1.0, 0.45, 0.30))

    def on_volume_changed(self, scale):
        self.audio_volume = int(round(scale.get_value()))
        self.pc_synth.set_volume(self.audio_volume / 100.0)
        self._guardar_preferencias()

    def on_vertical_mode_toggled(self, btn):
        self.vertical_mode = btn.get_active()
        self._kb_cache = None
        self._kb_cache_key = ()
        self._bg_cache = None
        self._bg_cache_key = ('', 0, 0)
        self._canvas_drag_split = None
        self._canvas_hover_split = None
        self._set_canvas_cursor(None)
        self.hit_effects.clear()
        self.canvas.queue_draw()
        self._guardar_preferencias()
        if self.vertical_mode:
            self._show_toast('📱 Modo Vertical activo (teclado lateral · notas → izquierda)', (0.35, 0.88, 1.0))
        else:
            self._show_toast('🎹 Modo Horizontal clásico activo', (0.75, 0.82, 0.92))

    def on_stream_clean_toggled(self, btn):
        self._set_stream_clean(btn.get_active())

    def _set_stream_clean(self, active: bool):
        self.stream_clean_mode = bool(active)
        if hasattr(self, 'chk_stream_clean') and self.chk_stream_clean.get_active() != self.stream_clean_mode:
            self.chk_stream_clean.set_active(self.stream_clean_mode)
        if self.stream_clean_mode:
            if hasattr(self, 'btn_opts') and self.btn_opts.get_active():
                self.btn_opts.set_active(False)
            if hasattr(self, 'btn_library') and self.btn_library.get_active():
                self.btn_library.set_active(False)
            self.topbar.set_visible(False)
            self.timeline.set_visible(False)
            self._show_toast('🎬 Modo Stream limpio (pulsa H o Esc para restaurar barras)', (0.35, 0.92, 0.72))
        else:
            self.topbar.set_visible(True)
            self.timeline.set_visible(True)
        self.canvas.queue_draw()

    def on_toggle_aspect_916(self, _btn=None):
        self._is_portrait_win = not self._is_portrait_win
        if self._is_portrait_win:
            self.unmaximize()
            self.resize(540, 960)
            if not self.vertical_mode and hasattr(self, 'chk_vertical'):
                self.chk_vertical.set_active(True)
            if hasattr(self, 'btn_aspect_916'):
                self.btn_aspect_916.set_label('🖥 Restaurar ventana 16:9 (1280×780)')
            self._show_toast('📐 Ventana ajustada a 9:16 (540×960)', (0.35, 0.88, 1.0))
        else:
            self.resize(1280, 780)
            if hasattr(self, 'btn_aspect_916'):
                self.btn_aspect_916.set_label('📐 Ventana 9:16 (540×960)')
            self._show_toast('🖥 Ventana restaurada a 1280×780', (0.75, 0.82, 0.92))

    def on_lookahead_changed(self, scale):
        if self._syncing_zoom_ui:
            return
        self.roll_lookahead = max(1.5, min(5.0, round(scale.get_value(), 2)))
        self.canvas.queue_draw()
        self._guardar_preferencias()

    def on_auto_fit_toggled(self, btn):
        self.auto_fit_range = btn.get_active()
        self._kb_cache = None
        self._kb_cache_key = ()
        self.canvas.queue_draw()
        self._guardar_preferencias()
        if self.auto_fit_range:
            lo, hi = self._rango_visible()
            self._show_toast(
                f'🔭 Rango ajustado: {midi_to_name(lo, self.spanish_names)} – {midi_to_name(hi, self.spanish_names)}',
                (0.35, 0.88, 1.0),
            )
        else:
            self._show_toast('🎹 Teclado completo (61 teclas · C2 – C7)', (0.75, 0.82, 0.92))

    def on_canvas_scroll(self, _widget, event):
        if not (event.state & Gdk.ModifierType.CONTROL_MASK):
            return False
        step = 0.25
        if event.direction == Gdk.ScrollDirection.UP:
            delta = -step
        elif event.direction == Gdk.ScrollDirection.DOWN:
            delta = step
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            ok, _dx, dy = event.get_scroll_deltas()
            if not ok or abs(dy) < 0.01:
                return False
            delta = step if dy > 0 else -step
        else:
            return False
        new_val = max(1.5, min(5.0, round(self.roll_lookahead + delta, 2)))
        if abs(new_val - self.roll_lookahead) < 0.001:
            return True
        self.roll_lookahead = new_val
        if hasattr(self, 'scale_lookahead'):
            self._syncing_zoom_ui = True
            try:
                self.scale_lookahead.set_value(new_val)
            finally:
                self._syncing_zoom_ui = False
        self.canvas.queue_draw()
        self._guardar_preferencias()
        self._show_toast(f'🔍 Zoom Piano Roll: {new_val:.2f}s', (0.35, 0.88, 1.0))
        return True

    def _rango_visible(self) -> Tuple[int, int]:
        """Devuelve (min_note, max_note) visibles según auto_fit_range (siempre acotado a teclas blancas)."""
        if not self.auto_fit_range or not self.song or not self.song.notes:
            return MIN_NOTE, MAX_NOTE
        pitches = [n.pitch for n in self.song.notes if MIN_NOTE <= n.pitch <= MAX_NOTE]
        if not pitches:
            return MIN_NOTE, MAX_NOTE
        lo = max(MIN_NOTE, (min(pitches) // 12) * 12)
        hi = min(MAX_NOTE, ((max(pitches) // 12) + 1) * 12)
        # Garantizar al menos 2 octavas completas (25 semitonos) para proporciones cómodas
        while hi - lo < 24:
            if hi + 12 <= MAX_NOTE:
                hi += 12
            elif lo - 12 >= MIN_NOTE:
                lo -= 12
            else:
                break
        if is_black(lo) and lo > MIN_NOTE:
            lo -= 1
        if is_black(hi) and hi < MAX_NOTE:
            hi += 1
        return lo, hi

    def _draw_black_key_label(self, cr: cairo.Context, kx: float, kw: float, bottom_y: float, btxt: str, alpha: float):
        """Dibuja la etiqueta de tecla negra con alto contraste y ajuste dinámico al ancho."""
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        font_sz = max(10.5, min(14.0, kw * 0.54))
        cr.set_font_size(font_sz)
        bext = cr.text_extents(btxt)
        max_w = max(8.0, kw - 3.0)
        if bext.width > max_w:
            font_sz = max(8.5, font_sz * (max_w / max(1.0, bext.width)))
            cr.set_font_size(font_sz)
            bext = cr.text_extents(btxt)
        tx = kx + (kw - bext.width) / 2.0 - bext.x_bearing
        ty = bottom_y - 7.5
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.88)
        cr.move_to(tx + 0.9, ty + 0.9)
        cr.show_text(btxt)
        cr.set_source_rgba(0.96, 0.98, 1.0, alpha)
        cr.move_to(tx, ty)
        cr.show_text(btxt)

    def on_reverb_changed(self, scale):
        self.reverb_pct = int(round(scale.get_value()))
        self.pc_synth.set_reverb(self.reverb_pct / 100.0)
        self._guardar_preferencias()

    def _midi_hotplug_loop(self):
        """Detecta teclados USB-MIDI en segundo plano sin bloquear el hilo GTK."""
        while not self._midi_poll_stop.wait(3.5):
            if self.playing or self.midi_in is not None or self._midi_poll_pending:
                continue
            try:
                in_names = mido.get_input_names()
                if any('through' not in n.lower() for n in in_names):
                    self._midi_poll_pending = True
                    GLib.idle_add(self._on_midi_hotplug_detected)
            except Exception:
                pass

    def _on_midi_hotplug_detected(self):
        self._midi_poll_pending = False
        if self.midi_in is None:
            self.refrescar_midi()
        return False

    def on_toggle_library(self, btn):
        if btn.get_active():
            if not self._card_buttons or self._library_dirty:
                self._poblar_biblioteca()
                self._library_dirty = False
            if self.current_song_path and not self.preview_song_path:
                self._mostrar_preview(self.current_song_path)
            self.stack.set_visible_child_name('biblioteca')
        else:
            self.stack.set_visible_child_name('piano')

    def _cargar_inicial(self):
        last_path = str(self.settings.get('last_song_path', '') or '')
        if last_path and Path(last_path).is_file():
            self.cargar_archivo(last_path)
            self._mostrar_preview(last_path)
            return
        nuevos_dir = CANCIONES_DIR / 'nuevos_deltarune'
        mids = sorted(nuevos_dir.glob('*.mid')) if nuevos_dir.is_dir() else []
        if not mids and CANCIONES_DIR.is_dir():
            mids = sorted(CANCIONES_DIR.glob('*.mid')) or sorted(CANCIONES_DIR.rglob('*.mid'))
        if mids:
            self.cargar_archivo(str(mids[0]))
            self._mostrar_preview(str(mids[0]))
            return
        self.actualizar_info()

    def _song_key(self, path: Optional[str] = None) -> str:
        target = path or self.current_song_path
        return Path(target).name if target else ''

    def _volcar_errores_sesion(self):
        if self.session_bar_errors and self.current_song_path:
            self.progress.registrar_errores_sesion(self._song_key(), self.session_bar_errors)
            self.session_bar_errors.clear()

    def _show_toast(self, text: str, color: Tuple[float, float, float] = (0.22, 0.78, 1.00)):
        self.toast_msg = (text, color, 0.0)

    def _reproducir_nota_salida(self, pitch: int, velocity: int):
        if self.midi_out is not None:
            try:
                self.midi_out.send(mido.Message('note_on', channel=0, note=pitch, velocity=velocity))
                self.active_out_notes.add(pitch)
            except Exception:
                pass
        if self.use_pc_audio or self.midi_out is None:
            self.pc_synth.note_on(pitch, velocity)

    def _detener_nota_salida(self, pitch: int):
        if self.use_pc_audio or self.midi_out is None:
            self.pc_synth.note_off(pitch)
        if pitch in self.active_out_notes and self.midi_out is not None:
            try:
                self.midi_out.send(mido.Message('note_off', channel=0, note=pitch, velocity=0))
                self.active_out_notes.discard(pitch)
            except Exception:
                pass

    def _iniciar_cuenta_atras(self):
        if not self.song:
            return
        bpm_eff = max(30.0, self.song.bpm * self.speed)
        beats = max(1, int(round(self.song.beats_per_measure)))
        self.countin_beat_dur = 60.0 / bpm_eff
        self.countin_total_beats = beats
        self.countin_remaining = beats * self.countin_beat_dur
        self.countin_last_beat = -1
        self._last_metro_beat = -1

    def cargar_archivo(self, path: str):
        self._volcar_errores_sesion()
        self.detener_notas_salida()
        self.current_song_path = path
        self.song = self._obtener_midi_cacheado(path)
        self._note_starts = [n.start for n in self.song.notes]
        self._max_note_dur = max((n.end - n.start for n in self.song.notes), default=1.0)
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
        if hasattr(self, 'btn_pc_mode'):
            ctx = self.btn_pc_mode.get_style_context()
            if self.midi_in is not None:
                ctx.add_class('midi-ok')
                lbl_p = '🎹 MIDI · QWERTY' if self.pc_keyboard_mode else '🎹 MIDI'
                self.btn_pc_mode.set_label(lbl_p)
                self.btn_pc_mode.set_tooltip_text(f'{self.midi_port_name} · Clic o tecla K para activar teclado QWERTY')
            else:
                ctx.remove_class('midi-ok')
                lbl_p = '⌨ QWERTY ON' if self.pc_keyboard_mode else '💻 Modo PC'
                self.btn_pc_mode.set_label(lbl_p)
                self.btn_pc_mode.set_tooltip_text('Sin teclado MIDI · Clic o tecla K para tocar 2 octavas con QWERTY (Z–M / Q–P)')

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
        kx, ky, kw, kh = self.key_rects[pitch]
        sparks = []
        if self.vertical_mode:
            for _ in range(14):
                dy = random.uniform(-kh * 0.42, kh * 0.42)
                vx = random.uniform(75.0, 240.0)
                vy = random.uniform(-42.0, 42.0)
                sz = random.uniform(1.8, 3.6)
                sparks.append((dy, vx, vy, sz))
            self.hit_effects.append(HitEffect(x=kx + kw, y=ky + kh / 2.0, w=kh, color=color, sparks=sparks))
        else:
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

        if self.countin_remaining > 0.0:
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
                m_err = paso.measure
                self.session_bar_errors[m_err] = self.session_bar_errors.get(m_err, 0) + 1
        elif self.mode == 'normal':
            matched = False
            i0 = bisect_left(self._note_starts, self.current_time - 0.35)
            i1 = bisect_right(self._note_starts, self.current_time + 0.35)
            for idx in range(i0, i1):
                if idx in self.normal_hit_notes:
                    continue
                n = self.song.notes[idx]
                if self.hand_filter != 'both' and n.hand != self.hand_filter:
                    continue
                if n.pitch == pitch and abs(n.start - self.current_time) <= 0.30:
                    self.normal_hit_notes.add(idx)
                    self.streak += 1
                    self.normal_max_streak = max(self.normal_max_streak, self.streak)
                    col = self._theme_col('left') if n.hand == 'left' else self._theme_col('right')
                    self.pressed_notes[pitch] = col
                    self._spawn_hit_effect(pitch, col)
                    delta_t = self.current_time - n.start
                    if abs(delta_t) <= 0.075:
                        self.timing_feedback = ('PERFECTO', (0.20, 0.94, 0.65), 0.0)
                    elif delta_t < 0:
                        self.timing_feedback = ('TEMPRANO', (0.98, 0.78, 0.20), 0.0)
                    else:
                        self.timing_feedback = ('TARDE', (1.00, 0.52, 0.32), 0.0)
                    matched = True
                    break
            if not matched:
                self.streak = 0
                self.wrong_flash_notes[pitch] = 0.20
                m_err = self._time_to_measure(self.current_time)
                self.session_bar_errors[m_err] = self.session_bar_errors.get(m_err, 0) + 1

    def leer_midi_entrante(self):
        if self.midi_in is None:
            return
        try:
            for msg in self.midi_in.iter_pending():
                if msg.type == 'note_on' and msg.velocity > 0:
                    self.sustained_notes.discard(msg.note)
                    self._procesar_nota_pulsada(msg.note)
                elif msg.type == 'note_off' or (msg.type == 'note_on' and msg.velocity == 0):
                    if self.sustain_down:
                        self.sustained_notes.add(msg.note)
                    else:
                        self.pressed_notes.pop(msg.note, None)
                elif msg.type == 'control_change' and msg.control == 64:
                    down = (msg.value >= 64)
                    if self.use_pc_audio or self.midi_out is None:
                        self.pc_synth.set_sustain(down)
                    if self.sustain_down and not down:
                        for sn in list(self.sustained_notes):
                            self.pressed_notes.pop(sn, None)
                            if self.use_pc_audio:
                                self.pc_synth.note_off(sn)
                        self.sustained_notes.clear()
                    self.sustain_down = down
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
        self.is_new_record = False
        self.countin_remaining = 0.0
        self._last_metro_beat = -1
        self.timing_feedback = None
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
        self._ghost_note_timers.clear()
        self.pc_synth.all_notes_off()

    def on_frame(self):
        now = GLib.get_monotonic_time()
        dt = min(0.05, (now - self.last_tick) / 1_000_000.0)
        self.last_tick = now



        for e in self.hit_effects:
            e.age += dt
        self.hit_effects = [e for e in self.hit_effects if e.age < e.duration]

        for p in list(self.wrong_flash_notes.keys()):
            self.wrong_flash_notes[p] -= dt
            if self.wrong_flash_notes[p] <= 0:
                del self.wrong_flash_notes[p]

        if self.timing_feedback is not None:
            tf_lbl, tf_col, tf_age = self.timing_feedback
            tf_age += dt
            self.timing_feedback = (tf_lbl, tf_col, tf_age) if tf_age < 0.75 else None

        if self.toast_msg is not None:
            tm_txt, tm_col, tm_age = self.toast_msg
            tm_age += dt
            self.toast_msg = (tm_txt, tm_col, tm_age) if tm_age < 2.4 else None

        for gp in list(self._ghost_note_timers.keys()):
            self._ghost_note_timers[gp] -= dt
            if self._ghost_note_timers[gp] <= 0.0:
                del self._ghost_note_timers[gp]
                self._detener_nota_salida(gp)
                self.pressed_notes.pop(gp, None)

        self.leer_midi_entrante()

        if self.song and self.mode == 'practica':
            diff = self.current_time - self.visual_time
            if abs(diff) > 0.001:
                self.visual_time += diff * min(1.0, dt * 14.0)
            else:
                self.visual_time = self.current_time

        if self.song and self.playing:
            if self.countin_remaining > 0.0:
                total_ci = self.countin_total_beats * self.countin_beat_dur
                elapsed_ci = max(0.0, total_ci - self.countin_remaining)
                beat_ci = int(elapsed_ci // self.countin_beat_dur)
                if beat_ci != self.countin_last_beat and 0 <= beat_ci < self.countin_total_beats:
                    self.countin_last_beat = beat_ci
                    self.pc_synth.play_click(accent=(beat_ci == 0))
                self.countin_remaining -= dt
                if self.countin_remaining <= 0.0:
                    self.countin_remaining = 0.0
                    self._last_metro_beat = -1
            elif self.mode == 'practica':
                self._avanzar_si_no_hay_notas_de_mano()
                if self.step_idx < len(self.song.steps):
                    paso = self.song.steps[self.step_idx]
                    req = self._step_requerido(paso)
                    if req.issubset(self.step_satisfied_notes):
                        old_idx = self.step_idx
                        self.step_satisfied_notes.clear()
                        self.step_idx += 1
                        self._avanzar_si_no_hay_notas_de_mano()
                        # Mano fantasma en Práctica: acompaña las notas de la otra mano al avanzar
                        if self.ghost_hand and self.hand_filter != 'both':
                            ghost_side = 'right' if self.hand_filter == 'left' else 'left'
                            end_idx = min(self.step_idx, len(self.song.steps))
                            for gi in range(old_idx, max(old_idx + 1, end_idx)):
                                if gi >= len(self.song.steps):
                                    break
                                gst = self.song.steps[gi]
                                for gp, gh in zip(gst.notes, gst.hands):
                                    if gh == ghost_side:
                                        self._reproducir_nota_salida(gp, 62)
                                        self._ghost_note_timers[gp] = 0.35
                                        self.pressed_notes[gp] = self._theme_col(ghost_side)
                        if self.step_idx >= len(self.song.steps):
                            if self.loop_enabled:
                                self._volcar_errores_sesion()
                                self._saltar_a_compas(self.loop_start_bar)
                            else:
                                self._volcar_errores_sesion()
                                self.current_time = self.song.duration + 0.4
                                self.playing = False
                                self.btn_play.set_label('▶ Iniciar')
                else:
                    if not self.loop_enabled:
                        self._volcar_errores_sesion()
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

                # Metrónomo sincronizado al pulso en Modo Normal y Demo
                if self.metronome_enabled and self.song.bpm > 0:
                    beats_per_bar = max(1, int(round(self.song.beats_per_measure)))
                    curr_beat = int(math.floor(self.current_time * (self.song.bpm / 60.0)))
                    if curr_beat != self._last_metro_beat and curr_beat >= 0:
                        self._last_metro_beat = curr_beat
                        self.pc_synth.play_click(accent=(curr_beat % beats_per_bar == 0))

                # En Modo Demo suena la canción; en Modo Normal suena la Mano Fantasma si practicas 1 mano
                play_demo = (self.mode == 'demo')
                play_ghost = (self.mode == 'normal' and self.ghost_hand and self.hand_filter != 'both')
                if play_demo or play_ghost:
                    ghost_side = 'right' if self.hand_filter == 'left' else 'left'
                    # Con motor Rust (cpal) no hace falta compensación artificial de pipe
                    is_rust = self.pc_synth.backend_name.startswith('Rust')
                    audio_off = 0.0 if (is_rust or (self.midi_out is not None and not self.use_pc_audio)) else 0.025
                    a_prev = prev_t + audio_off
                    a_curr = self.current_time + audio_off
                    i0 = bisect_left(self._note_starts, prev_t - self._max_note_dur - 0.05)
                    i1 = bisect_right(self._note_starts, a_curr + 0.02)
                    for idx_n in range(i0, i1):
                        n = self.song.notes[idx_n]
                        if play_demo:
                            match_hand = (self.hand_filter == 'both' or n.hand == self.hand_filter)
                            vel_out = n.velocity
                        else:
                            match_hand = (n.hand == ghost_side)
                            vel_out = max(32, int(n.velocity * 0.72))
                        if not match_hand:
                            continue
                        if a_prev <= n.start < a_curr:
                            self._reproducir_nota_salida(n.pitch, vel_out)
                        if prev_t <= n.start < self.current_time:
                            col = self._theme_col('left') if n.hand == 'left' else self._theme_col('right')
                            self.pressed_notes[n.pitch] = col
                            if play_demo:
                                self._spawn_hit_effect(n.pitch, col)
                        if prev_t <= n.end < self.current_time:
                            self.pressed_notes.pop(n.pitch, None)
                        if a_prev <= n.end < a_curr:
                            self._detener_nota_salida(n.pitch)

                if self.loop_enabled:
                    end_sec = next(
                        (s.time for s in self.song.steps if s.measure > self.loop_end_bar),
                        self.song.duration + 0.3,
                    )
                    if self.current_time >= end_sec:
                        # Auto-aceleración progresiva en bucle si precisión >= 95%
                        if self.mode == 'normal' and self.auto_ramp:
                            loop_idxs = [
                                i for i, n in enumerate(self.song.notes)
                                if self.loop_start_bar <= n.measure <= self.loop_end_bar
                                and MIN_NOTE <= n.pitch <= MAX_NOTE
                                and (self.hand_filter == 'both' or n.hand == self.hand_filter)
                            ]
                            if loop_idxs:
                                hits_loop = sum(1 for i in loop_idxs if i in self.normal_hit_notes)
                                pct_loop = (hits_loop / len(loop_idxs)) * 100.0
                                if pct_loop >= 95.0:
                                    cur_v = int(round(self.scale_speed.get_value()))
                                    if cur_v < 120:
                                        nxt_v = min(120, cur_v + 5)
                                        self.scale_speed.set_value(nxt_v)
                                        self._show_toast(
                                            f'📈 ¡{pct_loop:.0f}% en el bucle! Velocidad → {nxt_v}%',
                                            (0.20, 0.94, 0.65),
                                        )
                                    else:
                                        self._show_toast(
                                            f'🔥 ¡{pct_loop:.0f}% al máximo (120%)!',
                                            (1.00, 0.84, 0.32),
                                        )
                        self._volcar_errores_sesion()
                        self.detener_notas_salida()
                        if self.mode == 'demo':
                            self.pressed_notes.clear()
                        self._last_metro_beat = -1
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
                        self.is_new_record = self.progress.registrar_resultado(
                            self._song_key(),
                            self.hand_filter,
                            self.final_score_pct,
                            self.normal_max_streak,
                            int(round(self.speed * 100)),
                            self.session_bar_errors,
                        )
                        self.session_bar_errors.clear()
                        self._library_dirty = True
                        self.show_score_banner = True

        # Animaciones suaves por frame: reloj visual, easing de teclas 3D y barras Demo
        self._anim_clock += dt
        for kn, kcol in self.pressed_notes.items():
            self._key_press_anim[kn] = min(1.0, self._key_press_anim.get(kn, 0.0) + dt * 18.0)
            self._key_press_color[kn] = kcol
        for kn in list(self._key_press_anim.keys()):
            if kn not in self.pressed_notes:
                nv = self._key_press_anim[kn] - dt * 11.0
                if nv <= 0.01:
                    del self._key_press_anim[kn]
                    self._key_press_color.pop(kn, None)
                else:
                    self._key_press_anim[kn] = nv
        if self.mode == 'demo' and self.playing:
            targets = [0.0] * 16
            for kn in self.pressed_notes:
                idx_b = max(0, min(15, int((kn - MIN_NOTE) * 16 / max(1, (MAX_NOTE - MIN_NOTE + 1)))))
                targets[idx_b] = min(1.0, targets[idx_b] + 0.72)
                if idx_b > 0:
                    targets[idx_b - 1] = min(1.0, targets[idx_b - 1] + 0.25)
                if idx_b < 15:
                    targets[idx_b + 1] = min(1.0, targets[idx_b + 1] + 0.25)
            for bi in range(16):
                cur = self._viz_bars[bi]
                tgt = targets[bi]
                self._viz_bars[bi] = cur + (tgt - cur) * min(1.0, dt * (16.0 if tgt > cur else 7.5))
        elif any(v > 0.01 for v in self._viz_bars):
            self._viz_bars = [max(0.0, v - dt * 4.5) for v in self._viz_bars]

        self.actualizar_info()
        if self.stack.get_visible_child_name() == 'piano':
            needs_canvas = (
                self.playing
                or bool(self.hit_effects)
                or bool(self.wrong_flash_notes)
                or bool(self._key_press_anim)
                or bool(self.pressed_notes)
                or self.timing_feedback is not None
                or self.toast_msg is not None
                or self.countin_remaining > 0.0
                or abs(self.current_time - self.visual_time) > 0.001
                or any(v > 0.01 for v in self._viz_bars)
            )
            if needs_canvas:
                self.canvas.queue_draw()
            if (
                abs(self.current_time - self._last_tl_draw_t) >= 0.045
                or self._timeline_drag_mode is not None
                or self._timeline_hover_x is not None
            ):
                self._last_tl_draw_t = self.current_time
                self.timeline.queue_draw()
        return True

    def actualizar_info(self):
        if not self.song:
            markup = 'Sin canción'
        elif self.mode == 'practica':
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
                markup = f'<span size="14500">Compás {paso.measure}/{self.song.total_measures} · {" + ".join(partes)}</span>'
            else:
                markup = '<span size="14500" foreground="#38bdf8"><b>🎉 ¡Completada!</b></span>'
        elif self.countin_remaining > 0.0:
            beat_num = max(1, min(self.countin_total_beats, self.countin_last_beat + 1))
            markup = f'<span size="14500" foreground="#fbbf24"><b>⏱ Cuenta atrás: {beat_num} / {self.countin_total_beats}</b></span>'
        elif self.mode == 'normal' and self.waiting_first_note:
            markup = '<span size="14000" foreground="#fbbf24"><b>🎹 Toca cualquier nota para empezar...</b></span>'
        elif self.mode == 'normal' and self.show_score_banner:
            markup = f'<span size="14500" foreground="#38bdf8"><b>🏆 Precisión: {self.final_score_pct:.1f}%</b> · {self.final_hits}/{self.final_total}</span>'
        else:
            markup = f'<span size="13500">{self.current_time:.1f}s / {self.song.duration:.1f}s · {int(self.speed*100)}% · Racha: <b>{self.streak}</b></span>'

        if markup != self._last_info_markup:
            self._last_info_markup = markup
            if not self.song:
                self.info_lbl.set_text(markup)
            else:
                self.info_lbl.set_markup(markup)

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

    def _calcular_layout_canvas(self, h: int) -> Tuple[int, int, int]:
        min_roll = 110
        min_piano = 96
        min_staff = 115
        if self.show_staff and h >= (min_roll + min_piano + min_staff):
            staff_h = int(round(h * self.staff_ratio))
            staff_h = max(min_staff, min(staff_h, h - min_roll - min_piano))
            piano_h = int(round(h * self.piano_ratio))
            piano_h = max(min_piano, min(piano_h, h - min_roll - staff_h))
            roll_h = max(min_roll, h - piano_h - staff_h)
        else:
            staff_h = 0
            piano_h = int(round(h * self.piano_ratio))
            piano_h = max(min_piano, min(piano_h, max(min_piano, h - min_roll)))
            roll_h = max(1, h - piano_h)
        return roll_h, piano_h, staff_h

    def _draw_splitter_handle(
        self,
        cr: cairo.Context,
        w: float,
        y: float,
        active: bool,
        hovered: bool,
        accent_rgb: Tuple[float, float, float],
    ):
        ar, ag, ab = accent_rgb
        if active or hovered:
            cr.set_source_rgba(ar, ag, ab, 0.22 if active else 0.14)
            cr.rectangle(0, y - 3.5, w, 7.0)
            cr.fill()
            cr.set_source_rgba(ar, ag, ab, 0.92 if active else 0.65)
            cr.set_line_width(2.0 if active else 1.4)
            cr.move_to(0, y)
            cr.line_to(w, y)
            cr.stroke()
        gw = 66.0 if (active or hovered) else 46.0
        gh = 6.0 if (active or hovered) else 4.0
        gx = (w - gw) * 0.5
        gy = y - gh * 0.5
        rounded_rect(cr, gx, gy, gw, gh, gh * 0.5)
        if active:
            cr.set_source_rgba(ar, ag, ab, 0.95)
        elif hovered:
            cr.set_source_rgba(ar, ag, ab, 0.78)
        else:
            cr.set_source_rgba(0.60, 0.70, 0.84, 0.30)
        cr.fill()

    def _draw_shortcuts_overlay(self, cr: cairo.Context, w: float, h: float):
        """Dibuja la ventana flotante de atajos de teclado."""
        cr.set_source_rgba(0.01, 0.02, 0.05, 0.68)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        sw, sh = min(560.0, w - 40.0), min(340.0, h - 40.0)
        sx, sy = (w - sw) / 2.0, (h - sh) / 2.0
        rounded_rect(cr, sx, sy, sw, sh, 16.0)
        cr.set_source_rgba(0.05, 0.08, 0.14, 0.96)
        cr.fill_preserve()
        cr.set_source_rgba(0.22, 0.74, 0.97, 0.88)
        cr.set_line_width(2.0)
        cr.stroke()
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(16.0)
        cr.set_source_rgb(0.96, 0.98, 1.0)
        cr.move_to(sx + 24.0, sy + 34.0)
        cr.show_text('Atajos de Teclado · Piano Neón')
        cr.set_font_size(11.0)
        cr.set_source_rgba(0.58, 0.64, 0.74, 0.95)
        cr.move_to(sx + sw - 120.0, sy + 32.0)
        cr.show_text('Esc / ? cerrar')
        left_col = [
            ('Espacio', 'Iniciar / Pausar'),
            ('R', 'Reiniciar canción'),
            ('1 / 2 / 3', 'Práctica / Normal / Demo'),
            ('L', 'Activar / desactivar bucle'),
            ('← / →', 'Saltar 1 compás (Shift = 4)'),
            ('+ / -', 'Subir / bajar velocidad'),
            ('B', 'Abrir / cerrar Biblioteca'),
        ]
        right_col = [
            ('T', 'Cambiar tema visual'),
            ('H / V', 'Stream limpio / Vertical'),
            ('P', 'Mostrar / ocultar Partitura'),
            ('G', 'Estilo Pergamino / Oscura'),
            ('M', 'Metrónomo y cuenta atrás'),
            ('F', 'Mano fantasma (1 mano)'),
            ('D', 'Bucle en compases difíciles'),
        ]
        for col_i, items in enumerate((left_col, right_col)):
            cx_col = sx + 24.0 + col_i * (sw / 2.0 - 8.0)
            for row_i, (k_txt, d_txt) in enumerate(items):
                ry = sy + 66.0 + row_i * 36.0
                rounded_rect(cr, cx_col, ry - 15.0, 68.0, 22.0, 6.0)
                cr.set_source_rgba(0.12, 0.18, 0.28, 0.95)
                cr.fill_preserve()
                cr.set_source_rgba(0.30, 0.45, 0.65, 0.75)
                cr.set_line_width(1.0)
                cr.stroke()
                cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(10.5)
                ek = cr.text_extents(k_txt)
                cr.set_source_rgb(0.38, 0.88, 1.0)
                cr.move_to(cx_col + (68.0 - ek.width) / 2.0, ry)
                cr.show_text(k_txt)
                cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
                cr.set_font_size(11.5)
                cr.set_source_rgb(0.86, 0.90, 0.96)
                cr.move_to(cx_col + 78.0, ry)
                cr.show_text(d_txt)

    def _draw_vertical_mode(self, cr: cairo.Context, w: int, h: int, theme: dict):
        """Renderiza el piano en modo vertical 9:16 (teclado en el borde izquierdo, notas derecha → izquierda)."""
        kb_w = max(94.0, min(168.0, w * 0.24))
        roll_x = kb_w
        roll_w = max(100.0, float(w) - kb_w)

        bg_surf = self._ensure_bg_cache(w, h)
        cr.set_source_surface(bg_surf, 0, 0)
        cr.paint()

        # Pulso suave de la corona del eclipse centrado en el área de notas
        if self.theme_id == 'eclipse' and roll_w >= 140:
            cx_e = roll_x + roll_w * 0.56
            cy_e = h * 0.28
            er_e = max(24.0, min(roll_w * 0.14, h * 0.09))
            breath = 0.5 + 0.5 * math.sin(self._anim_clock * 2.1)
            energy = min(1.0, len(self.pressed_notes) * 0.16)
            pulse_a = 0.05 + 0.07 * breath + 0.14 * energy
            p_rad = cairo.RadialGradient(cx_e, cy_e, er_e * 0.85, cx_e, cy_e, er_e * (2.6 + 0.45 * energy))
            p_rad.add_color_stop_rgba(0.0, 1.00, 0.86, 0.42, pulse_a)
            p_rad.add_color_stop_rgba(0.45, 0.98, 0.56, 0.14, pulse_a * 0.45)
            p_rad.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
            cr.set_source(p_rad)
            cr.rectangle(roll_x, 0, roll_w, h)
            cr.fill()

        # Visualizador de espectro sutil en la parte superior del área de notas
        if roll_w >= 160 and any(v > 0.02 for v in self._viz_bars):
            vw = min(200.0, roll_w * 0.52)
            vx0 = roll_x + (roll_w - vw) * 0.5
            vy_base = 34.0
            bar_step = vw / 16.0
            ar, ag, ab = theme['right']
            for bi, val in enumerate(self._viz_bars):
                bh_v = max(2.0, val * 20.0)
                bx_v = vx0 + bi * bar_step + 2.0
                bw_v = max(3.0, bar_step - 4.0)
                rounded_rect(cr, bx_v, vy_base - bh_v, bw_v, bh_v, 2.0)
                cr.set_source_rgba(ar, ag, ab, 0.20 + 0.55 * val)
                cr.fill()

        # Geometría del teclado vertical en el borde izquierdo (graves abajo, agudos arriba)
        vis_min, vis_max = self._rango_visible()
        white_notes = [n for n in range(vis_min, vis_max + 1) if not is_black(n)]
        white_h = h / max(1, len(white_notes))
        self.key_rects.clear()

        y_map = {}
        for idx, n in enumerate(white_notes):
            ky = h - (idx + 1) * white_h
            y_map[n] = (ky, white_h)
            self.key_rects[n] = (0.0, ky, kb_w, white_h)

        black_w = kb_w * 0.62
        black_h = white_h * 0.62
        for n in range(vis_min, vis_max + 1):
            if is_black(n):
                prev_y, _ = y_map.get(n - 1, (h - white_h, white_h))
                by = prev_y - black_h / 2.0
                self.key_rects[n] = (0.0, by, black_w, black_h)

        # Guías horizontales de octava (C) sobre el área de notas
        cr.set_line_width(1.0)
        for n in white_notes:
            if n % 12 == 0:
                ky, _ = y_map[n]
                cr.set_source_rgba(1, 1, 1, 0.055)
                cr.move_to(roll_x, ky + white_h)
                cr.line_to(w, ky + white_h)
                cr.stroke()

        lookahead = self.roll_lookahead
        px_per_sec = roll_w / lookahead
        t_view = self.visual_time

        # Líneas verticales de compás desplazándose de derecha a izquierda
        if self.song:
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(10)
            for m_num, m_time in self.song.measure_times:
                if t_view - 0.1 <= m_time <= t_view + lookahead:
                    x_m = roll_x + (m_time - t_view) * px_per_sec
                    cr.set_source_rgba(1, 1, 1, 0.065)
                    cr.set_line_width(1.0)
                    cr.move_to(x_m, 0)
                    cr.line_to(x_m, h)
                    cr.stroke()
                    cr.set_source_rgba(1, 1, 1, 0.26)
                    cr.move_to(x_m + 4, 15)
                    cr.show_text(f'{m_num}')

        target_notes: Set[int] = set()
        if self.song:
            if self.mode == 'practica' and self.step_idx < len(self.song.steps):
                target_notes = self._step_requerido(self.song.steps[self.step_idx])

            i0 = bisect_left(self._note_starts, t_view - self._max_note_dur - 0.20)
            i1 = bisect_right(self._note_starts, t_view + lookahead + 0.05)
            visibles = [
                n for n in self.song.notes[i0:i1]
                if n.end >= t_view - 0.15 and n.start <= t_view + lookahead and n.pitch in self.key_rects
            ]
            by_pitch: Dict[int, list] = {}
            for n in visibles:
                by_pitch.setdefault(n.pitch, []).append(n)

            geom = {}
            for pitch, pnotes in by_pitch.items():
                pnotes.sort(key=lambda x: x.start)
                for idx_p, n in enumerate(pnotes):
                    xl = roll_x + (n.start - t_view) * px_per_sec
                    xr = roll_x + (n.end - t_view) * px_per_sec
                    desired_r = max(xr, xl + 22.0)
                    if idx_p + 1 < len(pnotes):
                        next_n = pnotes[idx_p + 1]
                        next_xl = roll_x + (next_n.start - t_view) * px_per_sec
                        if next_n.start > n.start + 0.02:
                            desired_r = min(desired_r, next_xl - 4.0)
                    if desired_r - xl < 10.0:
                        desired_r = xl + 10.0
                    overlaps_prev = idx_p > 0 and pnotes[idx_p - 1].end > n.start + 0.02
                    geom[id(n)] = (xl, desired_r, overlaps_prev)

            visibles.sort(key=lambda x: (-(x.end - x.start), x.start))
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)

            cr.save()
            cr.rectangle(roll_x, 0, roll_w, h)
            cr.clip()

            for n in visibles:
                if self.roll_opacity <= 0.01:
                    continue
                _, ky, _, kh = self.key_rects[n.pitch]
                x_left, x_right, overlaps_prev = geom[id(n)]
                bar_w = max(10.0, x_right - x_left)
                inset = 3.5 if overlaps_prev else 2.0
                by = ky + inset
                bh = max(7.0, kh - 2.0 * inset)

                activo = (self.hand_filter == 'both' or n.hand == self.hand_filter)
                is_target = (
                    self.mode == 'practica'
                    and n.pitch in target_notes
                    and abs(n.start - self.current_time) <= 0.04
                )
                already_hit = is_target and (n.pitch in self.step_satisfied_notes)

                r_c, g_c, b_c = theme['hit'] if already_hit else (theme['left'] if n.hand == 'left' else theme['right'])
                alpha = (0.92 if activo else 0.16) * self.roll_opacity
                vel_f = max(0.38, min(1.0, getattr(n, 'velocity', 85) / 127.0))

                if activo:
                    pad_g = 1.8 + 2.0 * vel_f
                    rounded_rect(cr, x_left - pad_g, by - pad_g, bar_w + pad_g * 2.0, bh + pad_g * 2.0, 7.5)
                    cr.set_source_rgba(r_c, g_c, b_c, (0.14 + 0.22 * vel_f) * self.roll_opacity)
                    cr.fill()

                rounded_rect(cr, x_left, by, bar_w, bh, 5.5)
                if activo:
                    grad = cairo.LinearGradient(x_left, by, x_left, by + bh)
                    grad.add_color_stop_rgba(0.0, r_c, g_c, b_c, alpha * 0.90)
                    grad.add_color_stop_rgba(0.5, min(1.0, r_c + 0.25), min(1.0, g_c + 0.25), min(1.0, b_c + 0.25), alpha * 0.65)
                    grad.add_color_stop_rgba(1.0, r_c * 0.85, g_c * 0.85, b_c * 0.85, alpha * 0.95)
                    cr.set_source(grad)
                else:
                    cr.set_source_rgba(r_c, g_c, b_c, alpha * 0.85)
                cr.fill_preserve()

                if is_target and not already_hit:
                    cr.set_source_rgba(1.0, 0.96, 0.70, self.roll_opacity)
                    cr.set_line_width(2.2)
                else:
                    cr.set_source_rgba(min(1.0, r_c + 0.45), min(1.0, g_c + 0.45), min(1.0, b_c + 0.45), (0.95 if activo else 0.25) * self.roll_opacity)
                    cr.set_line_width(1.5)
                cr.stroke()

                if activo and self.roll_opacity >= 0.35 and bh >= 8.0:
                    label = midi_to_name(n.pitch, self.spanish_names)
                    if already_hit:
                        label = f'✓{label}'
                    font_sz = max(8.5, min(13.0, bh * 0.68))
                    cr.set_font_size(font_sz)
                    ekey = (label, int(round(font_sz * 2.0)))
                    ew_eh = self._text_ext_cache.get(ekey)
                    if ew_eh is None:
                        ext = cr.text_extents(label)
                        ew_eh = (ext.width, ext.height)
                        if len(self._text_ext_cache) < 512:
                            self._text_ext_cache[ekey] = ew_eh
                    ew, eh = ew_eh
                    if bar_w >= ew + 6.0:
                        tx = x_left + 5.0
                        ty = by + (bh + eh) / 2.0 - 0.5
                        cr.set_source_rgba(0.0, 0.0, 0.0, 0.88)
                        cr.move_to(tx + 1.0, ty + 1.0)
                        cr.show_text(label)
                        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                        cr.move_to(tx, ty)
                        cr.show_text(label)
                    else:
                        pill_w = ew + 7.0
                        pill_h = max(13.5, eh + 4.0)
                        px_c = x_left + (bar_w - pill_w) / 2.0
                        py_c = by + (bh - pill_h) / 2.0
                        rounded_rect(cr, px_c, py_c, pill_w, pill_h, 4.0)
                        cr.set_source_rgba(0.05, 0.08, 0.14, 0.90 * self.roll_opacity)
                        cr.fill_preserve()
                        cr.set_source_rgba(r_c, g_c, b_c, 0.95 * self.roll_opacity)
                        cr.set_line_width(1.1)
                        cr.stroke()
                        cr.set_source_rgba(1.0, 1.0, 1.0, self.roll_opacity)
                        cr.move_to(px_c + (pill_w - ew) / 2.0, py_c + (pill_h + eh) / 2.0 - 0.5)
                        cr.show_text(label)
            cr.restore()

        # Línea láser vertical en el borde de impacto (tema Neón)
        if theme['laser_line']:
            edge = cairo.LinearGradient(roll_x, 0, roll_x + 14, 0)
            edge.add_color_stop_rgba(0.0, 0.15, 0.75, 1.0, 0.45)
            edge.add_color_stop_rgba(1.0, 0.0, 0.65, 1.0, 0.0)
            cr.set_source(edge)
            cr.rectangle(roll_x, 0, 14, h)
            cr.fill()
            cr.set_source_rgba(0.45, 0.88, 1.0, 0.9)
            cr.set_line_width(2.0)
            cr.move_to(roll_x, 0)
            cr.line_to(roll_x, h)
            cr.stroke()

        # Efectos de impacto horizontales (haces de luz y chispas hacia la derecha)
        for ef in self.hit_effects:
            p = ef.age / ef.duration
            inv = 1.0 - p
            r_c, g_c, b_c = ef.color
            beam_w = 135.0 * (0.35 + 0.65 * p)
            beam = cairo.LinearGradient(ef.x, ef.y, ef.x + beam_w, ef.y)
            beam.add_color_stop_rgba(0.0, r_c, g_c, b_c, 0.52 * inv)
            beam.add_color_stop_rgba(0.55, r_c, g_c, b_c, 0.16 * inv)
            beam.add_color_stop_rgba(1.0, r_c, g_c, b_c, 0.0)
            cr.set_source(beam)
            cr.rectangle(ef.x, ef.y - ef.w * 0.42, beam_w, ef.w * 0.84)
            cr.fill()

            rad = max(8.0, ef.w * (0.45 + 0.55 * p))
            glow = cairo.RadialGradient(ef.x, ef.y, 1.0, ef.x, ef.y, rad)
            glow.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.85 * inv)
            glow.add_color_stop_rgba(0.4, r_c, g_c, b_c, 0.52 * inv)
            glow.add_color_stop_rgba(1.0, r_c, g_c, b_c, 0.0)
            cr.set_source(glow)
            cr.arc(ef.x, ef.y, rad, 0, 2 * math.pi)
            cr.fill()

            for dy_s, vx, vy, sz in ef.sparks:
                sx = ef.x + vx * ef.age
                sy = ef.y + dy_s + vy * ef.age
                cr.set_source_rgba(min(1.0, r_c + 0.3), min(1.0, g_c + 0.3), min(1.0, b_c + 0.3), 0.90 * inv)
                cr.arc(sx, sy, sz * (0.4 + 0.6 * inv), 0, 2 * math.pi)
                cr.fill()

        # Teclado vertical en caché (ImageSurface)
        felt_w = 5.0
        kb_vis_w = max(24.0, kb_w - felt_w)
        kb_key = ('vert', self.theme_id, int(kb_w), int(h), self.spanish_names, vis_min, vis_max)
        if self._kb_cache is None or self._kb_cache_key != kb_key:
            ksurf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, int(kb_w)), max(1, int(h)))
            kcr = cairo.Context(ksurf)
            kcr.set_source_rgb(0.03, 0.035, 0.045)
            kcr.rectangle(0, 0, kb_w, h)
            kcr.fill()

            for n in white_notes:
                _, ky, _, kh = self.key_rects[n]
                kgrad = cairo.LinearGradient(0, ky, kb_vis_w, ky)
                if theme['ivory']:
                    kgrad.add_color_stop_rgb(0.00, 0.84, 0.82, 0.78)
                    kgrad.add_color_stop_rgb(0.12, 0.96, 0.94, 0.90)
                    kgrad.add_color_stop_rgb(0.88, 0.91, 0.88, 0.83)
                    kgrad.add_color_stop_rgb(1.00, 0.78, 0.75, 0.70)
                else:
                    kgrad.add_color_stop_rgb(0.00, 0.84, 0.88, 0.93)
                    kgrad.add_color_stop_rgb(0.12, 0.97, 0.98, 1.00)
                    kgrad.add_color_stop_rgb(0.88, 0.87, 0.90, 0.94)
                    kgrad.add_color_stop_rgb(1.00, 0.76, 0.80, 0.86)
                kcr.set_source(kgrad)
                rounded_rect(kcr, 0.0, ky + 0.5, kb_vis_w - 1.0, max(4.0, kh - 1.2), 2.5)
                kcr.fill_preserve()
                kcr.set_source_rgb(0.10, 0.11, 0.14)
                kcr.set_line_width(0.9)
                kcr.stroke()

                kcr.set_source_rgb(0.08, 0.09, 0.12 if n % 12 == 0 else 0.36)
                kcr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                w_fsz = max(9.0, min(13.0, kh * 0.54))
                kcr.set_font_size(w_fsz + 0.6 if n % 12 == 0 else w_fsz)
                txt = midi_to_name(n, self.spanish_names)
                ext = kcr.text_extents(txt)
                kcr.move_to(kb_vis_w - ext.width - 7.0, ky + (kh + ext.height) / 2.0 - 0.5)
                kcr.show_text(txt)

            for n in range(vis_min, vis_max + 1):
                if not is_black(n):
                    continue
                _, ky, bw_k, kh = self.key_rects[n]
                kcr.set_source_rgba(0.0, 0.0, 0.0, 0.35)
                rounded_rect(kcr, 2.0, ky + 2.0, bw_k, kh + 1.0, 2.5)
                kcr.fill()
                bgrad = cairo.LinearGradient(0, ky, bw_k, ky)
                bgrad.add_color_stop_rgb(0.00, 0.22, 0.24, 0.29)
                bgrad.add_color_stop_rgb(0.80, 0.06, 0.07, 0.10)
                bgrad.add_color_stop_rgb(0.92, 0.16, 0.18, 0.22)
                bgrad.add_color_stop_rgb(1.00, 0.04, 0.05, 0.07)
                kcr.set_source(bgrad)
                rounded_rect(kcr, 0.0, ky, bw_k, kh, 2.5)
                kcr.fill_preserve()
                kcr.set_source_rgb(0.02, 0.03, 0.05)
                kcr.set_line_width(0.9)
                kcr.stroke()
                btxt = midi_to_name(n, self.spanish_names)[:-1]
                kcr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                b_fsz = max(8.0, min(11.5, kh * 0.68))
                kcr.set_font_size(b_fsz)
                bext = kcr.text_extents(btxt)
                kcr.set_source_rgba(0.96, 0.98, 1.0, 0.90)
                kcr.move_to(bw_k - bext.width - 6.0, ky + (kh + bext.height) / 2.0 - 0.5)
                kcr.show_text(btxt)

            # Tira de fieltro vertical en el borde derecho del teclado
            fr, fg, fb = theme['felt']
            fgrad = cairo.LinearGradient(kb_vis_w, 0, kb_w, 0)
            fgrad.add_color_stop_rgb(0.0, fr * 0.55, fg * 0.55, fb * 0.55)
            fgrad.add_color_stop_rgb(0.55, fr, fg, fb)
            fgrad.add_color_stop_rgb(1.0, fr * 0.40, fg * 0.40, fb * 0.40)
            kcr.set_source(fgrad)
            kcr.rectangle(kb_vis_w, 0, felt_w, h)
            kcr.fill()

            self._kb_cache = ksurf
            self._kb_cache_key = kb_key

        cr.set_source_surface(self._kb_cache, 0, 0)
        cr.paint()

        # Teclas activas / pulsadas en modo vertical
        active_keys = (
            set(self.pressed_notes.keys())
            | set(self._key_press_anim.keys())
            | target_notes
            | set(self.wrong_flash_notes.keys())
        )
        dirty_blacks: Set[int] = set()
        for n in active_keys:
            if n not in self.key_rects:
                continue
            if is_black(n):
                dirty_blacks.add(n)
                continue
            _, ky, _, kh = self.key_rects[n]
            press_amt = self._key_press_anim.get(n, 1.0 if n in self.pressed_notes else 0.0)
            pressed = (n in self.pressed_notes) or (press_amt > 0.04)
            dx = 2.6 * press_amt
            if n in self.wrong_flash_notes:
                cr.set_source_rgb(0.95, 0.25, 0.25)
            elif pressed:
                rc, gc, bc = self.pressed_notes.get(n) or self._key_press_color.get(n, theme['right'])
                br, bg_c, bb = (0.94, 0.92, 0.88) if theme['ivory'] else (0.94, 0.96, 0.99)
                cr.set_source_rgb(br + (rc - br) * press_amt, bg_c + (gc - bg_c) * press_amt, bb + (bc - bb) * press_amt)
            elif n in target_notes and n in self.step_satisfied_notes:
                cr.set_source_rgb(*theme['hit'])
            else:
                cr.set_source_rgb(0.68, 0.92, 1.00) if not theme['ivory'] else cr.set_source_rgb(1.00, 0.91, 0.62)
            rounded_rect(cr, 0.0, ky + 0.5, max(12.0, kb_vis_w - 1.0 - dx), max(4.0, kh - 1.2), 2.5)
            cr.fill_preserve()
            cr.set_source_rgb(0.10, 0.11, 0.14)
            cr.set_line_width(0.9)
            cr.stroke()
            cr.set_source_rgb(0.08, 0.09, 0.12)
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(max(9.0, min(13.0, kh * 0.54)))
            txt = midi_to_name(n, self.spanish_names)
            ext = cr.text_extents(txt)
            cr.move_to(kb_vis_w - ext.width - 7.0 - dx * 0.5, ky + (kh + ext.height) / 2.0 - 0.5)
            cr.show_text(txt)
            if n - 1 >= vis_min and is_black(n - 1) and (n - 1) in self.key_rects:
                dirty_blacks.add(n - 1)
            if n + 1 <= vis_max and is_black(n + 1) and (n + 1) in self.key_rects:
                dirty_blacks.add(n + 1)

        for n in dirty_blacks:
            _, ky, bw_k, kh = self.key_rects[n]
            press_amt = self._key_press_anim.get(n, 1.0 if n in self.pressed_notes else 0.0)
            pressed = (n in self.pressed_notes) or (press_amt > 0.04)
            dx = 2.0 * press_amt
            if n in self.wrong_flash_notes:
                cr.set_source_rgb(0.90, 0.18, 0.18)
            elif pressed:
                rc, gc, bc = self.pressed_notes.get(n) or self._key_press_color.get(n, theme['right'])
                cr.set_source_rgb(0.10 + (rc - 0.10) * press_amt, 0.11 + (gc - 0.11) * press_amt, 0.14 + (bc - 0.14) * press_amt)
            elif n in target_notes and n in self.step_satisfied_notes:
                cr.set_source_rgb(*theme['hit'])
            elif n in target_notes:
                cr.set_source_rgb(0.22, 0.78, 0.96) if not theme['ivory'] else cr.set_source_rgb(0.96, 0.78, 0.28)
            else:
                cr.set_source_rgb(0.08, 0.09, 0.12)
            rounded_rect(cr, 0.0, ky, max(10.0, bw_k - dx), kh, 2.5)
            cr.fill_preserve()
            cr.set_source_rgb(0.02, 0.03, 0.05)
            cr.set_line_width(0.9)
            cr.stroke()
            btxt = midi_to_name(n, self.spanish_names)[:-1]
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(max(8.0, min(11.5, kh * 0.68)))
            bext = cr.text_extents(btxt)
            cr.set_source_rgba(1.0, 1.0, 1.0, 1.0 if (n in target_notes or pressed) else 0.90)
            cr.move_to(bw_k - bext.width - 6.0 - dx * 0.5, ky + (kh + bext.height) / 2.0 - 0.5)
            cr.show_text(btxt)

        # HUD concierto (desplazado al área de notas) + Toast
        if self.show_concert_hud and self.song:
            cr.save()
            cr.translate(roll_x, 0)
            self._draw_concert_hud(cr, int(roll_w), h)
            cr.restore()

        if self.toast_msg is not None:
            tm_txt, tm_col, tm_age = self.toast_msg
            alpha_tm = min(1.0, tm_age / 0.18) * min(1.0, max(0.0, (2.4 - tm_age) / 0.45))
            if alpha_tm > 0.02:
                cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(13.0)
                ext = cr.text_extents(tm_txt)
                pw, ph = ext.width + 26.0, 32.0
                px = roll_x + (roll_w - pw) / 2.0
                py = h - 52.0
                rounded_rect(cr, px, py, pw, ph, 10.0)
                cr.set_source_rgba(0.04, 0.07, 0.14, 0.90 * alpha_tm)
                cr.fill_preserve()
                cr.set_source_rgba(*tm_col, 0.85 * alpha_tm)
                cr.set_line_width(1.4)
                cr.stroke()
                cr.set_source_rgba(0.97, 0.98, 1.0, alpha_tm)
                cr.move_to(px + 13.0, py + 21.0)
                cr.show_text(tm_txt)

        if self.show_shortcuts_overlay:
            self._draw_shortcuts_overlay(cr, w, h)

    def on_draw(self, widget, cr: cairo.Context):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        theme = THEMES.get(self.theme_id, THEMES['eclipse'])
        if self.vertical_mode:
            self._draw_vertical_mode(cr, w, h, theme)
            return

        roll_h, piano_h, staff_h = self._calcular_layout_canvas(h)
        self._last_layout = (roll_h, piano_h, staff_h)

        bg_surf = self._ensure_bg_cache(w, roll_h)
        cr.set_source_surface(bg_surf, 0, 0)
        cr.paint()

        # Pulso dinámico suave en la corona del eclipse (reactivo a las notas activas)
        if self.theme_id == 'eclipse' and roll_h >= 140:
            cx_e = w * 0.5
            cy_e = roll_h * 0.34
            er_e = max(26.0, min(w * 0.075, roll_h * 0.23))
            breath = 0.5 + 0.5 * math.sin(self._anim_clock * 2.1)
            energy = min(1.0, len(self.pressed_notes) * 0.16)
            pulse_a = 0.05 + 0.07 * breath + 0.14 * energy
            p_rad = cairo.RadialGradient(cx_e, cy_e, er_e * 0.92, cx_e, cy_e, er_e * (2.6 + 0.45 * energy))
            p_rad.add_color_stop_rgba(0.0, 1.00, 0.86, 0.42, pulse_a)
            p_rad.add_color_stop_rgba(0.45, 0.98, 0.56, 0.14, pulse_a * 0.45)
            p_rad.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
            cr.set_source(p_rad)
            cr.rectangle(0, 0, w, roll_h)
            cr.fill()

        # Visualizador sutil de espectro en modo Demo
        if roll_h >= 150 and any(v > 0.02 for v in self._viz_bars):
            vw = min(220.0, w * 0.28)
            vx0 = (w - vw) * 0.5
            vy_base = 34.0
            bar_step = vw / 16.0
            ar, ag, ab = theme['right']
            for bi, val in enumerate(self._viz_bars):
                bh_v = max(2.0, val * 22.0)
                bx_v = vx0 + bi * bar_step + 2.0
                bw_v = max(3.0, bar_step - 4.0)
                rounded_rect(cr, bx_v, vy_base - bh_v, bw_v, bh_v, 2.0)
                cr.set_source_rgba(ar, ag, ab, 0.20 + 0.55 * val)
                cr.fill()

        cr.set_source_rgb(0.03, 0.035, 0.045)
        cr.rectangle(0, roll_h, w, piano_h)
        cr.fill()

        vis_min, vis_max = self._rango_visible()
        white_notes = [n for n in range(vis_min, vis_max + 1) if not is_black(n)]
        white_w = w / max(1, len(white_notes))
        self.key_rects.clear()

        x_map = {}
        for idx, n in enumerate(white_notes):
            x = idx * white_w
            x_map[n] = (x, white_w)
            self.key_rects[n] = (x, roll_h, white_w, piano_h)

        black_w = white_w * 0.62
        black_h = piano_h * 0.62
        for n in range(vis_min, vis_max + 1):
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

        lookahead = self.roll_lookahead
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

            i0 = bisect_left(self._note_starts, t_view - self._max_note_dur - 0.20)
            i1 = bisect_right(self._note_starts, t_view + lookahead + 0.05)
            visibles = [
                n for n in self.song.notes[i0:i1]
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

                vel_f = max(0.38, min(1.0, getattr(n, 'velocity', 85) / 127.0))
                if activo:
                    pad_g = 2.0 + 2.2 * vel_f
                    rounded_rect(cr, bx - pad_g, y_top - pad_g, bw + pad_g * 2.0, bar_h + pad_g * 2.0, 8.5)
                    cr.set_source_rgba(r_c, g_c, b_c, (0.14 + 0.22 * vel_f) * self.roll_opacity)
                    cr.fill()

                rounded_rect(cr, bx, y_top, bw, bar_h, 6.0)
                if activo:
                    grad = cairo.LinearGradient(bx, y_top, bx + bw, y_top)
                    grad.add_color_stop_rgba(0.0, r_c, g_c, b_c, alpha * 0.90)
                    grad.add_color_stop_rgba(0.5, min(1.0, r_c + 0.25), min(1.0, g_c + 0.25), min(1.0, b_c + 0.25), alpha * 0.65)
                    grad.add_color_stop_rgba(1.0, r_c * 0.85, g_c * 0.85, b_c * 0.85, alpha * 0.95)
                    cr.set_source(grad)
                else:
                    cr.set_source_rgba(r_c, g_c, b_c, alpha * 0.85)
                cr.fill_preserve()

                if is_target and not already_hit:
                    cr.set_source_rgba(1.0, 0.96, 0.70, self.roll_opacity)
                    cr.set_line_width(2.4)
                else:
                    cr.set_source_rgba(min(1.0, r_c + 0.45), min(1.0, g_c + 0.45), min(1.0, b_c + 0.45), (0.95 if activo else 0.25) * self.roll_opacity)
                    cr.set_line_width(1.6)
                cr.stroke()

                if activo and self.roll_opacity >= 0.35 and bw >= 8:
                    label = midi_to_name(n.pitch, self.spanish_names)
                    if already_hit:
                        label = f'✓{label}'
                    font_sz = 14.0 if len(label) <= 2 else (11.5 if len(label) == 3 else 10.0)
                    if bar_h < 22.0:
                        font_sz = min(font_sz, max(9.5, bar_h * 0.68))

                    def _measure(txt_s: str, fsz: float) -> Tuple[float, float]:
                        k = (txt_s, int(round(fsz * 2.0)))
                        res = self._text_ext_cache.get(k)
                        if res is None:
                            cr.set_font_size(fsz)
                            ext = cr.text_extents(txt_s)
                            res = (ext.width, ext.height)
                            if len(self._text_ext_cache) < 512:
                                self._text_ext_cache[k] = res
                        return res

                    ew, eh = _measure(label, font_sz)
                    max_txt_w = max(7.0, bw - 3.5)
                    if bar_h >= 15.0:
                        if ew > max_txt_w:
                            font_sz = max(8.5, font_sz * (max_txt_w / max(1.0, ew)))
                            ew, eh = _measure(label, font_sz)
                        cr.set_font_size(font_sz)
                        tx = bx + (bw - ew) / 2.0
                        ty = min(y_bottom - 3.5, y_top + bar_h / 2.0 + eh / 2.0)
                        cr.set_source_rgba(0.0, 0.0, 0.0, 0.88)
                        cr.move_to(tx + 1.0, ty + 1.0)
                        cr.show_text(label)
                        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                        cr.move_to(tx, ty)
                        cr.show_text(label)
                    else:
                        # Nota muy corta/delgada (p. ej. semicorchea F5): píldora legible centrada
                        pill_fsz = max(9.0, min(10.5, font_sz))
                        ew, eh = _measure(label, pill_fsz)
                        pill_w = max(bw, ew + 7.0)
                        pill_h = max(14.5, eh + 5.0)
                        px_c = bx + (bw - pill_w) / 2.0
                        py_c = y_top + (bar_h - pill_h) / 2.0
                        rounded_rect(cr, px_c, py_c, pill_w, pill_h, 4.0)
                        cr.set_source_rgba(0.05, 0.08, 0.14, 0.90 * self.roll_opacity)
                        cr.fill_preserve()
                        cr.set_source_rgba(r_c, g_c, b_c, 0.95 * self.roll_opacity)
                        cr.set_line_width(1.1)
                        cr.stroke()
                        cr.set_font_size(pill_fsz)
                        tx = px_c + (pill_w - ew) / 2.0
                        ty = py_c + (pill_h + eh) / 2.0 - 0.5
                        cr.set_source_rgba(1.0, 1.0, 1.0, self.roll_opacity)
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

        # Teclado 3D cacheado en ImageSurface (reposo) + redibujado solo de teclas activas
        felt_h = 5.0
        key_top_y = roll_h + felt_h
        kb_key = (self.theme_id, int(w), int(piano_h), self.spanish_names, vis_min, vis_max)
        if self._kb_cache is None or self._kb_cache_key != kb_key:
            ksurf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, int(w)), max(1, int(piano_h)))
            kcr = cairo.Context(ksurf)
            fr, fg, fb = theme['felt']
            fgrad = cairo.LinearGradient(0, 0, 0, felt_h)
            fgrad.add_color_stop_rgb(0.0, fr * 0.65, fg * 0.65, fb * 0.65)
            fgrad.add_color_stop_rgb(0.55, fr, fg, fb)
            fgrad.add_color_stop_rgb(1.0, fr * 0.45, fg * 0.45, fb * 0.45)
            kcr.set_source(fgrad)
            kcr.rectangle(0, 0, w, felt_h)
            kcr.fill()

            for n in white_notes:
                kx, _, kw, kh = self.key_rects[n]
                kh_vis = max(20.0, kh - felt_h)
                key_grad = cairo.LinearGradient(kx, felt_h, kx, felt_h + kh_vis)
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
                kcr.set_source(key_grad)
                rounded_rect(kcr, kx + 0.6, felt_h, kw - 1.4, kh_vis - 2.5, 3.0)
                kcr.fill_preserve()
                kcr.set_source_rgb(0.10, 0.11, 0.14)
                kcr.set_line_width(1.0)
                kcr.stroke()
                kcr.set_source_rgba(0.0, 0.0, 0.0, 0.22)
                kcr.rectangle(kx + 1.0, felt_h + kh_vis - 3.0, kw - 2.2, 3.0)
                kcr.fill()
                kcr.set_source_rgb(0.08, 0.09, 0.12 if n % 12 == 0 else 0.36)
                kcr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                w_fsz = max(10.5, min(14.0, kw * 0.36))
                kcr.set_font_size(w_fsz + 0.8 if n % 12 == 0 else w_fsz)
                txt = midi_to_name(n, self.spanish_names)
                ext = kcr.text_extents(txt)
                kcr.move_to(kx + (kw - ext.width) / 2.0, felt_h + kh_vis - 10.0)
                kcr.show_text(txt)

            fshad = cairo.LinearGradient(0, felt_h, 0, felt_h + 9.0)
            fshad.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.45)
            fshad.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.00)
            kcr.set_source(fshad)
            kcr.rectangle(0, felt_h, w, 9.0)
            kcr.fill()

            for n in range(vis_min, vis_max + 1):
                if not is_black(n):
                    continue
                kx, _, kw, kh = self.key_rects[n]
                kh_vis = max(16.0, kh - felt_h)
                kcr.set_source_rgba(0.0, 0.0, 0.0, 0.32)
                rounded_rect(kcr, kx + 2.5, felt_h + 3.0, kw, kh_vis + 2.0, 3.0)
                kcr.fill()
                bgrad = cairo.LinearGradient(kx, felt_h, kx, felt_h + kh_vis)
                bgrad.add_color_stop_rgb(0.00, 0.22, 0.24, 0.29)
                bgrad.add_color_stop_rgb(0.78, 0.06, 0.07, 0.10)
                bgrad.add_color_stop_rgb(0.92, 0.16, 0.18, 0.22)
                bgrad.add_color_stop_rgb(1.00, 0.04, 0.05, 0.07)
                kcr.set_source(bgrad)
                rounded_rect(kcr, kx, felt_h, kw, kh_vis, 3.0)
                kcr.fill_preserve()
                kcr.set_source_rgb(0.02, 0.03, 0.05)
                kcr.set_line_width(1.0)
                kcr.stroke()
                kcr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
                rounded_rect(kcr, kx + 2.2, felt_h + 2.0, max(2.0, kw - 4.4), max(4.0, kh_vis - 14.0), 2.0)
                kcr.fill()
                btxt = midi_to_name(n, self.spanish_names)[:-1]
                self._draw_black_key_label(kcr, kx, kw, felt_h + kh_vis, btxt, 0.90)

            self._kb_cache = ksurf
            self._kb_cache_key = kb_key

        cr.set_source_surface(self._kb_cache, 0, roll_h)
        cr.paint()

        active_keys = (
            set(self.pressed_notes.keys())
            | set(self._key_press_anim.keys())
            | target_notes
            | set(self.wrong_flash_notes.keys())
        )
        dirty_blacks: Set[int] = set()
        for n in active_keys:
            if n not in self.key_rects:
                continue
            if is_black(n):
                dirty_blacks.add(n)
                continue
            kx, ky, kw, kh = self.key_rects[n]
            kh_vis = max(20.0, kh - felt_h)
            press_amt = self._key_press_anim.get(n, 1.0 if n in self.pressed_notes else 0.0)
            pressed = (n in self.pressed_notes) or (press_amt > 0.04)
            dy = 2.8 * press_amt

            if n in self.wrong_flash_notes:
                cr.set_source_rgb(0.95, 0.25, 0.25)
            elif pressed:
                rc, gc, bc = self.pressed_notes.get(n) or self._key_press_color.get(n, theme['right'])
                br, bg_c, bb = (0.94, 0.92, 0.88) if theme['ivory'] else (0.94, 0.96, 0.99)
                mix_r = br + (rc - br) * press_amt
                mix_g = bg_c + (gc - bg_c) * press_amt
                mix_b = bb + (bc - bb) * press_amt
                kgrad = cairo.LinearGradient(kx, key_top_y + dy, kx, key_top_y + kh_vis)
                kgrad.add_color_stop_rgb(0.0, mix_r * 0.85, mix_g * 0.85, mix_b * 0.85)
                kgrad.add_color_stop_rgb(0.45, min(1.0, mix_r + 0.18), min(1.0, mix_g + 0.18), min(1.0, mix_b + 0.18))
                kgrad.add_color_stop_rgb(1.0, min(1.0, mix_r + 0.32), min(1.0, mix_g + 0.32), min(1.0, mix_b + 0.32))
                cr.set_source(kgrad)
            elif n in target_notes and n in self.step_satisfied_notes:
                cr.set_source_rgb(*theme['hit'])
            else:
                cr.set_source_rgb(0.68, 0.92, 1.00) if not theme['ivory'] else cr.set_source_rgb(1.00, 0.91, 0.62)

            rounded_rect(cr, kx + 0.6, key_top_y + dy, kw - 1.4, kh_vis - dy - (0.0 if pressed else 2.5), 3.0)
            cr.fill_preserve()
            cr.set_source_rgb(0.10, 0.11, 0.14)
            cr.set_line_width(1.0)
            cr.stroke()

            if not pressed:
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.22)
                cr.rectangle(kx + 1.0, key_top_y + kh_vis - 3.0, kw - 2.2, 3.0)
                cr.fill()

            cr.set_source_rgb(0.08, 0.09, 0.12)
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(max(11.0, min(14.5, kw * 0.37)))
            txt = midi_to_name(n, self.spanish_names)
            ext = cr.text_extents(txt)
            cr.move_to(kx + (kw - ext.width) / 2.0, key_top_y + kh_vis - 10 + (1.5 if pressed else 0.0))
            cr.show_text(txt)

            # Marcar teclas negras adyacentes para preservar el orden Z sobre esta tecla blanca
            if n - 1 >= vis_min and is_black(n - 1) and (n - 1) in self.key_rects:
                dirty_blacks.add(n - 1)
            if n + 1 <= vis_max and is_black(n + 1) and (n + 1) in self.key_rects:
                dirty_blacks.add(n + 1)

        for n in dirty_blacks:
            kx, ky, kw, kh = self.key_rects[n]
            kh_vis = max(16.0, kh - felt_h)
            press_amt = self._key_press_anim.get(n, 1.0 if n in self.pressed_notes else 0.0)
            pressed = (n in self.pressed_notes) or (press_amt > 0.04)
            dy = 2.2 * press_amt

            cr.set_source_rgba(0.0, 0.0, 0.0, 0.32 - 0.16 * press_amt)
            rounded_rect(cr, kx + 2.5, key_top_y + 3.0, kw, kh_vis + 2.0, 3.0)
            cr.fill()

            if n in self.wrong_flash_notes:
                cr.set_source_rgb(0.90, 0.18, 0.18)
            elif pressed:
                rc, gc, bc = self.pressed_notes.get(n) or self._key_press_color.get(n, theme['right'])
                mr = 0.10 + (rc - 0.10) * press_amt
                mg = 0.11 + (gc - 0.11) * press_amt
                mb = 0.14 + (bc - 0.14) * press_amt
                bgrad = cairo.LinearGradient(kx, key_top_y + dy, kx, key_top_y + kh_vis)
                bgrad.add_color_stop_rgb(0.0, mr * 0.75, mg * 0.75, mb * 0.75)
                bgrad.add_color_stop_rgb(1.0, mr, mg, mb)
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

            if not pressed and n not in self.wrong_flash_notes:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
                rounded_rect(cr, kx + 2.2, key_top_y + 2.0, max(2.0, kw - 4.4), max(4.0, kh_vis - 14.0), 2.0)
                cr.fill()

            btxt = midi_to_name(n, self.spanish_names)[:-1]
            self._draw_black_key_label(
                cr, kx, kw, key_top_y + kh_vis + (1.0 if pressed else 0.0), btxt,
                1.0 if (n in target_notes or pressed) else 0.90,
            )

        # Reflejo luminoso sutil sobre el fieltro al pulsar teclas
        for kn, kcol in self.pressed_notes.items():
            if kn not in self.key_rects:
                continue
            kx, _, kw, _ = self.key_rects[kn]
            fglow = cairo.RadialGradient(kx + kw * 0.5, roll_h + 2.5, 1.0, kx + kw * 0.5, roll_h + 2.5, max(14.0, kw * 0.95))
            fglow.add_color_stop_rgba(0.0, *kcol, 0.55)
            fglow.add_color_stop_rgba(1.0, *kcol, 0.0)
            cr.set_source(fglow)
            cr.rectangle(kx - kw * 0.5, roll_h - 4.0, kw * 2.0, 12.0)
            cr.fill()

        # Etiquetas QWERTY discretas sobre las teclas cuando Modo Teclado PC está activo
        if self.pc_keyboard_mode:
            base_c = 48 + self.pc_octave_shift
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            for semi, q_lbl in QWERTY_PIANO_MAP.values():
                pn = base_c + semi
                if pn not in self.key_rects:
                    continue
                kx, _, kw, kh = self.key_rects[pn]
                is_b = is_black(pn)
                cr.set_font_size(8.5 if is_b else 10.0)
                qext = cr.text_extents(q_lbl)
                bw_q = max(13.0, qext.width + 6.0)
                bh_q = 13.0 if is_b else 15.0
                qx = kx + (kw - bw_q) * 0.5
                qy = (key_top_y + 7.0) if is_b else (key_top_y + kh - felt_h - 38.0)
                rounded_rect(cr, qx, qy, bw_q, bh_q, 3.5)
                cr.set_source_rgba(0.06, 0.10, 0.18, 0.86 if not is_b else 0.90)
                cr.fill_preserve()
                cr.set_source_rgba(0.98, 0.78, 0.24, 0.75)
                cr.set_line_width(0.9)
                cr.stroke()
                cr.set_source_rgba(0.99, 0.90, 0.55, 0.96)
                cr.move_to(qx + (bw_q - qext.width) * 0.5, qy + bh_q - 3.5)
                cr.show_text(q_lbl)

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

        # Divisores horizontales arrastrables (Piano Roll <-> Teclado <-> Partitura)
        accent_rgb = theme['right']
        self._draw_splitter_handle(
            cr,
            float(w),
            float(roll_h),
            active=(self._canvas_drag_split == 'roll_kb'),
            hovered=(self._canvas_hover_split == 'roll_kb'),
            accent_rgb=accent_rgb,
        )
        if staff_h > 0:
            self._draw_splitter_handle(
                cr,
                float(w),
                float(roll_h + piano_h),
                active=(self._canvas_drag_split == 'kb_staff'),
                hovered=(self._canvas_hover_split == 'kb_staff'),
                accent_rgb=accent_rgb,
            )
        if self._canvas_drag_split is not None and h > 0:
            p_roll = int(round(roll_h * 100.0 / h))
            p_kb = int(round(piano_h * 100.0 / h))
            if staff_h > 0:
                p_st = max(0, 100 - p_roll - p_kb)
                badge = f'Roll {p_roll}% · Teclado {p_kb}% · Partitura {p_st}%'
            else:
                badge = f'Roll {p_roll}% · Teclado {p_kb}%'
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11.5)
            bext = cr.text_extents(badge)
            bw, bh = bext.width + 20.0, 24.0
            bx = w - bw - 14.0
            by = (float(roll_h) if self._canvas_drag_split == 'roll_kb' else float(roll_h + piano_h)) - bh - 8.0
            by = max(8.0, min(float(h) - bh - 8.0, by))
            rounded_rect(cr, bx, by, bw, bh, 12.0)
            cr.set_source_rgba(0.04, 0.07, 0.13, 0.90)
            cr.fill_preserve()
            cr.set_source_rgba(*accent_rgb, 0.85)
            cr.set_line_width(1.2)
            cr.stroke()
            cr.set_source_rgba(0.95, 0.98, 1.0, 0.96)
            cr.move_to(bx + 10.0, by + 16.0)
            cr.show_text(badge)

        # Feedback flotante de ritmo (PERFECTO / TEMPRANO / TARDE)
        if self.timing_feedback is not None and roll_h > 90:
            tf_lbl, tf_col, tf_age = self.timing_feedback
            alpha = max(0.0, 1.0 - (tf_age / 0.75))
            rise = tf_age * 28.0
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(14.5)
            ext = cr.text_extents(tf_lbl)
            pw = ext.width + 26.0
            ph = 28.0
            px = (w - pw) / 2.0
            py = roll_h - 42.0 - rise
            rounded_rect(cr, px, py, pw, ph, 14.0)
            cr.set_source_rgba(0.04, 0.07, 0.12, 0.82 * alpha)
            cr.fill_preserve()
            cr.set_source_rgba(*tf_col, 0.90 * alpha)
            cr.set_line_width(1.6)
            cr.stroke()
            cr.set_source_rgba(*tf_col, alpha)
            cr.move_to(px + (pw - ext.width) / 2.0, py + 19.0)
            cr.show_text(tf_lbl)

        # Notificación flotante (Auto-acelerar bucle / Compases difíciles)
        if self.toast_msg is not None and roll_h > 80:
            tm_txt, tm_col, tm_age = self.toast_msg
            alpha = 1.0 if tm_age < 1.8 else max(0.0, 1.0 - (tm_age - 1.8) / 0.6)
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(13.0)
            ext = cr.text_extents(tm_txt)
            pw = ext.width + 28.0
            ph = 32.0
            px = (w - pw) / 2.0
            py = 56.0
            rounded_rect(cr, px, py, pw, ph, 16.0)
            cr.set_source_rgba(0.04, 0.07, 0.13, 0.90 * alpha)
            cr.fill_preserve()
            cr.set_source_rgba(*tm_col, 0.92 * alpha)
            cr.set_line_width(1.6)
            cr.stroke()
            cr.set_source_rgba(0.96, 0.98, 1.0, alpha)
            cr.move_to(px + (pw - ext.width) / 2.0, py + 21.0)
            cr.show_text(tm_txt)

        # Overlay grande de cuenta atrás (1 · 2 · 3 · 4)
        if self.countin_remaining > 0.0 and roll_h > 100:
            beat_num = max(1, min(self.countin_total_beats, self.countin_last_beat + 1))
            cx_ci = w / 2.0
            cy_ci = roll_h / 2.0
            cr.arc(cx_ci, cy_ci, 54.0, 0.0, 2.0 * math.pi)
            cr.set_source_rgba(0.04, 0.07, 0.14, 0.86)
            cr.fill_preserve()
            cr.set_source_rgba(1.00, 0.84, 0.32, 0.95)
            cr.set_line_width(3.0)
            cr.stroke()

            b_str = str(beat_num)
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(48.0)
            eb = cr.text_extents(b_str)
            cr.set_source_rgb(1.0, 0.96, 0.82)
            cr.move_to(cx_ci - eb.width / 2.0 - eb.x_bearing, cy_ci + eb.height / 2.0)
            cr.show_text(b_str)

            sub_ci = 'CUENTA ATRÁS · PREPÁRATE'
            cr.set_font_size(11.5)
            es = cr.text_extents(sub_ci)
            cr.set_source_rgba(0.88, 0.92, 0.98, 0.90)
            cr.move_to(cx_ci - es.width / 2.0, cy_ci + 76.0)
            cr.show_text(sub_ci)

        # Indicador visual de Pedal de Sustain MIDI (CC 64)
        if self.sustain_down and roll_h > 60:
            pw_p, ph_p = 74.0, 24.0
            px_p = w - pw_p - 16.0
            py_p = roll_h - ph_p - 10.0
            rounded_rect(cr, px_p, py_p, pw_p, ph_p, 12.0)
            cr.set_source_rgba(0.05, 0.08, 0.14, 0.85)
            cr.fill_preserve()
            cr.set_source_rgba(1.00, 0.84, 0.32, 0.92)
            cr.set_line_width(1.5)
            cr.stroke()
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(10.5)
            ep = cr.text_extents('PEDAL')
            cr.set_source_rgb(1.00, 0.88, 0.45)
            cr.move_to(px_p + (pw_p - ep.width) / 2.0, py_p + 16.0)
            cr.show_text('PEDAL')

        # Ventana flotante de Atajos de Teclado (? / F1)
        if self.show_shortcuts_overlay:
            self._draw_shortcuts_overlay(cr, w, h)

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

            if self.is_new_record:
                tip_r = '✨ ¡NUEVO RÉCORD PERSONAL GUARDADO!'
                cr.set_source_rgb(0.20, 0.94, 0.65)
            else:
                tip_r = 'Pulsa ⏮ Reiniciar para mejorar tu récord'
                cr.set_source_rgb(0.58, 0.64, 0.74)
            cr.set_font_size(11.5)
            e4 = cr.text_extents(tip_r)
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

        # Mapa de calor de errores por compás (franja inferior roja/ámbar)
        err_map = self.progress.obtener_errores_compas(self._song_key())
        for em, ec in self.session_bar_errors.items():
            if ec > 0:
                err_map[em] = err_map.get(em, 0) + ec
        if err_map:
            max_err = max(err_map.values())
            for em, ec in err_map.items():
                if em > total_m:
                    continue
                t0 = self._measure_to_time(em)
                t1 = self._measure_to_time(em + 1) if em < total_m else c.duration
                ex0 = pad_x + (t0 / c.duration) * uw
                ex1 = max(ex0 + 3.0, pad_x + (t1 / c.duration) * uw)
                ratio = min(1.0, ec / max(1, max_err))
                alpha_h = 0.28 + 0.58 * ratio
                if ratio >= 0.6:
                    cr.set_source_rgba(1.00, 0.24, 0.30, alpha_h)
                else:
                    cr.set_source_rgba(0.98, 0.62, 0.18, alpha_h)
                cr.rectangle(ex0, bar_y + bar_h - 5.0, ex1 - ex0, 4.5)
                cr.fill()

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

        # Tooltip flotante al pasar el ratón sobre la barra de tiempo
        if self._timeline_hover_x is not None and self.song and self.song.duration > 0:
            hx = max(pad_x, min(w - pad_x, self._timeline_hover_x))
            ht = self._timeline_x_to_time(hx, w)
            hm = self._time_to_measure(ht)
            mins = int(ht) // 60
            secs = int(ht) % 60
            errs = self.progress.obtener_errores_compas(self._song_key()).get(hm, 0) + self.session_bar_errors.get(hm, 0)
            tip = f'c.{hm} · {mins}:{secs:02d}' + (f' · {errs} fallos' if errs > 0 else '')
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.45)
            cr.set_line_width(1.0)
            cr.move_to(hx, bar_y)
            cr.line_to(hx, bar_y + bar_h)
            cr.stroke()
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(10.0)
            text = cr.text_extents(tip)
            tw = text.width + 14.0
            th = 17.0
            tx = max(pad_x, min(w - pad_x - tw, hx - tw * 0.5))
            ty = max(2.0, bar_y + (bar_h - th) * 0.5)
            rounded_rect(cr, tx, ty, tw, th, 8.0)
            cr.set_source_rgba(0.04, 0.07, 0.13, 0.92)
            cr.fill_preserve()
            cr.set_source_rgba(0.22, 0.78, 1.0, 0.85)
            cr.set_line_width(1.0)
            cr.stroke()
            cr.set_source_rgba(0.95, 0.98, 1.0, 0.96)
            cr.move_to(tx + 7.0, ty + 12.2)
            cr.show_text(tip)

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
        self._timeline_hover_x = event.x
        if not self._timeline_drag_mode or not self.song or self.song.duration <= 0:
            self.timeline.queue_draw()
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

    def on_timeline_leave(self, widget, event):
        self._timeline_hover_x = None
        self.timeline.queue_draw()
        return False

    def _nota_en_punto(self, x: float, y: float) -> Optional[int]:
        for n, (kx, ky, kw, kh) in self.key_rects.items():
            if is_black(n) and kx <= x <= kx + kw and ky <= y <= ky + kh:
                return n
        for n, (kx, ky, kw, kh) in self.key_rects.items():
            if not is_black(n) and kx <= x <= kx + kw and ky <= y <= ky + kh:
                return n
        return None

    def _on_lib_paned_allocate(self, paned, alloc):
        if not self._lib_paned_init and alloc.width > 400:
            self._lib_paned_init = True
            self._lib_paned_syncing = True
            pos = max(320, alloc.width - self.lib_preview_width)
            paned.set_position(pos)
            self._lib_paned_syncing = False

    def _on_lib_paned_pos_changed(self, paned, _pspec):
        if self._lib_paned_syncing or not self._lib_paned_init:
            return
        alloc_w = paned.get_allocated_width()
        if alloc_w <= 400:
            return
        pw = max(260, min(640, alloc_w - paned.get_position()))
        if pw == self.lib_preview_width:
            return
        self.lib_preview_width = pw
        if self._lib_save_timer_id:
            GLib.source_remove(self._lib_save_timer_id)
        self._lib_save_timer_id = GLib.timeout_add(260, self._guardar_ancho_biblioteca)

    def _guardar_ancho_biblioteca(self):
        self._lib_save_timer_id = 0
        self.settings.update(lib_preview_width=int(self.lib_preview_width))
        return False

    def on_reset_layout(self, _btn=None):
        self.piano_ratio = 0.21
        self.staff_ratio = 0.34
        self.lib_preview_width = 380
        self.settings.update(
            piano_ratio=self.piano_ratio,
            staff_ratio=self.staff_ratio,
            lib_preview_width=self.lib_preview_width,
        )
        if hasattr(self, 'lib_paned'):
            alloc_w = self.lib_paned.get_allocated_width()
            if alloc_w > 400:
                self._lib_paned_syncing = True
                self.lib_paned.set_position(max(320, alloc_w - self.lib_preview_width))
                self._lib_paned_syncing = False
        self._show_toast('↕ Tamaños de paneles restablecidos', (0.22, 0.78, 1.00))
        self.canvas.queue_draw()

    def _splitter_en_y(self, y: float) -> Optional[str]:
        if self.vertical_mode:
            return None
        h = self.canvas.get_allocated_height()
        if h <= 0:
            return None
        roll_h, piano_h, staff_h = self._calcular_layout_canvas(h)
        if staff_h > 0 and abs(y - (roll_h + piano_h)) <= 7.0:
            return 'kb_staff'
        if abs(y - roll_h) <= 7.0:
            return 'roll_kb'
        return None

    def _set_canvas_cursor(self, cursor_name: Optional[str]):
        win = self.canvas.get_window()
        if win is None:
            return
        if cursor_name is None:
            win.set_cursor(None)
            return
        display = win.get_display()
        cur = Gdk.Cursor.new_from_name(display, cursor_name)
        if cur is None:
            cur = Gdk.Cursor.new_for_display(display, Gdk.CursorType.SB_V_DOUBLE_ARROW)
        win.set_cursor(cur)

    def on_canvas_press(self, widget, event):
        if event.button == 1:
            split = self._splitter_en_y(event.y)
            if split is not None:
                if event.type == Gdk.EventType._2BUTTON_PRESS:
                    if split == 'roll_kb':
                        self.piano_ratio = 0.21
                    else:
                        self.staff_ratio = 0.34
                    self._canvas_drag_split = None
                    self.settings.update(
                        piano_ratio=round(self.piano_ratio, 4),
                        staff_ratio=round(self.staff_ratio, 4),
                    )
                    self._show_toast('↕ Altura restablecida', (0.22, 0.78, 1.00))
                    self.canvas.queue_draw()
                    return True
                self._canvas_drag_split = split
                self._canvas_hover_split = split
                self._set_canvas_cursor('row-resize')
                self.canvas.queue_draw()
                return True
        n = self._nota_en_punto(event.x, event.y)
        if n is not None:
            self._mouse_note = n
            self._procesar_nota_pulsada(n)
            if self.use_pc_audio or self.midi_out is None:
                self.pc_synth.note_on(n, 85)
            self.canvas.queue_draw()

    def on_canvas_motion(self, widget, event):
        h = widget.get_allocated_height()
        if h <= 0:
            return False
        if self._canvas_drag_split is not None:
            min_roll = 110
            min_piano = 96
            min_staff = 115
            roll_h, piano_h, staff_h = self._calcular_layout_canvas(h)
            if self._canvas_drag_split == 'roll_kb':
                max_piano = max(min_piano, h - staff_h - min_roll)
                new_piano = max(min_piano, min(max_piano, int(round((h - staff_h) - event.y))))
                self.piano_ratio = max(0.13, min(0.45, new_piano / float(h)))
            elif self._canvas_drag_split == 'kb_staff' and staff_h > 0:
                max_staff = max(min_staff, h - min_roll - min_piano)
                new_staff = max(min_staff, min(max_staff, int(round(h - event.y))))
                self.staff_ratio = max(0.16, min(0.55, new_staff / float(h)))
                # Si el roll llega al mínimo, ajustar ligeramente el teclado para no desbordar
                if h - new_staff - piano_h < min_roll:
                    adj_piano = max(min_piano, h - new_staff - min_roll)
                    self.piano_ratio = max(0.13, min(0.45, adj_piano / float(h)))
            self.canvas.queue_draw()
            return True

        if self._mouse_note is not None:
            n = self._nota_en_punto(event.x, event.y)
            if n != self._mouse_note:
                prev_m = self._mouse_note
                if self.use_pc_audio or self.midi_out is None:
                    self.pc_synth.note_off(prev_m)
                self.pressed_notes.pop(prev_m, None)
                self._mouse_note = n
                if n is not None:
                    self._procesar_nota_pulsada(n)
                    if self.use_pc_audio or self.midi_out is None:
                        self.pc_synth.note_on(n, 85)
                self.canvas.queue_draw()
            return True

        hover = self._splitter_en_y(event.y)
        if hover != self._canvas_hover_split:
            self._canvas_hover_split = hover
            self._set_canvas_cursor('row-resize' if hover is not None else None)
            self.canvas.queue_draw()
        return False

    def on_canvas_leave(self, widget, event):
        if self._canvas_drag_split is None and self._canvas_hover_split is not None:
            self._canvas_hover_split = None
            self._set_canvas_cursor(None)
            self.canvas.queue_draw()
        return False

    def on_canvas_release(self, widget, event):
        if self._canvas_drag_split is not None:
            self._canvas_drag_split = None
            self.settings.update(
                piano_ratio=round(self.piano_ratio, 4),
                staff_ratio=round(self.staff_ratio, 4),
            )
            self._canvas_hover_split = self._splitter_en_y(event.y)
            self._set_canvas_cursor('row-resize' if self._canvas_hover_split is not None else None)
            self.canvas.queue_draw()
            return True
        if self._mouse_note is not None:
            mn = self._mouse_note
            self._mouse_note = None
            if self.use_pc_audio or self.midi_out is None:
                self.pc_synth.note_off(mn)
            self.pressed_notes.pop(mn, None)
            self.canvas.queue_draw()
            return True
        for n in list(self.pressed_notes.keys()):
            if self.use_pc_audio or self.midi_out is None:
                self.pc_synth.note_off(n)
        self.pressed_notes.clear()
        self.canvas.queue_draw()

    def on_key_press(self, widget, event):
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Entry, Gtk.SpinButton)):
            return False

        kv = event.keyval
        if kv == Gdk.KEY_Escape:
            if self.stream_clean_mode:
                self._set_stream_clean(False)
                return True
            if hasattr(self, 'btn_opts') and self.btn_opts.get_active():
                self.btn_opts.set_active(False)
                return True
            if self.show_shortcuts_overlay:
                self.show_shortcuts_overlay = False
                self.canvas.queue_draw()
                return True
            if self.stack.get_visible_child_name() == 'biblioteca':
                if hasattr(self, 'lib_search') and self.lib_search.get_text():
                    self.lib_search.set_text('')
                else:
                    self.btn_library.set_active(False)
                return True

        if kv in (Gdk.KEY_question, Gdk.KEY_F1):
            if self.stack.get_visible_child_name() == 'piano':
                self._toggle_shortcuts_overlay()
                return True

        if kv in (Gdk.KEY_b, Gdk.KEY_B):
            self.btn_library.set_active(not self.btn_library.get_active())
            return True

        if self.stack.get_visible_child_name() == 'biblioteca':
            if kv == Gdk.KEY_slash and hasattr(self, 'lib_search'):
                self.lib_search.grab_focus()
                return True
            return False

        if self.stack.get_visible_child_name() != 'piano':
            return False

        if kv in (Gdk.KEY_v, Gdk.KEY_V) and not self.pc_keyboard_mode and not (event.state & Gdk.ModifierType.CONTROL_MASK):
            if hasattr(self, 'chk_vertical'):
                self.chk_vertical.set_active(not self.vertical_mode)
            return True

        if kv in (Gdk.KEY_h, Gdk.KEY_H) and not self.pc_keyboard_mode and not (event.state & Gdk.ModifierType.CONTROL_MASK):
            self._set_stream_clean(not self.stream_clean_mode)
            return True

        if kv in (Gdk.KEY_k, Gdk.KEY_K) and not (event.state & Gdk.ModifierType.CONTROL_MASK):
            if hasattr(self, 'btn_pc_mode'):
                self.btn_pc_mode.set_active(not self.btn_pc_mode.get_active())
            return True

        if self.pc_keyboard_mode:
            if kv == Gdk.KEY_Escape:
                self.btn_pc_mode.set_active(False)
                return True
            if kv in (Gdk.KEY_bracketleft, Gdk.KEY_F2):
                self.pc_octave_shift = max(-12, self.pc_octave_shift - 12)
                self._show_toast(f'⌨ Octava QWERTY: C{3 + self.pc_octave_shift // 12}–E{5 + self.pc_octave_shift // 12}', (0.98, 0.78, 0.24))
                self.canvas.queue_draw()
                return True
            if kv in (Gdk.KEY_bracketright, Gdk.KEY_F3):
                self.pc_octave_shift = min(12, self.pc_octave_shift + 12)
                self._show_toast(f'⌨ Octava QWERTY: C{3 + self.pc_octave_shift // 12}–E{5 + self.pc_octave_shift // 12}', (0.98, 0.78, 0.24))
                self.canvas.queue_draw()
                return True
            kv_low = Gdk.keyval_to_lower(kv)
            if kv_low in QWERTY_PIANO_MAP:
                if kv_low not in self._qwerty_held:
                    semi, _ = QWERTY_PIANO_MAP[kv_low]
                    pitch = 48 + self.pc_octave_shift + semi
                    if MIN_NOTE <= pitch <= MAX_NOTE:
                        self._qwerty_held[kv_low] = pitch
                        self._procesar_nota_pulsada(pitch)
                        if self.use_pc_audio or self.midi_out is None:
                            self.pc_synth.note_on(pitch, 88)
                        self.canvas.queue_draw()
                return True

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
        if kv in (Gdk.KEY_m, Gdk.KEY_M):
            self.chk_metronome.set_active(not self.chk_metronome.get_active())
            return True
        if kv in (Gdk.KEY_f, Gdk.KEY_F):
            self.chk_ghost.set_active(not self.chk_ghost.get_active())
            return True
        if kv in (Gdk.KEY_d, Gdk.KEY_D):
            self.on_loop_hardest_bars()
            return True
        return False

    def on_key_release(self, widget, event):
        kv_low = Gdk.keyval_to_lower(event.keyval)
        pitch = self._qwerty_held.pop(kv_low, None)
        if pitch is not None:
            if self.use_pc_audio or self.midi_out is None:
                self.pc_synth.note_off(pitch)
            self.pressed_notes.pop(pitch, None)
            self.canvas.queue_draw()
            return True
        return False

    def on_pc_mode_toggled(self, btn):
        self.pc_keyboard_mode = btn.get_active()
        if not self.pc_keyboard_mode:
            for p in list(self._qwerty_held.values()):
                if self.use_pc_audio or self.midi_out is None:
                    self.pc_synth.note_off(p)
                self.pressed_notes.pop(p, None)
            self._qwerty_held.clear()
        else:
            if self.midi_out is None and not self.use_pc_audio and hasattr(self, 'chk_pc_audio'):
                self.chk_pc_audio.set_active(True)
            self._show_toast('⌨ Modo Teclado PC activo (Z–M y Q–P · [ / ] octava · K salir)', (0.98, 0.78, 0.24))
        if self.midi_in is not None:
            btn.set_label('🎹 MIDI · QWERTY' if self.pc_keyboard_mode else '🎹 MIDI')
        else:
            btn.set_label('⌨ QWERTY ON' if self.pc_keyboard_mode else '💻 Modo PC')
        self.canvas.queue_draw()

    def on_toggle_play(self, *_):
        self.playing = not self.playing
        self.btn_play.set_label('⏸ Pausar' if self.playing else '▶ Iniciar')
        if self.playing:
            self.show_score_banner = False
            self.is_new_record = False
            self._last_metro_beat = -1
            if self.mode == 'normal' and self.current_time <= 0.05:
                self.normal_hit_notes.clear()
                self.streak = 0
                self.normal_max_streak = 0
                if self.metronome_enabled:
                    self.waiting_first_note = False
                    self._iniciar_cuenta_atras()
                else:
                    self.waiting_first_note = True
            elif self.mode == 'normal' and self.metronome_enabled:
                self._iniciar_cuenta_atras()
            elif self.mode == 'demo':
                self._forzar_voz_piano_yamaha()
                if self.metronome_enabled:
                    self._iniciar_cuenta_atras()
        else:
            self.waiting_first_note = False
            self.countin_remaining = 0.0
            self.detener_notas_salida()
            if self.mode == 'demo':
                self.pressed_notes.clear()

    def on_metronome_toggled(self, chk):
        self.metronome_enabled = chk.get_active()
        self._last_metro_beat = -1
        if not self.metronome_enabled:
            self.countin_remaining = 0.0
        self._show_toast(
            '⏱ Metrónomo activado' if self.metronome_enabled else '⏱ Metrónomo desactivado',
            (0.98, 0.78, 0.20) if self.metronome_enabled else (0.58, 0.64, 0.74),
        )

    def on_ghost_hand_toggled(self, chk):
        self.ghost_hand = chk.get_active()
        if not self.ghost_hand:
            self.detener_notas_salida()
        self._show_toast(
            '👻 Mano fantasma activada' if self.ghost_hand else '👻 Mano fantasma desactivada',
            (0.30, 0.92, 0.96) if self.ghost_hand else (0.58, 0.64, 0.74),
        )

    def on_auto_ramp_toggled(self, chk):
        self.auto_ramp = chk.get_active()
        self._show_toast(
            '📈 Auto-acelerar bucle activado (+5% si ≥95%)' if self.auto_ramp else '📈 Auto-acelerar bucle desactivado',
            (0.20, 0.94, 0.65) if self.auto_ramp else (0.58, 0.64, 0.74),
        )

    def on_loop_hardest_bars(self, *_):
        if not self.song:
            return
        rango = self.progress.obtener_peor_rango(
            self._song_key(),
            self.song.total_measures,
            ancho=3,
            extra_errors=self.session_bar_errors,
        )
        if rango is None:
            self._show_toast('🎯 Aún no hay fallos registrados en esta canción', (0.58, 0.64, 0.74))
            return
        b_start, b_end, total_err = rango
        self.loop_start_bar = b_start
        self.loop_end_bar = b_end
        self.loop_enabled = True
        self._sync_loop_ui()
        self._saltar_a_compas(b_start)
        self._show_toast(
            f'🎯 Bucle en compases difíciles: {b_start}–{b_end} ({total_err} fallos)',
            (1.00, 0.42, 0.48),
        )

    def on_pc_audio_toggled(self, chk):
        self.use_pc_audio = chk.get_active()
        if not self.use_pc_audio:
            self.pc_synth.all_notes_off()

    def on_mode_btn_toggled(self, btn, mode_id: str):
        if not btn.get_active():
            return
        self.mode = mode_id
        self.waiting_first_note = False
        self.countin_remaining = 0.0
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

    def _guardar_preferencias(self):
        self.settings.update(
            theme_id=self.theme_id,
            show_concert_hud=self.show_concert_hud,
            show_staff=self.show_staff,
            staff_style=self.staff_style,
            roll_opacity=self.roll_opacity,
            spanish_names=self.spanish_names,
            ghost_hand=self.ghost_hand,
            metronome_enabled=self.metronome_enabled,
            auto_ramp=self.auto_ramp,
            speed_pct=int(round(self.speed * 100)),
            last_song_path=self.current_song_path or '',
            sf2_path=self.sf2_path,
            audio_volume=self.audio_volume,
            reverb_pct=self.reverb_pct,
            roll_lookahead=self.roll_lookahead,
            auto_fit_range=self.auto_fit_range,
            vertical_mode=self.vertical_mode,
            favorite_songs=sorted(self._favorites),
            lib_category=self._lib_category,
            lib_sort=self._lib_sort,
        )

    def al_cerrar(self, *_):
        self._midi_poll_stop.set()
        self._volcar_errores_sesion()
        self._guardar_preferencias()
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
