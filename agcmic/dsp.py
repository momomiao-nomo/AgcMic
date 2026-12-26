import math
import numpy as np


def _db(x):
    return 20.0 * math.log10(max(float(x), 1e-9))


def _hpf_coeffs(fc, sr, q=0.70710678):
    w0 = 2.0 * math.pi * fc / sr
    cw = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    return ((1.0 + cw) / 2.0 / a0, -(1.0 + cw) / a0, (1.0 + cw) / 2.0 / a0,
            -2.0 * cw / a0, (1.0 - alpha) / a0)


def _notch_coeffs(fc, sr, q=20.0):
    w0 = 2.0 * math.pi * fc / sr
    cw = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    return (1.0 / a0, -2.0 * cw / a0, 1.0 / a0,
            -2.0 * cw / a0, (1.0 - alpha) / a0)


class BiquadBank:
    def __init__(self, coeffs_list):
        self.coeffs = [tuple(c) for c in coeffs_list]
        self.z1 = [0.0] * len(self.coeffs)
        self.z2 = [0.0] * len(self.coeffs)

    def process(self, data):
        x = data.astype(np.float64)
        for i, (b0, b1, b2, a1, a2) in enumerate(self.coeffs):
            z1 = self.z1[i]
            z2 = self.z2[i]
            out = np.empty_like(x)
            for n in range(x.size):
                v = float(x[n])
                y = b0 * v + z1
                z1 = b1 * v - a1 * y + z2
                z2 = b2 * v - a2 * y
                out[n] = y
            self.z1[i] = z1
            self.z2[i] = z2
            x = out
        return x.astype(np.float32)


class SpectralGate:
    def __init__(self, sr, frame=512, hop=128, floor_db=-24.0, over_sub=1.5, quiet_db=-42.0):
        self.sr = sr
        self.frame = int(frame)
        self.hop = int(hop)
        self.floor = 10.0 ** (floor_db / 20.0)
        self.over_sub = float(over_sub)
        self.quiet_db = float(quiet_db)
        self.win = np.sqrt(np.hanning(self.frame + 1)[:-1]).astype(np.float32)
        acc = np.zeros(self.frame * 2, dtype=np.float64)
        for k in range(0, self.frame + 1, self.hop):
            if k < self.frame:
                acc[k:k + self.frame] += self.win.astype(np.float64) ** 2
        self.norm = float(np.mean(acc[self.hop:self.frame]))
        self.in_buf = np.zeros(0, dtype=np.float32)
        self.ola = np.zeros(self.frame, dtype=np.float32)
        self.out_fifo = np.zeros(0, dtype=np.float32)
        self.noise_ps = None
        self.gain_prev = None

    def process(self, x):
        x = np.asarray(x, dtype=np.float32).reshape(-1)
        self.in_buf = np.concatenate([self.in_buf, x])
        while self.in_buf.size >= self.frame:
            fr = self.in_buf[:self.frame]
            self.in_buf = self.in_buf[self.hop:]
            spec = np.fft.rfft(fr * self.win)
            mag2 = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float64)
            rms = float(np.sqrt(np.mean(fr.astype(np.float64) ** 2)))
            quiet = _db(rms) < self.quiet_db
            if self.noise_ps is None:
                self.noise_ps = mag2.copy()
                self.gain_prev = np.ones(mag2.size, dtype=np.float64)
            elif quiet:
                self.noise_ps = 0.92 * self.noise_ps + 0.08 * mag2
            snr = mag2 / (self.over_sub * self.noise_ps + 1e-14)
            g = np.sqrt(np.maximum(0.0, 1.0 - 1.0 / np.maximum(snr, 1e-9)))
            g = np.maximum(g, self.floor)
            g = 0.65 * self.gain_prev + 0.35 * g
            self.gain_prev = g
            y = np.fft.irfft(spec * g, n=self.frame).astype(np.float32) * self.win
            self.ola += y
            self.out_fifo = np.concatenate([self.out_fifo, self.ola[:self.hop] / self.norm])
            self.ola[:-self.hop] = self.ola[self.hop:]
            self.ola[-self.hop:] = 0.0
        n = x.size
        if self.out_fifo.size >= n:
            out = self.out_fifo[:n].copy()
            self.out_fifo = self.out_fifo[n:]
        else:
            out = np.zeros(n, dtype=np.float32)
            m = self.out_fifo.size
            if m:
                out[:m] = self.out_fifo
            self.out_fifo = np.zeros(0, dtype=np.float32)
        return out


