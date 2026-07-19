# 鸟类项目 IMU 实时采集器

本项目用于 **维特智能 WT9011DCL-BT50** 的实时数据采集、CSV 保存和网页曲线显示。

本机实机已通过验收；具体设备名、包率、电量、温度和 GATT 证据见 [HARDWARE_TEST.md](./HARDWARE_TEST.md)。

已经按 BT50 专用协议实现：

- BLE 5.0 扫描、连接、GATT 枚举和 Notify 订阅；
- 断线、漏扫及“仍显示连接但 Notify 已静默”的持续自动重连；
- BT50 固定 20 字节 `55 61` 实时帧；
- `55 71` 寄存器回包，可选读取四元数、温度、电量等；
- 常见维特 11 字节协议、ASCII 和未知原始数据的兼容保存；
- 实时网页、标准 CSV、原始 `raw.bin`、检测/采集 JSON 报告；
- 模拟数据和离线重放，无硬件也能先验收整套流程。

> 重要：该型号的 USB-C 接口是充电接口，正常数据通道是 BLE 5.0。`capture-serial` 是为其他串口版传感器保留的兼容入口。

## 最快开始

在终端进入本目录：

```bash
cd "/Users/huyubo/Desktop/智勇/鸟/imu_recorder"
source .venv/bin/activate
```

先扫描：

```bash
imu-recorder scan-ble --seconds 10
```

看到名称包含 `WT` 的设备后，持续采集并打开实时网页：

```bash
imu-recorder capture-ble \
  --name WT \
  --duration 0 \
  --poll-extra quaternion,temperature,battery \
  --web
```

网页地址为 <http://127.0.0.1:8000>。按 `Ctrl+C` 会安全关闭并写完 CSV、原始数据和报告。

采集命令现在默认保持会话常驻：扫描暂时找不到设备、连接失败、连接中断，或已连接后连续 5 秒收不到 Notify，都会自动重新扫描和订阅。等待时间按 `1、2、4、8、15` 秒逐步退避并以 15 秒封顶，恢复后仍追加到同一份 CSV 和 `raw.bin`，包序号不会从头开始。`--duration 0` 会一直运行到按下 `Ctrl+C`；指定有限时长时，只累计已经建立 Notify 后的采集时间，扫描与重连等待不占用该时长。

网页右上角会区分“网页在线”和传感器的“正在连接 / 已连接 / 重连中 / 未连接”，所以暂时没有曲线时也能看出后台是否仍在找设备。

也可以双击 [start_bt50_realtime.command](./start_bt50_realtime.command)。它只读取数据，不会修改设备配置。

默认重连参数可以按需要调整：

```bash
imu-recorder capture-ble \
  --name WT901BLE67 \
  --duration 0 \
  --reconnect-initial-delay 1 \
  --reconnect-max-delay 15 \
  --notification-timeout 5 \
  --web
```

仅在排错时需要“一次失败就退出”，可加 `--no-reconnect`。`--notification-timeout 0` 可关闭静默看门狗，但长期采集不建议关闭。

### macOS 第一次使用

如果扫描报权限错误，在“系统设置 → 隐私与安全性 → 蓝牙”里允许终端或 Python 使用蓝牙。采集前请让手机上的 WitMotion App 与传感器断开，BLE 设备通常只能保持一个主连接。

macOS 扫描结果中的 `address` 是 CoreBluetooth UUID，不是传感器外壳上的 MAC。可以直接使用：

```bash
imu-recorder capture-ble --address "扫描所得 UUID" --duration 60 --web
```

## 无硬件实时演示

```bash
imu-recorder simulate --rate 50 --duration 0 --web
```

或双击 [start_realtime_demo.command](./start_realtime_demo.command)。模拟器生成真实 BT50 二进制帧，再走和硬件相同的分帧、解析、CSV 和 WebSocket 链路，不是前端假动画。

## 输出文件

未指定 `--out` 时，每次采集创建独立目录：

