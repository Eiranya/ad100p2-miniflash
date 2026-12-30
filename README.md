# AD100 Pro II 极简网页刷机台

只支持 **Godox AD100 Pro II（V1.07）** 的独立本地网页刷机工具：把原厂固件拖进网页 → 调整参数 → 生成并完整离线校验 → 连接设备后刷入。页面不访问外网，服务只监听 `127.0.0.1`。

这是一个**独立项目**：补丁引擎与 G3 legacy HID 刷写协议已经随附在 `engine/` 中，不依赖其它仓库或父目录。原厂固件不随仓库分发。

## 工具边界（已按需求裁剪）

- **保留**的本地设备选项（5 项，按页面顺序）：
  - `key_menu14`：第 14 项 KEY 三态菜单（OFF / ON / AR，本地点按切换并掉电保存）
  - `zoom_auto`：焦距 AUTO 档与手动锁定
  - `badge`：主屏 KEY / AR / ATK 徽标
  - `overdrive_11`：1.1/1 满放档
  - `min_power`：最低功率档（1/256、1/512、1/1024）
- **剥离**的两项：
  - `remote_key_ar`：远程 KEY/AR 属性帧接收——网页不显示，接口不接受，生成时强制关闭
  - `pct_adc_debug`：电量原始 ADC 标定显示——网页不显示，接口不接受，生成时强制关闭
- 仍支持：16-bit 私有密钥（随机/口令派生）、可选 AR 独立密钥（32 位 HEX 或口令；留空为兼容模式）。AR 防重放属于本地三态的一部分，仍保留。
- 页面打开后自动生成一把随机 16-bit 私有密钥（刷新会重新生成）；AR 默认兼容模式，可手动改为独立密钥。
- **随机边界**：点击私有密钥的「随机」只生成新的 16-bit 私有密钥，**不会写入或改动 AR 独立密钥**；AR 独立密钥默认留空（兼容模式）。需要独立加密时，用 AR 旁的「随机 128-bit」「从文件派生」或手动输入单独设置；「清空」回到兼容模式。
- 产物文件名带 `noremotark` 等后缀，可据此确认远程选项确实关闭。
- 原厂固件只认 AD100 Pro II V1.07 的长度 `357,004 B` 与 SHA-256；只在当前服务内存中处理，不落盘。
- 只接受本工具刚生成的补丁固件（`368,640 B`），不接受任意文件刷写。
- 刷写使用 `0483:572B` HID 的 legacy 协议；该协议不上报机型，必须由用户手动勾选「我已确认当前设备是 AD100 Pro II」，且只允许连接一台设备。只支持从升级模式刷入。

## 与上游原始仓库 AD100 Pro II 的功能对比

