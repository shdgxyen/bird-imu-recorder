from __future__ import annotations

import argparse
import asyncio
import csv
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Coroutine
import webbrowser

from . import __version__
from .capture import CapturePipeline
from .detector import detect_devices
from .parsers import create_parser
from .realtime import RealtimeHub
from .report import build_capture_report, write_json
from .schema import CSV_FIELDS, default_session_paths
from .sources.base import SourceError
from .sources.ble import capture_ble, configure_bt50, scan_ble
from .sources.replay import replay_file, run_simulation
from .sources.serial import capture_serial


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="imu-recorder",
        description="WT9011DCL-BT50 实时采集、CSV 记录和本地网页。",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    detect = commands.add_parser("detect", help="列出串口并扫描 BLE")
    detect.add_argument("--seconds", type=float, default=8.0, help="BLE 扫描秒数")
    detect.add_argument("--out", default="data/detect_report.json")

    scan = commands.add_parser("scan-ble", help="只扫描 BLE 并保存广播信息")
    scan.add_argument("--seconds", type=float, default=10.0)
    scan.add_argument("--out", default="data/ble_scan.json")

    serial = commands.add_parser("capture-serial", help="从 USB/蓝牙串口采集")
    serial.add_argument("--port", required=True)
    serial.add_argument("--baud", default="auto")
    serial.add_argument("--probe-seconds", type=float, default=3.0)
    _add_capture_arguments(serial)

    ble = commands.add_parser("capture-ble", help="从 BT50 BLE Notify 实时采集")
    target = ble.add_mutually_exclusive_group()
    target.add_argument("--name", default="WT", help="设备名包含文本；默认 WT")
    target.add_argument("--address", help="扫描所得标识；macOS 下通常是 UUID")
    ble.add_argument("--scan-seconds", type=float, default=8.0)
    ble.add_argument("--scan-attempts", type=int, default=3, help="广播偶发漏扫时自动重试次数")
    ble.add_argument("--candidate-seconds", type=float, default=5.0)
    ble.add_argument("--notify-uuid")
    ble.add_argument("--write-uuid")
    ble.add_argument(
        "--reconnect",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="断线、漏扫或 Notify 静默后持续重连（默认开启；可用 --no-reconnect 关闭）",
    )
    ble.add_argument(
        "--reconnect-initial-delay",
        type=float,
        default=1.0,
        help="首次重连等待秒数；连续失败时指数退避",
    )
    ble.add_argument(
        "--reconnect-max-delay",
        type=float,
        default=15.0,
        help="连续失败时的最长重连等待秒数",
    )
    ble.add_argument(
        "--notification-timeout",
        type=float,
        default=5.0,
        help="已连接但无 Notify 多少秒后强制重连；0 表示关闭看门狗",
    )
    ble.add_argument(
        "--poll-extra",
        default="",
        help="只读查询，逗号分隔：quaternion,temperature,battery,mag,rate,version",
    )
    _add_capture_arguments(ble)

    simulate = commands.add_parser("simulate", help="硬件未到时生成 BT50 实时模拟数据")
    simulate.add_argument("--rate", type=float, default=50.0)
    simulate.add_argument("--fast", action="store_true", help="不按真实时间等待")
    _add_capture_arguments(simulate, duration=10.0)

    replay = commands.add_parser("replay", help="重放保存的 raw.bin")
    replay.add_argument("input")
    replay.add_argument("--chunk-size", type=int, default=256)
    replay.add_argument("--chunk-interval", type=float, default=0.0)
    _add_capture_arguments(replay, duration=None)

    serve = commands.add_parser("serve", help="用网页查看已有或正在追加的 CSV")
    serve.add_argument("--csv", required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    configure = commands.add_parser(
        "configure-bt50", help="显式写入回传率/数据模式（采集命令绝不会自动写配置）"
    )
    configure_target = configure.add_mutually_exclusive_group()
    configure_target.add_argument("--name", default="WT")
    configure_target.add_argument("--address")
    configure.add_argument("--rate", type=int, choices=[10, 20, 50, 100, 200], default=200)
    configure.add_argument("--mode", choices=["imu", "displacement"], default="imu")
    configure.add_argument("--scan-seconds", type=float, default=8.0)
    configure.add_argument("--scan-attempts", type=int, default=3)
    configure.add_argument("--write-uuid")
    configure.add_argument(
        "--yes-i-understand",
        action="store_true",
        help="确认将解锁、写入并保存传感器配置",
    )
    configure.add_argument("--out", default="data/configure_report.json")
    return parser


def _add_capture_arguments(parser: argparse.ArgumentParser, duration: float | None = 60.0) -> None:
    if duration is not None:
        parser.add_argument("--duration", type=float, default=duration, help="秒；0 表示直到 Ctrl+C")
    parser.add_argument("--out", help="CSV 路径；省略则创建时间戳会话目录")
    parser.add_argument("--raw-out", help="原始字节路径；省略则与 CSV 同目录")
    parser.add_argument("--report-out", help="采集报告路径")
    parser.add_argument(
        "--parser",
        choices=["auto", "bt50", "witmotion11", "ascii", "raw"],
        default="auto",
    )
    parser.add_argument("--mode", choices=["imu", "displacement"], default="imu")
    parser.add_argument("--web", action="store_true", help="同时启动实时网页")
    parser.add_argument("--web-host", default="127.0.0.1")
    parser.add_argument("--web-port", type=int, default=8000)


def _parser_for(name: str, mode: str):
    if name == "auto":
        return create_parser(name, bt50_mode=mode)
    if name == "bt50":
        return create_parser(name, mode=mode)
    return create_parser(name)


def _capture_paths(args: argparse.Namespace) -> tuple[Path, Path, Path]:
    defaults = default_session_paths()
    csv_path = Path(args.out).expanduser() if args.out else defaults["csv"]
    raw_path = (
        Path(args.raw_out).expanduser()
        if args.raw_out
        else csv_path.with_name(csv_path.stem + ".raw.bin")
    )
    report_path = (
        Path(args.report_out).expanduser()
        if args.report_out
        else csv_path.with_name("capture_report.json")
    )
    return csv_path, raw_path, report_path


def _start_web(hub: RealtimeHub, csv_path: Path, host: str, port: int) -> threading.Thread:
    try:
        from .webapp import run_web_server
    except ImportError as exc:
        raise SourceError(
            "实时网页依赖尚未安装；请执行 pip install -e '.[web]'。"
        ) from exc
    thread = threading.Thread(
        target=run_web_server,
        kwargs={"hub": hub, "csv_path": csv_path, "host": host, "port": port},
        daemon=True,
        name="imu-web-server",
    )
    thread.start()
    url = f"http://{host}:{port}"
    print(f"实时网页：{url}")
    if host in {"127.0.0.1", "localhost"}:
        opener = threading.Timer(0.8, lambda: webbrowser.open(url))
        opener.daemon = True
        opener.start()
    return thread


def _write_capture_reports(
    report_path: Path, report: dict[str, Any], *, update_hardware_latest: bool
) -> None:
    write_json(report_path, report)
    if not update_hardware_latest:
        return
    attempt = Path("data/last_capture_attempt.json")
    if report_path.resolve() != attempt.resolve():
        write_json(attempt, report)
    latest = Path("data/capture_report.json")
    # Once a physical stream has passed the full stability check, a later
    # discovery timeout must not erase that verified result.
    existing_verified = False
    if latest.is_file():
        try:
            existing_verified = bool(json.loads(latest.read_text(encoding="utf-8")).get("hardware_verified"))
        except (OSError, ValueError, TypeError):
            existing_verified = False
    if report.get("hardware_verified") or not existing_verified:
        if report_path.resolve() != latest.resolve():
            write_json(latest, report)


def _run_pipeline(
    args: argparse.Namespace,
    *,
    source_type: str,
    source_id: str,
    operation: Callable[[CapturePipeline], Any],
) -> int:
    csv_path, raw_path, report_path = _capture_paths(args)
    hub = RealtimeHub(max_records=1000)
    pipeline = CapturePipeline(
        parser=_parser_for(args.parser, args.mode),
        csv_path=csv_path,
        raw_path=raw_path,
        source_type=source_type,
        source_id=source_id,
        hub=hub,
    )
    if args.web:
        _start_web(hub, csv_path, args.web_host, args.web_port)

    detail: dict[str, Any] = {}
    error: str | None = None
    interrupted = False
    try:
        result = operation(pipeline)
        if isinstance(result, dict):
            detail = result
    except KeyboardInterrupt:
        interrupted = True
        live_detail = getattr(pipeline, "source_detail", None)
        if isinstance(live_detail, dict):
            detail = live_detail
        print("\n收到 Ctrl+C，正在安全写完 CSV……")
    except Exception as exc:
        error = str(exc)
        diagnostic = getattr(exc, "details", None)
        if isinstance(diagnostic, dict):
            detail = diagnostic
    finally:
        pipeline.close()

    final_source_type = pipeline.source_type
    final_source_id = pipeline.source_id
    baudrate = detail.get("baudrate")
    gatt = detail if final_source_type == "ble" and detail else None
    report = build_capture_report(
        pipeline.metrics,
        source_type=final_source_type,
        source_id=final_source_id,
        baudrate=baudrate,
        csv_path=csv_path,
        raw_path=raw_path,
        gatt=gatt,
        error=error,
    )
    report["data_mode"] = args.mode
    report["interrupted"] = interrupted
    _write_capture_reports(
        report_path,
        report,
        update_hardware_latest=final_source_type in {"ble", "serial", "bluetooth_spp"},
    )

    print(f"CSV：{csv_path.resolve()}")
    print(f"原始数据：{raw_path.resolve()}")
    print(f"报告：{report_path.resolve()}")
    print(
        f"结果：{report['transmission_capable']}；"
        f"{report['packets_parsed_ok']}/{report['packets_received']} 包解析成功；"
        f"实时数据约 {report['estimated_data_rate_hz']:.2f} Hz"
    )
    if error:
        print(f"错误：{error}", file=sys.stderr)
        return 2
    return 0


def _run_async_operation(
    factory: Callable[[], Coroutine[Any, Any, dict[str, Any]]]
) -> dict[str, Any]:
    return asyncio.run(factory())


def _print_ble(devices: list[dict[str, Any]]) -> None:
    if not devices:
        print("  （未发现）")
        return
    for index, item in enumerate(devices, 1):
        services = ", ".join(item.get("service_uuids") or []) or "-"
        print(
            f"  {index}. {item.get('name') or '(无名称)'} | "
            f"{item.get('address')} | RSSI {item.get('rssi')} | {services}"
        )


def _serve_csv(path: Path, host: str, port: int) -> int:
    hub = RealtimeHub(max_records=1000)
    seen = 0
    if path.is_file():
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            for record in csv.DictReader(stream):
                hub.publish(_coerce_csv_record(record))
                seen += 1

    def tail() -> None:
        nonlocal seen
        while True:
            try:
                if path.is_file():
                    with path.open("r", encoding="utf-8-sig", newline="") as stream:
                        rows = list(csv.DictReader(stream))
                    for row in rows[seen:]:
                        hub.publish(_coerce_csv_record(row))
                    seen = len(rows)
            except (OSError, csv.Error):
                pass
            time.sleep(0.5)

    threading.Thread(target=tail, daemon=True, name="csv-tail").start()
    print(f"已载入 {seen} 行；网页：http://{host}:{port}")
    from .webapp import run_web_server

    run_web_server(hub, path, host, port)
    return 0


def _coerce_csv_record(record: dict[str, str]) -> dict[str, Any]:
    result: dict[str, Any] = dict(record)
    for key, value in list(result.items()):
        if value == "":
            continue
        if key == "packet_ok":
            result[key] = value.strip().lower() == "true"
            continue
        if key in {"packet_index", "pc_time_ns"}:
            try:
                result[key] = int(value)
            except ValueError:
                pass
            continue
        if key not in {"source_type", "source_id", "parser", "raw_hex", "raw_text", "notes", "pc_time_iso"}:
            try:
                result[key] = float(value)
            except ValueError:
                pass
    return result


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "detect":
            report = asyncio.run(detect_devices(ble_seconds=args.seconds))
            write_json(args.out, report)
            print("[USB SERIAL]")
            if report["serial_ports"]:
                for index, port in enumerate(report["serial_ports"], 1):
                    print(f"  {index}. {port['device']} | {port['description']}")
            else:
                print("  （未发现）")
            print("[BLE]")
            _print_ble(report["ble_devices"])
            print(f"建议：{report['recommendation']}")
            print(f"报告：{Path(args.out).resolve()}")
            return 0

        if args.command == "scan-ble":
            devices = asyncio.run(scan_ble(args.seconds))
            payload = {
                "scan_seconds": args.seconds,
                "count": len(devices),
                "devices": devices,
                "macos_note": "address 在 macOS 下是 CoreBluetooth UUID，不是物理 MAC。",
            }
            write_json(args.out, payload)
            _print_ble(devices)
            print(f"扫描结果：{Path(args.out).resolve()}")
            return 0

        if args.command == "capture-serial":
            return _run_pipeline(
                args,
                source_type="serial",
                source_id=args.port,
                operation=lambda pipeline: capture_serial(
                    port=args.port,
                    baud=args.baud,
                    duration=args.duration,
                    pipeline=pipeline,
                    mode=args.mode,
                    probe_seconds=args.probe_seconds,
                ),
            )

        if args.command == "capture-ble":
            extras = [part.strip() for part in args.poll_extra.split(",") if part.strip()]
            target = args.address or args.name or "WT"
            return _run_pipeline(
                args,
                source_type="ble",
                source_id=target,
                operation=lambda pipeline: _run_async_operation(
                    lambda: capture_ble(
                        pipeline=pipeline,
                        duration=args.duration,
                        address=args.address,
                        name=None if args.address else args.name,
                        scan_seconds=args.scan_seconds,
                        scan_attempts=args.scan_attempts,
                        notify_characteristic=args.notify_uuid,
                        write_characteristic=args.write_uuid,
                        candidate_seconds=args.candidate_seconds,
                        poll_extra=extras,
                        reconnect=args.reconnect,
                        reconnect_initial_delay=args.reconnect_initial_delay,
                        reconnect_max_delay=args.reconnect_max_delay,
                        notification_timeout=args.notification_timeout,
                    )
                ),
            )

        if args.command == "simulate":
            if args.rate <= 0:
                raise SourceError("--rate 必须大于 0。")
            return _run_pipeline(
                args,
                source_type="simulation",
                source_id=f"WT9011DCL-BT50@{args.rate:g}Hz",
                operation=lambda pipeline: run_simulation(
                    pipeline=pipeline,
                    rate_hz=args.rate,
                    duration=args.duration,
                    realtime=not args.fast,
                ),
            )

        if args.command == "replay":
            source = Path(args.input)
            if not source.is_file():
                raise SourceError(f"找不到原始数据文件：{source}")
            return _run_pipeline(
                args,
                source_type="replay",
                source_id=str(source.resolve()),
                operation=lambda pipeline: replay_file(
                    source,
                    pipeline=pipeline,
                    chunk_size=args.chunk_size,
                    chunk_interval_s=args.chunk_interval,
                ),
            )

        if args.command == "serve":
            return _serve_csv(Path(args.csv).expanduser(), args.host, args.port)

        if args.command == "configure-bt50":
            if not args.yes_i_understand:
                raise SourceError(
                    "此命令会保存设备配置；确认型号和模式后，加 --yes-i-understand 才会执行。"
                )
            result = asyncio.run(
                configure_bt50(
                    address=args.address,
                    name=None if args.address else args.name,
                    rate_hz=args.rate,
                    mode=args.mode,
                    scan_seconds=args.scan_seconds,
                    scan_attempts=args.scan_attempts,
                    write_characteristic=args.write_uuid,
                )
            )
            write_json(args.out, result)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except SourceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已停止。")
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
