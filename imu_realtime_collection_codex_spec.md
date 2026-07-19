# IMU / 陀螺仪实时数据采集工程说明

> 用途：把本说明交给 Codex，让 Codex 实现本地电脑端的 IMU 数据采集、实时传输检测、CSV 记录和简单实时可视化。
>
> 当前硬件来源：用户已采购天猫商品：`https://detail.tmall.com/item.htm?id=723976837857&skuId=5200355858329`
>
> 注意：该商品页在当前环境无法读取到完整参数，因此代码必须做“协议/接口自动检测”，不要假定唯一型号、唯一波特率或唯一数据格式。

---

## 0. 背景与重要边界

本阶段目标是先做 **陀螺仪 / IMU 数据收集**，不是直接生成鸟的三维 `x/y/z` 位置。

IMU 可能输出以下一种或多种数据：

- 三轴加速度：`ax, ay, az`
- 三轴角速度：`gx, gy, gz`
- 姿态角：`roll, pitch, yaw`
- 四元数：`qw, qx, qy, qz`
- 温度：`temp_c`
- 原始二进制帧或 ASCII 文本帧

这些数据适合用于：

- 检测飞行、停留、振翅、转向等行为
- 记录运动强度
- 与后续摄像头 3D 轨迹按时间戳合并
- 在网页中实时显示姿态和角速度曲线

但是，**不要在本阶段承诺用陀螺仪单独得到真实三维位置**。如果后续要得到鸟的真实 `x/y/z` 轨迹，应使用多摄像头、UWB 或 GNSS 等外部定位来源。

---

## 1. 本项目要实现的功能

实现一个 Python 项目，支持在本地电脑上检测 IMU 是否可以实时传输数据，并将数据保存为标准 CSV，同时提供可选的本地实时网页界面。

### 1.1 最小目标

必须实现：

1. 自动检测 USB 串口设备。
2. 自动尝试常见波特率。
3. 读取原始数据流。
4. 自动识别至少三类数据格式：
   - ASCII 文本行，例如逗号分隔数字。
   - 常见 WitMotion/维特智能二进制帧：`0x55 0x51/0x52/0x53 ... checksum`。
   - 未知二进制流：仍保存 `raw_hex`，不崩溃。
5. 保存 CSV。
6. 输出一个检测报告 JSON，判断是否能实时传输。

### 1.2 推荐目标

建议实现：

1. BLE 蓝牙低功耗扫描。
2. BLE GATT 服务/特征枚举。
3. BLE Notify 特征订阅。
4. Classic Bluetooth SPP 虚拟串口支持：如果系统配对后生成 COM 口，则按串口方式读取。
5. WebSocket 实时推送数据。
6. 本地 HTML 实时曲线：加速度、角速度、姿态角、包率、丢包/异常计数。

---

## 2. “可以实时传输”的判断标准

本项目里的“实时传输”定义为：

> 电脑端程序无需手动导出文件，能够连续收到设备发来的 IMU 数据包，并能边接收边保存/显示。

检测结果分三档：

| 结果 | 条件 |
|---|---|
| `true` | 10 秒内稳定收到数据，且传感器转动时数据发生合理变化 |
| `partial` | 能收到数据，但协议未知、频率不稳定、只能保存原始数据 |
| `false` | 无法检测到串口/BLE，或能连接但无持续数据输出 |

默认量化指标：

- 最低通过：`>= 1 Hz`，说明设备确实在实时输出。
- 可用目标：`>= 20 Hz`，足够观察鸟体运动趋势。
- 较好目标：`50–100 Hz`，适合飞行动作和振翅分析。
- 记录时长：默认 `60 s`。
- 数据完整性：解析成功率 `>= 90%` 为通过；未知协议则以原始包接收率为准。

---

## 3. 推荐项目结构

请 Codex 按如下结构实现：