对照基准为 [godox-firmware-lab](https://github.com/shengmojiaogexing/godox-firmware-lab) 中的 `keypatch/devices/ad100proii.py`（`main` @ `3ae9b08`）。本项目的 `engine/devices/ad100proii.py` 是从该设备模块派生的独立副本，功能差异如下：

| 能力 | 上游原始仓库 `ad100proii` | 本项目 `ad100p2-miniflash` |
|---|---|---|
| 交付形态 | 多机型 CLI / Studio 中的一个设备条目 | 单设备独立本地网页工具，仅支持 AD100 Pro II V1.07 |
| 私有同步字 `KEY ^ (ID & 0x7F)` + 双 CC2500 同步字入口 | 支持 | 支持 |
| 菜单第 14 项 OFF / ON / AR 三态、点按即时生效并掉电保存 | 支持（上游 `docs/设备清单.md` 仍留「复用 Delay」旧描述，代码已改为第 14 项） | 支持 |
| **AR 真抗重放**：12 B SPECK-64/128 滚动码 + 32-bit MAC + 白化/频偏 + `ATK` 红字告警 | 未启用（上游选项说明写明「AR 与 ON 同值，抗重放尚未启用」） | **已启用**，含 `RXBYTES≥12` 门禁与 `AR_RF_READY` 启动期门闩 |
| 主屏徽标 | KEY 金色 / AR 青色 | KEY 金色 / AR 青色 / **ATK 红色** |
| **焦距 AUTO 档与手动锁定**（`zoom_auto`） | 无 | 支持：AUTO 专用字库、标签 80px、mm 右移；可切换手动档并掉电记忆 |
| **主屏电量百分比与跌落刷新保护** | 无 | 支持：复用原厂 ADC 二级中值，保留原厂 4 档格子，含跌落确认与限幅 |
| 最低功率档 `min_power`（`256` / `512` / `1024`） | 支持，默认 `1024` | 支持，同三档 |
| `overdrive_11`（1.1/1 满放档） | 支持 | 支持 |
| `remote_key_ar`（远程 KEY/AR 属性帧接收） | 可选开关 | **已剥离**，网页不显示、接口拒绝、生成时强制关闭 |
| `pct_adc_debug`（电量原始 ADC 标定显示） | 可选开关 | **已剥离**，网页不显示、接口拒绝、生成时强制关闭 |
| 离线校验 | 由 CLI / Studio 按需触发 | 每次生成自动执行完整离线校验（默认选项 121 项） |
| 刷写通道 | Studio / CLI + 官方 G3 工具 | 内置 `0483:572B` HID legacy 协议与人工确认闸门 |

归纳：**本项目是上游 AD100 Pro II 引擎的「功能增强 + 交互收敛」独立版**——补齐了真 AR 抗重放、焦距 AUTO 与锁定、电量百分比及刷新保护；同时按极简工具定位剥离远程切换与 ADC 调试两个选项，页面只保留 5 个本地设备选项。两者都不分发原厂固件，输出补丁长度同为 `368,640 B`（原厂 `357,004 B` 尾部延长），刷后均可用官方 G3 工具回刷 V1.07 原厂固件。

## 环境要求

- 系统：Windows 10/11、macOS 或 Linux（64 位）。
- **Python 3.9 或更高版本**（已用 Python 3.9.6 新建的本地虚拟环境与 Python 3.13.12 工程虚拟环境跑通全部 13 项测试；验证版本：unicorn 2.1.4、capstone 5.0.7/5.0.9、hidapi 0.15.0）。
- 首次启动需要联网安装依赖：`capstone`（完整校验）、`unicorn`（完整校验）、`hidapi`（USB HID 刷写）。生成补丁本身只用标准库。
- 刷写时需要系统能识别 `0483:572B` HID 设备（进入升级模式并连接 USB）。

## 启动

### 方式一：双击（Windows）

双击 `start_windows.bat`。脚本会在项目目录内创建 `.venv`、首次自动安装 `requirements.txt`，然后启动服务并打开浏览器窗口。黑窗口是本地服务，请保持打开；按 `Ctrl+C` 或关闭窗口即可停止。

### 方式二：双击（macOS）

双击 `start_macos.command`。同样会在项目目录内创建 `.venv`、按需安装依赖、启动并打开浏览器。首次可能需要在终端里确认运行权限；也可在终端执行 `chmod +x start_macos.command`。

### 方式三：手动启动（按需）

```bash
# 在项目目录执行
python -m venv .venv
# Windows:
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python server.py --port 18781 --open
# macOS / Linux:
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py --port 18781 --open
```

不用 `--open` 时手动访问 <http://127.0.0.1:18781/>。端口被占用可加 `--port 18782`；建议保持默认仅本机监听，不要随意改成对外地址。

## 使用步骤

1. 灯进入升级模式并接好 USB（只在需要写入时连接也可以）。
2. 把本地原厂 `AD100ProII_RF433V1_07.bin` 拖入（或点击选择）——大小或 SHA-256 不符会被拒绝。
3. 页面自动生成随机 16-bit 私有密钥；点击「随机」只重新生成 16-bit 私有密钥，AR 独立密钥保持默认留空（兼容模式）。也可手动输入或用口令派生 16-bit 密钥。如需 AR 独立加密，可在 AR 字段手动填写，或点「随机 128-bit」「从文件派生」单独设置；留空即兼容模式。
4. 调整需要的本地设备选项（默认值等同于 Studio 的 AD100 Pro II 默认值，但远程与 ADC 强制关闭）。
5. 点击「生成并校验补丁固件」。**完整离线校验约需 1–2 分钟**（默认选项实测 121 项，全部通过）；等待期间不要关闭页面。
6. 校验通过后可下载补丁 `.bin` 留存。
7. 确需写入时：点击「扫描」，确认只识别到一台设备，勾选人工确认，再点「写入 AD100 Pro II」。刷写中不要断电、拔线或关闭页面。

## 安全提示

- 刷机有风险，仅用于自有设备研究与维护。
- 原厂固件本身就是回刷备份，请保留在本地；若刷后无法开机，请断开后重新进入升级模式，用官方 G3 工具或兼容刷写器刷回 V1.07 原厂固件。
- 灯与引闪器必须使用相同的 16-bit 私有密钥与 AR 安全密钥（如果启用了 AR 密钥），否则无法互通。
- 本工具不会在未勾选确认、无设备或多设备时发起写入。
- 完整风险与法律说明请看 `DISCLAIMER.md`、`NOTICE.md` 与 `LICENSE`。

## 自动化测试

在项目目录执行（测试用临时端口启动服务，**不会发送真实 USB 写命令**）：

```bash
# macOS / Linux：需要原厂固件的 10 个用例读取以下变量指向的文件
AD100P2_ORIGINAL_FIRMWARE=/path/to/AD100ProII_RF433V1_07.bin \
  .venv/bin/python -m unittest discover -s tests -v
```

```powershell
# Windows PowerShell
$env:AD100P2_ORIGINAL_FIRMWARE = "C:\path\to\AD100ProII_RF433V1_07.bin"
.venv\Scripts\python -m unittest discover -s tests -v
```

若未设置该变量，测试还会尝试读取 `firmware/AD100ProII_RF433V1_07.bin`；找不到原厂固件时，依赖固件的用例自动跳过，配置契约、静态页面与随机密钥接口三个用例仍会执行。共 13 项测试，覆盖配置契约、上传校验、随机密钥接口、生成/下载一致性、被剥离选项的拒绝、AR 独立密钥语义、完整校验、功能开关组合校验、刷写确认闸门、设备扫描错误与模拟设备刷写进度。

### 选项组合全量校验（96 组）

`tests/verify_option_matrix.py` 会遍历 5 个网页选项的全部组合（`key_menu14` / `zoom_auto` / `badge` / `overdrive_11` 各开/关 × `min_power` 三档 × AR 兼容 16-bit / 独立 128-bit 两种模式 = 96 组），每组都调用与接口相同的 `generate_build(..., verify=True)` 并检查 `verify.failures == []`、`passed == total`。在 macOS 上用 8 个进程实测 **96/96 全部通过**（约 3 分钟），不发送任何 USB 命令：

```bash
AD100P2_ORIGINAL_FIRMWARE=/path/to/AD100ProII_RF433V1_07.bin \
  .venv/bin/python tests/verify_option_matrix.py --workers 8
```

## 平台验证状态

当前验证在 macOS 工程环境完成，包括本地接口自动化测试与浏览器页面全流程。代码路径全部使用 `pathlib`/`os.path` 纯 Python 写法，USB 依赖 PyPI 跨平台 `hidapi`，Windows 使用原生 `.bat` 启动脚本；但**Windows 实机尚未执行过**，首次在 Windows 运行时请确认 Python 依赖、驱动与端口。

## 项目结构

```
ad100p2-miniflash/
├── server.py                 # 本地 HTTP API、上传/生成/刷写安全闸门
├── static/                   # 单页界面（HTML / CSS / JS / SVG），无外部资源
├── engine/                   # 随附的 AD100 Pro II 补丁引擎与 macflash HID 协议子集
│   ├── devices/ad100proii.py
│   └── ...
├── tests/test_server.py      # 本地接口测试（mock USB，不发真实写入）
├── start_windows.bat         # Windows 一键启动
├── start_macos.command       # macOS 一键启动
├── requirements.txt
├── LICENSE                   # GPL-3.0-or-later（含许可范围说明）
├── NOTICE.md                 # 上游来源与修改说明
└── DISCLAIMER.md             # 免责声明与刷机风险
```

## 代码说明

- `server.py`：本地 HTTP 服务，负责原厂固件校验、生成流程、下载、校验结果与刷写前闸门。
- `engine/`：从 `godox-firmware-lab`（GPL-3.0-or-later）取的 AD100 Pro II 补丁引擎和 `macflash` G3 legacy HID 协议所需子集，来源与修改见 `NOTICE.md`。`engine/devices/ad100proii.py` 的尾部镜像缓存键已加入 AR 独立密钥，避免同一进程内先「兼容模式」再切「独立 AR 密钥」时生成字节不变。
- `tests/test_server.py`：通过临时端口启动服务做本地接口测试；需要原厂固件的用例使用 `AD100P2_ORIGINAL_FIRMWARE` 或本地 `firmware/` 下的文件，文件不进版本库。
- 原厂固件与补丁 `.bin` 均被 `.gitignore` 排除；`.venv`、日志与缓存也不提交。

## 许可与致谢

本项目按 GNU GPL v3（`GPL-3.0-or-later`）发布。补丁引擎与刷写协议源自
[godox-firmware-lab](https://github.com/shengmojiaogexing/godox-firmware-lab)，上游版权归原作者及贡献者所有。
本仓库不包含任何厂商固件、升级工具或厂商文档。详见 `LICENSE`、`NOTICE.md`、`DISCLAIMER.md`。
