#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AD100 Pro II 极简网页刷机工具（仅支持 AD100 Pro II）。

独立可运行项目，不依赖主仓库。本文件只做三件事：
1. 接收网页拖入的 AD100 Pro II V1.07 原厂固件（只在内存里保存）；
2. 复用本目录 ``engine/`` 内的 AD100 补丁引擎，按网页传入的密钥、AR 密钥与
   Studio 同款设备选项生成补丁固件，并执行完整离线校验；
3. 复用本目录 ``engine/macflash/`` 的 G3 legacy HID 协议，把刚生成的固件刷入
   唯一一台 0483:572B 设备。

安全边界：
- 只允许与仓库声明完全一致的 AD100 Pro II 原厂固件（长度 + SHA-256）；
- 只允许刷写本服务刚生成的固件（内存中的 build），不接受任意文件；
- 刷写前必须由用户勾选确认「设备是 AD100 Pro II」；legacy 设备不上报机型，
  这是唯一的机型闸门；
- 只绑定 127.0.0.1，不对外暴露；
- 无真实设备时，页面仍可完成拖入、参数调整、生成、校验、下载；
- 不主动真机刷写，只有网页点击且勾选确认后才发 USB 写命令。

用法：
    python server.py --port 18781 --open
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from collections import OrderedDict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = HERE
STATIC_DIR = os.path.join(HERE, "static")
ENGINE_DIR = os.path.join(ROOT, "engine")
if ENGINE_DIR not in sys.path:
    # 平铺模块（antireplay/common/devices/...）放进 engine/，让独立引擎优先于
    # 可能同名的站点包；本目录不包含 keypatch.py，不影响 ``from keypatch`` 的
    # ImportError 回退到本地 ``import common``。
    sys.path.insert(0, ENGINE_DIR)

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - Windows 旧控制台不支持时保持原样
            pass

# --- 仅依赖本项目 engine/ 中已验证过的 AD100 Pro II 补丁引擎与 G3 HID 刷写协议 ----------
try:
    # 与上游 Studio 一致：使用平铺导入（antireplay / common / devices），
    # 让引擎与 ad100proii.py 内部的 ``import antireplay`` 共用同一个模块对象。
    import antireplay
    import common as kp_common
    import devices as dev_registry

    ad100proii = dev_registry.load("ad100proii")
    if ad100proii is None:
        raise ImportError("devices.load('ad100proii') 加载失败")
except Exception as exc:  # pragma: no cover - 环境缺依赖时给出可操作提示
    sys.stderr.write(
        "[错误] 无法加载 keypatch AD100 Pro II 补丁引擎：%s\n"
        "  请确认本项目 engine/ 目录完整，并执行：python -m pip install -r requirements.txt\n" % exc
    )
    raise SystemExit(2)

try:
    import macflash.protocol as mf_protocol
    import macflash.transport as mf_transport
except Exception as exc:  # pragma: no cover
    mf_protocol = None  # type: ignore[assignment]
    mf_transport = None  # type: ignore[assignment]
    _FLASH_IMPORT_ERROR = exc
else:
    _FLASH_IMPORT_ERROR = None

DEVICE = ad100proii.DEVICE
DEVICE_ID = "ad100proii"
ORIG_SIZE = ad100proii.IMAGE_SIZE
OUT_SIZE = ad100proii.IMAGE_OUT_SIZE
ORIG_SHA256 = ad100proii.IMAGE_SHA256
MAX_UPLOAD = 2 * 1024 * 1024
MAX_JSON_BODY = 1 * 1024 * 1024
MAX_BUILDS = 12
SERVER_VERSION = "1.0.0"