class AgcProcessor:
    def __init__(self, cfg):
        self.sr = int(cfg.get("samplerate", 48000))
        self.gain_db = 0.0
        self.comp_env_db = -60.0
        self.gate_env = 1.0
        self.speech = False
        self.hold = 0.0
        self.bypass = False
        self.clipping = False
        self.last_input_db = -60.0
        self.last_output_db = -60.0
        self.filters = []
        self.spectral = None
        self._idle = True
        self.noise_floor_db = -90.0
        self._comfort = None
        self._comfort_pos = 0
        self.apply_config(cfg)

    def _build_filters(self):
        banks = []
        if self.enable_hpf:
            banks.append(BiquadBank([
                _hpf_coeffs(self.hpf_hz, self.sr),
                _hpf_coeffs(self.hpf_hz, self.sr),
            ]))
        if self.enable_hum and self.hum_hz > 0:
            coeffs = []
            for k in range(1, self.hum_notch_count + 1):
                f = self.hum_hz * k
                if f < self.sr * 0.45:
                    coeffs.append(_notch_coeffs(f, self.sr, self.hum_notch_q))
            if coeffs:
                banks.append(BiquadBank(coeffs))
        self.filters = banks

    def apply_config(self, cfg):
        self.cfg = dict(cfg)
        s = max(0.0, min(1.0, float(cfg.get("strength", 50)) / 100.0))
        self.strength = s
        self.gain_mode = str(cfg.get("gain_mode", "auto"))
        self.manual_gain_db = float(cfg.get("manual_gain_db", 0.0))
        self.enable_agc = bool(cfg.get("enable_agc", True)) and s > 0.0 and self.gain_mode != "manual"
        self.enable_hpf = bool(cfg.get("enable_hpf", True))
        self.enable_hum = bool(cfg.get("enable_hum_filter", True))
        self.enable_compressor = bool(cfg.get("enable_compressor", True)) and s > 0.0 and self.gain_mode != "manual"
        self.enable_limiter = bool(cfg.get("enable_limiter", True))
        self.enable_gate = bool(cfg.get("enable_gate", True))
        self.enable_spectral = bool(cfg.get("enable_spectral_denoise", True))
        self.hpf_hz = float(cfg.get("hpf_hz", 110))
        self.hum_hz = float(cfg.get("hum_base_hz", 50))
        self.hum_notch_q = float(cfg.get("hum_notch_q", 25.0))
        self.hum_notch_count = int(cfg.get("hum_notch_count", 8))
        self.spectral = None
        if self.enable_spectral:
            self.spectral = SpectralGate(
                self.sr,
                frame=int(cfg.get("denoise_frame", 256)),
                hop=int(cfg.get("denoise_hop", 64)),
                floor_db=float(cfg.get("denoise_floor_db", -12.0)),
                over_sub=float(cfg.get("denoise_over_sub", 1.0)),
                quiet_db=float(cfg.get("denoise_quiet_db", -55.0)),
            )
        self.target_db = -20.0 + 2.0 * s
        self.max_boost = 10.0 + 10.0 * s
        self.max_cut = 6.0 + 3.0 * s
        self.deadband = 2.5 - 1.0 * s
        self.agc_attack = 0.020 - 0.012 * s
        self.agc_release = 0.350 - 0.150 * s
        self.comp_threshold = -20.0
        self.comp_ratio = 2.0 + 2.0 * s
        self.comp_knee = 6.0
        self.comp_attack = 0.005
        self.comp_release = 0.120
        self.gate_open_db = float(cfg.get("gate_open_db", -58.0))
        self.gate_close_db = float(cfg.get("gate_close_db", -62.0))
        self.gate_hold = 0.25
        self.gate_floor = float(cfg.get("gate_floor", 0.5))
        self.gate_attack = 0.006
        self.gate_release = 0.15
        self.peak_open_db = float(cfg.get("peak_open_db", -42.0))
        self._build_filters()

    def process(self, x):
        data = np.asarray(x, dtype=np.float32).reshape(-1)
        n = data.size
        if n == 0:
            return data
        if self.bypass:
            peak = float(np.max(np.abs(data)))
            self.clipping = peak > 0.999
            self.last_input_db = _db(np.sqrt(np.mean(data * data)))
            self.last_output_db = self.last_input_db
            return data
        raw_peak = float(np.max(np.abs(data)))
        if raw_peak < 2e-5:
            self._idle = True
            self.speech = False
            self.hold = 0.0
            self.gate_env += (self.gate_floor - self.gate_env) * 0.25
            self.clipping = False
            self.last_input_db = _db(np.sqrt(np.mean(data * data)))
            self.last_output_db = -66.0
            if self._comfort is None:
                buf = np.random.default_rng(7).standard_normal(max(48000, n)).astype(np.float32)
                self._comfort = buf * 0.0005
            if self._comfort_pos + n > self._comfort.size:
                self._comfort_pos = 0
            out = self._comfort[self._comfort_pos:self._comfort_pos + n].copy()
            self._comfort_pos += n
            return out
        self._idle = False
        block_sec = n / self.sr

        y = data
        for bank in self.filters:
            y = bank.process(y)

        rms = float(np.sqrt(np.mean(y * y)))
        in_db = _db(rms)
        self.last_input_db = in_db

        y_clean = self.spectral.process(y) if self.spectral is not None else y

        if in_db < self.noise_floor_db:
            self.noise_floor_db = in_db
        else:
            self.noise_floor_db = min(self.gate_open_db, self.noise_floor_db + 0.6 * block_sec)
        open_thr = max(self.gate_open_db, self.noise_floor_db + 6.0)
        raw_peak_db = _db(raw_peak)
        if in_db > open_thr or raw_peak_db > self.peak_open_db:
            self.speech = True
            self.hold = self.gate_hold
        elif self.hold > 0.0:
            self.hold -= block_sec
            if self.hold <= 0.0:
                self.speech = False
        elif in_db < self.gate_close_db:
            self.speech = False

        if self.gain_mode == "manual":
            self.gain_db = self.manual_gain_db
        elif self.enable_agc and self.speech:
            error = self.target_db - in_db
            if abs(error) <= self.deadband:
                desired = self.gain_db
            else:
                desired = max(-self.max_cut, min(self.max_boost, error))
            tc = self.agc_attack if desired < self.gain_db else self.agc_release
            alpha = 1.0 - math.exp(-block_sec / max(tc, 1e-4))
            self.gain_db += (desired - self.gain_db) * alpha
        elif not self.enable_agc:
            self.gain_db = 0.0

        out = y_clean * (10.0 ** (self.gain_db / 20.0))

        if self.enable_compressor:
            peak = float(np.max(np.abs(out)))
            peak_db = _db(peak)
            tc = self.comp_attack if peak_db > self.comp_env_db else self.comp_release
            alpha = 1.0 - math.exp(-block_sec / max(tc, 1e-4))
            self.comp_env_db += (peak_db - self.comp_env_db) * alpha
            over = self.comp_env_db - self.comp_threshold
            knee = self.comp_knee
            ratio = self.comp_ratio
            if over > knee / 2.0:
                gr = (1.0 - 1.0 / ratio) * over
            elif over > -knee / 2.0:
                gr = (1.0 - 1.0 / ratio) * ((over + knee / 2.0) ** 2) / (2.0 * knee)
            else:
                gr = 0.0
            out = out * (10.0 ** (-max(0.0, gr) / 20.0))

        if self.enable_gate:
            if self.speech:
                gate_target = 1.0
                gate_tc = self.gate_attack
            else:
                gate_target = self.gate_floor
                gate_tc = self.gate_release
            gate_alpha = 1.0 - math.exp(-block_sec / gate_tc)
            self.gate_env += (gate_target - self.gate_env) * gate_alpha
            out = out * self.gate_env

        peak = float(np.max(np.abs(out))) if out.size else 0.0
        ceiling = 10.0 ** (-1.0 / 20.0)
        self.clipping = peak > ceiling
        if self.enable_limiter and peak > ceiling:
            out = out * (ceiling / peak)
        self.last_output_db = _db(float(np.sqrt(np.mean(out * out))))
        return out.astype(np.float32)
