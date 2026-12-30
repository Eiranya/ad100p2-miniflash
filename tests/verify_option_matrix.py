#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对网页暴露的 5 个设备选项做全组合生成 + 完整离线校验。

覆盖：key_menu14 / zoom_auto / badge / overdrive_11 各开/关（16 种）×
min_power（256 / 512 / 1024 三档）× AR 密钥模式（兼容 16-bit / 独立 128-bit）
= 96 个组合。远程 KEY/AR 已从引擎删除；ADC 标定按工具边界强制关闭，不参与组合。

在项目根目录运行：
    AD100P2_ORIGINAL_FIRMWARE=/path/to/AD100ProII_RF433V1_07.bin \
        .venv/bin/python tests/verify_option_matrix.py

不发送任何 USB 命令；只做内存中生成与离线校验。任一组合失败时退出码为 1。
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402

KEY = 0xAE2D
AR_MODES = {
    "legacy16": "",
    "hex128": "0123456789ABCDEF0123456789ABCDEF",
}
BOOL_OPTIONS = ("key_menu14", "zoom_auto", "badge", "overdrive_11")
MIN_POWER_CHOICES = ("256", "512", "1024")

_ORIG_PATH = Path(
    os.environ.get(
        "AD100P2_ORIGINAL_FIRMWARE",
        str(ROOT / "firmware" / "AD100ProII_RF433V1_07.bin"),
    )
)
ORIGINAL = _ORIG_PATH.read_bytes() if _ORIG_PATH.is_file() else None


def build_cases() -> list[dict]:
    cases = []
    for bits in itertools.product((False, True), repeat=len(BOOL_OPTIONS)):
        for min_power in MIN_POWER_CHOICES:
            for ar_name, ar_secret in AR_MODES.items():
                options = dict(zip(BOOL_OPTIONS, bits))
                options["min_power"] = min_power
                cases.append({
                    "options": options,
                    "ar_name": ar_name,
                    "ar_secret": ar_secret,
                })
    return cases


def run_case(case: dict) -> dict:
    started = time.monotonic()
    options = case["options"]
    try:
        if ORIGINAL is None:
            raise RuntimeError("未找到原厂固件，请设置 AD100P2_ORIGINAL_FIRMWARE")
        build = server.generate_build(
            ORIGINAL,
            key=KEY,
            ar_secret=case["ar_secret"],
            options=options,
            verify=True,
        )
        verify = build["verify"]
        ok = bool(verify["ran"] and verify["total"] and not verify["failures"])
        return {
            "ok": ok,
            "options": options,
            "ar": case["ar_name"],
            "patches": build["patch_count"],
            "verify": "%d/%d" % (verify["passed"], verify["total"]),
            "filename": build["filename"],
            "elapsed": round(time.monotonic() - started, 1),
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "options": options,
            "ar": case["ar_name"],
            "patches": 0,
            "verify": "",
            "filename": "",
            "elapsed": round(time.monotonic() - started, 1),
            "error": str(exc),
        }


def _label(item: dict) -> str:
    opts = item["options"]
    return "menu=%s zoom=%s badge=%s od11=%s min=%s ar=%s" % (
        opts["key_menu14"], opts["zoom_auto"], opts["badge"],
        opts["overdrive_11"], opts["min_power"], item.get("ar") or item.get("ar_name"),
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workers", type=int, default=max(1, min(8, (os.cpu_count() or 4) - 2)),
        help="并行进程数（默认 CPU 数 - 2，最多 8）",
    )
    parser.add_argument("--json", default="", help="把结果写到指定 JSON 文件")
    parser.add_argument("--only-failures", action="store_true", help="只打印失败项")
    args = parser.parse_args(argv)

    if ORIGINAL is None:
        print("未找到原厂固件：%s" % _ORIG_PATH, file=sys.stderr)
        print("请放到 firmware/ 或设置 AD100P2_ORIGINAL_FIRMWARE", file=sys.stderr)
        return 2

    cases = build_cases()
    print("共 %d 个组合，%d 个进程并行…" % (len(cases), args.workers))
    started = time.monotonic()
    results = []
    ctx = get_context("spawn")
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=ctx) as pool:
        for case, result in zip(cases, pool.map(run_case, cases)):
            results.append(result)
            if not result["ok"] or not args.only_failures:
                print("[%s] %s | patches=%s verify=%s %ss%s" % (
                    "PASS" if result["ok"] else "FAIL",
                    _label(case), result["patches"], result["verify"],
                    result["elapsed"],
                    (" | " + result["error"]) if result["error"] else "",
                ))
                sys.stdout.flush()
    failed = [r for r in results if not r["ok"]]
    print("-" * 72)
    print("总计 %d，通过 %d，失败 %d，耗时 %.1fs" % (
        len(results), len(results) - len(failed), len(failed), time.monotonic() - started,
    ))
    for r in failed:
        print("FAIL: %s | %s" % (_label(r), r["error"] or ("verify " + r["verify"])))
    if args.json:
        Path(args.json).write_text(
            json.dumps({"total": len(results), "failed": len(failed), "results": results},
                       ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
