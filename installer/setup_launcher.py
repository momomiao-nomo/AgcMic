import ctypes
import os
import shutil
import subprocess
import sys
import time
import zipfile

APP_NAME = "AgcMic"
LOCAL_APP = os.path.join(os.environ.get("LOCALAPPDATA", ""), APP_NAME, "AgcMic.exe")
VAC_SETUP_MARKERS = [
    r"C:\Windows\System32\drivers\vrtaucbl.sys",
    r"C:\Program Files\Virtual Audio Cable\vrtaucbl.inf",
]
VB_UNINSTALLER = r"C:\Program Files\VB\CABLE\VBCABLE_Setup_x64.exe"


def log(msg):
    print(msg, flush=True)
    try:
        os.makedirs(os.path.join(os.environ.get("LOCALAPPDATA", ""), APP_NAME), exist_ok=True)
        with open(os.path.join(os.environ.get("LOCALAPPDATA", ""), APP_NAME, "setup.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg + "\n")
    except Exception:
        pass


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_elevated():
    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = " ".join('"%s"' % a for a in sys.argv[1:])
    else:
        exe = sys.executable
        params = '"%s" %s' % (os.path.abspath(sys.argv[0]), " ".join('"%s"' % a for a in sys.argv[1:]))
    ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)


def wait_for_vac(timeout=300):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for p in VAC_SETUP_MARKERS:
            if os.path.exists(p):
                return True
        time.sleep(2)
    return False


def remove_old_vb():
    log("[1/4] 卸载旧的 VB-Cable / Voicemeeter 驱动...")
    if os.path.exists(VB_UNINSTALLER):
        try:
            subprocess.run([VB_UNINSTALLER, "-u", "-h"], timeout=120)
            log("  VB-Cable 卸载命令已执行")
        except Exception as e:
            log("  VB-Cable 卸载命令异常: %s" % e)
    else:
        log("  未发现 VB-Cable 安装目录")
    try:
        out = subprocess.run(["pnputil", "/enum-drivers"], capture_output=True, text=True, errors="ignore", timeout=60).stdout
        for block in out.split("\n\n"):
            low = block.lower()
            if ("vb-audio" in low or "vbmme" in low or "voicemeeter" in low) and "oem" in low:
                pub = ""
                orig = ""
                for line in block.splitlines():
                    t = line.strip()
                    if t.startswith("Published Name:") or t.startswith("发布名称:"):
                        pub = t.split(":", 1)[1].strip()
                    if t.startswith("原始名称:") or t.startswith("Original Name:"):
                        orig = t.split(":", 1)[1].strip()
                if pub and (("vb" in orig.lower()) or ("voicemeeter" in low) or ("vb-audio" in low)):
                    log("  删除残留驱动包 %s (%s)" % (pub, orig))
                    subprocess.run(["pnputil", "/delete-driver", pub, "/uninstall", "/force"],
                                   capture_output=True, text=True, errors="ignore", timeout=60)
        for dev in ("ROOT\\MEDIA\\0002", "ROOT\\MEDIA\\0008"):
            subprocess.run(["pnputil", "/remove-device", dev],
                           capture_output=True, text=True, errors="ignore", timeout=60)
    except Exception as e:
        log("  清理残留驱动时出错: %s" % e)


def install_vac(base):
    log("[2/4] 安装 Virtual Audio Cable Lite 虚拟线缆...")
    if any(os.path.exists(p) for p in VAC_SETUP_MARKERS):
        log("  VAC 已安装，跳过")
        return True
    vac_zip = os.path.join(base, "vac471lite.zip")
    vac_dir = os.path.join(os.environ.get("TEMP", "."), "AgcMic_VAC")
    if os.path.isdir(vac_dir):
        shutil.rmtree(vac_dir, ignore_errors=True)
    os.makedirs(vac_dir, exist_ok=True)
    with zipfile.ZipFile(vac_zip) as z:
        z.extractall(vac_dir)
    setup = os.path.join(vac_dir, "setup.exe")
    log("")
    log("  >>> 即将打开 VAC 安装向导。请在弹出的窗口里一路点确定/Install 完成安装。")
    log("  >>> 安装完成后向导会关闭，本安装器会自动继续。")
    log("")
    subprocess.Popen([setup], cwd=vac_dir)
    ok = wait_for_vac(timeout=300)
    if ok:
        log("  VAC 驱动已就位")
    else:
        log("  未检测到 VAC 驱动（可能向导未完成，或系统需要重启）")
    return ok


def install_app(base):
    log("[3/4] 安装 AgcMic 主程序...")
    dst_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), APP_NAME)
    os.makedirs(dst_dir, exist_ok=True)
    src_exe = os.path.join(base, "AgcMic.exe")
    shutil.copy2(src_exe, LOCAL_APP)
    cfg_dst = os.path.join(dst_dir, "config.json")
    if not os.path.exists(cfg_dst):
        shutil.copy2(os.path.join(base, "config.json"), cfg_dst)
    log("  主程序已安装到 " + LOCAL_APP)

    def shortcut(link_path, target, desc):
        ps = (
            "$w=New-Object -ComObject WScript.Shell;"
            "$s=$w.CreateShortcut('%s');"
            "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.Description='%s';"
            "$s.Save()" % (link_path, target, dst_dir, desc)
        )
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, timeout=30)

    start_menu = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\AgcMic.lnk")
    startup = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup\AgcMic.lnk")
    desktop = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop", "AgcMic.lnk")
    for p in (start_menu, startup, desktop):
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            shortcut(p, LOCAL_APP, "AgcMic 人声自动增益")
        except Exception as e:
            log("  创建快捷方式失败 %s: %s" % (p, e))
    log("  已创建 开始菜单 / 桌面 / 开机自启 快捷方式")
    return dst_dir


def start_app():
    log("[4/4] 启动 AgcMic...")
    try:
        subprocess.Popen([LOCAL_APP], cwd=os.path.dirname(LOCAL_APP))
        log("  已启动，请查看任务栏窗口")
    except Exception as e:
        log("  启动失败: %s" % e)


def main():
    log("==== AgcMic 一键安装 ====")
    if not is_admin():
        log("需要管理员权限，正在自动请求提权…")
        relaunch_elevated()
        return
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    remove_old_vb()
    vac_ok = install_vac(base)
    install_app(base)
    start_app()
    log("")
    log("安装完成。")
    if not vac_ok:
        log("提示：VAC 驱动尚未检测到，若刚完成安装请按提示重启电脑后，再双击桌面的 AgcMic 启动。")
    log("使用步骤：AgcMic 会自动把 NVIDIA Broadcast 的输入切成虚拟线缆并开启降噪/回声消除。")
    log("如果 Broadcast 里显示输入未切换，点 AgcMic 窗口里的“重新配置 Broadcast”即可。")
    if sys.stdin and sys.stdin.isatty():
        input("按回车退出…")


if __name__ == "__main__":
    main()
