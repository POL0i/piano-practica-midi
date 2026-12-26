"""Almacenamiento local de progreso, récords, mapa de calor y preferencias de usuario."""

import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


DATA_DIR = Path.home() / '.local' / 'share' / 'piano-neon'
DEFAULT_PROGRESS_PATH = DATA_DIR / 'progreso.json'
DEFAULT_SETTINGS_PATH = DATA_DIR / 'ajustes.json'

DEFAULT_SETTINGS: Dict[str, Any] = {
    'theme_id': 'eclipse',
    'show_concert_hud': True,
    'show_staff': True,
    'staff_style': 'parchment',
    'roll_opacity': 1.0,
    'spanish_names': False,
    'ghost_hand': True,
    'metronome_enabled': False,
    'auto_ramp': False,
    'speed_pct': 100,
    'last_song_path': '',
    'piano_ratio': 0.21,
    'staff_ratio': 0.34,
    'lib_preview_width': 380,
    'sf2_path': '',
    'audio_volume': 100,
    'reverb_pct': 28,
    'roll_lookahead': 3.0,
    'auto_fit_range': False,
    'vertical_mode': False,
    'favorite_songs': [],
    'lib_category': 'all',
    'lib_sort': 'default',
}


class SettingsStore:
    """Guarda y restaura preferencias visuales y de práctica en ajustes.json."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path is not None else DEFAULT_SETTINGS_PATH
        self.values: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self):
        self.values = dict(DEFAULT_SETTINGS)
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k in DEFAULT_SETTINGS:
                    if k in raw:
                        self.values[k] = raw[k]
        except Exception:
            pass

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(
                json.dumps(self.values, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            tmp.replace(self.path)
        except Exception:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, DEFAULT_SETTINGS.get(key, default))

    def update(self, **kwargs):
        changed = False
        for k, v in kwargs.items():
            if k in DEFAULT_SETTINGS and self.values.get(k) != v:
                self.values[k] = v
                changed = True
        if changed:
            self.save()


class ProgressStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path is not None else DEFAULT_PROGRESS_PATH
        self.data: Dict[str, dict] = {'songs': {}}
        self.load()

    def load(self):
        if not self.path.is_file():
            self.data = {'songs': {}}
            return
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(raw, dict) and isinstance(raw.get('songs'), dict):
                self.data = raw
            else:
                self.data = {'songs': {}}
        except Exception:
            self.data = {'songs': {}}

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            tmp.replace(self.path)
        except Exception:
            pass

    def _entry(self, song_key: str) -> dict:
        songs = self.data.setdefault('songs', {})
        entry = songs.get(song_key)
        if not isinstance(entry, dict):
            entry = {'hands': {}, 'bar_errors': {}}
            songs[song_key] = entry
        entry.setdefault('hands', {})
        entry.setdefault('bar_errors', {})
        return entry

    def registrar_errores_sesion(self, song_key: str, bar_errors: Dict[int, int]):
        if not song_key or not bar_errors:
            return
        entry = self._entry(song_key)
        stored = entry['bar_errors']
        changed = False
        for m, cnt in bar_errors.items():
            if cnt > 0 and m >= 1:
                k = str(int(m))
                stored[k] = int(stored.get(k, 0)) + int(cnt)
                changed = True
        if changed:
            self.save()

    def registrar_resultado(
        self,
        song_key: str,
        hand: str,
        pct: float,
        streak: int,
        speed_pct: int,
        bar_errors: Optional[Dict[int, int]] = None,
    ) -> bool:
        """Guarda una sesión de Modo Normal y devuelve True si superó el récord de precisión."""
        if not song_key:
            return False
        entry = self._entry(song_key)
        hands = entry['hands']
        prev = hands.get(hand)
        prev_best = float(prev.get('best_pct', -1.0)) if isinstance(prev, dict) else -1.0
        is_new_record = pct > prev_best + 0.05

        rec = prev if isinstance(prev, dict) else {
            'best_pct': 0.0,
            'best_streak': 0,
            'best_speed': 0,
            'plays': 0,
            'last_played': '',
        }
        rec['best_pct'] = round(max(float(rec.get('best_pct', 0.0)), float(pct)), 1)
        rec['best_streak'] = max(int(rec.get('best_streak', 0)), int(streak))
        if pct >= 80.0 or int(rec.get('best_speed', 0)) == 0:
            rec['best_speed'] = max(int(rec.get('best_speed', 0)), int(speed_pct))
        rec['plays'] = int(rec.get('plays', 0)) + 1
        rec['last_played'] = date.today().isoformat()
        hands[hand] = rec

        if bar_errors:
            stored = entry['bar_errors']
            for m, cnt in bar_errors.items():
                if cnt > 0 and m >= 1:
                    k = str(int(m))
                    stored[k] = int(stored.get(k, 0)) + int(cnt)

        self.save()
        return is_new_record

    def obtener_mejor(self, song_key: str, hand: Optional[str] = None) -> Optional[dict]:
        if not song_key:
            return None
        entry = self.data.get('songs', {}).get(song_key)
        if not isinstance(entry, dict):
            return None
        hands = entry.get('hands', {})
        if not isinstance(hands, dict) or not hands:
            return None
        if hand is not None:
            rec = hands.get(hand)
            return dict(rec) if isinstance(rec, dict) else None
        best_rec = None
        for rec in hands.values():
            if not isinstance(rec, dict):
                continue
            if best_rec is None or float(rec.get('best_pct', 0.0)) > float(best_rec.get('best_pct', 0.0)):
                best_rec = rec
        return dict(best_rec) if best_rec is not None else None

    def obtener_errores_compas(self, song_key: str) -> Dict[int, int]:
        if not song_key:
            return {}
        entry = self.data.get('songs', {}).get(song_key)
        if not isinstance(entry, dict):
            return {}
        raw = entry.get('bar_errors', {})
        out: Dict[int, int] = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                try:
                    mi = int(k)
                    vi = int(v)
                    if mi >= 1 and vi > 0:
                        out[mi] = vi
                except (TypeError, ValueError):
                    continue
        return out

    def obtener_peor_rango(
        self,
        song_key: str,
        total_measures: int,
        ancho: int = 3,
        extra_errors: Optional[Dict[int, int]] = None,
    ) -> Optional[Tuple[int, int, int]]:
        """Encuentra la ventana de `ancho` compases consecutivos con más errores."""
        if total_measures < 1:
            return None
        combinado = self.obtener_errores_compas(song_key)
        if extra_errors:
            for m, cnt in extra_errors.items():
                if cnt > 0 and 1 <= m <= total_measures:
                    combinado[m] = combinado.get(m, 0) + int(cnt)
        if not combinado:
            return None

        w = max(1, min(ancho, total_measures))
        mejor_inicio = 1
        mejor_fin = w
        mejor_suma = 0
        for inicio in range(1, total_measures - w + 2):
            fin = inicio + w - 1
            suma = sum(combinado.get(m, 0) for m in range(inicio, fin + 1))
            if suma > mejor_suma:
                mejor_suma = suma
                mejor_inicio = inicio
                mejor_fin = fin

        if mejor_suma <= 0:
            return None
        return (mejor_inicio, mejor_fin, mejor_suma)