```text
imu_recorder/
  pyproject.toml 或 requirements.txt
  README.md
  imu_recorder/
    __init__.py
    __main__.py
    cli.py
    detector.py
    serial_source.py
    ble_source.py
    bluetooth_spp_notes.py
    parsers/
      __init__.py
      base.py
      ascii_parser.py
      witmotion_parser.py
      raw_parser.py
    logger.py
    metrics.py
    realtime_buffer.py
    webapp.py
    static/
      index.html
  tests/
    test_witmotion_parser.py
    test_ascii_parser.py
    test_metrics.py
  data/
    .gitkeep
```

---

## 4. Python 依赖

`requirements.txt` 建议：

```txt
pyserial>=3.5
bleak>=0.22
fastapi>=0.110
uvicorn[standard]>=0.27
websockets>=12.0
pandas>=2.0
numpy>=1.24
plotly>=5.20
```

最小版本只需要：

```txt
pyserial>=3.5
bleak>=0.22
```

---

## 5. 命令行接口设计

请实现以下命令。

### 5.1 设备检测

```bash
python -m imu_recorder detect
```

功能：

- 列出当前所有串口。
- 扫描 BLE 设备。
- 给出候选设备列表。
- 输出 `data/detect_report.json`。

示例输出：

```text
[USB SERIAL]
1. COM3 - USB-SERIAL CH340
2. COM5 - Silicon Labs CP210x

[BLE]
1. WT901BLECL - AA:BB:CC:DD:EE:FF - RSSI -58
2. Unknown IMU - 11:22:33:44:55:66 - RSSI -71

Recommendation:
- Try serial COM3 at 115200 first.
- If no data, try BLE device WT901BLECL.
```

### 5.2 串口采集

```bash
python -m imu_recorder capture-serial --port COM3 --baud auto --duration 60 --out data/imu_serial.csv
```

参数：

- `--port`：Windows 如 `COM3`，macOS 如 `/dev/tty.usbserial-xxxx`，Linux 如 `/dev/ttyUSB0`。
- `--baud`：支持 `auto` 或指定值。
- `--duration`：采集秒数，`0` 表示持续采集直到 Ctrl+C。
- `--out`：CSV 输出路径。
- `--raw-out`：可选，保存原始二进制文件。
- `--web`：可选，启动实时网页。

自动波特率列表：

```python
BAUD_CANDIDATES = [
    9600, 19200, 38400, 57600, 115200,
    230400, 460800, 500000, 921600, 1000000
]
```

自动波特率逻辑：

1. 每个波特率试读 3 秒。
2. 如果识别到可解析帧，立即选用该波特率。
3. 如果无法解析但能收到稳定字节流，也允许 raw 模式继续。
4. 如果所有波特率都无数据，返回失败报告。

### 5.3 BLE 扫描

```bash
python -m imu_recorder scan-ble --seconds 10
```

功能：

- 扫描附近 BLE 设备。
- 打印名称、地址、RSSI、广播服务 UUID。
- 保存 `data/ble_scan.json`。

### 5.4 BLE 采集

```bash
python -m imu_recorder capture-ble --name WT --duration 60 --out data/imu_ble.csv
```

或：

```bash
python -m imu_recorder capture-ble --address AA:BB:CC:DD:EE:FF --duration 60 --out data/imu_ble.csv
```

功能：

1. 连接 BLE 设备。
2. 枚举 GATT services/characteristics。
3. 找出支持 `notify` 的 characteristic。
4. 对每个候选 notify characteristic 订阅 5 秒。
5. 如果收到数据，则开始正式采集。
6. 保存原始 notification 数据和解析结果。

### 5.5 本地实时网页

```bash
python -m imu_recorder serve --csv data/imu_serial.csv
```

或采集中同时打开：

```bash
python -m imu_recorder capture-serial --port COM3 --baud auto --web
```

网页地址：

```text
http://127.0.0.1:8000
```

网页至少显示：

- 当前数据源：Serial / BLE / Raw
- 当前包率 Hz
- 当前解析器：ASCII / WitMotion / Raw
- `gx, gy, gz` 实时曲线
- `ax, ay, az` 实时曲线
- `roll, pitch, yaw` 实时曲线
- 最近 20 条原始帧
- CSV 下载按钮

