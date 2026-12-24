use std::cell::UnsafeCell;
use std::ffi::CStr;
use std::fs::File;
use std::io::BufReader;
use std::os::raw::c_char;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SampleFormat, SizedSample, Stream, StreamConfig};
use rustysynth::{SoundFont, Synthesizer, SynthesizerSettings};

const TWO_PI: f32 = std::f32::consts::TAU;
const CMD_CAP: usize = 256;
const CMD_MASK: usize = CMD_CAP - 1;

#[derive(Copy, Clone)]
enum AudioCmd {
    NoteOn(i32, i32),
    NoteOff(i32),
    SetSustain(bool),
    PlayClick(bool),
    AllNotesOff,
    SetVolume(f32),
    SetReverb(f32),
}

struct CommandRing {
    buf: [UnsafeCell<AudioCmd>; CMD_CAP],
    head: AtomicUsize,
    tail: AtomicUsize,
    prod_lock: Mutex<()>,
}

unsafe impl Sync for CommandRing {}

impl CommandRing {
    fn new() -> Self {
        Self {
            buf: std::array::from_fn(|_| UnsafeCell::new(AudioCmd::AllNotesOff)),
            head: AtomicUsize::new(0),
            tail: AtomicUsize::new(0),
            prod_lock: Mutex::new(()),
        }
    }

    fn push(&self, cmd: AudioCmd) {
        let _guard = self.prod_lock.lock().ok();
        let tail = self.tail.load(Ordering::Relaxed);
        let next = (tail + 1) & CMD_MASK;
        if next == self.head.load(Ordering::Acquire) {
            return;
        }
        unsafe {
            *self.buf[tail].get() = cmd;
        }
        self.tail.store(next, Ordering::Release);
    }

    #[inline]
    fn pop(&self) -> Option<AudioCmd> {
        let head = self.head.load(Ordering::Relaxed);
        if head == self.tail.load(Ordering::Acquire) {
            return None;
        }
        let cmd = unsafe { *self.buf[head].get() };
        self.head.store((head + 1) & CMD_MASK, Ordering::Release);
        Some(cmd)
    }
}

enum Sf2Swap {
    Load(Arc<SoundFont>),
    Unload,
}

struct CombFilter {
    buf: Vec<f32>,
    idx: usize,
    feedback: f32,
    damp1: f32,
    damp2: f32,
    filter_store: f32,
}

impl CombFilter {
    fn new(len: usize, feedback: f32, damp: f32) -> Self {
        Self {
            buf: vec![0.0; len.max(16)],
            idx: 0,
            feedback,
            damp1: damp,
            damp2: 1.0 - damp,
            filter_store: 0.0,
        }
    }

    #[inline]
    fn process(&mut self, input: f32) -> f32 {
        let out = self.buf[self.idx];
        self.filter_store = out * self.damp2 + self.filter_store * self.damp1;
        if self.filter_store.abs() < 1e-20 {
            self.filter_store = 0.0;
        }
        let val = input + self.filter_store * self.feedback;
        self.buf[self.idx] = if val.abs() < 1e-20 { 0.0 } else { val };
        self.idx += 1;
        if self.idx >= self.buf.len() {
            self.idx = 0;
        }
        out
    }
}

struct AllpassFilter {
    buf: Vec<f32>,
    idx: usize,
}

impl AllpassFilter {
    fn new(len: usize) -> Self {
        Self {
            buf: vec![0.0; len.max(16)],
            idx: 0,
        }
    }

    #[inline]
    fn process(&mut self, input: f32) -> f32 {
        let buf_out = self.buf[self.idx];
        let out = -input + buf_out;
        let val = input + buf_out * 0.5;
        self.buf[self.idx] = if val.abs() < 1e-20 { 0.0 } else { val };
        self.idx += 1;
        if self.idx >= self.buf.len() {
            self.idx = 0;
        }
        out
    }
}

struct StereoReverb {
    combs_l: [CombFilter; 4],
    combs_r: [CombFilter; 4],
    allpass_l: [AllpassFilter; 2],
    allpass_r: [AllpassFilter; 2],
}

