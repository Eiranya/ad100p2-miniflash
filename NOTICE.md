# 来源与修改说明 / NOTICE

本项目是一个独立的 AD100 Pro II 极简网页刷机工具，按 **GNU GPL v3**（SPDX：
`GPL-3.0-or-later`）发布，完整许可见同目录 `LICENSE`。

## 上游来源

- 项目的补丁引擎与 G3 legacy HID 刷写协议来自 `godox-firmware-lab` 项目：
  <https://github.com/shengmojiaogexing/godox-firmware-lab>
- 本目录 `engine/` 中的以下文件是从该仓库复制并按如下方式修改后的子集：
  - `engine/ad100_auto_glyphs.py`、`antireplay.py`、`common.py`、`container.py`、
    `native_ttl_rx.py`、`speedlite_cm4_native_ttl.py`、`trigger_native_ttl.py`
  - `engine/devices/__init__.py`、`engine/devices/ad100proii.py`
  - `engine/families/__init__.py`、`cm4_proii.py`、`hss_cm4.py`、`hss_touch.py`、
    `it30pro_gr_hooks.py`、`lvgl_menu_font.py`、`proii_direct.py`、
    `shoot_touch.py`、`speedlite_direct.py`
  - `engine/macflash/__init__.py`、`container.py`、`protocol.py`、`transport.py`
- 上游项目的版权归其原作者及贡献者所有；本项目保留其 GPL 许可。

## 本项目的修改与新增

- `engine/devices/ad100proii.py`：尾部镜像缓存 `_TAIL_CACHE` 的键加入 AR 独立密钥
  （`ar_secret_context` 当前值），避免同进程先兼容模式再切独立 AR 密钥时复用到旧字节。
- `engine/macflash/*`：包引用整理为 `macflash.*` 相对包导入，以适配独立项目目录。
- `server.py`：新增本地 HTTP 服务、固件上传校验、生成/下载/校验接口、设备扫描与刷写
  安全闸门。仅保留 5 个设备选项；`remote_key_ar` 已从引擎中删除，`pct_adc_debug`
  从网页和接口中剥离，生成时强制关闭。
- `static/`：新增单页网页界面（HTML/CSS/JS，无外部资源）。
- `tests/test_server.py`：新增本地接口自动化测试（不发送真实 USB 写命令）。
- `README.md`、`DISCLAIMER.md`、启动脚本与依赖清单。

## 不包含的内容

本仓库**不包含、不再分发**任何厂商固件（`*.bin`）、官方升级工具或厂商文档。使用者需要
自行从官方渠道取得 AD100 Pro II V1.07 原厂固件。GPL 许可不授予对厂商固件、商标或
第三方组件的权利。详见 `DISCLAIMER.md` 与 `LICENSE` 末尾的许可范围说明。