# 极简工具只暴露这 5 个设备选项；远程 KEY/AR 属性帧接收（remote_key_ar）与
# 电量 ADC 标定（pct_adc_debug）按需求剥离，生成时强制关闭，不接受网页传入。
TOOL_OPTION_IDS = ("key_menu14", "zoom_auto", "badge", "overdrive_11", "min_power")
_DEVICE_OPTION_BY_ID = {opt.get("id"): opt for opt in DEVICE.get("options", [])}
TOOL_OPTION_SCHEMAS = tuple(
    _DEVICE_OPTION_BY_ID[oid] for oid in TOOL_OPTION_IDS if oid in _DEVICE_OPTION_BY_ID
)
TOOL_STRIPPED_OPTIONS = {"remote_key_ar": False, "pct_adc_debug": False}
STRIPPED_OPTION_MESSAGE = (
    "本极简工具已剥离「远程 KEY/AR 属性帧接收」与「电量 ADC 标定」选项，"
    "生成时会强制关闭这两项"
)


class ApiError(Exception):
    """可读的 API 错误，带 HTTP 状态码与附加字段。"""

    def __init__(self, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.status = int(status)
        self.extra = extra


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _key_obj(key: int) -> dict:
    return {
        "hex": "0x%04X" % key,
        "decimal": key,
        "sync1": "0x%02X" % (key >> 8),
        "sync0": "0x%02X" % (key & 0xFF),
    }


def _parse_key(text, *, strict: bool = True) -> int:
    """解析密钥（对齐 Studio：0x 前缀 / 1-4 位十六进制 / 十进制）。"""
    raw = (text or "").strip() if isinstance(text, str) else text
    if raw is None or raw == "":
        raise ApiError("私有密钥不能为空")
    if isinstance(raw, int):
        try:
            return kp_common.validate_key(raw)
        except kp_common.PatchError as exc:
            raise ApiError(str(exc)) from exc
    text = str(raw).strip()
    try:
        if text.lower().startswith("0x"):
            value = int(text, 16)
        elif len(text) <= 4 and all(c in "0123456789abcdefABCDEF" for c in text):
            value = int(text, 16)
        elif text.isdigit():
            value = int(text, 10)
        elif strict:
            raise ApiError("密钥必须是 1-4 位十六进制或十进制数字")
        else:
            value = -1
    except ValueError as exc:
        raise ApiError("无法解析密钥 %r" % text) from exc
    if value < 0:
        raise ApiError("密钥必须是 1-4 位十六进制或十进制数字")
    try:
        return kp_common.validate_key(value)
    except kp_common.PatchError as exc:
        raise ApiError(str(exc)) from exc


def _normalize_options(raw) -> dict:
    """把网页传入的 5 个工具选项合并进引擎选项，并强制关闭被剥离的两项。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ApiError("options 必须是 JSON 对象")
    unknown = [str(k) for k in raw if k not in TOOL_OPTION_IDS]
    if unknown:
        raise ApiError(
            "不支持的选项：%s（%s）" % ("、".join(unknown), STRIPPED_OPTION_MESSAGE)
        )
    engine_raw = dict(raw)
    engine_raw.update(TOOL_STRIPPED_OPTIONS)
    try:
        return kp_common.normalize_options(DEVICE, engine_raw)
    except kp_common.PatchError as exc:
        raise ApiError(str(exc)) from exc


def _tool_options(full_options: dict) -> dict:
    """只保留网页可见的 5 项，用于配置与返回给网页的 build 元数据。"""
    return {oid: full_options.get(oid) for oid in TOOL_OPTION_IDS}


def _default_options() -> dict:
    return _tool_options(_normalize_options({}))


def _validate_original(data: bytes) -> dict:
    if len(data) != ORIG_SIZE:
        raise ApiError(
            "文件大小 %d B，不是 AD100 Pro II V1.07 原厂固件（应为 %d B）"
            % (len(data), ORIG_SIZE)
        )
    digest = _sha256(data)
    if digest != ORIG_SHA256:
        raise ApiError(
            "原厂固件 SHA-256 不匹配，拒绝继续（期望 %s…，实际 %s…）"
            % (ORIG_SHA256[:16], digest[:16])
        )
    return {"size": len(data), "sha256": digest}


def _build_public(build: dict) -> dict:
    """返回给网页的 build 元数据（不含原始字节）。"""
    return {
        "id": build["id"],
        "filename": build["filename"],
        "size": build["size"],
        "sha256": build["sha256"],
        "original_sha256": build["original_sha256"],
        "created": build["created"],
        "key": build["key"],
        "ar_security": build["ar_security"],
        "options": build["options"],
        "patch_count": build["patch_count"],
        "verify": build["verify"],
        "download": "/api/download/%s" % build["id"],
    }


def _verify_summary(results: list) -> dict:
    normalized = []
    for item in results or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            normalized.append((bool(item[0]), str(item[1])))
        else:
            normalized.append((bool(item), str(item)))
    failed = [msg for ok, msg in normalized if not ok]
    return {
        "ran": True,
        "passed": sum(1 for ok, _ in normalized if ok),
        "total": len(normalized),
        "failures": failed[:12],
    }


def generate_build(original: bytes, *, key: int, ar_secret: str, options: dict, verify: bool = True) -> dict:
    """应用 AD100 补丁并（可选）执行完整离线校验。纯函数，不碰 USB。"""
    norm_options = _normalize_options(options)
    try:
        with antireplay.ar_secret_context(ar_secret):
            patched, log = kp_common.call_with_options(
                ad100proii.apply, original, key, options=norm_options
            )
        kp_common.validate_patch_output(DEVICE, original, patched)
    except (kp_common.PatchError, ValueError) as exc:
        raise ApiError(str(exc), status=400) from exc
    if len(patched) != OUT_SIZE:
        raise ApiError("生成固件长度 %d 与期望 %d 不符" % (len(patched), OUT_SIZE), status=500)
    verify_info = {"ran": False, "passed": 0, "total": 0, "failures": []}
    if verify:
        try:
            verifier = getattr(ad100proii, "verify", None)
            if verifier is None:
                raise ApiError("AD100 补丁模块缺少 verify()", status=500)
            with antireplay.ar_secret_context(ar_secret):
                raw_results = kp_common.call_with_options(
                    verifier, patched, key, options=norm_options
                )
            verify_info = _verify_summary(raw_results)
            if not verify_info["total"] or verify_info["failures"]:
                first = verify_info["failures"][0] if verify_info["failures"] else "无校验结果"
                raise ApiError("离线校验未通过：%s" % first, status=422, verify=verify_info)
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ApiError("离线校验执行失败：%s" % exc, status=422, verify=verify_info) from exc

    ar_security = antireplay.classify_ar_secret(ar_secret)
    filename, _container = kp_common.format_output_names(
        DEVICE, key, norm_options, ar_security.get("fingerprint", "")
    )
    return {
        "id": uuid.uuid4().hex[:12],
        "filename": os.path.basename(filename),
        "size": len(patched),
        "sha256": _sha256(patched),
        "original_sha256": ORIG_SHA256,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "key": _key_obj(key),
        "ar_security": ar_security,
        "options": _tool_options(norm_options),
        "engine_options": norm_options,
        "patch_count": len(log or []),
        "verify": verify_info,
        "data": patched,
        "key_int": key,
    }


def _decode_filename(value: str) -> str:
    name = unquote(value or "").strip()
    name = os.path.basename(name.replace("\\", "/")) or "AD100ProII_original.bin"
    return name[:180]


class AppState:
    def __init__(self):
        self.lock = threading.RLock()
        self.generate_lock = threading.Lock()
        self.flash_lock = threading.Lock()
        self.original: bytes | None = None
        self.original_meta: dict | None = None
        self.upload_id: str = ""
        self.builds: "OrderedDict[str, dict]" = OrderedDict()
        self.flash_job: dict | None = None
        self.flash_thread: threading.Thread | None = None


def _apply_public_original(state: AppState) -> dict:
    with state.lock:
        if state.original is None:
            return {"uploaded": False, "required_size": ORIG_SIZE, "required_sha256": ORIG_SHA256}
        return {
            "uploaded": True,
            "upload_id": state.upload_id,
            "filename": state.original_meta["filename"],
            "size": state.original_meta["size"],
            "sha256": state.original_meta["sha256"],
            "required_size": ORIG_SIZE,
            "required_sha256": ORIG_SHA256,
        }


def _config_payload(state: AppState) -> dict:
    return {
        "ok": True,
        "server_version": SERVER_VERSION,
        "device": {
            "id": DEVICE_ID,
            "name": DEVICE.get("name", "Godox AD100Pro II"),
            "model": DEVICE.get("model", "AD100Pro II"),
            "kind": DEVICE.get("kind", "flash"),
            "firmware_version": DEVICE.get("firmware_version", "V1.07"),
            "original_filename": os.path.basename(DEVICE.get("image", "")),
            "original_size": ORIG_SIZE,
            "original_sha256": ORIG_SHA256,
            "output_size": OUT_SIZE,
            "original": _apply_public_original(state),
        },
        "options": list(TOOL_OPTION_SCHEMAS),
        "default_options": _default_options(),
        "hid_available": bool(mf_transport is not None and mf_transport.is_available()),
        "flash_import_error": str(_FLASH_IMPORT_ERROR) if _FLASH_IMPORT_ERROR else "",
    }


def _store_original(state: AppState, data: bytes, filename: str) -> dict:
    meta = _validate_original(data)
    filename = _decode_filename(filename)
    with state.lock:
        state.original = data
        state.original_meta = {"filename": filename, **meta}
        state.upload_id = uuid.uuid4().hex[:12]
        return {
            "uploaded": True,
            "upload_id": state.upload_id,
            "filename": filename,
            "size": meta["size"],
            "sha256": meta["sha256"],
            "required_size": ORIG_SIZE,
            "required_sha256": ORIG_SHA256,
        }


def _store_build(state: AppState, build: dict) -> None:
    with state.lock:
        state.builds[build["id"]] = build
        while len(state.builds) > MAX_BUILDS:
            state.builds.popitem(last=False)


def _get_build(state: AppState, build_id: str) -> dict | None:
    with state.lock:
        return state.builds.get(build_id)


def _scan_devices() -> list[dict]:
    if mf_transport is None:
        raise ApiError("缺少 macflash 刷写模块：%s" % _FLASH_IMPORT_ERROR, status=503)
    if not mf_transport.is_available():
        raise ApiError(
            "缺少 hidapi 依赖，无法访问 USB。请先安装：python -m pip install hidapi",
            status=503,
            hid_available=False,
        )
    try:
        devices = mf_transport.enumerate()
    except mf_transport.TransportUnavailable as exc:
        raise ApiError(str(exc), status=503) from exc
    return [
        {"path": d.get("path", ""), "serial": d.get("serial", "")}
        for d in devices
        if d.get("path")
    ]


def _job_public(job: dict | None) -> dict | None:
    if job is None:
        return None
    out = dict(job)
    out.pop("_raw", None)
    return out


def _flash_worker(state: AppState, job_id: str, raw: bytes, device_path: str) -> None:
    started = time.monotonic()
    try:
        if mf_protocol is None or mf_transport is None:
            raise RuntimeError("刷写模块不可用")

        def progress(done: int, total: int) -> None:
            percent = (100.0 * done / total) if total else 100.0
            with state.lock:
                job = state.flash_job
                if job is not None and job.get("id") == job_id:
                    job.update({
                        "done": done,
                        "total": total,
                        "percent": round(percent, 1),
                        "message": "写入中 %d/%d 块" % (done, total),
                    })

        with mf_transport.open(device_path) as dev:
            stats = mf_protocol.flash(
                dev,
                raw,
                progress_cb=progress,
                ack_policy="tolerant",
                mode="legacy",
            )
        elapsed = time.monotonic() - started
        with state.lock:
            job = state.flash_job
            if job is not None and job.get("id") == job_id:
                job.update({
                    "status": "done",
                    "stage": "done",
                    "done": job.get("total", 0),
                    "percent": 100.0,
                    "elapsed_sec": round(elapsed, 2),
                    "stats": stats,
                    "message": "刷写完成，请断电重启设备检查",
                })
    except Exception as exc:  # noqa: BLE001
        with state.lock:
            job = state.flash_job
            if job is not None and job.get("id") == job_id:
                job.update({
                    "status": "failed",
                    "stage": "failed",
                    "error": str(exc),
                    "elapsed_sec": round(time.monotonic() - started, 2),
                    "message": "刷写失败：%s" % exc,
                })
    finally:
        try:
            state.flash_lock.release()
        except RuntimeError:
            pass


def _start_flash(state: AppState, body: dict) -> dict:
    build_id = body.get("build_id")
    if not isinstance(build_id, str) or not build_id.strip():
        raise ApiError("缺少 build_id，请先生成补丁固件")
    build_id = build_id.strip()
    build = _get_build(state, build_id)
    if build is None:
        raise ApiError("找不到对应的补丁固件，请重新生成", status=404)
    confirmed = body.get("user_confirmed_model", False)
    if not isinstance(confirmed, bool):
        raise ApiError("user_confirmed_model 必须是 JSON 布尔值", status=400)
    if confirmed is not True:
        raise ApiError(
            "必须先在网页勾选「我已确认设备是 AD100 Pro II」才能刷写",
            status=409,
            confirmation_required=True,
        )
    raw = build.get("data")
    if not isinstance(raw, bytes) or len(raw) != OUT_SIZE:
        raise ApiError("补丁固件数据异常，请重新生成", status=500)
    if mf_protocol is None or mf_transport is None:
        raise ApiError(
            "缺少 macflash 刷写模块，无法访问 USB：%s" % _FLASH_IMPORT_ERROR,
            status=503,
        )

    if not state.flash_lock.acquire(blocking=False):
        raise ApiError("已有刷写任务正在进行中，请等待完成", status=409)

    try:
        devices = _scan_devices()
        if not devices:
            raise ApiError(
                "未发现 0483:572B 升级模式设备。请先让 AD100 Pro II 进入升级模式并连接 USB。",
                status=400,
                hid_available=True,
            )
        if len(devices) > 1:
            raise ApiError(
                "检测到 %d 台 0483:572B 设备；为避免误刷，只保留一台 AD100 Pro II 后再试"
                % len(devices),
                status=409,
                devices=devices,
            )
        target = devices[0]
        job_id = uuid.uuid4().hex[:12]
        total_blocks = len(mf_protocol.block_sums(raw))
        job = {
            "id": job_id,
            "build_id": build_id,
            "filename": build["filename"],
            "status": "running",
            "stage": "starting",
            "done": 0,
            "total": total_blocks,
            "percent": 0.0,
            "message": "准备写入 %d 块…" % total_blocks,
            "error": "",
            "elapsed_sec": 0.0,
            "stats": {},
            "device": {"path": target["path"], "serial": target["serial"]},
            "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        with state.lock:
            state.flash_job = job
        thread = threading.Thread(
            target=_flash_worker,
            args=(state, job_id, raw, target["path"]),
            name="ad100p2-flash",
            daemon=True,
        )
        state.flash_thread = thread
        thread.start()
        return _job_public(job) or job
    except Exception:
        try:
            state.flash_lock.release()
        except RuntimeError:
            pass
        raise


class Handler(BaseHTTPRequestHandler):
    server_version = "AD100P2MiniFlash/" + SERVER_VERSION
    protocol_version = "HTTP/1.1"

    @property
    def state(self) -> AppState:
        return self.server.state  # type: ignore[attr-defined]

    # ---- 响应工具 ----
    def _send_bytes(self, data: bytes, content_type: str, status: int = 200,
                    extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            data,
            "application/json; charset=utf-8",
            status,
            {"X-Frame-Options": "DENY"},
        )

    def _send_error_json(self, message: str, status: int, **extra) -> None:
        payload = {"ok": False, "error": message}
        payload.update(extra)
        self._send_json(payload, status)

    def _read_body(self, limit: int) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ApiError("缺少 Content-Length", status=411)
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ApiError("Content-Length 非法", status=400) from exc
        if length < 0 or length > limit:
            raise ApiError("请求体过大（上限 %d B）" % limit, status=413)
        data = self.rfile.read(length)
        if len(data) != length:
            raise ApiError("请求体不完整", status=400)
        return data

    def _read_json(self) -> dict:
        body = self._read_body(MAX_JSON_BODY)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ApiError("JSON 格式错误", status=400) from exc
        if not isinstance(payload, dict):
            raise ApiError("请求必须是 JSON 对象", status=400)
        return payload

    def _serve_static(self, relpath: str) -> None:
        rel = relpath.lstrip("/") or "index.html"
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        static_root = os.path.normpath(STATIC_DIR)
        if full != static_root and not full.startswith(static_root + os.sep):
            raise ApiError("非法路径", status=404)
        if not os.path.isfile(full):
            raise ApiError("资源不存在", status=404)
        with open(full, "rb") as fh:
            data = fh.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8" if ctype.startswith("text/") or ctype == "application/javascript" else ""
        self._send_bytes(
            data,
            ctype,
            200,
            {
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                    "form-action 'self'; frame-ancestors 'none'"
                ),
                "X-Frame-Options": "DENY",
            },
        )

    # ---- 路由 ----
    def do_GET(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/health":
                self._send_json({"ok": True, "version": SERVER_VERSION})
                return
            if path == "/api/config":
                self._send_json(_config_payload(self.state))
                return
            if path == "/api/device":
                try:
                    devices = _scan_devices()
                except ApiError as exc:
                    raise
                self._send_json({
                    "ok": True,
                    "hid_available": True,
                    "devices": devices,
                    "flash_busy": self.state.flash_lock.locked(),
                })
                return
            if path == "/api/flash/status":
                with self.state.lock:
                    job = _job_public(self.state.flash_job)
                self._send_json({"ok": True, "job": job, "busy": self.state.flash_lock.locked()})
                return
            if path.startswith("/api/download/"):
                build_id = path[len("/api/download/"):].strip()
                build = _get_build(self.state, build_id) if build_id else None
                if build is None:
                    raise ApiError("固件不存在或已过期，请重新生成", status=404)
                filename = build["filename"]
                safe = "".join(ch for ch in filename if ch.isalnum() or ch in "._-")
                if not safe:
                    safe = "AD100ProII_patched.bin"
                self._send_bytes(
                    build["data"],
                    "application/octet-stream",
                    200,
                    {"Content-Disposition": 'attachment; filename="%s"' % safe},
                )
                return
            if path in ("/", "/index.html"):
                self._serve_static("index.html")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
                return
            if path == "/favicon.ico":
                self._serve_static("favicon.svg")
                return
            raise ApiError("未知路径: %s" % path, status=404)
        except ApiError as exc:
            self._send_error_json(str(exc), exc.status, **exc.extra)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._send_error_json("服务器内部错误：%s" % exc, 500)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/firmware":
                raw = self._read_body(MAX_UPLOAD)
                filename = _decode_filename(self.headers.get("X-Filename", ""))
                try:
                    info = _store_original(self.state, raw, filename)
                except ApiError:
                    raise
                self._send_json({"ok": True, "firmware": info, "device": _config_payload(self.state)["device"]})
                return

            if path == "/api/key/validate":
                body = self._read_json()
                key = _parse_key(body.get("text"), strict=True)
                self._send_json({"ok": True, "key": _key_obj(key)})
                return

            if path == "/api/key/random":
                _ = self._read_body(MAX_JSON_BODY)
                key = kp_common.random_key()
                ar_sec = antireplay.generate_ar_secret()
                self._send_json({
                    "ok": True,
                    "key": _key_obj(key),
                    "ar_secret": ar_sec,
                    "ar_security": antireplay.classify_ar_secret(ar_sec),
                })
                return

            if path == "/api/key/random-ar":
                _ = self._read_body(MAX_JSON_BODY)
                ar_sec = antireplay.generate_ar_secret()
                self._send_json({
                    "ok": True,
                    "ar_secret": ar_sec,
                    "ar_security": antireplay.classify_ar_secret(ar_sec),
                })
                return

            if path == "/api/key/derive":
                body = self._read_json()
                passphrase = (body.get("passphrase") or "").strip()
                if not passphrase:
                    raise ApiError("口令不能为空")
                try:
                    key = kp_common.derive_key(passphrase)
                except kp_common.PatchError as exc:
                    raise ApiError(str(exc)) from exc
                self._send_json({"ok": True, "key": _key_obj(key)})
                return

            if path == "/api/generate":
                body = self._read_json()
                with self.state.lock:
                    original = self.state.original
                    upload_id = self.state.upload_id
                if original is None:
                    raise ApiError("请先拖入 AD100 Pro II V1.07 原厂固件", status=400)
                req_upload_id = body.get("upload_id")
                if req_upload_id and str(req_upload_id) != upload_id:
                    raise ApiError("原厂固件已更换，请刷新后重新生成", status=409)
                key = _parse_key(body.get("key"), strict=True)
                ar_secret = antireplay.normalize_ar_secret(body.get("ar_secret"))
                raw_options = body.get("options")
                verify = body.get("verify", True)
                if not isinstance(verify, bool):
                    raise ApiError("verify 必须是 JSON 布尔值")
                if not self.state.generate_lock.acquire(blocking=False):
                    raise ApiError("已有固件正在生成中，请稍候", status=409)
                try:
                    build = generate_build(
                        original, key=key, ar_secret=ar_secret,
                        options=raw_options, verify=verify,
                    )
                    _store_build(self.state, build)
                finally:
                    try:
                        self.state.generate_lock.release()
                    except RuntimeError:
                        pass
                self._send_json({"ok": True, "build": _build_public(build)})
                return

            if path == "/api/flash":
                body = self._read_json()
                job = _start_flash(self.state, body)
                self._send_json({"ok": True, "job": job})
                return

            raise ApiError("未知接口: %s" % path, status=404)
        except ApiError as exc:
            self._send_error_json(str(exc), exc.status, **exc.extra)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._send_error_json("服务器内部错误：%s" % exc, 500)

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        if os.environ.get("AD100P2_MINIFLASH_QUIET"):
            return
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))


class MiniServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, state: AppState | None = None):
        self.state = state or AppState()
        super().__init__(addr, handler)


def make_server(host: str = "127.0.0.1", port: int = 18781) -> MiniServer:
    return MiniServer((host, int(port)), Handler)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="AD100 Pro II 极简网页刷机工具（只支持 AD100 Pro II）"
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    parser.add_argument("--port", type=int, default=18781, help="监听端口（默认 18781）")
    parser.add_argument("--open", action="store_true", help="启动后在浏览器打开页面")
    args = parser.parse_args(argv)

    try:
        httpd = make_server(args.host, args.port)
    except OSError as exc:
        print("[错误] 无法监听 %s:%s —— %s" % (args.host, args.port, exc), file=sys.stderr)
        print("[提示] 端口可能被占用，换一个：--port 18782", file=sys.stderr)
        return 1

    host, port = httpd.server_address[0], httpd.server_address[1]
    url = "http://%s:%d/" % (host, port)
    print("[AD100P2 MiniFlash] 已启动：%s" % url)
    print("[AD100P2 MiniFlash] 仅支持 Godox AD100 Pro II（V1.07 原厂固件）")
    print("[AD100P2 MiniFlash] 拖入原厂固件 -> 调整参数 -> 生成并校验 -> 连接设备后刷入")
    print("[AD100P2 MiniFlash] 按 Ctrl+C 停止服务")
    sys.stdout.flush()
    if args.open:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[AD100P2 MiniFlash] 正在停止…")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
