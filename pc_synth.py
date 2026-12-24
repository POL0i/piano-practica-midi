"""Motor de audio PC: puente ctypes a Rust (cpal + synth/SF2) con fallback a paplay."""

import ctypes
import subprocess
import threading
from pathlib import Path
from typing import Dict, List, Optional
import numpy as np

BASE_DIR = Path(__file__).resolve().parent


def _buscar_lib_rust() -> Optional[Path]:
    candidatos = [
        BASE_DIR / 'libpiano_audio_rs.so',
        BASE_DIR / 'piano_audio_rs' / 'target' / 'release' / 'libpiano_audio_rs.so',
    ]
    for c in candidatos:
        if c.is_file():
            return c
    return None


def listar_soundfonts(extra_path: Optional[str] = None) -> List[Path]:
    """Devuelve todos los archivos .sf2 detectados en carpetas estándar + ruta personalizada."""
    carpetas = [
        BASE_DIR / 'soundfonts',
        Path.home() / '.local' / 'share' / 'piano-neon',
        Path('/usr/share/sounds/sf2'),
    ]
    vistos = set()
    encontrados: List[Path] = []
    if extra_path:
        ep = Path(extra_path)
        if ep.is_file() and ep.suffix.lower() == '.sf2':
            r = str(ep.resolve())
            vistos.add(r)
            encontrados.append(ep)
    for carp in carpetas:
        if not carp.is_dir():
            continue
        for sf in sorted(carp.glob('*.sf2')):
            r = str(sf.resolve())
            if r not in vistos:
                vistos.add(r)
                encontrados.append(sf)
    return encontrados

def _buscar_soundfont() -> Optional[Path]:
    sf2s = listar_soundfonts()
    return sf2s[0] if sf2s else None


class RustAudioSynth:
    """Wrapper ctypes de baja latencia sobre libpiano_audio_rs.so (cpal + synth/SF2)."""

    def __init__(self, lib_path: Path):
        self._lib = ctypes.CDLL(str(lib_path))
        self._lib.piano_audio_new.restype = ctypes.c_void_p
        self._lib.piano_audio_free.argtypes = [ctypes.c_void_p]
        self._lib.piano_audio_start.argtypes = [ctypes.c_void_p]
        self._lib.piano_audio_start.restype = ctypes.c_int
        self._lib.piano_audio_stop.argtypes = [ctypes.c_void_p]
        self._lib.piano_audio_note_on.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self._lib.piano_audio_note_off.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._lib.piano_audio_set_sustain.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._lib.piano_audio_play_click.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._lib.piano_audio_all_notes_off.argtypes = [ctypes.c_void_p]
        self._lib.piano_audio_load_sf2.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self._lib.piano_audio_load_sf2.restype = ctypes.c_int
        self._lib.piano_audio_has_sf2.argtypes = [ctypes.c_void_p]
        self._lib.piano_audio_has_sf2.restype = ctypes.c_int
        self._has_vol = hasattr(self._lib, 'piano_audio_set_volume')
        if self._has_vol:
            self._lib.piano_audio_set_volume.argtypes = [ctypes.c_void_p, ctypes.c_float]
        self._has_rev = hasattr(self._lib, 'piano_audio_set_reverb')
        if self._has_rev:
            self._lib.piano_audio_set_reverb.argtypes = [ctypes.c_void_p, ctypes.c_float]
        self._has_unload = hasattr(self._lib, 'piano_audio_unload_sf2')
        if self._has_unload:
            self._lib.piano_audio_unload_sf2.argtypes = [ctypes.c_void_p]

        self._ptr = self._lib.piano_audio_new()
        if not self._ptr:
            raise RuntimeError('No se pudo inicializar PianoAudioEngine en Rust')
        self.running = False
        self.sf2_name: Optional[str] = None
        self.sf2_path: Optional[str] = None
        self.volume: float = 1.0
        self.reverb: float = 0.28

    @property
    def backend_name(self) -> str:
        if self.sf2_name:
            return f'Rust · SF2 ({self.sf2_name})'
        return 'Rust · cpal (baja latencia)'

    def load_soundfont(self, path: Path) -> bool:
        if not self._ptr:
            return False
        ok = bool(self._lib.piano_audio_load_sf2(self._ptr, str(path).encode('utf-8')))
        if ok:
            self.sf2_name = Path(path).stem
            self.sf2_path = str(path)
        return ok

    def unload_soundfont(self):
        if self._ptr and self._has_unload:
            self._lib.piano_audio_unload_sf2(self._ptr)
        self.sf2_name = None
        self.sf2_path = None

    def set_volume(self, vol: float):
        self.volume = max(0.0, min(1.8, float(vol)))
        if self._ptr and self._has_vol:
            self._lib.piano_audio_set_volume(self._ptr, ctypes.c_float(self.volume))

    def set_reverb(self, mix: float):
        self.reverb = max(0.0, min(1.0, float(mix)))
        if self._ptr and self._has_rev:
            self._lib.piano_audio_set_reverb(self._ptr, ctypes.c_float(self.reverb))

    def start(self):
        if self.running or not self._ptr:
            return
        if self._lib.piano_audio_start(self._ptr):
            self.running = True

    def note_on(self, pitch: int, velocity: int = 80):
        if not self._ptr:
            return
        if not self.running:
            self.start()
        self._lib.piano_audio_note_on(self._ptr, int(pitch), int(velocity))

    def note_off(self, pitch: int):
        if self._ptr:
            self._lib.piano_audio_note_off(self._ptr, int(pitch))

    def set_sustain(self, down: bool):
        if self._ptr:
            self._lib.piano_audio_set_sustain(self._ptr, 1 if down else 0)

    def play_click(self, accent: bool = False):
        if not self._ptr:
            return
        if not self.running:
            self.start()
        self._lib.piano_audio_play_click(self._ptr, 1 if accent else 0)

    def all_notes_off(self):
        if self._ptr:
            self._lib.piano_audio_all_notes_off(self._ptr)

    def stop(self):
        if self._ptr:
            self._lib.piano_audio_stop(self._ptr)
            self._lib.piano_audio_free(self._ptr)
            self._ptr = None
        self.running = False