impl StereoReverb {
    fn new(sample_rate: f32) -> Self {
        let scale = (sample_rate / 44100.0).clamp(0.5, 4.0);
        let s = |n: usize| ((n as f32 * scale).round() as usize).max(16);
        let fb = 0.80;
        let damp = 0.28;
        Self {
            combs_l: [
                CombFilter::new(s(1116), fb, damp),
                CombFilter::new(s(1188), fb, damp),
                CombFilter::new(s(1277), fb, damp),
                CombFilter::new(s(1356), fb, damp),
            ],
            combs_r: [
                CombFilter::new(s(1139), fb, damp),
                CombFilter::new(s(1211), fb, damp),
                CombFilter::new(s(1300), fb, damp),
                CombFilter::new(s(1379), fb, damp),
            ],
            allpass_l: [AllpassFilter::new(s(556)), AllpassFilter::new(s(441))],
            allpass_r: [AllpassFilter::new(s(579)), AllpassFilter::new(s(464))],
        }
    }

    #[inline]
    fn process(&mut self, in_l: f32, in_r: f32, mix: f32) -> (f32, f32) {
        if mix <= 0.005 {
            return (in_l, in_r);
        }
        let mono_in = (in_l + in_r) * 0.015;
        let mut wl = 0.0_f32;
        let mut wr = 0.0_f32;
        for c in &mut self.combs_l {
            wl += c.process(mono_in);
        }
        for c in &mut self.combs_r {
            wr += c.process(mono_in);
        }
        for a in &mut self.allpass_l {
            wl = a.process(wl);
        }
        for a in &mut self.allpass_r {
            wr = a.process(wr);
        }
        let wet = mix.clamp(0.0, 1.0) * 0.55;
        (in_l + wl * wet, in_r + wr * wet)
    }
}

struct Voice {
    pitch: i32,
    phase: f32,
    phase_inc: f32,
    env: f32,
    age: f32,
    attack_dur: f32,
    decay_rate: f32,
    release_rate: f32,
    amp: f32,
    brightness: f32,
    released: bool,
    sustained: bool,
}

impl Voice {
    fn new(pitch: i32, velocity: i32, sample_rate: f32) -> Self {
        let vel = (velocity.clamp(1, 127) as f32) / 127.0;
        let freq = 440.0_f32 * 2.0_f32.powf((pitch - 69) as f32 / 12.0);
        let pitch_decay = 1.15 + ((pitch - 36).max(0) as f32 / 60.0) * 2.4;
        Self {
            pitch,
            phase: 0.0,
            phase_inc: TWO_PI * freq / sample_rate,
            env: 0.0,
            age: 0.0,
            attack_dur: 0.0055,
            decay_rate: (-pitch_decay / sample_rate).exp(),
            release_rate: (-18.0 / sample_rate).exp(),
            amp: 0.14 + 0.24 * vel * vel,
            brightness: 0.25 + 0.75 * vel,
            released: false,
            sustained: false,
        }
    }

    #[inline]
    fn next_sample(&mut self, inv_sr: f32) -> f32 {
        self.age += inv_sr;
        if !self.released {
            if self.age < self.attack_dur {
                self.env = (self.age / self.attack_dur).min(1.0);
            } else {
                if self.env <= 0.0 {
                    self.env = 1.0;
                }
                self.env *= self.decay_rate;
            }
        } else {
            self.env *= self.release_rate;
        }

        let p = self.phase;
        let bright = self.brightness * (0.35 + 0.65 * (-self.age * 4.5).exp());
        let wave = 0.68 * p.sin()
            + (0.20 * bright) * (2.0 * p).sin()
            + (0.09 * bright) * (3.0 * p).sin()
            + (0.03 * bright) * (4.0 * p).sin();

        self.phase += self.phase_inc;
        if self.phase >= TWO_PI {
            self.phase -= TWO_PI;
        }
        wave * self.amp * self.env
    }
}

#[derive(Copy, Clone)]
struct ClickVoice {
    accent: bool,
    pos: usize,
}

fn build_click_wave(sample_rate: f32, freq: f32, dur: f32, amp: f32) -> Vec<f32> {
    let n = ((sample_rate * dur) as usize).max(1);
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let t = i as f32 / sample_rate;
        let env = (-t * 185.0).exp();
        let w = 0.75 * (TWO_PI * freq * t).sin() + 0.25 * (TWO_PI * freq * 2.0 * t).sin();
        out.push(w * env * amp);
    }
    out
}

