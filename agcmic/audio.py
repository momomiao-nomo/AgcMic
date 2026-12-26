import ctypes
import ctypes.wintypes as wt
import uuid
import sounddevice as sd

ole32 = ctypes.windll.ole32
ole32.CoInitialize(None)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, s=""):
        super().__init__()
        if s:
            u = uuid.UUID(s)
            self.Data1 = u.time_low
            self.Data2 = u.time_mid
            self.Data3 = u.time_hi_version
            for i, b in enumerate(u.bytes[8:]):
                self.Data4[i] = b


def _vt(ptr):
    return ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


def _fn(vtable, idx, restype, *argtypes):
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[idx])


def _enumerator():
    ole32.CoInitialize(None)
    ole32.CoCreateInstance.restype = ctypes.c_long
    p = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")),
        None, 23,
        ctypes.byref(GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")),
        ctypes.byref(p),
    )
    if hr != 0:
        raise RuntimeError("MMDeviceEnumerator failed 0x%08X" % (hr & 0xffffffff))
    return p


def _friendly_name(endpoint_id, flow):
    import winreg
    folder = "Capture" if flow == 1 else "Render"
    guid = endpoint_id.rsplit(".", 1)[-1]
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\%s\%s\Properties" % (folder, guid)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            val, _ = winreg.QueryValueEx(k, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")
            name = str(val)
            try:
                desc, _ = winreg.QueryValueEx(k, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6")
                desc = str(desc)
                if desc and desc.lower() not in name.lower():
                    name = "%s (%s)" % (name, desc)
            except OSError:
                pass
            return name
    except OSError:
        return ""


def mm_endpoints(flow=1):
    p_enum = _enumerator()
    ev = _vt(p_enum.value)
    GetDefault = _fn(ev, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
    Enum = _fn(ev, 3, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
    p_def = ctypes.c_void_p()
    GetDefault(p_enum, flow, 0, ctypes.byref(p_def))
    default_id = ""
    if p_def.value:
        GetId = _fn(_vt(p_def.value), 5, ctypes.c_long, ctypes.POINTER(wt.LPWSTR))
        s = wt.LPWSTR()
        GetId(p_def, ctypes.byref(s))
        default_id = s.value or ""
    p_col = ctypes.c_void_p()
    Enum(p_enum, flow, 0xF, ctypes.byref(p_col))
    cv = _vt(p_col.value)
    GetCount = _fn(cv, 3, ctypes.c_long, ctypes.POINTER(wt.UINT))
    Item = _fn(cv, 4, ctypes.c_long, wt.UINT, ctypes.POINTER(ctypes.c_void_p))
    cnt = wt.UINT()
    GetCount(p_col, ctypes.byref(cnt))
    out = []
    for i in range(cnt.value):
        p_dev = ctypes.c_void_p()
        Item(p_col, i, ctypes.byref(p_dev))
        if not p_dev.value:
            continue
        GetId = _fn(_vt(p_dev.value), 5, ctypes.c_long, ctypes.POINTER(wt.LPWSTR))
        s = wt.LPWSTR()
        GetId(p_dev, ctypes.byref(s))
        name = _friendly_name(s.value or "", flow)
        out.append({"id": (s.value or ""), "name": name, "default": (s.value or "").lower() == default_id.lower()})
    return out


def set_endpoint_volume(endpoint_id, scalar=1.0, unmute=True):
    if not endpoint_id:
        return False
    p_enum = _enumerator()
    GetDevice = _fn(_vt(p_enum.value), 5, ctypes.c_long, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))
    p_dev = ctypes.c_void_p()
    if GetDevice(p_enum, endpoint_id, ctypes.byref(p_dev)) != 0:
        return False
    Activate = _fn(_vt(p_dev.value), 3, ctypes.c_long, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    p_vol = ctypes.c_void_p()
    hr = Activate(p_dev, ctypes.byref(GUID("5CDF2C82-841E-4546-9722-0CF74078229A")), 23, None, ctypes.byref(p_vol))
    if hr != 0:
        return False
    vv = _vt(p_vol.value)
    ok = True
    if unmute:
        SetMute = _fn(vv, 14, ctypes.c_long, wt.BOOL, ctypes.c_void_p)
        ok = SetMute(p_vol, 0, None) >= 0
    SetScalar = _fn(vv, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)
    ok = (SetScalar(p_vol, ctypes.c_float(scalar), None) >= 0) and ok
    return ok


def _sd_devices():
    hostapis = sd.query_hostapis()
    wasapi = {i for i, h in enumerate(hostapis) if "WASAPI" in h.get("name", "")}
    return [dict(d, index=i) for i, d in enumerate(sd.query_devices()) if d["hostapi"] in wasapi]


def list_capture_names():
    return sorted({d["name"] for d in _sd_devices() if d["max_input_channels"] > 0})


def find_devices(cfg):
    devs = _sd_devices()
    hint = cfg.get("input_device", "") or cfg.get("input_device_hint", "15- USB Audio Device")
    prefs = cfg.get("virtual_cable_preference", ["Line 1 (Virtual Audio Cable)", "CABLE "])

    physical = None
    for d in devs:
        if d["max_input_channels"] > 0 and d["name"].lower() == hint.lower():
            physical = d
            break
    if physical is None:
        for d in devs:
            if d["max_input_channels"] > 0 and hint.lower() in d["name"].lower():
                physical = d
                break
    if physical is None:
        virtual = ["virtual audio cable", "nvidia broadcast", "voicemeeter", "cable",
                   "uu远程", "avsoft", "steam streaming", "vb-audio"]
        for d in devs:
            if d["max_input_channels"] > 0 and not any(v in d["name"].lower() for v in virtual):
                physical = d
                break

    render = None
    capture = None
    for pref in prefs:
        for d in devs:
            if pref.lower() in d["name"].lower():
                if d["max_output_channels"] > 0 and render is None:
                    render = d
                if d["max_input_channels"] > 0 and capture is None:
                    capture = d
        if render and capture:
            break

    if render is None or capture is None:
        missing = []
        if render is None: missing.append("虚拟线缆播放端")
        if capture is None: missing.append("虚拟线缆录制端")
        raise RuntimeError("缺少设备: " + ", ".join(missing))

    cap_guid = ""
    best = 0
    for ep in mm_endpoints(1):
        nm = ep["name"].lower()
        if nm and nm in capture["name"].lower() and len(nm) > best:
            cap_guid = ep["id"]
            best = len(nm)
    return {
        "input_index": physical["index"] if physical else None,
        "output_index": render["index"],
        "input_name": physical["name"] if physical else None,
        "input_missing": physical is None,
        "output_name": render["name"],
        "capture_name": capture["name"],
        "capture_guid": cap_guid,
    }
