use std::ffi::CStr;
use std::fs::File;
use std::io::BufReader;
use std::os::raw::c_char;
use std::sync::{Arc, Mutex};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SampleFormat, SizedSample, Stream, StreamConfig};
use rustysynth::{SoundFont, Synthesizer, SynthesizerSettings};

const TWO_PI: f32 = std::f32::consts::TAU;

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
        // Notas agudas decaen más rápido que las graves, como en un piano acústico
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
            amp: (0.14 + 0.24 * vel * vel),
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

struct ClickState {
    samples: Vec<f32>,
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

struct SynthState {
    sample_rate: f32,
    voices: Vec<Voice>,
    clicks: Vec<ClickState>,
    click_accent: Vec<f32>,
    click_beat: Vec<f32>,
    sustain_down: bool,
    sf2_font: Option<Arc<SoundFont>>,
    sf2_synth: Option<Synthesizer>,
    sf2_left: Vec<f32>,
    sf2_right: Vec<f32>,
}

impl SynthState {
    fn new(sample_rate: f32) -> Self {
        Self {
            sample_rate,
            voices: Vec::with_capacity(64),
            clicks: Vec::with_capacity(8),
            click_accent: build_click_wave(sample_rate, 1320.0, 0.020, 0.36),
            click_beat: build_click_wave(sample_rate, 880.0, 0.017, 0.25),
            sustain_down: false,
            sf2_font: None,
            sf2_synth: None,
            sf2_left: Vec::with_capacity(1024),
            sf2_right: Vec::with_capacity(1024),
        }
    }

    fn set_sample_rate(&mut self, sr: f32) {
        if (self.sample_rate - sr).abs() > 1.0 {
            self.sample_rate = sr;
            self.click_accent = build_click_wave(sr, 1320.0, 0.020, 0.36);
            self.click_beat = build_click_wave(sr, 880.0, 0.017, 0.25);
            if let Some(ref sf) = self.sf2_font {
                let settings = SynthesizerSettings::new(sr.round() as i32);
                if let Ok(mut synth) = Synthesizer::new(sf, &settings) {
                    synth.set_master_volume(1.1);
                    self.sf2_synth = Some(synth);
                }
            }
        }
    }

    fn note_on(&mut self, pitch: i32, velocity: i32) {
        let vel = velocity.clamp(1, 127);
        if let Some(ref mut synth) = self.sf2_synth {
            synth.note_on(0, pitch, vel);
            return;
        }
        // Reemplazar nota previa del mismo pitch para evitar acumulación de fase
        self.voices.retain(|v| v.pitch != pitch);
        if self.voices.len() >= 64 {
            self.voices.remove(0);
        }
        self.voices.push(Voice::new(pitch, vel, self.sample_rate));
    }

    fn note_off(&mut self, pitch: i32) {
        if let Some(ref mut synth) = self.sf2_synth {
            synth.note_off(0, pitch);
            return;
        }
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

    fn set_sustain(&mut self, down: bool) {
        self.sustain_down = down;
        if let Some(ref mut synth) = self.sf2_synth {
            synth.process_midi_message(0, 0xB0, 64, if down { 127 } else { 0 });
            return;
        }
        if !down {
            for v in &mut self.voices {
                if v.sustained {
                    v.sustained = false;
                    v.released = true;
                }
            }
        }
    }

    fn play_click(&mut self, accent: bool) {
        let buf = if accent {
            self.click_accent.clone()
        } else {
            self.click_beat.clone()
        };
        if self.clicks.len() >= 12 {
            self.clicks.remove(0);
        }
        self.clicks.push(ClickState {
            samples: buf,
            pos: 0,
        });
    }

    fn all_notes_off(&mut self) {
        self.voices.clear();
        if let Some(ref mut synth) = self.sf2_synth {
            synth.note_off_all(true);
        }
    }

    fn render_interleaved(&mut self, frames: usize, channels: usize, out_l: &mut Vec<f32>, out_r: &mut Vec<f32>) {
        out_l.clear();
        out_r.clear();
        out_l.resize(frames, 0.0);
        out_r.resize(frames, 0.0);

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
                    // Ligero paneo estéreo natural: graves un poco a la izq, agudos a la der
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

        if !self.clicks.is_empty() {
            for clk in &mut self.clicks {
                let rem = clk.samples.len().saturating_sub(clk.pos);
                let take = rem.min(frames);
                for i in 0..take {
                    let c = clk.samples[clk.pos + i];
                    out_l[i] += c;
                    out_r[i] += c;
                }
                clk.pos += take;
            }
            self.clicks.retain(|c| c.pos < c.samples.len());
        }

        // Soft-clipping suave para evitar distorsión en acordes densos
        let _ = channels;
        for i in 0..frames {
            out_l[i] = out_l[i].tanh();
            out_r[i] = out_r[i].tanh();
        }
    }
}

pub struct PianoAudioEngine {
    state: Arc<Mutex<SynthState>>,
    stream: Option<Stream>,
    sample_rate: u32,
}

fn build_typed_stream<T>(
    device: &cpal::Device,
    config: &StreamConfig,
    state: Arc<Mutex<SynthState>>,
) -> Result<Stream, cpal::BuildStreamError>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = config.channels as usize;
    let mut buf_l: Vec<f32> = Vec::with_capacity(1024);
    let mut buf_r: Vec<f32> = Vec::with_capacity(1024);

