# WT9011DCL-BT50 实机验收记录

测试日期：2026-07-18（Asia/Shanghai）

## 结论

本机已成功发现并连接传感器，**BLE 实时传输、协议解析、CSV、原始数据、扩展寄存器读取和实时网页均可用**。

最终报告结论：

```text
transmission_capable = true
hardware_verified = true
stable_data_stream = true
```

## 实际设备

- 采购型号：`WT9011DCL-BT50`
- 实际广播名称：`WT901BLE67`
- 本 Mac 的 CoreBluetooth 标识：`F7862478-CB59-1EE1-F806-C3C49DD71925`
- 扫描信号：约 `-39` 至 `-43 dBm`
- 广播服务：`0000FFE5-0000-1000-8000-00805F9A34FB`
- Notify：`0000FFE4-0000-1000-8000-00805F9A34FB`
- Write：`0000FFE9-0000-1000-8000-00805F9A34FB`

CoreBluetooth 标识只适用于当前 Mac；换电脑后应重新执行 `scan-ble`，不要把它当作物理 MAC 地址。

## 最终采集结果

最终数据位于 [data/wt901ble67_final](./data/wt901ble67_final/)：

- Notify 回调：133 次；部分回调包含多个 20 字节帧。
- 总帧数：144。
- 成功解析：144，失败：0。
- `55 61` 实时主数据：119 帧。
- `55 71` 只读寄存器回包：25 帧。
- 实测实时主数据率：`9.935 Hz`。
- 主数据连续时长：`11.877 s`。
- 最大主数据间隔：`0.151 s`。
- 丢弃通知：0。
- 原始数据：2880 字节，正好等于 144 × 20 字节。
- 检测到真实转动变化：是。

扩展字段实测：

- 当前回传率寄存器：`10 Hz`，和统计值吻合。
- 模块温度：`24.65–25.11 °C`。
- 电池寄存器：`3.74 V`。
- 按官方分段表换算电量：约 `50%`。
- 四元数 `qw/qx/qy/qz`：读取成功。
- 磁场 `hx_raw/hy_raw/hz_raw`：读取成功；由于官方协议与 SDK 对比例系数存在差异，CSV 保留原始有符号值，不擅自标成 µT 或 mG。

## 实时网页验收

模拟数据和实机数据都已验证：

- WebSocket 自动连接；
- 加速度、角速度、姿态角三组曲线实时刷新；
- 显示数据源、解析器、实时包率、异常和丢弃计数；
- 保留最近 1000 点和最近 20 条原始帧；
- CSV 下载可用；
- 浏览器控制台无错误。

## 持续重连验收

2026-07-18 已加入会话常驻重连机制：

- 初次漏扫或连接失败后不会退出；
- 真实 BLE 断链后重新扫描并订阅 `FFE4`；
- CoreBluetooth 仍显示已连接但连续 5 秒无 Notify 时，由静默看门狗主动重连；
- 重连前后的数据继续写入同一 CSV 和 `raw.bin`，`packet_index` 保持连续；
- 网页独立显示传感器的连接、已连接、重连中和未连接状态；
- 仅 `Ctrl+C` 正常结束长期采集，且重连过程不会写入或修改传感器配置。

自动化测试覆盖了首次漏扫、首次连接失败、真实断链、逻辑连接但数据静默，以及取消前无限运行。随后又用当前实机完成 12 秒回归采集，结果位于 [data/reconnect_validation](./data/reconnect_validation/)：

- 设备：`WT901BLE67`，RSSI `-38 dBm`；
- 连接尝试 1 次，成功 1 次，本次无需重连；
- 135/135 帧成功解析，0 丢弃；
- 主数据率 `9.943 Hz`，连续 `11.968 s`，最大间隔 `0.150 s`；
- `transmission_capable = true`，`hardware_verified = true`。

绿灯闪烁本身不要求手动反复按键；只要设备保持开机并未被手机 App 占用，采集器会持续寻找并恢复连接。

## 直接开始长期采集

双击 [start_bt50_realtime.command](./start_bt50_realtime.command)，或运行：

```bash
cd "/Users/huyubo/Desktop/智勇/鸟/imu_recorder"
.venv/bin/python -m imu_recorder capture-ble \
  --name WT901BLE67 \
  --duration 0 \
  --poll-extra quaternion,temperature,battery \
  --web
```

按 `Ctrl+C` 安全停止。程序会写完 CSV、`raw.bin` 和 JSON 报告。

## 200 Hz 说明

目前设备实测为默认 `10 Hz`。本次验收没有修改设备配置。

官方专用协议对本型号规定 200 Hz 的速率值为 `0x0B`。只有在确实需要更高时间分辨率时才建议显式配置，并在配置后重新按统计包率验收：

```bash
.venv/bin/python -m imu_recorder configure-bt50 \
  --name WT901BLE67 \
  --rate 200 \
  --mode imu \
  --yes-i-understand
```

## 官方依据

- [WT9011DCL-BT50 产品规格书](https://wit-motion.yuque.com/wumwnr/docs/rwiclb)
- [WT9011DCL-BT50 蓝牙 5.0 专用协议](https://wit-motion.yuque.com/wumwnr/docs/ycui87fgg1mepk1u)
- [维特智能官方 BLE 5.0 SDK](https://github.com/WITMOTION/WitBluetooth_BWT901BLE5_0)
