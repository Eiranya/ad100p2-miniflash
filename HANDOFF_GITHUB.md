# GitHub 首次上传交接

这份文档是给首次把本项目上传到 GitHub 的人用的。**本项目当前尚未执行 `git init`、尚未创建或推送任何 GitHub 仓库；**请按下面顺序在自己的账号下完成。

所有命令都在 `ad100p2-miniflash/` 项目目录里执行（Windows 用 Git Bash / PowerShell，macOS 用终端）。

## 0. 上传前检查清单

- [x] 项目已独立：`engine/`、`static/`、`server.py`、`tests/`、启动脚本、依赖清单都在本目录内，不引用父仓库路径。
- [x] `.gitignore` 排除了 `.venv/`、`__pycache__/`、`*.pyc`、`*.bin`、`firmware/`、日志、系统垃圾文件。
- [x] 包含 `LICENSE`（GPL-3.0-or-later）、`NOTICE.md`（上游来源与修改）、`DISCLAIMER.md`（刷机风险与权责）。
- [x] 原厂固件与补丁 `.bin` 不会进仓库；原厂固件只在本机测试时由 `AD100P2_ORIGINAL_FIRMWARE` 指向，或临时放到被忽略的 `firmware/`。
- [x] macOS 工程环境：接口测试 13/13 通过（含随机密钥接口、完整离线校验、AR 独立密钥语义、被剥离选项拒绝、模拟刷写进度与闸门）；5 个选项 × AR 两种模式共 96 组组合校验全部通过；浏览器实测私有密钥随机保持 AR 留空、`0x` 前缀粘贴与开关选项后的生成校验均通过。
- [ ] **Windows 实机尚未验证**（见第 5 节清单；上传后或上传前请在一台 Windows 上跑一遍，再把结果写进 Release 说明或 Issue）。
- [ ] 请确认没有把本机路径、个人密钥、token、原厂固件误加入 Git。

提交前人工确认：

```bash
git init -b main
git add .
git status --short --ignored
```

重点确认 `git status --short --ignored` 中**不应出现在已暂存列表**的内容：`.venv/`、任何 `*.bin`、`firmware/`、`__pycache__/`、`.DS_Store`。

## 1. 推荐方式：命令行 + GitHub 空仓库（不依赖 gh）

1. 浏览器打开 <https://github.com/new>，新建一个**空仓库**：
   - Owner：你的账号；Repository name 建议 `ad100p2-miniflash`（可自定）。
   - 描述建议：`面向 Godox AD100 Pro II (V1.07) 的本地网页固件补丁与刷写工具（独立项目）`。
   - Public / Private 按你意愿选择。
   - **不要勾选** “Add a README file”“Add .gitignore”“Choose a license”——本项目这些文件已经存在，勾选会导致首次推送非快进。
   - 不要添加任何原厂固件或升级工具作为附件。
2. 在本机项目目录设置提交身份（如果全局还没配置）并做首次提交：

```bash
git config user.name "<你的 GitHub 显示名>"
git config user.email "<你的 GitHub 邮箱>"
git commit -m "Initial standalone release: AD100 Pro II minimal web flasher"
```

3. 绑定远端并推送：

```bash
git remote add origin https://github.com/<你的GitHub账号>/ad100p2-miniflash.git
git push -u origin main
```

如果 HTTPS 推送要求登录：优先用 GitHub 浏览器 OAuth / 凭据管理器登录；账号启用了 2FA 时，不能用登录密码，应使用 Git Credential Manager 或 Personal Access Token（只放在本机凭据管理器里，**不要写进任何文件或聊天记录**）。网络受限时也可以给仓库配置 SSH remote。

4. 验证：

```bash
git remote -v
git status -sb
git ls-files
```

在 GitHub 网页确认 `README.md`、`LICENSE`、`server.py`、`engine/`、`static/`、启动脚本都在，且没有 `*.bin`。注意 GitHub 对可执行位（`start_macos.command`）会保留 Git 记录的 `+x`；但网页下载 zip 可能丢失可执行位，macOS 上可执行 `chmod +x start_macos.command` 后双击。

## 2. 备选方式：已安装并登录 `gh` CLI

当前环境没有可用的 `gh`，也没有配置 GitHub 凭据；如果你在别的机器上已登录，可在**完成本地首次 commit 后**用：

```bash
gh auth login
gh repo create ad100p2-miniflash --public --source=. --remote=origin \
  --description "面向 Godox AD100 Pro II (V1.07) 的本地网页固件补丁与刷写工具（独立项目）" \
  --push
```

同样不要选择预先生成 README/.gitignore。若远端仓库已有内容，不要 `--force` 覆盖。

## 3. 提交前的文件白名单

建议提交前用以下命令检查，确认没有固件或本地环境：

```bash
git add .
git diff --cached --stat
git ls-files | grep -E '(^|/)\.venv/|__pycache__|\.py[cod]$|\.bin$|^firmware/|(^|/)\.DS_Store$' || echo "OK: 未发现应忽略的文件"
```

Windows PowerShell 可改用：

```powershell
git ls-files | Select-String -Pattern '\.venv/|__pycache__|\.bin$|^firmware/|\.DS_Store$'
```

预期被跟踪的文件只有这些（38 个，不含本检查产生的新文件）：

- 根目录：`README.md`、`HANDOFF_GITHUB.md`、`LICENSE`、`NOTICE.md`、`DISCLAIMER.md`、`requirements.txt`、`.gitignore`、`start_windows.bat`、`start_macos.command`、`server.py`
- `static/`：`index.html`、`styles.css`、`app.js`、`favicon.svg`
- `tests/test_server.py`、`tests/verify_option_matrix.py`
- `engine/`：`devices/ad100proii.py`、`devices/__init__.py`、`macflash/{__init__,container,protocol,transport}.py`、`families/` 9 个 Python 文件，以及 7 个平铺的公共/原生协议 Python 文件。