---

## 6. 标准 CSV 输出格式

所有数据都输出到统一 CSV。即使解析失败，也要保存原始数据。

字段：

```csv
pc_time_iso,pc_time_ns,elapsed_s,source_type,source_id,packet_index,parser,packet_ok,raw_hex,raw_text,ax_g,ay_g,az_g,gx_dps,gy_dps,gz_dps,roll_deg,pitch_deg,yaw_deg,qw,qx,qy,qz,temp_c,rssi,notes
```

字段说明：

| 字段 | 说明 |
|---|---|
| `pc_time_iso` | 电脑收到数据时的 ISO 时间 |
| `pc_time_ns` | `time.time_ns()` |
| `elapsed_s` | 采集开始后的秒数 |
| `source_type` | `serial` / `ble` / `raw_file` |
| `source_id` | COM 口、BLE 地址或文件名 |
| `packet_index` | 递增包序号 |
| `parser` | `ascii` / `witmotion` / `raw` |
| `packet_ok` | `true` / `false` |
| `raw_hex` | 原始字节十六进制 |
| `raw_text` | 如果是文本，保存原始文本 |
| `ax_g, ay_g, az_g` | 加速度，单位 g |
| `gx_dps, gy_dps, gz_dps` | 角速度，单位 degree/s |
| `roll_deg, pitch_deg, yaw_deg` | 姿态角，单位 degree |
| `qw, qx, qy, qz` | 四元数，可为空 |
| `temp_c` | 温度，可为空 |
| `rssi` | BLE RSSI，可为空 |
| `notes` | 错误或补充说明 |

---

## 7. 解析器要求

### 7.1 Raw parser

所有数据源都必须经过 raw parser 兜底。

要求：

- 不因未知字节崩溃。
- 保存 `raw_hex`。
- 若能 UTF-8/ASCII 解码，则保存 `raw_text`。
- 如果无法解码，`raw_text` 留空。

### 7.2 ASCII parser

支持这些情况：

```text
ax,ay,az,gx,gy,gz,roll,pitch,yaw
0.01,0.02,1.00,0.2,-0.1,0.0,1.2,3.4,5.6
```

或没有表头：

```text
0.01,0.02,1.00,0.2,-0.1,0.0,1.2,3.4,5.6
```

无表头时可按 6 或 9 个数字推断：

- 6 个数字：`ax, ay, az, gx, gy, gz`
- 9 个数字：`ax, ay, az, gx, gy, gz, roll, pitch, yaw`

### 7.3 WitMotion / 维特智能常见协议 parser

很多国内 IMU/姿态传感器使用类似 WitMotion 的二进制协议。该 parser 不应作为唯一协议，但应作为内置候选。

常见帧：

```text
帧头: 0x55
长度: 11 bytes
第 2 字节 ID:
  0x51 = acceleration
  0x52 = angular velocity
  0x53 = angle
  0x54 = magnetic
  0x59 = quaternion，部分型号支持
校验: sum(frame[0:10]) & 0xFF == frame[10]
```

常见换算，注意最终应做成配置项：

```python
# int16 小端
acc_g = raw / 32768.0 * 16.0
gyro_dps = raw / 32768.0 * 2000.0
angle_deg = raw / 32768.0 * 180.0
```

实现要求：

1. 使用缓冲区流式解析，不要假设一次 read 就是完整帧。
2. 能从任意字节流中重新同步到 `0x55` 帧头。
3. 校验失败时丢弃当前帧并记录错误计数。
4. 一个完整输出行可以由最近的 `0x51/0x52/0x53` 组合生成。
5. 如果只收到 `0x52` 角速度，也必须记录。

---

## 8. 串口读取实现要点

串口读取应避免永久阻塞。

建议：

```python
serial.Serial(port, baudrate=baud, timeout=0.05)
```

读取策略：

- 每次 `read(1024)`。
- 有数据就传给 parser。
- 没数据就继续循环，直到 duration 结束或 Ctrl+C。
- Ctrl+C 时要正常关闭串口、flush CSV。