class PianoSynthPC:
    """Sintetizador fallback en Python (numpy + paplay) si no existe libpiano_audio_rs.so."""

    def __init__(self, sample_rate: int = 44100, block_size: int = 256):
        self.sr = sample_rate
        self.block_size = block_size
        self.active: Dict[int, list] = {}  # pitch -> [phase, amp, released]
        self.clicks: List[list] = []       # [samples_f32, offset]
        self.sustain_down = False
        self.lock = threading.Lock()
        self.running = False
        self.proc = None
        self.thread = None
        self._click_accent = self._build_click_wave(freq=1320.0, dur=0.020, amp=0.36)
        self._click_beat = self._build_click_wave(freq=880.0, dur=0.017, amp=0.25)

    @property
    def backend_name(self) -> str:
        return 'Python · paplay (fallback)'

    def load_soundfont(self, path: Path) -> bool:
        return False

    def unload_soundfont(self):
        pass

    def set_volume(self, vol: float):
        pass

    def set_reverb(self, mix: float):
        pass

    def _build_click_wave(self, freq: float, dur: float, amp: float) -> np.ndarray:
        n = max(1, int(self.sr * dur))
        t = np.arange(n, dtype=np.float32) / self.sr
        env = np.exp(-t * 185.0).astype(np.float32)
        wave = (
            0.75 * np.sin(2.0 * np.pi * freq * t)
            + 0.25 * np.sin(2.0 * np.pi * (freq * 2.0) * t)
        ).astype(np.float32)
        return wave * env * amp

    def start(self):
        if self.running:
            return
        self.running = True
        self.proc = subprocess.Popen(
            ['paplay', '--raw', f'--rate={self.sr}', '--channels=1', '--format=s16le', '--latency-msec=10'],
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.thread = threading.Thread(target=self._audio_loop, daemon=True)
        self.thread.start()

    def note_on(self, pitch: int, velocity: int = 80):
        if not self.running:
            self.start()
        amp = min(1.0, max(0.12, velocity / 127.0)) * 0.26
        with self.lock:
            self.active[pitch] = [0.0, amp, False]

    def note_off(self, pitch: int):
        with self.lock:
            if pitch in self.active and not self.sustain_down:
                self.active[pitch][2] = True

    def set_sustain(self, down: bool):
        with self.lock:
            was_down = self.sustain_down
            self.sustain_down = down
            if was_down and not down:
                for state in self.active.values():
                    state[2] = True

    def play_click(self, accent: bool = False):
        """Dispara un clic seco de metrónomo (acento en tiempo 1 o pulso normal)."""
        if not self.running:
            self.start()
        buf = self._click_accent if accent else self._click_beat
        with self.lock:
            self.clicks.append([buf, 0])

    def all_notes_off(self):
        with self.lock:
            self.active.clear()

    def stop(self):
        self.running = False
        with self.lock:
            self.active.clear()
            self.clicks.clear()
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
            except Exception:
                pass
            self.proc = None

    def _audio_loop(self):
        t_step = np.arange(self.block_size, dtype=np.float32) / self.sr
        decay_hold = 0.994
        decay_rel = 0.91
        while self.running and self.proc and self.proc.poll() is None:
            mix = np.zeros(self.block_size, dtype=np.float32)
            with self.lock:
                to_del = []
                for pitch, state in self.active.items():
                    phase, amp, released = state
                    freq = 440.0 * (2.0 ** ((pitch - 69) / 12.0))
                    w = 2.0 * np.pi * freq
                    wave = (
                        0.72 * np.sin(w * t_step + phase)
                        + 0.20 * np.sin(2.0 * w * t_step + 2.0 * phase)
                        + 0.08 * np.sin(3.0 * w * t_step + 3.0 * phase)
                    )
                    mix += wave * amp
                    state[0] = float((phase + w * (self.block_size / self.sr)) % (2.0 * np.pi))
                    state[1] *= (decay_rel if released else decay_hold)
                    if state[1] < 0.002:
                        to_del.append(pitch)
                for p in to_del:
                    del self.active[p]

                if self.clicks:
                    rem_clicks = []
                    for clk in self.clicks:
                        buf, pos = clk
                        take = min(self.block_size, len(buf) - pos)
                        if take > 0:
                            mix[:take] += buf[pos:pos + take]
                            pos += take
                        if pos < len(buf):
                            clk[1] = pos
                            rem_clicks.append(clk)
                    self.clicks = rem_clicks

            mix = np.tanh(mix) * 24000.0
            pcm = mix.astype('<i2').tobytes()
            try:
                # paplay stdin bloquea al ritmo exacto del reloj de audio (sin sleep artificial)
                self.proc.stdin.write(pcm)
                self.proc.stdin.flush()
            except Exception:
                break


def crear_sintetizador_pc():
    """Carga el motor nativo en Rust si está compilado; si no, usa PianoSynthPC."""
    lib = _buscar_lib_rust()
    if lib is not None:
        try:
            return RustAudioSynth(lib)
        except Exception:
            pass
    return PianoSynthPC()
