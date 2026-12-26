# AgcMic

Windows 人声自动增益 / 去电流声 / 频谱降噪软件，串在物理麦克风与 NVIDIA Broadcast 之间：

```
USB 麦克风
   │  WASAPI 采集 (48kHz, 10ms 块)
   ▼
AgcMic 主程序
   ├─ 4 阶高通 110Hz（去轰隆/直流）
   ├─ 50Hz 工频陷波组（50–400Hz，8 次谐波，Q=25，去电流声/嗡嗡声）
   ├─ 轻量频谱降噪（512 点 STFT 自适应噪声门）
   ├─ 人声检测 + 门限（安静时压低底噪，不放大）
   ├─ 自动增益 AGC（小声自动提、大声自动压，强度 0–100% 可调）
   ├─ 压缩器（软拐点）
   └─ 限幅器（-1 dBFS 防削波）
   │  WASAPI 写入
   ▼
Virtual Audio Cable (Line 1) 播放端 ──► 录制端
   ▼
NVIDIA Broadcast（输入选 Line 1，降噪 + 回声消除）
   ▼
麦克风 (NVIDIA Broadcast) ──► 微信 / Discord / 游戏 / 直播
```

## 功能

- 自动增益（AGC）：目标音量、最大提升/压低、起控/释放速度都由「强度」滑杆联动（0–100%）
- 手动固定增益：一键切换到「手动」模式，用增益滑杆人工调高调低（−24 ~ +30 dB，步进 0.5 dB），输出增益固定不变
- 去电流声：针对 50Hz 工频及其谐波的级联陷波（中国市电 50Hz）
- 频谱降噪：适合处理 AI 降噪不擅长的残余底噪，同时基本不损伤人声
- 压缩 + 限幅：保证再大声也不爆音
- 控制面板：输入/输出电平条、当前增益 dB、削波灯、预设（聊天/游戏/录音/关闭 AGC）、旁路对比、去电流声与频谱降噪开关
- 自动配置 NVIDIA Broadcast：启动后每 5 秒检查并把 Broadcast 输入切到虚拟线缆、确保降噪/回声消除开启、确保虚拟麦克风未静音且音量为 100%
- 按硬件名称自动识别 USB 麦克风与虚拟线缆设备
- 后台常驻：点窗口关闭按钮只是收进系统托盘（右键托盘图标：显示主界面 / 暂停继续 / 退出），支持单实例（重复启动会唤出已有窗口）
- 开机自启：启动文件夹快捷方式带 `--minimized`，开机直接后台启动到托盘
- 低占用：静音/无输入时走快速路径（CPU 接近 0）；处理时进程优先级设为低于正常，实测持续语音约占单核 6–10%、内存约 70MB

## 目录

- `agcmic/` 主程序源码
  - `main.py` 入口、音频流、Broadcast 自动配置守护
  - `dsp.py` DSP：高通、陷波、频谱降噪、AGC、压缩、限幅
  - `audio.py` WASAPI 设备发现、端点音量/静音（ctypes COM）
  - `broadcast.py` NVIDIA Broadcast 本地 MCP 网关客户端
  - `ui.py` Tkinter 控制面板
  - `config.json` 默认配置
- `installer/setup_launcher.py` 一键安装器（卸载 VB-Audio、安装 VAC、部署主程序、快捷方式、开机自启）

## 运行（源码）

需要 Python 3.10+ 与依赖：

```bash
pip install numpy sounddevice
python agcmic/main.py            # 启动带界面
python agcmic/main.py --no-ui    # 仅后台运行
python agcmic/main.py --check    # 检查设备匹配
```

前置：系统需已安装 Virtual Audio Cable（VAC Lite 即可），且 NVIDIA Broadcast 正在运行。

## 打包

```bash
pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name AgcMic \
  --add-data "agcmic/config.json;." agcmic/main.py
python -m PyInstaller --noconfirm --onefile --console --name AgcMic_Setup \
  --add-data "dist/AgcMic.exe;." --add-data "agcmic/config.json;." \
  --add-data "vac471lite.zip;." installer/setup_launcher.py
```

> 安装器需要把 VAC Lite 官方包命名为 `vac471lite.zip` 放在构建目录（请从 <https://vac.muzychenko.net/> 官方下载）。
> VAC Lite 仅允许个人家庭使用，本仓库不包含其二进制文件。

## 配置说明（config.json）

| 键 | 默认 | 说明 |
|---|---|---|
| `strength` | 50 | AGC 强度 0–100 |
| `enable_agc` / `enable_compressor` / `enable_limiter` | true | 各处理模块开关 |
| `enable_hpf` / `hpf_hz` | true / 110 | 高通开关与截止频率 |
| `enable_hum_filter` / `hum_base_hz` / `hum_notch_q` / `hum_notch_count` | true / 50 / 25 / 8 | 工频陷波组（60Hz 电网改 `hum_base_hz: 60`） |
| `enable_spectral_denoise` / `denoise_floor_db` / `denoise_over_sub` / `denoise_quiet_db` | true / -18 / 1.2 / -50 | 频谱降噪参数 |
| `enable_gate` / `gate_open_db` / `gate_close_db` | true / -55 / -60 | 人声门限 |
| `auto_configure_broadcast` / `broadcast_check_interval` | true / 5.0 | 自动配置 Broadcast |
| `input_device_hint` | `15- USB Audio Device` | 物理麦克风匹配关键字 |
| `virtual_cable_preference` | `["Line 1 (Virtual Audio Cable)", "CABLE "]` | 虚拟线缆匹配顺序 |

## 已知说明

- 需要 NVIDIA Broadcast 的本地 MCP 网关（默认 `http://127.0.0.1:18100/gateway`，Broadcast 2.3+ 自带）
- 只对 50Hz 电网有效；60Hz 地区请把 `hum_base_hz` 改为 60
- 音频链路会引入约 20–40ms 延迟
