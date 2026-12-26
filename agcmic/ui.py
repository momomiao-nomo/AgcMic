import queue
import tkinter as tk
from tkinter import ttk

from audio import list_capture_names
from tray import TrayIcon


def _db_to_pct(db):
    return max(0.0, min(100.0, (db + 60.0) / 60.0 * 100.0))


def run_ui(app, start_minimized=False):
    root = tk.Tk()
    root.title("AgcMic · 人声自动增益")
    root.geometry("470x610")
    root.minsize(470, 610)
    root.resizable(False, False)
    root.attributes("-topmost", bool(app.cfg.get("ui_always_on_top", False)))

    actions = queue.Queue()
    tray = TrayIcon(actions)
    tray.start()
    visible = [not start_minimized]

    pad = {"padx": 14, "pady": 6}
    ttk.Label(root, text="AgcMic 人声自动增益", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", **pad)
    var_status = tk.StringVar(value="正在启动…")
    ttk.Label(root, textvariable=var_status, foreground="#4a90d9", font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=14)

    src_frame = ttk.Frame(root)
    src_frame.pack(fill="x", padx=14, pady=(6, 0))
    ttk.Label(src_frame, text="输入源", width=8).pack(side="left")
    var_src = tk.StringVar(value=(app.devices.get("input_name", "") if app.devices else app.cfg.get("input_device", "")))

    def refresh_devices():
        combo["values"] = list_capture_names()
        if app.devices and app.devices.get("input_name"):
            var_src.set(app.devices["input_name"])

    combo = ttk.Combobox(src_frame, textvariable=var_src, values=list_capture_names(), state="readonly", width=34)
    combo.pack(side="left", fill="x", expand=True)
    ttk.Button(src_frame, text="刷新设备", width=9, command=refresh_devices).pack(side="left", padx=6)

    def on_src(_):
        name = var_src.get()
        cur = app.devices.get("input_name", "")
        if not name or name == cur:
            return
        try:
            app.switch_input(name)
            var_status.set("已切换到输入源: " + name)
        except Exception as e:
            var_status.set("切换失败: " + str(e)[:50])
            var_src.set(cur)

    combo.bind("<<ComboboxSelected>>", on_src)

    def meter_row(label):
        frame = ttk.Frame(root)
        frame.pack(fill="x", padx=14, pady=3)
        ttk.Label(frame, text=label, width=8).pack(side="left")
        canvas = tk.Canvas(frame, height=16, bg="#20242b", highlightthickness=0)
        canvas.pack(side="left", fill="x", expand=True, padx=6)
        bar = canvas.create_rectangle(0, 0, 0, 16, fill="#4caf50", outline="")
        val = tk.StringVar(value="-60 dB")
        ttk.Label(frame, textvariable=val, width=10, anchor="e").pack(side="right")
        return canvas, bar, val

    c_in, b_in, v_in = meter_row("输入")
    c_out, b_out, v_out = meter_row("输出")

    info = ttk.Frame(root)
    info.pack(fill="x", padx=14, pady=6)
    var_gain = tk.StringVar(value="当前增益: 0.0 dB")
    ttk.Label(info, textvariable=var_gain, font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
    var_clip = tk.StringVar(value="")
    lbl_clip = ttk.Label(info, textvariable=var_clip, foreground="#e53935", font=("Microsoft YaHei UI", 10, "bold"))
    lbl_clip.pack(side="right")

    sep = ttk.Separator(root)
    sep.pack(fill="x", padx=14, pady=6)

    var_strength = tk.IntVar(value=int(app.cfg.get("strength", 50)))
    row = ttk.Frame(root)
    row.pack(fill="x", padx=14, pady=4)
    ttk.Label(row, text="自动增益强度", font=("Microsoft YaHei UI", 10)).pack(anchor="w")
    scale = ttk.Scale(root, from_=0, to=100, orient="horizontal", variable=var_strength)
    scale.pack(fill="x", padx=14)
    var_strength_text = tk.StringVar(value=str(var_strength.get()) + "%")
    ttk.Label(root, textvariable=var_strength_text, foreground="#555").pack(anchor="e", padx=14)

    def on_strength(_):
        v = int(round(var_strength.get()))
        var_strength_text.set(str(v) + "%")
        app.update(strength=v)

    scale.configure(command=on_strength)

    var_manual = tk.DoubleVar(value=float(app.cfg.get("manual_gain_db", 0.0)))
    manual_label = tk.StringVar(value="手动增益: %+.1f dB" % var_manual.get())
    ttk.Label(root, textvariable=manual_label, foreground="#555").pack(anchor="e", padx=14)
    manual_scale = ttk.Scale(root, from_=-24, to=30, orient="horizontal", variable=var_manual)
    manual_scale.pack(fill="x", padx=14)

    def on_manual(_):
        v = round(var_manual.get() * 2) / 2
        manual_label.set("手动增益: %+.1f dB" % v)
        app.update(manual_gain_db=v)

    manual_scale.configure(command=on_manual)

    def on_mode():
        m = var_mode.get()
        app.update(gain_mode=m)
        if m == "manual":
            scale.state(["disabled"])
            manual_scale.state(["!disabled"])
        else:
            scale.state(["!disabled"])
            manual_scale.state(["disabled"])

    mode_frame = ttk.Frame(root)
    mode_frame.pack(fill="x", padx=14, pady=(6, 0))
    ttk.Label(mode_frame, text="增益模式", font=("Microsoft YaHei UI", 10)).pack(anchor="w")
    var_mode = tk.StringVar(value=app.cfg.get("gain_mode", "auto"))
    ttk.Radiobutton(mode_frame, text="自动", variable=var_mode, value="auto", command=on_mode).pack(side="left", padx=(0, 8))
    ttk.Radiobutton(mode_frame, text="手动固定增益", variable=var_mode, value="manual", command=on_mode).pack(side="left")

    if app.cfg.get("gain_mode", "auto") == "manual":
        scale.state(["disabled"])
        manual_scale.state(["!disabled"])

    ttk.Label(root, text="预设", font=("Microsoft YaHei UI", 10)).pack(anchor="w", padx=14, pady=(8, 2))
    preset_row = ttk.Frame(root)
    preset_row.pack(fill="x", padx=14)
    for key, text in [("chat", "聊天"), ("game", "游戏"), ("record", "录音"), ("off", "关闭 AGC")]:
        ttk.Button(preset_row, text=text, width=9, command=lambda k=key: (app.apply_preset(k), var_strength.set(int(app.cfg["strength"])), var_strength_text.set(str(app.cfg["strength"]) + "%"))).pack(side="left", padx=2)

    opt_row = ttk.Frame(root)
    opt_row.pack(fill="x", padx=14, pady=6)
    var_bypass = tk.BooleanVar(value=app.dsp.bypass)
    ttk.Checkbutton(opt_row, text="旁路（原声对比）", variable=var_bypass,
                    command=lambda: setattr(app.dsp, "bypass", bool(var_bypass.get()))).pack(side="left")
    var_hum = tk.BooleanVar(value=bool(app.cfg.get("enable_hum_filter", True)))
    ttk.Checkbutton(opt_row, text="去电流声(50Hz)", variable=var_hum,
                    command=lambda: app.update(enable_hum_filter=bool(var_hum.get()))).pack(side="left", padx=12)
    var_spec = tk.BooleanVar(value=bool(app.cfg.get("enable_spectral_denoise", True)))
    ttk.Checkbutton(opt_row, text="频谱降噪", variable=var_spec,
                    command=lambda: app.update(enable_spectral_denoise=bool(var_spec.get()))).pack(side="left", padx=12)

    var_bc = tk.StringVar(value="Broadcast: 未检测")
    ttk.Label(root, textvariable=var_bc, foreground="#666", font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=14)

    var_dev = tk.StringVar(value="")
    ttk.Label(root, textvariable=var_dev, foreground="#888", font=("Microsoft YaHei UI", 8), wraplength=440).pack(anchor="w", padx=14, pady=(2, 6))

    btn_row = ttk.Frame(root)
    btn_row.pack(fill="x", padx=14, pady=6)
    var_btn = tk.StringVar(value="暂停")
    ttk.Button(btn_row, textvariable=var_btn, command=lambda: toggle()).pack(side="left")
    ttk.Button(btn_row, text="重新配置 Broadcast", command=lambda: app.update(auto_configure_broadcast=True)).pack(side="left", padx=8)
    ttk.Button(btn_row, text="退出", command=lambda: do_exit()).pack(side="right")

    def toggle():
        if app.stream is not None:
            app.stop()
            var_btn.set("启动")
        else:
            try:
                app.start()
                var_btn.set("暂停")
            except Exception as e:
                var_status.set("启动失败: " + str(e)[:60])

    def show_window():
        visible[0] = True
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        root.after(100, lambda: root.attributes("-topmost", bool(app.cfg.get("ui_always_on_top", False))))
        root.focus_force()

    def hide_window():
        visible[0] = False
        root.withdraw()
        tray.notify("AgcMic 仍在后台运行", "关闭窗口不会退出，右键托盘图标可打开或退出")

    def do_exit():
        try:
            app.stop()
        except Exception:
            pass
        try:
            tray.stop()
        except Exception:
            pass
        root.destroy()

    def poll_actions():
        try:
            while True:
                act = actions.get_nowait()
                if act == "show":
                    show_window()
                elif act == "toggle":
                    toggle()
                elif act == "quit":
                    do_exit()
                    return
        except queue.Empty:
            pass
        root.after(120, poll_actions)

    def refresh():
        if visible[0]:
            t = app.telemetry
            c_in.itemconfigure(b_in, width=int(c_in.winfo_width() * _db_to_pct(t["input_db"]) / 100.0))
            c_out.itemconfigure(b_out, width=int(c_out.winfo_width() * _db_to_pct(t["output_db"]) / 100.0))
            v_in.set("%.1f dB" % t["input_db"])
            v_out.set("%.1f dB" % t["output_db"])
            var_gain.set("当前增益: %+.1f dB" % t["gain_db"])
            var_clip.set("削波!" if t["clipping"] else "")
            var_bc.set("Broadcast: " + str(t["broadcast"]))
            if app.devices and var_src.get() != app.devices.get("input_name", ""):
                var_src.set(app.devices["input_name"])
            if app.devices:
                var_dev.set("输入: %s\n输出: %s" % (app.devices.get("input_name", ""), app.devices.get("output_name", "")))
            if t["error"]:
                var_status.set("音频错误: " + t["error"][:60])
            elif t.get("input_missing"):
                var_status.set("未找到可用麦克风，请插入后点『刷新设备』并选择输入源")
            else:
                var_status.set("运行中 · 强度 %d%%" % int(app.cfg.get("strength", 50)))
            delay = 60
        else:
            delay = 400
        root.after(delay, refresh)

    root.protocol("WM_DELETE_WINDOW", hide_window)
    poll_actions()
    refresh()
    if start_minimized:
        root.withdraw()
        tray.notify("AgcMic 已在后台启动", "右键托盘图标可打开窗口或退出")
    try:
        root.mainloop()
    finally:
        try:
            tray.stop()
        except Exception:
            pass