struct AudioDsp {
    sample_rate: f32,
    voices: Vec<Voice>,
    clicks: Vec<ClickVoice>,
    click_accent: Vec<f32>,
    click_beat: Vec<f32>,
    sustain_down: bool,
    master_volume: f32,
    reverb_mix: f32,
    reverb: StereoReverb,
    sf2_synth: Option<Synthesizer>,
    sf2_left: Vec<f32>,
    sf2_right: Vec<f32>,
}

impl AudioDsp {
    fn new(sample_rate: f32) -> Self {
        Self {
            sample_rate,
            voices: Vec::with_capacity(64),
            clicks: Vec::with_capacity(12),
            click_accent: build_click_wave(sample_rate, 1320.0, 0.020, 0.36),
            click_beat: build_click_wave(sample_rate, 880.0, 0.017, 0.25),
            sustain_down: false,
            master_volume: 1.0,
            reverb_mix: 0.28,
            reverb: StereoReverb::new(sample_rate),
            sf2_synth: None,
            sf2_left: vec![0.0; 2048],
            sf2_right: vec![0.0; 2048],
        }
    }

    fn apply_sf2_swap(&mut self, swap: Sf2Swap) {
        self.voices.clear();
        match swap {
            Sf2Swap::Load(sf) => {
                let settings = SynthesizerSettings::new(self.sample_rate.round() as i32);
                if let Ok(mut synth) = Synthesizer::new(&sf, &settings) {
                    synth.set_master_volume(1.1);
                    self.sf2_synth = Some(synth);
                }
            }
            Sf2Swap::Unload => {
                self.sf2_synth = None;
            }
        }
    }

    fn apply_cmd(&mut self, cmd: AudioCmd) {
        match cmd {
            AudioCmd::NoteOn(pitch, velocity) => {
                let vel = velocity.clamp(1, 127);
                if let Some(ref mut synth) = self.sf2_synth {
                    synth.note_on(0, pitch, vel);
                } else {
                    self.voices.retain(|v| v.pitch != pitch);
                    if self.voices.len() >= 64 {
                        self.voices.remove(0);
                    }
                    self.voices.push(Voice::new(pitch, vel, self.sample_rate));
                }
            }
            AudioCmd::NoteOff(pitch) => {
                if let Some(ref mut synth) = self.sf2_synth {
                    synth.note_off(0, pitch);
                } else {
                    for v in &mut self.voices {
                        if v.pitch == pitch {
                            if self.sustain_down {
                                v.sustained = true;
                            } else {
                                v.released = true;
                            }
                        }
                    }
                }
            }
            AudioCmd::SetSustain(down) => {
                self.sustain_down = down;
                if let Some(ref mut synth) = self.sf2_synth {
                    synth.process_midi_message(0, 0xB0, 64, if down { 127 } else { 0 });
                } else if !down {
                    for v in &mut self.voices {
                        if v.sustained {
                            v.sustained = false;
                            v.released = true;
                        }
                    }
                }
            }
            AudioCmd::PlayClick(accent) => {
                if self.clicks.len() >= 12 {
                    self.clicks.remove(0);
                }
                self.clicks.push(ClickVoice { accent, pos: 0 });
            }
            AudioCmd::AllNotesOff => {
                self.voices.clear();
                if let Some(ref mut synth) = self.sf2_synth {
                    synth.note_off_all(true);
                }
            }
            AudioCmd::SetVolume(vol) => {
                self.master_volume = vol.clamp(0.0, 1.8);
            }
            AudioCmd::SetReverb(mix) => {
                self.reverb_mix = mix.clamp(0.0, 1.0);
            }
        }
    }