```text
data/sessions/YYYYMMDD_HHMMSS/
├── imu.csv
├── imu.raw.bin
└── capture_report.json
```

实机 BLE/串口采集还会写 `data/last_capture_attempt.json`。通过完整稳定性验证后，结果保存为 `data/capture_report.json`；后续一次扫描超时不会覆盖已经通过的实机结论。模拟和回放报告也不会覆盖它。

CSV 前 26 列固定为：

```text
pc_time_iso, pc_time_ns, elapsed_s, source_type, source_id,
packet_index, parser, packet_ok, raw_hex, raw_text,
ax_g, ay_g, az_g, gx_dps, gy_dps, gz_dps,
roll_deg, pitch_deg, yaw_deg, qw, qx, qy, qz,
temp_c, rssi, notes
```

其后保留 BT50 专用扩展列，例如位移模式的 `x_mm/y_mm/z_mm`、速度、磁场原始值、电池和实际回传率，避免专用回包被静默丢弃。

BLE 报告还会保存 `connection_attempts`、`successful_connections`、`connection_failures`、`reconnect_count`、`active_capture_s` 和最近 100 条 `connection_events`，便于追查具体何时断开及恢复。

报告中的 `transmission_capable`：

- `true`：持续收到数据、绝大多数可解析，而且检测到转动变化；
- `partial`：收到数据但采样过短、传感器没动或协议只能部分识别；
- `false`：没有收到有效数据。
- `unknown`：模拟/回放只证明软件链路，尚未验收实机。

## 设备检测和常用命令

同时检查串口与 BLE：

```bash
imu-recorder detect --seconds 8
```

指定 60 秒输出：

```bash
imu-recorder capture-ble \
  --name WT \
  --duration 60 \
  --out data/bird_imu.csv \
  --raw-out data/bird_imu.raw.bin \
  --web
```

重放一次保存的原始流：

```bash
imu-recorder replay data/bird_imu.raw.bin --out data/replayed.csv --web
```

只查看已有或仍在追加的 CSV：

```bash
imu-recorder serve --csv data/bird_imu.csv
```

其他串口版维特传感器可使用：

```bash
imu-recorder capture-serial \
  --port /dev/cu.usbserial-xxxx \
  --baud auto \
  --duration 60 \
  --web
```

## 10 Hz 与 200 Hz

官方规格支持 0.2–200 Hz，但设备默认通常为 10 Hz。采集命令为安全起见**绝不自动写设备配置**。

确实需要 200 Hz 时，先短时采集确认型号，再显式执行：

```bash
imu-recorder configure-bt50 \
  --name WT \
  --rate 200 \
  --mode imu \
  --yes-i-understand
```

该命令会按官方流程解锁、写入 `RATE=0x0B`、设为惯性数据模式并保存。设备没有明确的写入 ACK，因此配置后必须重新采集，查看网页和报告中的实际包率；电脑和周围无线环境也可能限制实际 200 Hz 吞吐。

如果设备之前被人为切换到“位移模式”，采集时需相应使用 `--mode displacement`。默认 `--mode imu` 对应加速度、角速度和姿态角。

## 鸟类项目使用边界

IMU 很适合分析姿态、转动、振动、拍翅节律和行为分类，也可通过 `pc_time_ns` 与视频对齐。但单个 IMU 的加速度二次积分会快速漂移，不能把它当成长期真实三维坐标。需要笼内绝对 `x/y/z` 轨迹时，应再接入多摄像头、UWB 或其他定位来源。

## 开发与验证

重新安装全部依赖：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install '.[web,test]'
```

运行测试：

```bash
.venv/bin/python -m pytest
```

官方资料：

- [WT9011DCL-BT50 产品规格书](https://wit-motion.yuque.com/wumwnr/docs/rwiclb)
- [BT50 蓝牙 5.0 专用协议](https://wit-motion.yuque.com/wumwnr/docs/ycui87fgg1mepk1u)
- [维特智能官方 BLE 5.0 SDK](https://github.com/WITMOTION/WitBluetooth_BWT901BLE5_0)
