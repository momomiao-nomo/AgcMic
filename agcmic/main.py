import argparse
import json
import os
import sys
import threading
import time
import sounddevice as sd

from dsp import AgcProcessor
from audio import find_devices, mm_endpoints, set_endpoint_volume
from broadcast import ensure_broadcast

PRESETS = {
    "chat": {"strength": 50, "enable_hpf": True, "enable_compressor": True},
    "game": {"strength": 65, "enable_hpf": True, "enable_compressor": True},
    "record": {"strength": 35, "enable_hpf": True, "enable_compressor": False},
    "off": {"strength": 0, "enable_hpf": True, "enable_compressor": False},
}


def default_config_path():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "AgcMic", "config.json")
        if os.path.isfile(local):
            return local
        bundled = os.path.join(getattr(sys, "_MEIPASS", base), "config.json")
        return bundled if os.path.isfile(bundled) else os.path.join(base, "config.json")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


def _log_error(text):
    try:
        d = os.path.join(os.environ.get("LOCALAPPDATA", ""), "AgcMic")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text + "\n")
    except Exception:
        pass


def _memory_trim_loop(stop_evt):
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
        psapi.EmptyWorkingSet.restype = ctypes.c_int
    except Exception:
        return
    while not stop_evt.is_set():
        stop_evt.wait(20.0)
        try:
            psapi.EmptyWorkingSet(kernel32.GetCurrentProcess())
        except Exception:
            pass


class AgcMicApp:
    def __init__(self, config_path=None):
        self.config_path = config_path or default_config_path()
        with open(self.config_path, "r", encoding="utf-8") as f:
            self.cfg = json.load(f)
        self.dsp = AgcProcessor(self.cfg)
        self.stream = None
        self.devices = {}
        self.telemetry = {
            "running": False, "input_db": -60.0, "output_db": -60.0,
            "gain_db": 0.0, "clipping": False, "speech": False,
            "voip": "未启动", "broadcast": "未检测", "error": "",
            "input_missing": False,
        }
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._broadcast_thread = None
        self.status = {}

    def save_config(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.config_path)), exist_ok=True)
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, ensure_ascii=False, indent=2)

    def update(self, **kwargs):
        self.cfg.update(kwargs)
        self.dsp.apply_config(self.cfg)
        self.save_config()

    def apply_preset(self, name):
        if name in PRESETS:
            self.cfg["preset"] = name
            self.update(**PRESETS[name])

    def _callback(self, indata, outdata, frames, timing, status):
        try:
            mono = indata[:, 0] if indata.ndim > 1 else indata.reshape(-1)
            out = self.dsp.process(mono)
            outdata[:, 0] = out
            if outdata.shape[1] > 1:
                outdata[:, 1] = out
            with self._lock:
                self.telemetry["input_db"] = self.dsp.last_input_db
                self.telemetry["output_db"] = self.dsp.last_output_db
                self.telemetry["gain_db"] = self.dsp.gain_db
                self.telemetry["clipping"] = self.dsp.clipping
                self.telemetry["speech"] = self.dsp.speech
        except Exception as e:
            with self._lock:
                self.telemetry["error"] = str(e)

    def _broadcast_loop(self):
        while not self._stop_evt.is_set():
            if self.cfg.get("auto_configure_broadcast", True) and self.devices.get("capture_guid"):
                try:
                    st = ensure_broadcast(self.devices["capture_guid"])
                    if st["available"]:
                        msg = "已就绪"
                        if st["input_switched"]:
                            msg += " / 已切输入"
                        if st["effects_enabled"]:
                            msg += " / 已开降噪"
                        self.telemetry["broadcast"] = msg
                    else:
                        self.telemetry["broadcast"] = "Broadcast 未运行"
                except Exception as e:
                    self.telemetry["broadcast"] = "配置异常: " + str(e)[:40]
            self._stop_evt.wait(float(self.cfg.get("broadcast_check_interval", 5.0)))

    def start(self):
        return self._open_stream()

    def _open_stream(self):
        self.devices = find_devices(self.cfg)
        for ep in mm_endpoints(1):
            if ep["name"].lower() == self.devices["capture_name"].lower():
                set_endpoint_volume(ep["id"], 1.0, True)
        for ep in mm_endpoints(0):
            if ep["name"].lower() == self.devices["output_name"].lower():
                set_endpoint_volume(ep["id"], 1.0, True)
        if self.devices.get("input_missing"):
            self.telemetry["running"] = False
            self.telemetry["input_missing"] = True
            self.telemetry["voip"] = "未连接输入设备"
            self._stop_evt.clear()
            if self._broadcast_thread is None or not self._broadcast_thread.is_alive():
                self._broadcast_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
                self._broadcast_thread.start()
            return self.devices
        self.stream = sd.Stream(
            device=(self.devices["input_index"], self.devices["output_index"]),
            channels=(1, 2),
            samplerate=int(self.cfg.get("samplerate", 48000)),
            blocksize=int(self.cfg.get("blocksize", 480)),
            dtype="float32",
            latency="low",
            callback=self._callback,
        )
        self.stream.start()
        self.telemetry["running"] = True
        self.telemetry["input_missing"] = False
        self.telemetry["voip"] = self.devices["capture_name"]
        self._stop_evt.clear()
        self._broadcast_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self._broadcast_thread.start()
        return self.devices

    def stop(self):
        self._stop_evt.set()
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.telemetry["running"] = False

    def switch_input(self, name):
        self.cfg["input_device"] = name
        self.save_config()
        self.stop()
        return self._open_stream()


def _fatal(title, msg):
    _log_error(title + ": " + msg)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, title, 0x10)
    except Exception:
        print(title + ": " + msg, file=sys.stderr)


def _single_instance():
    import ctypes
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    h = kernel32.CreateMutexW(None, False, "AgcMic_SingleInstance_v1")
    if kernel32.GetLastError() == 183:
        from tray import signal_show
        signal_show()
        return None
    return h


def main():
    ap = argparse.ArgumentParser(description="AgcMic 人声自动增益")
    ap.add_argument("--no-ui", action="store_true")
    ap.add_argument("--minimized", action="store_true", help="启动后最小化到托盘")
    ap.add_argument("--config", default=None)
    ap.add_argument("--check", action="store_true", help="仅检查设备与配置")
    args = ap.parse_args()

    if not args.check and not args.no_ui:
        if _single_instance() is None:
            return
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        pass
    try:
        app = AgcMicApp(args.config)
        threading.Thread(target=_memory_trim_loop, args=(threading.Event(),), daemon=True).start()
        if args.check:
            print(json.dumps(find_devices(app.cfg), ensure_ascii=False, indent=2))
            return
        devices = app.start()
        _log_error("started: in=%s out=%s cap=%s" % (devices["input_name"], devices["output_name"], devices["capture_name"]))
        print("AgcMic 已启动:")
        print("  输入:", devices["input_name"])
        print("  输出:", devices["output_name"])
        print("  虚拟麦:", devices["capture_name"], devices["capture_guid"])
        if args.no_ui:
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                app.stop()
        else:
            from ui import run_ui
            run_ui(app, start_minimized=args.minimized)
    except Exception as e:
        _fatal("AgcMic 启动失败", str(e))
        raise


if __name__ == "__main__":
    main()