    fn render(&mut self, frames: usize, out_l: &mut Vec<f32>, out_r: &mut Vec<f32>) {
        if out_l.len() < frames {
            out_l.resize(frames, 0.0);
            out_r.resize(frames, 0.0);
        }
        for i in 0..frames {
            out_l[i] = 0.0;
            out_r[i] = 0.0;
        }

        if let Some(ref mut synth) = self.sf2_synth {
            if self.sf2_left.len() < frames {
                self.sf2_left.resize(frames, 0.0);
                self.sf2_right.resize(frames, 0.0);
            }
            let l_slice = &mut self.sf2_left[..frames];
            let r_slice = &mut self.sf2_right[..frames];
            synth.render(l_slice, r_slice);
            for i in 0..frames {
                out_l[i] = l_slice[i];
                out_r[i] = r_slice[i];
            }
        } else if !self.voices.is_empty() {
            let inv_sr = 1.0 / self.sample_rate;
            for i in 0..frames {
                let mut mix_l = 0.0_f32;
                let mut mix_r = 0.0_f32;
                for v in &mut self.voices {
                    let s = v.next_sample(inv_sr);
                    let pan = ((v.pitch - 36) as f32 / 60.0).clamp(0.0, 1.0);
                    let gl = 0.72 + (1.0 - pan) * 0.28;
                    let gr = 0.72 + pan * 0.28;
                    mix_l += s * gl;
                    mix_r += s * gr;
                }
                out_l[i] = mix_l;
                out_r[i] = mix_r;
            }
            self.voices.retain(|v| v.env > 0.0012 || v.age < v.attack_dur);
        }

        let rev_mix = self.reverb_mix;
        if rev_mix > 0.005 {
            for i in 0..frames {
                let (rl, rr) = self.reverb.process(out_l[i], out_r[i], rev_mix);
                out_l[i] = rl;
                out_r[i] = rr;
            }
        }

        if !self.clicks.is_empty() {
            let acc_len = self.click_accent.len();
            let beat_len = self.click_beat.len();
            for clk in &mut self.clicks {
                let src = if clk.accent {
                    &self.click_accent
                } else {
                    &self.click_beat
                };
                let rem = src.len().saturating_sub(clk.pos);
                let take = rem.min(frames);
                for i in 0..take {
                    let c = src[clk.pos + i];
                    out_l[i] += c;
                    out_r[i] += c;
                }
                clk.pos += take;
            }
            self.clicks
                .retain(|c| c.pos < if c.accent { acc_len } else { beat_len });
        }

        let vol = self.master_volume;
        for i in 0..frames {
            out_l[i] = (out_l[i] * vol).tanh();
            out_r[i] = (out_r[i] * vol).tanh();
        }
    }
}

pub struct PianoAudioEngine {
    ring: Arc<CommandRing>,
    pending_sf2: Arc<Mutex<Option<Sf2Swap>>>,
    has_sf2: Arc<AtomicBool>,
    stream: Option<Stream>,
    sample_rate: u32,
}

fn build_typed_stream<T>(
    device: &cpal::Device,
    config: &StreamConfig,
    ring: Arc<CommandRing>,
    pending_sf2: Arc<Mutex<Option<Sf2Swap>>>,
    sample_rate: f32,
) -> Result<Stream, cpal::BuildStreamError>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = config.channels as usize;
    let mut dsp = AudioDsp::new(sample_rate);
    let mut buf_l: Vec<f32> = vec![0.0; 2048];
    let mut buf_r: Vec<f32> = vec![0.0; 2048];

    device.build_output_stream(
        config,
        move |data: &mut [T], _: &cpal::OutputCallbackInfo| {
            // 1. Intercambio no bloqueante de SoundFont (solo cuando el usuario cambia de .sf2)
            if let Ok(mut slot) = pending_sf2.try_lock() {
                if let Some(swap) = slot.take() {
                    dsp.apply_sf2_swap(swap);
                }
            }
            // 2. Drenaje 100% lock-free de todos los eventos MIDI/audio pendientes
            while let Some(cmd) = ring.pop() {
                dsp.apply_cmd(cmd);
            }

            let frames = data.len() / channels.max(1);
            dsp.render(frames, &mut buf_l, &mut buf_r);

            if channels == 1 {
                for i in 0..frames {
                    let m = 0.5 * (buf_l[i] + buf_r[i]);
                    data[i] = T::from_sample(m);
                }
            } else {
                for i in 0..frames {
                    let base = i * channels;
                    data[base] = T::from_sample(buf_l[i]);
                    data[base + 1] = T::from_sample(buf_r[i]);
                    for ch in 2..channels {
                        data[base + ch] = T::from_sample(0.0_f32);
                    }
                }
            }
        },
        |_err| {},
        None,
    )
}