注意：

- Windows COM 口可能被厂商上位机占用，需要提示用户关闭上位机。
- 如果 `PermissionError`，提示用户检查串口是否被占用。
- macOS/Linux 可能需要串口权限。

---

## 9. BLE 实现要点

BLE 的难点是不同厂商的 service/characteristic UUID 不同，所以不要硬编码唯一 UUID。

流程：

1. 使用 Bleak 扫描设备。
2. 连接目标设备。
3. 枚举所有 services。
4. 找到所有带 `notify` 属性的 characteristics。
5. 每个 notify characteristic 试订阅几秒。
6. 如果收到数据，就进入正式采集。
7. 将每次 notification 的 bytes 传给同一套 parser。

BLE 输出报告中必须包含：

```json
{
  "address": "AA:BB:CC:DD:EE:FF",
  "name": "WT901BLECL",
  "services": [
    {
      "uuid": "...",
      "characteristics": [
        {
          "uuid": "...",
          "properties": ["read", "notify"]
        }
      ]
    }
  ],
  "selected_notify_characteristic": "...",
  "received_notifications": 123,
  "bytes_received": 4567
}
```

---

## 10. 检测报告 JSON

每次检测或采集结束后输出：

```json
{
  "product_url": "https://detail.tmall.com/item.htm?id=723976837857&skuId=5200355858329",
  "test_time": "2026-07-18T12:00:00Z",
  "transmission_capable": "true | partial | false | unknown",
  "best_source_type": "serial | ble | bluetooth_spp | unknown",
  "best_source_id": "COM3",
  "baudrate": 115200,
  "parser": "witmotion",
  "duration_s": 60.0,
  "packets_received": 3000,
  "packets_parsed_ok": 2950,
  "bytes_received": 33000,
  "estimated_packet_rate_hz": 50.0,
  "estimated_byte_rate_Bps": 550.0,
  "fields_detected": ["ax_g", "ay_g", "az_g", "gx_dps", "gy_dps", "gz_dps", "roll_deg", "pitch_deg", "yaw_deg"],
  "recommendation": "Device can stream in real time over USB serial. Use COM3 at 115200 baud."
}
```

---

## 11. 实时网页要求

使用 FastAPI + WebSocket 或纯本地 HTML 均可。

推荐方式：

- 后端：FastAPI 提供 `/ws` WebSocket。
- 前端：Plotly 或原生 Canvas 绘制实时曲线。
- 保留最近 `N=1000` 个点，避免浏览器卡顿。
- 页面显示当前包率、数据源、解析器、异常计数。

页面不需要做 3D 位置轨迹。可以做一个“姿态球/姿态角预览”，但不是必须。

---

## 12. 与鸟类项目的数据接口

后续与摄像头 3D 轨迹合并时，按 `pc_time_ns` 或 `pc_time_iso` 对齐。

摄像头轨迹表：

```csv
pc_time_ns,x,y,z,track_confidence,visible_cameras
```

IMU 表：

```csv
pc_time_ns,ax_g,ay_g,az_g,gx_dps,gy_dps,gz_dps,roll_deg,pitch_deg,yaw_deg
```

合并后：

```csv
pc_time_ns,x,y,z,ax_g,ay_g,az_g,gx_dps,gy_dps,gz_dps,roll_deg,pitch_deg,yaw_deg,temp_c,humidity_pct
```

不要用 IMU 双积分直接生成长期 `x/y/z`。如果要短时间估计，可以作为实验功能，并必须标记为 `estimated_relative_motion`，不能当作真实定位。

---

## 13. 验收标准

Codex 实现完成后，至少满足：

1. `python -m imu_recorder detect` 能运行并生成报告。
2. `python -m imu_recorder capture-serial --port COMx --baud auto --duration 10` 能运行。
3. 未连接设备时程序能优雅报错，不崩溃。
4. 收到未知二进制数据时仍保存 `raw_hex`。
5. 对模拟 WitMotion 数据帧的单元测试通过。
6. 采集 CSV 包含标准字段。
7. 采集结束输出 `transmission_capable` 判断。
8. 可选：`--web` 启动实时页面，页面能显示实时数值。