    device.build_output_stream(
        config,
        move |data: &mut [T], _: &cpal::OutputCallbackInfo| {
            let frames = data.len() / channels.max(1);
            if let Ok(mut st) = state.lock() {
                st.render_interleaved(frames, channels, &mut buf_l, &mut buf_r);
            } else {
                buf_l.clear();
                buf_r.clear();
                buf_l.resize(frames, 0.0);
                buf_r.resize(frames, 0.0);
            }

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
        state: Arc::new(Mutex::new(SynthState::new(44100.0))),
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
    if let Ok(mut st) = engine.state.lock() {
        st.set_sample_rate(sr as f32);
    }

    let config: StreamConfig = supported.into();
    let state_clone = Arc::clone(&engine.state);

    let stream_res = match sample_format {
        SampleFormat::F32 => build_typed_stream::<f32>(&device, &config, state_clone),
        SampleFormat::I16 => build_typed_stream::<i16>(&device, &config, state_clone),
        SampleFormat::U16 => build_typed_stream::<u16>(&device, &config, state_clone),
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
    if let Ok(mut st) = engine.state.lock() {
        st.all_notes_off();
        st.clicks.clear();
    }
    engine.stream = None;
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_note_on(ptr: *mut PianoAudioEngine, pitch: i32, velocity: i32) {
    if ptr.is_null() {
        return;
    }
    let engine = &*ptr;
    if let Ok(mut st) = engine.state.lock() {
        st.note_on(pitch, velocity);
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_note_off(ptr: *mut PianoAudioEngine, pitch: i32) {
    if ptr.is_null() {
        return;
    }
    let engine = &*ptr;
    if let Ok(mut st) = engine.state.lock() {
        st.note_off(pitch);
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_set_sustain(ptr: *mut PianoAudioEngine, down: i32) {
    if ptr.is_null() {
        return;
    }
    let engine = &*ptr;
    if let Ok(mut st) = engine.state.lock() {
        st.set_sustain(down != 0);
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_play_click(ptr: *mut PianoAudioEngine, accent: i32) {
    if ptr.is_null() {
        return;
    }
    let engine = &*ptr;
    if let Ok(mut st) = engine.state.lock() {
        st.play_click(accent != 0);
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_all_notes_off(ptr: *mut PianoAudioEngine) {
    if ptr.is_null() {
        return;
    }
    let engine = &*ptr;
    if let Ok(mut st) = engine.state.lock() {
        st.all_notes_off();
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
    let sr = engine.sample_rate.max(22050) as i32;
    let settings = SynthesizerSettings::new(sr);
    let mut synth = match Synthesizer::new(&sf, &settings) {
        Ok(s) => s,
        Err(_) => return 0,
    };
    synth.set_master_volume(1.1);

    if let Ok(mut st) = engine.state.lock() {
        st.sf2_font = Some(sf);
        st.sf2_synth = Some(synth);
        1
    } else {
        0
    }
}

#[no_mangle]
pub unsafe extern "C" fn piano_audio_has_sf2(ptr: *mut PianoAudioEngine) -> i32 {
    if ptr.is_null() {
        return 0;
    }
    let engine = &*ptr;
    if let Ok(st) = engine.state.lock() {
        if st.sf2_synth.is_some() { 1 } else { 0 }
    } else {
        0
    }
}