#[no_mangle]
pub extern "C" fn piano_audio_new() -> *mut PianoAudioEngine {
    let engine = PianoAudioEngine {
        ring: Arc::new(CommandRing::new()),
        pending_sf2: Arc::new(Mutex::new(None)),
        has_sf2: Arc::new(AtomicBool::new(false)),
        stream: None,
        sample_rate: 44100,
    };
    Box::into_raw(Box::new(engine))
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_free(ptr: *mut PianoAudioEngine) {
    if !ptr.is_null() {
        let mut engine = Box::from_raw(ptr);
        engine.stream = None;
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_start(ptr: *mut PianoAudioEngine) -> i32 {
    if ptr.is_null() {
        return 0;
    }
    let engine = &mut *ptr;
    if engine.stream.is_some() {
        return 1;
    }

    let host = cpal::default_host();
    let device = match host.default_output_device() {
        Some(d) => d,
        None => return 0,
    };
    let supported = match device.default_output_config() {
        Ok(c) => c,
        Err(_) => return 0,
    };

    let sample_format = supported.sample_format();
    let sr = supported.sample_rate().0;
    engine.sample_rate = sr;
    let config: StreamConfig = supported.into();

    let ring = Arc::clone(&engine.ring);
    let pending_sf2 = Arc::clone(&engine.pending_sf2);
    let sr_f = sr as f32;

    let stream_res = match sample_format {
        SampleFormat::F32 => build_typed_stream::<f32>(&device, &config, ring, pending_sf2, sr_f),
        SampleFormat::I16 => build_typed_stream::<i16>(&device, &config, ring, pending_sf2, sr_f),
        SampleFormat::U16 => build_typed_stream::<u16>(&device, &config, ring, pending_sf2, sr_f),
        _ => return 0,
    };

    match stream_res {
        Ok(stream) => {
            if stream.play().is_ok() {
                engine.stream = Some(stream);
                1
            } else {
                0
            }
        }
        Err(_) => 0,
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_stop(ptr: *mut PianoAudioEngine) {
    if ptr.is_null() {
        return;
    }
    let engine = &mut *ptr;
    engine.ring.push(AudioCmd::AllNotesOff);
    engine.stream = None;
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_note_on(ptr: *mut PianoAudioEngine, pitch: i32, velocity: i32) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::NoteOn(pitch, velocity));
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_note_off(ptr: *mut PianoAudioEngine, pitch: i32) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::NoteOff(pitch));
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_set_sustain(ptr: *mut PianoAudioEngine, down: i32) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::SetSustain(down != 0));
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_play_click(ptr: *mut PianoAudioEngine, accent: i32) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::PlayClick(accent != 0));
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_all_notes_off(ptr: *mut PianoAudioEngine) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::AllNotesOff);
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_set_volume(ptr: *mut PianoAudioEngine, vol: f32) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::SetVolume(vol));
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_set_reverb(ptr: *mut PianoAudioEngine, mix: f32) {
    if !ptr.is_null() {
        (*ptr).ring.push(AudioCmd::SetReverb(mix));
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_load_sf2(
    ptr: *mut PianoAudioEngine,
    path: *const c_char,
) -> i32 {
    if ptr.is_null() || path.is_null() {
        return 0;
    }
    let c_str = match CStr::from_ptr(path).to_str() {
        Ok(s) => s,
        Err(_) => return 0,
    };
    let file = match File::open(c_str) {
        Ok(f) => f,
        Err(_) => return 0,
    };
    let mut reader = BufReader::new(file);
    let sf = match SoundFont::new(&mut reader) {
        Ok(s) => Arc::new(s),
        Err(_) => return 0,
    };

    let engine = &*ptr;
    if let Ok(mut slot) = engine.pending_sf2.lock() {
        *slot = Some(Sf2Swap::Load(sf));
        engine.has_sf2.store(true, Ordering::Relaxed);
        1
    } else {
        0
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_unload_sf2(ptr: *mut PianoAudioEngine) {
    if ptr.is_null() {
        return;
    }
    let engine = &*ptr;
    if let Ok(mut slot) = engine.pending_sf2.lock() {
        *slot = Some(Sf2Swap::Unload);
        engine.has_sf2.store(false, Ordering::Relaxed);
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_has_sf2(ptr: *mut PianoAudioEngine) -> i32 {
    if ptr.is_null() {
        return 0;
    }
    if (*ptr).has_sf2.load(Ordering::Relaxed) {
        1
    } else {
        0
    }
}
