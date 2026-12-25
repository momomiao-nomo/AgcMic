import json
import urllib.request
from audio import mm_endpoints, set_endpoint_volume

GATEWAY = "http://127.0.0.1:18100/gateway"


def _post(payload, timeout=6):
    req = urllib.request.Request(
        GATEWAY,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("utf-8", "replace")
    for line in text.splitlines():
        if line.startswith("data: "):
            text = line[6:]
            break
    return json.loads(text)


def _tool(name, arguments=None):
    return _post({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    })


def _struct(result):
    return result.get("result", {}).get("structuredContent", {})


def ensure_virtual_mic_volume():
    for ep in mm_endpoints(1):
        if "NVIDIA Broadcast" in ep["name"]:
            return set_endpoint_volume(ep["id"], 1.0, True)
    return False


def ensure_broadcast(capture_guid):
    status = {"available": False, "input_switched": False, "effects_enabled": False, "virtual_mic_unmuted": False}
    try:
        _post({
            "jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "AgcMic", "version": "1.0"}},
        })
    except Exception:
        return status
    status["available"] = True
    status["virtual_mic_unmuted"] = ensure_virtual_mic_volume()
    try:
        devices = _struct(_tool("list_devices")).get("microphones", [])
        active = next((d for d in devices if d.get("active")), None)
        wanted = capture_guid.lower() if capture_guid else ""
        if wanted and (not active or str(active.get("id", "")).lower() != wanted):
            target = next((d for d in devices if str(d.get("id", "")).lower() == wanted), None)
            if target:
                _tool("set_active_device", {"kind": "microphone", "deviceId": target["id"]})
                status["input_switched"] = True
    except Exception:
        pass
    try:
        state = _struct(_tool("get_broadcast_state")).get("microphone", {})
        need = []
        if not state.get("noise_removal", {}).get("enabled"):
            need.append({"effectId": "noise_removal", "enabled": True, "params": {"strength": 1}})
        if not state.get("room_echo_removal", {}).get("enabled"):
            need.append({"effectId": "room_echo_removal", "enabled": True, "params": {"strength": 1}})
        if need:
            _tool("set_effects", {"effects": need})
            status["effects_enabled"] = True
        else:
            status["effects_enabled"] = True
    except Exception:
        status["effects_enabled"] = False
    return status