**绝不能提交**：`*.bin`、`firmware/`、`.venv/`、`__pycache__/`、任何个人 token、系统 `.DS_Store`。上游来源和许可说明已写在 `NOTICE.md`，不要删除。

## 4. 发布说明草稿与可选标签

无人要求必须做 Release；如需要，可以在推送后创建首个标签：

```bash
git tag -a v0.1.0 -m "AD100 Pro II 极简网页刷机工具：独立首发（支持 Windows 启动脚本）"
git push origin v0.1.0
```

Release 说明建议写清：

- 仅支持 **Godox AD100 Pro II（V1.07）**，原厂固件需用户自备，仓库不提供。
- 网页保留 5 个本地选项；`remote_key_ar` 与 `pct_adc_debug` 已从网页和接口剥离、生成时强制关闭。
- 支持随机/手动/口令派生 16-bit 私有密钥，以及可选 AR 独立密钥（默认留空为兼容模式）；点击私有密钥的「随机」只生成新的 16-bit 私有密钥，不会写入 AR 密钥。
- 完整离线校验约 1–2 分钟，默认选项实测 121 项通过（本机）；5 个选项的 96 组组合全部通过。
- 刷写有变砖和硬件损坏风险，仅用于自有设备研究；详见 `DISCLAIMER.md`。
- 明确写出 **macOS 已测试、Windows 启动脚本待实机验证**；后续验证结果请更新到 Release / Issue。
- 来源与许可见 `LICENSE` 与 `NOTICE.md`；上游 `godox-firmware-lab` 为 GPL-3.0-or-later。

## 5. Windows 首次验证清单（上传后应在实机补做）

1. 准备一台 **64 位** Windows 10/11，安装 64 位 Python 3.9–3.13（建议 3.12 或 3.13），安装时勾选 “Add python.exe to PATH”，或安装 `py` 启动器。确认 `python --version` 或 `py -3 --version` 可用。
2. 从 GitHub 克隆（或下载解压）到含中文和空格的路径（例如 `D:\测试 目录\ad100p2-miniflash`）测试路径兼容性。
3. 双击 `start_windows.bat`：它应在本目录创建 `.venv`，首次 `pip install -r requirements.txt` 安装 `capstone/unicorn/hidapi`，然后打开 <http://127.0.0.1:18781/>。若窗口一闪而过，在项目目录打开 cmd/PowerShell 直接运行 `start_windows.bat`，脚本会在失败时 `pause` 显示原因。
4. 若依赖安装失败：确认是 64 位 Python、网络可访问 PyPI、没有把系统 Python 装在受限目录；可删除 `.venv` 后执行 `py -3.12 -m venv .venv`，再运行 `start_windows.bat`。若某个包尚无新版本 Python 的 wheel，优先改用 Python 3.12。
5. 确认页面能拖入自己的 V1.07 原厂固件、生成补丁、完整校验通过（默认选项为 121 项，全部通过），并确认被剥离的远程 KEY/AR 与 ADC 选项不在页面上。测试可直接使用页面下载的 `AD100ProII_RF433V1_07_..._noremotark.bin`，但不要把它提交到 Git。
6. 连接 AD100 Pro II 升级模式后，打开「设备管理器」确认能看到 `0483:572B` 对应 HID 设备；在页面点「扫描」，确认只识别到一台且未勾选确认时不会发起刷写。**真实刷写属于用户自行承担风险的操作**；验证阶段不要求执行真实写入。
7. 在 PowerShell 运行自动化测试（传入本机原厂固件路径）：
   ```powershell
   $env:AD100P2_ORIGINAL_FIRMWARE = "D:\path\to\AD100ProII_RF433V1_07.bin"
   .venv\Scripts\python -m unittest discover -s tests -v
   ```
   预期 13 项通过；确认测试全程没有真实 USB 写入。可另跑 `python tests/verify_option_matrix.py --workers 8` 做 96 组选项组合全量校验。
8. 将 Windows 验证结果（系统版本、Python 版本、是否通过、异常截断日志）补到 GitHub Issue 或 README/Release；若 Windows 上有修复，提交后 `git push`。

## 6. 上传后本地复核

```bash
git remote -v
git status -sb
```

另找一台干净机器（或新目录）执行：

```bash
git clone https://github.com/<你的GitHub账号>/ad100p2-miniflash.git
cd ad100p2-miniflash
# macOS/Linux:
python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
# Windows:
py -3 -m venv .venv && .venv\Scripts\python -m pip install -r requirements.txt
```

确认克隆里没有原厂固件、没有 `.bin`，并且启动脚本按 README 能起来。不要把上述示例中的占位符账号或任何 token 写进仓库文件；从干净副本启动时也不需要父仓库。

## 7. 已知限制与未完成事项

- 仅支持 **AD100 Pro II V1.07** 单一固件哈希；上传其它固件会被拒绝。
- 独立项目中 `remote_key_ar`（远程 KEY/AR）与 `pct_adc_debug`（ADC 校准）已剥离；不要通过改 HTML/API 尝试重新打开，服务端会拒绝。
- 完整离线校验较慢（约 1–2 分钟）；只在用户点击生成后运行。
- 真实刷写未经自动化测试验证；测试仅模拟 USB 设备，确保不会发真实写命令。
- **未在 Windows 实机运行过**；`.bat` 和 `hidapi` 按跨平台方式编写，但需要第 5 节实机确认后才能在文档中把 Windows 标为“已验证”。
- 尚未上传 GitHub（交接文档代替实际推送，用户已明确不需要代为上传）。