---

## 14. 手动测试流程

用户收到硬件后按以下顺序测试。

### 14.1 USB 测试

1. 用 USB 连接 IMU 到电脑。
2. Windows 打开设备管理器，查看是否出现 COM 口。
3. 运行：

```bash
python -m imu_recorder detect
```

4. 若找到 COM 口，运行：

```bash
python -m imu_recorder capture-serial --port COM3 --baud auto --duration 60 --out data/imu_test.csv --web
```

5. 轻轻转动传感器，观察 `gx, gy, gz` 或 `roll, pitch, yaw` 是否变化。

### 14.2 蓝牙测试

1. 如果 USB 没有数据，打开电脑蓝牙。
2. 运行：

```bash
python -m imu_recorder scan-ble --seconds 10
```

3. 找到疑似 IMU 的设备名称，例如包含 `WT`, `BLE`, `IMU`, `JY`, `BWT`, `901`, `61`。
4. 运行：

```bash
python -m imu_recorder capture-ble --name WT --duration 60 --out data/imu_ble_test.csv --web
```

5. 如果系统配对后生成 COM 口，改用串口方式读取。

---

## 15. 常见失败与提示

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 找不到 COM 口 | 驱动未安装、线只支持充电、设备不是 USB 串口版 | 换数据线，安装 CH340/CP210x 驱动 |
| 有 COM 口但无数据 | 波特率不对、设备默认不自动输出、上位机占用 | 自动扫波特率；关闭厂商上位机；查说明书 |
| BLE 能看到但连不上 | 设备只支持厂商 App、系统已连接占用 | 断开手机 App；重启蓝牙 |
| BLE 连接成功但无通知 | 订阅错 characteristic、需要先写入启动命令 | 枚举所有 notify；保存服务列表供人工分析 |
| 数据能收但解析失败 | 协议未知或不是 WitMotion 格式 | 保存 raw_hex，后续根据说明书补 parser |
| 姿态角漂移 | 陀螺仪积分漂移，磁场干扰 | 做校准；yaw 不作为长期绝对方向 |

---

## 16. 给 Codex 的直接任务提示词

请把下面这一段直接发给 Codex：

```text
请实现一个 Python 项目 imu_recorder，用于检测并采集 IMU/陀螺仪的实时数据。硬件具体型号未知，来自天猫商品 https://detail.tmall.com/item.htm?id=723976837857&skuId=5200355858329，因此代码必须支持自动检测 USB 串口、自动尝试波特率、BLE 扫描和 BLE Notify 订阅。项目需要能将数据保存为统一 CSV，并判断设备是否具备实时传输能力。

请按本文档中的项目结构、CLI、CSV 字段、检测报告 JSON 和验收标准实现。必须内置三类 parser：ASCII parser、WitMotion 常见 0x55 二进制协议 parser、Raw parser。未知协议时不能崩溃，必须保存 raw_hex。

优先完成：
1. python -m imu_recorder detect
2. python -m imu_recorder capture-serial --port COM3 --baud auto --duration 60 --out data/imu.csv
3. python -m imu_recorder scan-ble --seconds 10
4. python -m imu_recorder capture-ble --name WT --duration 60 --out data/imu_ble.csv
5. 采集结束生成 data/detect_report.json 或 data/capture_report.json
6. 单元测试：WitMotion 0x55 帧解析、ASCII 行解析、未知二进制 raw 保存

可选实现 --web：FastAPI + WebSocket + 本地 HTML 实时显示 ax/ay/az、gx/gy/gz、roll/pitch/yaw、包率和原始帧。
```

---

## 17. 备注

本项目采集的是 IMU 数据。IMU 数据可以用于行为识别、姿态分析和与摄像头轨迹同步，但不能替代多摄像头/UWB/GNSS 的真实三维位置来源。
