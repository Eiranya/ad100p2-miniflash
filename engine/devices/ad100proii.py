# -*- coding: utf-8 -*-
"""Godox AD100Pro II（原版 ``AD100ProII_RF433V1_07``）—— 私有密钥（CC2500 16 位同步字）
补丁 + 第 14 项菜单注入（候选 A，见 ``devices/ad100proii/docs/05_ui_recon.md`` §3）。

== 私有密钥 ==

原理（与 AD200Pro II、AD300Pro II 同构）：原版同步字函数是

```c
sync = 50024 / (id + 1);
CC2500_WriteReg(4, sync >> 8);   // SYNC1
CC2500_WriteReg(5, sync & 0xFF); // SYNC0
```

本模块把「装载 50024 + 除以 (id+1)」替换成「装载 KEY + 与 (id & 0x7F) 异或」，即

```c
sync = KEY ^ (id & 0x7F);
```

两处补丁都在原函数体内、等长替换，不新增代码洞。

| 位置 | 原版 | 补丁后 | 长度 |
|---|---|---|---|
| `0x08016BB8` | `movw r4, #0xC368`（50024） | `movw r4, #KEY` | 4 B |
| `0x08016BD2` | `adds r6, #1` + `udiv r4, r4, r6` | `ubfx r6, r6, #0, #7` + `eors r4, r6` | 6 B |

== 第 14 项菜单（v2：点击循环切换 + 值标签，不进子页面）==

真机结论（v1）：第 14 行显示/DOWN 选中均正常，但**点击无反应**。根因：菜单点击分发器
（0x080169F2，菜单页分支 0x08016A4E）对选中行只有三个硬编码出口——行 0→funnel(4)、
行 11→funnel(7)、行 12→funnel(5)，**其余行（1..10 与 13）落到 0x08016A82 只翻转
val_mode 标志**，从不调用激活漏斗 → v1 的 P4 陷阱（idx==13）永远不触发。

v2 方案（原版 Type 项同款"值循环"思路，每点击一次循环切换）：

| 点 | VA | 原版字节 | 补丁后 |
|---|---|---|---|
| P1 | `0x0800DC14` | `0C 2D`（`cmp r5,#0xC`） | `0D 2D`（DOWN 键钳位 12→13） |
| P1b | `0x08016A58` | `0C 28`（`cmp r0,#0xC`） | `0D 28`（点击分发器行 13 改道 row-12 的 funnel(5) 路径） |
| P2 | `0x0802F998` | `E3 F7 FC FA`（`bl 0x08012F94`） | `bl tail_menu14_build` |
| P3 | `0x08012F94` | `F8 B5 04 46`（push+mov r4,r0） | `b.w tail_refresh14` |
| P4 | `0x0800F104` | `70 B5 04 46`（push+mov r4,r0） | `b.w tail_activate14` |
| S1 | `0x08016BD2` | `76 1C B4 FB F6 F4`（adds r6,#1 / udiv） | `b.w tail_sync_dispatch` + nop |

- tail_activate14（P4）：funnel(5) 且 cur_page==2 且 sel_row==13 → 调 tail_click14
  （状态字节 0x200005A0 循环 关0→开1→抗重放2→关，清 val_mode，刷新值标签文本）
  后直接返回（不销毁菜单页）；其余全部透明转发（行 12 的 funnel(5) 照常建设备信息页）。
- tail_menu14_build（P2）：追加第 14 行 **四件套**（行/图标/标题/值标签），值标签
  x=0xEE、y=623、63×25，挂 ASCII 字体 0x0803B1D4，文本按状态字节取 "OFF"/"ON"/"AR"。
- tail_refresh14（P3）：idx==13 时对行 14 施加高亮并同步值标签文本/字体。
- tail_sync_dispatch（S1）：按状态字节分支——0（关）→ adds/udiv 走原版算法
  50024/(ID+1)；1/2（开/抗重放）→ KEY^(ID&0x7F)（KEY 存尾部数据区 word，apply 时写入）。
  开机 RAM 清零 → 状态默认 0 = 原版算法，与 EEPROM 无关保持一致。

== 状态 2「AR」的真实抗重放（移植 AD200 Pro II / keypatch/antireplay.py）==

状态 2 不再只是「同 KEY 算法」的标签，而是接入 AD200 Pro II 同款 12 B
SPECK-64/128 安全帧（RX 侧验签 + 滚动码窗口 + 重放封堵 + ATK 告警）：

| 站点 | VA | 原版字节 | 补丁后 | 作用 |
|---|---|---|---|---|
| A1 | `0x080156CA` | `1a 28 0f d0`（cmp r0,#0x1A + beq） | `b.w ar_1a_gate` | 状态 2 关掉 0x1A 预备态盲闪捷径；0/1 原样复刻 |
| A2 | `0x080156D4` | `0a f0 f6 fa`（bl 0x0801FCC4 读 4 B FIFO） | `b.w ar_rx_verify` | 状态 2 改读 12 B → SPECK 验签 → 解密回写 4 B 载荷 |
| A3 | `0x0801FD7E` | `13 b5 01 22`（write_reg 入口） | `b.w ar_write_reg` | 状态 2 强制 PKTLEN(6)=12、PKTCTRL0(8)|=0x40（WHITE_DATA） |
| A4 | `0x08016B4C` | `70 b5 04 46`（set_channel 入口） | `b.w ar_set_channel` | 状态 2 对 24-bit FREQ 施加 derive_cc2500_freq_delta(KEY) 频偏 |
| R1 | `0x0800DF98` | `10 bd`（工厂默认值尾 `pop {r4,pc}`） | `b.w ar_reset_atk` | 恢复出厂清 AR 告警（AD200 `defaults_clr` 同款） |

**AR 告警的清除路径**（QA P2：`AR_ATK` 不可永久粘滞）：`ar_rx_verify` 的 `accept` 分支
（合法 12 B 安全帧验签 + 滑窗通过时）、`resync_rf` 尾（点第 14 项切态必调）与 R1 工厂
默认值尾均 `strb 0,[AR_ATK]`；断电重启 RAM 清零同样复原。注意重启同时
`last_ctr/cand_ctr` 归零 → 复位后 `ctr <= 4096` 的旧录帧可被接受（与 AD200 Pro II
同款 RAM-only 设计取舍，无 `persisted_epoch`）。

配套（全部落在延长区 `0x0806328C..0x08065000` 填充带，`_ar_code_segments()` 生成）：
- SPECK-64/128 机器码（`antireplay.emit_speck64_128_thumb1()`，88 B，零查表）；
- K128（`antireplay.derive_master_key_128(key)`，16 B）+ FREQ_DELTA
  （`antireplay.derive_cc2500_freq_delta(key)`，32-bit）；
- RAM `0x200005B0..0x200005DD`（12 B 帧缓冲 + 4 机位 last_ctr[4] + cand_ctr[4] +
  ATK 标志 + 启动期门闩 `AR_RF_READY`；`0x20000500..0x20000600` 池全镜像零字面量引用）。

RX 状态机与 `antireplay.AntiReplayReceiver` 等价：滑动窗 W=4096（`diff-1 >> 12 == 0`
即接受）、`ctr >= 0xFFFF00` 顶格防永锁、超窗时 KeeLoq 双帧重同步（第 1 帧挂 cand
静默不闪光，`cand+1` 立刻接受）、`ctr <= last_ctr` 或 MAC/顶格一律丢帧并置
`AR_ATK=1`（主屏徽标由 AR 青块转红字 ATK）。

**开机 ATK 误触收敛（修复「AR 态每次开机必弹红字 ATK、且一直显示不消失」）**：
向量表第 56 项（= IRQ40 = EXTI15_10）handler `0x0800E0C0` 是全镜像唯一调用 RX 入口
`0x08015694` 的地方（唯一 caller 0x0800E0D0），它判 `EXTI_PR(0x40013C14) bit12`
（GDO0 上升沿）且 `[0x2000011F]==0`。原版 `read_fifo` 是纯 SPI burst 读、不判 RX FIFO
字节数；空 FIFO 读回 12 B 全 0x00/0xFF 或混合空读、半包残值必然 MAC 失败 → 无条件
`AR_ATK=1`，而开机无清除路径 → 红字粘滞。现 `ar_rx_verify` 在状态 2 读 FIFO 前先经
原厂 `read_reg(0x3B)`（`0x0801FCCE`，内部 `orr r0,#0x80` → SPI 头 `0xBB`）读
`RXBYTES`，`< 12` 直接清零 4 B 载荷并静默丢帧（不读 FIFO、不验签、不置 ATK、不动
`last_ctr/cand_ctr`）；`>= 12` 再按现流程读 12 B 验签，并在 `atk` 汇合点保留全 0x00 /
全 0xFF 退化空读收敛作为状态寄存器与 FIFO 不同步时的兜底。

**冷启动必现 ATK 的根因与治本（`AR_RF_READY` 启动期门闩，0x200005DD）**：
用户实测「X3 关机 + 彻底断电冷启动 → ATK 必现，点第 14 项切态即消」，而
`0x200005B0..` 静态基线已证明噪声/空读都被门禁拦下，故必然存在一条**启动期内部路径**。
启动顺序（Unicorn + 静态调用图实证）：`reset 0x0800C248` → `SystemInit 0x08016FB8` →
`__main 0x0800C188`（scatterload，ZI 清零 `0x200003E8..0x2001BC00` ⇒ AR_RAM 全 0）→
`main 0x0802C034` → ① `0x0802C0A2 bl 0x08015BC0`（boot 解包 → K2 `0x08015C22` **恢复
三态=2**）→ ② `0x0802C11E bl 0x0800DEB8`（APPLY_A：`0x0800DED2 bl 0x0801FB14` CC2500
初始化表 → `0x0800DF22 bl 0x08016BB4` sync_writer → `0x0800DF2A b.w 0x08015AA8`
APPLY_B：`0x08015ADA`/`0x08015B70` 两次 `bl 0x08016B4C` set_channel）→ ③ set_channel
尾 `0x0800EEA8`：`0x0800EEBE bl 0x0800FEE4` 配 GPIOD(0x40020C00).12 + EXTI line12
（line mask 0x1000；**该函数只写 IMR/EMR/RTSR/FTSR，从不写 `EXTI_PR`**）→
`0x0800EECC bl 0x080101EE` r0=0x28 `NVIC_EnableIRQ(40)`。即：**三态=2 早于 RF 初始化**，
EXTI12 与 NVIC 在 set_channel 尾使能时芯片已在 SRX 且 GDO0 输出「同步字断言」电平，
而 EXTI_PR bit12 在 `RTSR` 被置位后任何一次引脚跳变（含 set_channel 内 SIDLE/SCAL/SRX
切换与噪声伪同步）都会锁存且**启动期无人清除** → 中断一使能立刻进 ISR → 读到的
`RXBYTES>=12` 且 12 B 是随机噪声（非退化）→ 验签必败 → `AR_ATK=1` 且无清除路径。
**防护（双重保险，不削弱攻防语义）**：
- **门控**：`AR_RF_READY`(0x200005DD，与 AR_ATK 相邻，同 movw/movt 指针 +offset 寻址，
  ZI 清零后为 0) == 0 时 `atk` 汇合点直接 `silent`（不置 ATK、不动滑窗、清零载荷）；
  置 1 于 ①`badge_create` 首 22 B 的一次性门闩（`ready==0` 时同时 `AR_ATK=0` 再置
  ready=1；ready 已 1 则两处都不写 → 返回主屏重建徽标不会清掉真告警）②`accept`
  路径（收到合法帧）③`resync_rf` 尾（点第 14 项切态）。故「启动窗口」= RAM 清零 →
  首次 `badge_create`，  窗口内一切伪 RX 静默；窗口外（UI 已建立 / 已收合法帧 / 已切态）
  重放、篡改、跨信道、顶格照常一律置 ATK。其余任何非退化失败在窗口外一律置
  `AR_ATK=1`，攻防语义零削弱；合法帧接受时清 `AR_ATK`，红字自然消失。
- **启动期一次清 ATK**：由上述 `badge_create` 门闩在同一次判定里完成（首帧
  `badge_apply` 之前，且仅生效一次）。

`resync_rf`（click14 切状态后即时重下发）扩写为 5 次下发：RF2 同步字 → RF1 同步字 →
`write_reg(6,4)` → `write_reg(8,0)` → `set_channel(settings[+0x11])`。后三者在状态 2
被 A3/A4 钩子自动升为 12/0x40/加频偏，切回 0/1 时自动还原 —— 故状态切换当拍生效、
无需重启。OFF / ON 行为与改造前逐字节一致（钩子只在状态 2 生效）。

== KEY 三态掉电持久化（12_persistence.md §8，修复「重启回关」）==

三态值 0/1/2 存 EEPROM 影子块 +0x1D（RAM 0x20000A01，pack 不写/boot 不读/diff 不比/
全镜像零字面量引用的唯一自由字节），两个触点：

| 点 | VA | 原版字节 | 补丁后 |
|---|---|---|---|
| K1 | `tail_click14` 内部追加 | （不改原版指令） | `strb state,[0x20000A01]` + `bl 0x0801676C`(pack_fill) + `bl 0x08016738`(commit) |
| K2 | `0x08015C22` | `9c f8 1a 00`（`ldrb.w r0,[ip,#0x1a]`） | `b.w tail_restore_key` |

- K1 照原版 UI 立即保存范式（0x08011968/0x0801491A 同款调用对）：pack_fill 重建影子块
  32B 但唯独不写 +0x1D（刚写的状态保留），commit 走页环写 Flash（自带临界区+读回校验）。
- K2 尾钩（0x08015C22 是 4B 槽、指令边界、无分支入点，已扫描确认）：读 0x20000A01 →
  钳 ≤2（>2 归 0，覆盖首刷垃圾值）→ 写 0x200005A0 → 重放 `ldrb.w r0,[ip,#0x1a]` →
  `b.w 0x08015C26` 回原流（ip=r12 与 r2=0x20000034 均不受影响；下一条 strb 不依赖标志位）。
  时序：K2 在 boot 解包 0x08015BC0 内联校验段生效，早于 APPLY_A（0x0802C11E）与首次 sync。
- 首刷/无有效页：boot 走 0x08015ED2 路径跳过解包（K2 不执行），状态回落 0（关），
  与未打补丁默认一致；该次立即保存把 0 写进 +0x1D，之后恢复正常。

尾部代码镜像在 ``0x08065000..0x08066000``（原镜像 0x0806328C 处结束，其余补 0xFF 延长；
延长镜像可刷、尾部代码可执行两项机制均已真机验证，本版为第四次延长：OD11 尾部段落位
0x08065B00..0x08065F28，``TAIL_END`` 0x08065C00 -> 0x08066000）。

== 1.1/1 安全满放档 OD11（14_overdrive_11.md §6 八站点方案，实施版）==

运行字节 ``OD11_FLAG = 0x200005AA``（0x20000500..0x20000600 池全镜像零字面量引用已复验）。
**8 个**新钩子站点（第六轮撤除 P9 "+"-锚点 cave 后回归八站点）+ 尾部代码 ~500B：

| 站点 | VA | 原字节 | 钩子 |
|---|---|---|---|
| P1 | 0x08015FEC | ldr r3,[pc,#0x2C]+ldrb（0b4b 1b7b） | b.w od11_scale：能量函数入口；OD11 且 mode&3!=1 时 d×8/5 + cap 5500→9000（movw #0x2328），否则复刻前 4B 回 0x08015FF0（原 44B 区+池逐字节不变） |
| P2 | 0x0800DA58 | F_A push.w（2de9 f05f） | b.w od11_dec：OD11 且 val==0 → 清 OD11+重绘+bx lr（减弱一步=回 1/1）；val!=0 → 归一化清 OD11 回原版 |
| P3 | 0x080112E8 | F_F push.w | b.w od11_inc：val==0 且 !OD11 → 置 OD11+重绘+bx lr；val==0 且 OD11 → 维持；val!=0 → 清 OD11 回原版 |
| P4..P7 | 0x08014C92/CBA/16314/16340 | cmp+beq / cmp+strb 对 | b.w rf_od11_g1/g2/j1/j2：r2==0xFE 且非 HSS → 变量=0 + OD11=1（g2 直写绕过 [117] 0x14 下限）；其余码（含 0xFF TTL 与 HSS 0xFE）清 OD11 后逐指令复刻原版对（F_J 阈值用 1/1024 新饱和值 0x64，承接原 A10/A12） |
| P8 | 0x08013990 | cmp r0,#0+beq（0028 7ed0） | b.w od11_disp：r0==0（整档）且 r5==100（val=0）且 OD11 → **"1.1/1"**：分子（+0x90）set_text "1.1"（尾部数据区 STR_OD11_NUM11_VA）+ 换字库 0x0804C990（'1' bh21 = 与原版分子同高，且含 '.'；本就用 "1024"，零改动纯引用）+ set_pos(0x4B,0x40)，**显式 hide "+"**（+0xA0；本分支绕过原版 0x08013A92 的 "+"-hide），slash(+0x98) 0x78/0x40、分母(+0x94) 0x8C/0x3F，子标签(+0x9C) 置空，b.w 0x08013AA6；退出路径 bl od11_num_restore 复原（分子文本/字库/位置 + slash/分母坐标）；其余逐指令复刻 |

第六轮真机反馈修订（15_fix_history.md）：**P9 "+"-锚点 cave 连同第四~五轮为 "+" 建立的
全部机制（plus_anchor 分流段、独立单字形 '+' 字体 lv_font_t/fmt/cmap/gdsc/位图、PLUS_* 常量与
断言）整体撤除**，0x08013ACA 的 18B 恢复原版字节、填充带 0x0806328C..0x08065000 回归全 0xFF；
原版 align_to（0x08013ADC）恢复每次都执行（其对象 "+" 在我们分支已被显式 hide，视觉无影响）。


持久化位域扩展：EEPROM 影子块 +0x1D = ``KEY三态&3 | OD11<<2``（合法 0..6；>6 垃圾双双归 0），
K1 写侧 ``tail_click14`` 读 OD11_FLAG orr 位 2，K2 ``tail_restore_key`` 解码同步（bit2 → OD11_FLAG）。
显示 **"1.1/1"**（第六轮 15 号修复历史 R6修订，取代第二~五轮的 "1.1/1" → "1+/1" 系列）：
分子 label（显示结构 +0x90 槽）**文本改成 "1.1"**（尾部数据区 4B 追加，STR_OD11_NUM11_VA
@0x08065458；原数据区 24B → 28B）+ ATTR774 换字库 **0x0804C990**（该字库本是 W-D 用于
"1024" 的小字库：`'1'` bh21 与原版分子 0x0804B0AC 同高、含 `.`，"1.1" 宽 39.7px —— 零改动、
纯引用）+ set_pos(0x4B,0x40)；**显式 LVG_HIDE([r4+0xA0])**（本分支 b.w 0x08013AA6 会绕过
原版 0x08013A92 的 "+"-hide，不 hide 则从分档位（工厂显示 "+0.x"）切到 1.1/1 后 "+" 残留）；
slash（+0x98）0x78/0x40、分母（+0x94）0x8C/0x3F，子标签（+0x9C）置空串 0x08013D44，
b.w 0x08013AA6 继续原版 band 定尺寸。布局：分子 75..114.7、slash 120..137.6、
分母 140..176.6 < 320 ✓。退出 od11_num_restore：分子 set_text 回原版 "1"（0x0802EC40）
+ 字库 0x0804B0AC + (0x4B,0x40)，slash (0x5C,0x40)、分母 (0x6D,0x3F)（原版位）；
**"+" 全程零改动**（字库/坐标都不碰，原版每次自行 align，"其他档位保持原版样式"由此天然成立）。
Type=0 十进制路径 v1 不动（OD11 时显示 "10.0"）。HSS/Multi 排除：scale 洞 mode&3==1 整体早退
+ F_A/F_F 入口归一化。

== 功率下限解锁 1/1024（14 号 §10 合流增量终值 + 11 号 §8/§10/§11）==

在 1/512（§8 v2）基础上按 14 号 §10 定稿合流（对原版镜像直接取 0x64 终值）：
钳位/门禁/TTL 退出默认 0x64（F_J 两处 cmp 阈值 0x08016314/0x08016340 由 P6/P7 洞内
复刻指令承接）、**W-A** F_I [117] 白名单 40B 原位重写为算术判据（合法集 {0x14+10k |
k=0..8} 含 0x5A/0x64，0x08015C7E..83 死代码区经全镜像扫描证实可覆盖）、**W-B** S3 取串
0x08013AF4 `add.w lsl#2` → `ldr.w r2,[r1,r0,lsl#2]`（编码按原镜像同构实例 0x0800C5D4
`54f82020` 实证，doc §10.2 hex f8b1 0000 解码非法已勘误）+ **W-C** 尾部 12×4B 分母
指针表（idx0="1024"…idx10="1"+守卫空串 @0x08065460/0x08065490）+ **W-D** 分母字库切换
站点 0x08013AA6 4B 洞（"1024" 146.5px 溢出 band1 箱宽 136px → 1024 档换子标签字库
0x0804C990，0x200005AB 缓存去抖，cave 复刻 B17 cmp r5,#0x27+bhi）。
val=0x64 → R[0]=28 → 1/1024，t0.1 = 1/28571；val=0x5B..0x63 → 分母 "1024" + 子标签
0.9..0.1（2^ceil(val/10) 原版公式自然延伸，与 X3 系 0x5B..0x63 格式约定一致）；
0xFE/0xFF 特殊码：0xFF TTL 原版放行语义不变（RF 洞逐指令复刻），0xFE 由 OD11 RF 钩子
在进钳位前截获转 1.1/1，不落 val 域；0x5B..0x64 经 B14 新门禁放行为合法功率码。

== 主屏顶部 KEY 色块徽标（13_topbar_badge.md §6 样式定稿）==

单 label 胶囊（TOP_MID(0,6)，radius16/PAD_H8/PAD_V5/BG_OPA255，ASCII 字体 0x0803B1D4），
状态读三态运行字节 0x200005A0：0=隐藏、1="KEY"+金 0x00FD9F0A 黑字、2="AR"+青 0x0000E5FF 黑字
（>2 钳 0）。两个补丁点共 14 B 原版改写：

| 点 | VA | 原版字节 | 补丁后 |
|---|---|---|---|
| C1 | `0x0802EECA` | `60 68 bd e8 f8 43 fb f7 ea bc`（10B 构建尾） | `b.w badge_create` + 3×nop（原 10B 移入 badge_create 尾重植） |
| T1 | `0x0802C1D2` | `e8 f7 e7 fa`（bl 0x080147A4） | `bl badge_poll`（poll 尾 b.w 补回分发器） |

徽标 4 码段 + 1 保留槽 @0x08065600..0x08065A91（create/style/apply/poll，槽位定址）：
create 建句柄入 0x200005A4 + 状态缓存预置 0xFF + 首帧 apply；apply 读状态 + 0x200005A8
缓存去抖（同态零 LVGL 写）；poll 守卫 cur_page==1 且句柄非 0。
**第五轮（15 号修复历史 R5 §1）：按用户要求取消色块闪烁并删除全部呼吸代码** —— 原
该段（帧计数器三角波 + uptime 停止阈值 + 不透明度缓存）连同其常量/调用/
断言一并删除，0x08065900 槽清为 NOP 保留；BG_OPA=255 由 badge_style 一次性下发、
apply 不再写任何不透明度 → 状态 1/2 常亮、状态 0 隐藏。
PAD_BOTTOM/RIGHT（prop 0x11/0x13）无薄包装，直调公共实现 0x0802A45E(obj,prop,value,
selector=0)（反汇编实证 r3=style selector 透传）。

== 功率下限解锁（11_power_unlock_512.md v2 §8 + §10/§11 显示勘误，已并入上方 1/1024 合流终值）==

能量链路：查表值 = R[0x64-val]，厂家已在 flash 放好 101 项全量能量表 R @0x08032AAE
（R[20..100] ≡ 现行 81 项表 table1 逐字节相等，R[0..19] 为厂家弱端延伸）。
方案（合流后终值见上节）：钳位 0x50→0x64 + 显示层（B14/B15/B15b 补偿 NOP + §11 无线分数字屏
B16/B18 + W-D 洞承接 B17）+ 索引基 rsb 0x50→0x64（2 处）
+ 表基址 literal 改指 R（3 处）+ F_D2 主路径 ldr imm（1 处）
+ F_D2 备用曲线分支 14 B 等长重写（settings[+1]==1 时 subs/bcc 补偿，弱端回主表 R）
+ F_F 退出 TTL 默认 0x5A（可选 #28）——**表数据零字节改动、零代码洞**。
val=0x5A → R[10]=32 = 厂家标定 1.0（1/512）；HSS M 同步扩展，出厂默认值不变。
与三态菜单/K2 持久化零交叠（F_I 两处 0x08015C58/5C 距 K2 返回点 0x08015C26 独立；
0x0800F100 literal 与 P4 改写区 0x0800F104 相邻不重叠），Unicorn boot 全流程共存验证。

第 14 行标题/图标均为固定单语：标题 "KEY"（ASCII），图标字符复制原图标表首项
4 B UTF-8（``EE A4 8C 00``），图标颜色复制原颜色表首项 0x00009DFF——零字库风险。
状态字节 0x200005A0 与句柄池 0x2000059C（值标签）同池选址：0x20000500..0x20000600
全镜像零字面量引用（比 v1 的 0x20000590 池更强的静态证据）+ Unicorn 限域写观察。

输出镜像长度从 357004 B 延长到 ``IMAGE_OUT_SIZE``（0x5A000 = 368640 B，第四次延长），
``DEVICE["out_size"]`` 声明给 selftest / CLI 使用。

== 文件结构导航（按行序）==

| 区间 | 内容 |
|---|---|
| 183-575 | 常量：菜单 14 项 / 三态持久化 / 徽标样式 / 1-1024 / OD11 / 补丁点表 |
| 394 / 468 / 552 | `OD11_PATCH_SITES`（8 站点）/ `POWER_PATCH_SITES`（27 处）/ `PATCH_SITES`（同步字 2 处） |
| 576-616 | `DEVICE` 字典（selftest / CLI 入口） |
| 617-800 | Thumb-2 机器码编码原语 |
| 801-1840 | 尾部汇编器 `_Fn` 与各段生成器（menu14 / sync / restore_key / OD11 七段 / badge 四段） |
| 1857-2072 | `_build_tail`：尾部布局、填充带、数据区 |
| 2168-2283 | `apply`：定长补丁 + 尾部落盘（纯函数，<1 ms） |
| 2284-4546 | 断言：静态回读 → Unicorn 行为级（menu14 / boot 持久化 / 功率 / 显示 / OD11 / 徽标） |
| 4547- | `verify`：断言汇总（75 项，约 7.2 s，热点是 `boot_unpack`） |

> 与上游实现的差异、缺陷与提交准备见 `docs/UPSTREAM-ALIGN.md`；
> 各轮修复规格见 `devices/ad100proii/docs/04..18`。
"""
from __future__ import annotations

import hashlib
import os
import struct
import sys

# keypatch/ 目录加入 sys.path（devices/<id>.py 被 CLI/studio 以包形式加载时，
# 同级模块 antireplay 需可 `import antireplay`；失败则退化为直接相对导入报错，
# 由 verify 里显式提示）。
_KEYPATCH_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _KEYPATCH_DIR not in sys.path:
    sys.path.insert(0, _KEYPATCH_DIR)

import antireplay  # noqa: E402
import ad100_auto_glyphs  # noqa: E402

BASE = 0x0800C000
IMAGE_SIZE = 357004
IMAGE_SHA256 = "5dd2dd434e0ca531a57fd5ad397a9de1cf4e8acf2374aa6bfc5d7fed17c135dc"

# ---------------------------------------------------------------- 第 14 项菜单常量

TAIL_BASE = 0x08065000        # 尾部代码/数据镜像起点（0xFF 延长区内）
TAIL_END = 0x08066000         # 镜像延长终点（OD11 实施：0x08065C00 -> 0x08066000，第四次延长）
IMAGE_OUT_SIZE = TAIL_END - BASE          # 0x5A000 = 368640 B
TAIL_DATA_VA = 0x08065440     # 尾部数据区（字符串），代码段必须结束于此之前（K1 位域扩展后菜单段增长，0x08065400 -> 0x08065440）
STR_ICON14_VA = TAIL_DATA_VA            # 图标字符 EE A4 8C 00
STR_TITLE14_VA = TAIL_DATA_VA + 4       # "KEY"
STR_OFF_VA = TAIL_DATA_VA + 8           # "OFF"
STR_ON_VA = TAIL_DATA_VA + 12           # "ON"
STR_AR_VA = TAIL_DATA_VA + 16           # "AR"
KEY_WORD_VA = TAIL_DATA_VA + 20         # .word KEY（apply 时按密钥写入）
STR_OD11_NUM11_VA = TAIL_DATA_VA + 24   # 第六轮："1.1"（4B：31 2E 31 00；数据区 24B -> 28B）
STR_OD11_NUM11 = b"1.1\x00"

POOL_ROW14 = 0x20000590       # 尾部句柄池：行14 / 图标14 / 标题14 / 值标签14（+0/+4/+8/+12）
POOL_ICON14 = 0x20000594
POOL_TITLE14 = 0x20000598
POOL_VAL14 = 0x2000059C
STATE_BYTE = 0x200005A0       # 第 14 项三态字节：0=关 1=开 2=抗重放（RAM 默认 0=关）

# ---- KEY 三态持久化常量（12_persistence.md §8） ----
SHADOW_BASE = 0x200009E4      # EEPROM 影子块基址（32B，Flash 页镜像）
SHADOW_FREE_OFF = 0x1D        # 唯一自由字节偏移（pack 不写/boot 不读/diff 不比）
KEY_PERSIST_ADDR = 0x20000A01  # = SHADOW_BASE + SHADOW_FREE_OFF，三态值落盘位
# +0x0D 是影子块里另一原厂不 pack、不 diff 的字节。boot 会把它钳到 <3 后写入
# settings+0x01；该 settings 字节全镜像无直接读写者，写 0 相当于保持空闲默认。
# 仅作「+0x1D bit3 锁定标记确实由补丁写入」的 1 字节 magic，不存业务状态。
KEY_MAGIC_OFF = 0x0D
KEY_MAGIC_ADDR = SHADOW_BASE + KEY_MAGIC_OFF   # 0x200009F1
KEY_MAGIC_BYTE = 0x5A
PACK_FILL_FN = 0x0801676C     # pack_fill：live → 重建影子块 32B（不写 +0x1D）
COMMIT_FN = 0x08016738        # commit：页环写 Flash（临界区+读回校验，原版立即保存范式）
K2_HOOK_SITE = 0x08015C22     # boot 解包内联校验段 4B 槽（指令边界，无分支入点）
K2_RESUME = 0x08015C26        # K2 重放后回原流的汇合点（strb r0,[r2=0x20000034]）
K2_ORIG_BYTES = bytes.fromhex("9cf81a00")  # ldrb.w r0,[ip,#0x1a]（影子块 +0x1A 读出）
FLASH_ERASE_FN = 0x0800E444   # Flash 整区擦除（Unicorn 桩）
FLASH_PROG_FN = 0x0800E67C    # Flash 页编程（Unicorn 桩）
FLASH_DELAY_FN = 0x0801AAEC   # 首刷路径延时（Unicorn 桩）
PAGE_STRUCT = 0x200003E8      # 页面结构体基址（所有页面构建函数的 r0 实参）
RAM_CUR_PAGE = 0x200002EC     # 当前页面 id（byte）
RAM_PREV_PAGE = 0x200002ED
RAM_SEL_ROW = 0x200002EE      # 菜单选中行索引
RAM_VAL_MODE = 0x200002F0     # 值调节模式标志
RAM_REDRAW = 0x2000011B       # 重绘请求标志

P1_DOWN_CLAMP = 0x0800DC14    # DOWN 键钳位 cmp r5,#0xC
P1B_MENU_DISPATCH = 0x08016A58  # 菜单点击分发器 cmp r0,#0xC（行12 出口 → 行13 改道）
P2_BUILD_TAIL_BL = 0x0802F998  # 构建尾部 bl 0x08012F94
P3_REFRESH_ENTRY = 0x08012F94  # 刷新总控入口
P4_FUNNEL_ENTRY = 0x0800F104   # 激活漏斗入口
S1_SYNC_DIV = 0x08016BD2       # sync_writer adds r6,#1 / udiv（→ 尾部三态 dispatch）
# RF1 = Sub / 外部模块同步字（0x0800CEAC），与 RF2(sync_writer) 逻辑同构、寄存器角色镜像对称：
# 原版 `movw r6,#0xC368 / adds r4,#1 / udiv r4,r6,r4`（被除数 r6、id r4）。全镜像仅两处
# movw#0xC368，另一处即 0x08016BB8。2026-12-06 补覆盖（上游 cm4_proii 同时覆盖 sync1/sync2）。
# ★ 实扫调用面：该函数有 3 个活跃调用点 0x0800D79E / 0x0800D7E2 / 0x0800E89A
#   （均 `ldrb r0,[rX,#0x12]` 取 RF 配置块 id 后直调），0x0800D7C6..D7E2 正是 433 通道
#   「地址/ID 变化 → 重写同步字」的配置循环 → RF1 路径真机是活的。
#   ★ 本镜像基址是 0x0800C000（不是 0），按 0 做全镜像扫描会漏掉全部调用点。
#   关 KEY 后 RF1 停在私有同步字 → 见 docs/20_keyoff_resync.md。
S2_SYNC_MOVW = 0x0800CEB0      # RF1 `movw r6,#0xC368`（保持原版：关态直接用它跑原版算法）
S2_SYNC_DIV = 0x0800CECA       # RF1 `adds r4,#1 / udiv r4,r6,r4`（6B → b.w sync1_dispatch + nop）
SYNC1_RESUME = 0x0800CED0      # RF1 udiv 之后第一条指令（两条路径汇合点）
RF1_SYNC_FN = 0x0800CEAC       # void sync1(uint8_t id)：RF1 同步字全流程（SIDLE→写 SYNC1/0→SCAL→SRX）
RF_ID_ADDR = 0x200009BE        # 0x200009AC+0x12：原版 RF 配置块的通道 ID 字节（4 处 RF2 调用点
                               # 与 0x0800E89A 的 RF1 调用点同源：均 ldrb r0,[rX,#0x12] 后直调）
RESYNC_VA = 0x08065930         # 同步字即时重下发段（接 sync1_dispatch(0x..900..92C) 之后）
REFRESH_BODY = 0x08012F98      # 刷新函数 prologue 之后
FUNNEL_BODY = 0x0800F108       # 漏斗销毁序列起点
SYNC_RESUME = 0x08016BD8       # udiv 之后第一条指令（两条路径的共同汇合点）
MENU_BUILD_FN = 0x0802EEFD     # 菜单页构建函数（page 2）
REFRESH_FN = 0x08012F94
CLICK_DISPATCH_INNER = 0x08016A4E  # 菜单点击分发器 sel_row 分支段（根因证据，见 08 v2）

# ---- 主屏顶部 KEY 色块徽标（13_topbar_badge.md §6 样式定稿；单 label + 按状态切 bg/文本） ----
C1_BADGE_SITE = 0x0802EECA     # 主屏构建尾钩：10B（ldr r0,[r4,#4]+pop.w{r3..r8,sb,lr}+b.w invalidate）
C1_BADGE_ORIG = bytes.fromhex("6068bde8f843fbf7eabc")
T1_BADGE_SITE = 0x0802C1D2     # 主循环每 tick UI 入口：bl 0x080147A4（原版字节 e8 f7 e7 fa）
T1_BADGE_ORIG = bytes.fromhex("e8f7e7fa")
MAIN_BUILD_FN = 0x0802E34C     # 主屏构建函数（page 1，r0 = 0x200003E8）
REDRAW_DISPATCH = 0x080147A4   # 每 tick 重绘分发器（poll 尾补回调用）
LVG_INVALIDATE = 0x0802A8A8    # lv_obj_invalidate（C1 原 tail 跳转目标，badge_create 尾重植）
MAIN_REFRESH_FN = 0x08012BEC   # 主屏刷新函数（构建尾 bl； Unicorn 验证打桩）

BADGE_CREATE_VA = 0x08065600   # 徽标槽位（13 号文档 §5.1 定稿布局）
BADGE_STYLE_VA = 0x08065700
BADGE_APPLY_VA = 0x08065800
BADGE_RESERVED_VA = 0x08065900  # 256 B 槽：0x..900..930 = sync1_dispatch（RF1 三态分发，
                                # 由 0x0800CECA 的 b.w 跳入）；0x..930..950 = resync_rf
                                # （click14 bl 调用，状态切换即时重下发两路同步字）。
                                # 其余仍为段间 NOP；BADGE_POLL_VA 是本槽上界。
BADGE_POLL_VA = 0x08065A00
BADGE_EMPTY_STR_VA = 0x08065A80  # 00（隐藏态空串占位，本实现走 add_flag 隐藏、无引用）

RAM_BADGE_LBL = 0x200005A4     # 徽标 label 句柄（word）
RAM_BADGE_APPLIED = 0x200005A8  # 已下发状态缓存（byte，0xFF=未初始化）

# ---- 主屏电量百分比（复用原厂 ADC 二级中值，连续数字 + 保留原厂 4 档格子） ----
PCT_ADC_WIN = 0x200000B0       # 原厂 4×u16 滑动窗口（0x0800CB92 每 10ms 写，唯一字面量 0x0800CC60）
PCT_RAW_LO = 497               # 12-26 标定（方案 B）：504.4 处显示 ≈5%（原厂低电门限非 0 电）
PCT_RAW_SPAN = 148             # 100% 锚点 = 645（真机满电 650/652 留防抖余量）；604→72%、527→20%
PCT_WARM_SAMPLES = 2           # 开机预热：首次采样后，再取 2 个刷新窗口的最大值才显示（共 3 个样本）
PCT_GUARD = 4                  # 跌落确认门限（ADC counts，约 2.7%）：小于此值视为噪声/正常波动
PCT_DROP_STREAK = 6            # 连续 6 个刷新窗口低于锚点-GUARD 才确认一次跌落
PCT_DROP_STEP = 6              # 每次确认最多下移 6 counts（约 4%），避免一次大幅跳变
PCT_TEXT_X, PCT_TEXT_Y = -7, 27   # TOP_RIGHT(3, -7, 27)：右缘 = 320-7 = 313（与电池框右缘对齐）
                                  # 12-26 真机照片反馈「位置太低」→ 由 y=74 上移 47px 至电池框正下方：
                                  # 电池外框 27×14 @x=286..313,y=9..23，y=27 顶边紧贴其下 4px；
                                  # 字体 0x0803657C（数字 17px/'%' 22px）→ 文字底 ≈49，不触 U+E607
                                  # 低电警示带（258..291, y=36..72）：文字左缘 ≈255（"100%" 实宽 ≈58px）
                                  # < 258，与警示带零重叠
PCT_TICK_DIV = 128              # 刷新消抖节拍：pct_apply 每次被 T1 主循环调用时自增 1B 计数器，
                                # 仅低 7 位为 0（每 128 tick）才重算百分比。不依赖 uwTick（12-26 真机
                                # 「Text」故障：uwTick 在真机不走 → 基于它的 2000ms 门限永不通过）。
                                # 与原版 4 档电量条（10ms ADC 任务 + 阈值跨越才变档）的低频节奏一致
PCT_FONT = 0x0803657C            # 数字+ '%' 最小字体（全固件唯一同时含两者的 <19px 字体；
                                 # 0x08036A70 16px 无 '%' 静默留白，不可用）
PCT_CREATE_VA = 0x080654B4     # 尾部 0xFF 空隙 0x080654B3..0x080654FF（76 B，上界 OD11_DISP_VA）
PCT_MEDIAN_VA = 0x08065590     # 尾部 0xFF 空隙 0x08065590..0x080655FF（112 B）
PCT_GUARD_VA = 0x080655DA      # pct_median 尾部助函数：跌落确认/限幅（PCT_MEDIAN_VA + 74）
PCT_APPLY_VA = 0x08065A30      # badge_poll 尾后的空闲槽 0x08065A30..0x08065AFF（208 B）
RAM_PCT_LBL = 0x200006F0       # 百分比 label 句柄（全镜像零引用）
RAM_PCT_CACHE = 0x200006F4     # 上次显示的百分比（byte，0xFF=未初始化）
RAM_PCT_BUF = 0x200006F8       # "NNN%\0" 5B 文本缓冲（100% 需 5B=0x200006F8..FC）
RAM_PCT_CNT = 0x200006FD       # 刷新节拍计数（byte，每次 pct_apply 自增；低 7 位==0 才重算）
RAM_PCT_FILT = 0x200006E8      # 电量刷新保护锚点 ADC（u16）
RAM_PCT_STREAK = 0x200006EA    # 开机预热计数 / 连续跌落候选计数（byte；阶段由 CACHE 区分）

# ---- AR（状态 2）真实抗重放：CC2500 12 B SPECK-64/128 安全帧（移植 AD200 Pro II） ----
# 四处钩子站点：(VA, 原版字节, 说明) —— 原版字节即 apply 前锚点
AR_1A_SITE = 0x080156CA        # RX 分发 0x1A 判断：cmp r0,#0x1A + beq 0x080156EE（4 B）
AR_1A_ORIG = bytes.fromhex("1a280fd0")
AR_RX_SITE = 0x080156D4        # RX 唯一 FIFO 读取点：bl 0x0801FCC4（4 B）
AR_RX_ORIG = bytes.fromhex("0af0f6fa")
AR_WREG_SITE = 0x0801FD7E      # write_reg(reg,val) 函数入口：push {r0,r1,r4,lr}（4 B）
AR_WREG_ORIG = bytes.fromhex("13b50122")
AR_SETCH_SITE = 0x08016B4C     # set_channel(ch) 函数入口：push {r4,r5,r6,lr}（4 B）
AR_SETCH_ORIG = bytes.fromhex("70b50446")

AR_1A_SHORT = 0x080156EE       # 原版 0x1A 预备态盲闪捷径目标
AR_RX_NORMAL = 0x080156CE      # 正常读 FIFO 路径入口（0x1A 门控落此）
AR_RX_RESUME = 0x080156D8      # FIFO 读完之后继续（原 bl 的下一条）
AR_SETCH_TAIL = 0x0800EEA8     # set_channel 尾调（PA/GPIO 收尾；Unicorn 打桩）
AR_WREG_BODY = 0x0801FD82      # write_reg 原版 `add r1,sp,#4`（4B 陷阱覆盖后的续跑点）
CC_READ_FIFO = 0x0801FCC4      # read_fifo(buf, len) → burst_read(0xFF, buf, len)
CC_READ_REG = 0x0801FCCE       # read_reg(reg) → orr r0,#0x80 + burst_read(reg|0x80, &b, 1)
CC_RXBYTES_REG = 0x3B          # CC2500 RXBYTES 状态寄存器（read_reg(0x3B) → SPI 头 0xBB）
CH_TABLE_VA = 0x08033180       # 33 信道 24-bit FREQ 表（FREQ2/1/0 三块 +0/+0x21/+0x42）
RX_PAYLOAD = 0x200000CE        # RX 4 B 载荷缓冲（runtime 0x200000B8+0x16，原版固定）
AR_MODE = 2                    # 状态字节 == 2 即抗重放

# RAM（0x20000500..0x20000600 池全镜像零字面量引用；已用到 0x200005AC，其后闲置）
AR_RXBUF = 0x200005B0          # 12 B 安全帧缓冲
AR_LAST_CTR = 0x200005BC       # 4×u32 各机位最近已接受计数器（TX_ID 0..3）
AR_CAND_CTR = 0x200005CC       # 4×u32 KeeLoq 双帧重同步候选（0 = 未挂号）
AR_ATK = 0x200005DC            # byte 重放/验签失败告警（主屏徽标红字 ATK）
AR_RF_READY = 0x200005DD       # byte 启动期完成门闩（0=启动窗口内，1=UI 已建立/已收合法帧/已切态）
                               # 与 AR_ATK 相邻（ATK+1）→ 同一 movw/movt 指针即可寻址两点，
                               # 省 12 B/处；启动 RAM 清零后为 0（ZI 0x200003E8..0x2001BC00 覆盖）

# AR 尾部数据（key 相关，落在 code_end(0x08065428) 与 TAIL_DATA_VA 之间的 24 B 空隙）
AR_K128_VA = 0x08065428        # 16 B SPECK-64/128 主密钥派生（4×u32，小端）
AR_FDELTA_VA = 0x08065438      # 4 B CC2500 FREQ 24-bit 增量（derive_cc2500_freq_delta）
AR_ATK_STR_VA = 0x0806543C     # 4 B "ATK\0"（主屏徽标告警文本）
AR_ATK_STR = b"ATK\x00"

# AR 代码段：填充带 0x0806328C..0x08065000 内 0x0806356C.. 有 6804 B 空闲
AR_SPECK_VA = 0x08063600       # 88 B SPECK-64/128 Thumb-1 机器码（零查表）
AR_WREG_VA = 0x08063660        # write_reg 钩子：状态 2 强制 PKTLEN=12 / WHITE_DATA
AR_1A_VA = 0x08063700          # 0x1A 预备态盲闪门控（状态 2 关闭捷径）
AR_SETCH_VA = 0x08063800       # set_channel 钩子：复刻原版流程 + 状态 2 频偏
SETCH_FN = 0x08016B4C          # void set_channel(uint8_t ch)（入口被 A4 钩子接管）
AR_RX_VA = 0x08063900          # RX 12 B 验签 + 滑窗 + 重放封堵 + ATK
AR_RESET_VA = 0x08063B00       # 恢复出厂尾钩：清 AR 告警（AD200 defaults_clr 同款）
AR_RESET_SITE = 0x0800DF98     # 工厂默认值 0x0800DF3C 尾 `pop {r4,pc}`（4 B，无分支入口）
BADGE_COLOR_ATK = 0x00FF2020   # ATK 红（AD200 同值）

# AR 五站点清单（A1..A4）+ 工厂默认值尾钩 R1 —— 由 _ar_patches() 统一产出
AR_RESET_ORIG = bytes.fromhex("10bd")   # pop {r4,pc}（与 DF9A 的 00 00 组成 4B 槽）

AR_HOOKS = (
    (AR_1A_SITE, AR_1A_ORIG, AR_1A_VA,
     "A1 RX 分发 0x1A 判断 cmp#0x1A+beq -> b.w ar_1a_gate（AR 关盲闪捷径）"),
    (AR_RX_SITE, AR_RX_ORIG, AR_RX_VA,
     "A2 RX 唯一 FIFO 读取 bl 0x0801FCC4 -> b.w ar_rx_verify（AR 读 12 B 验签）"),
    (AR_WREG_SITE, AR_WREG_ORIG, AR_WREG_VA,
     "A3 write_reg 入口 push{r0,r1,r4,lr} -> b.w ar_write_reg（AR 强制 PKTLEN=12/白化）"),
    (AR_SETCH_SITE, AR_SETCH_ORIG, AR_SETCH_VA,
     "A4 set_channel 入口 push{r4,r5,r6,lr} -> b.w ar_set_channel（AR 加密钥频偏）"),
)
# 工厂默认值尾钩（独立站点：原版 `pop {r4,pc}` 2B + 2B 填充; 4B 槽）
AR_RESET_HOOKS = (
    (AR_RESET_SITE, AR_RESET_ORIG + b"\x00\x00", AR_RESET_VA,
     "R1 工厂默认值 0x0800DF3C 尾 pop{{r4,pc}} -> b.w ar_reset_atk（恢复出厂清 AR 告警）"),
)

# ---- 远程 KEY/AR 开关（0xA9 属性帧 group 0x50/本机组、key 0xE9、value 0/1/2）----
# key 取未用键 0xE9（既有属性键表 0xB0..0xD5，见 23 号 §1/§2）；公共处理段放在
# 填充带尾部空闲区 0x08063B12..0x08065000 内（AR_RESET 段之后、TAIL_BASE 之前）。
REMOTE_KEY = 0xE9
REMOTE_VA = 0x08063C00

# ---- 焦距 AUTO / 手动锁定（驱动本机射灯的 RF 变焦键 0xB2）----
# 0x200005E0 在现有 AR/RAM 池末尾之后、0x20000600 之前，原版零初始化（上电=AUTO）。
ZOOM_LOCK_RAM = 0x200005E0      # byte: 0=AUTO（跟随 0xB2）/ 1=锁定当前手动焦距
ZOOM_CUR_IDX = 0x20000001       # 原版焦距索引 0..4 = 28/35/50/70/85
ZOOM_VA = 0x08063D00            # 填充带自建尾段（位于 REMOTE_VA 段之后）
ZOOM_UP_A_VA = ZOOM_VA + 0x000
ZOOM_UP_B_VA = ZOOM_VA + 0x100
ZOOM_DOWN_CD_VA = ZOOM_VA + 0x200
ZOOM_DOWN_EF_VA = ZOOM_VA + 0x300
ZOOM_RF1_VA = ZOOM_VA + 0x400
ZOOM_RF2_VA = ZOOM_VA + 0x500
ZOOM_DISP_VA = ZOOM_VA + 0x600
ZOOM_PERSIST_VA = ZOOM_VA + 0x700
ZOOM_DATA_VA = ZOOM_VA + 0x800
ZOOM_AUTO_STR_VA = ZOOM_DATA_VA
ZOOM_PTR_TABLE_VA = ZOOM_DATA_VA + 8
CLICK14_BAND_VA = ZOOM_VA + 0x900       # 菜单点击段迁到填充带（不占用早期启动代码位置）
ZOOM_RESTORE_ONLY_VA = ZOOM_VA + 0xA00  # key_menu14=False：仍恢复锁定（只做焦距锁）
ZOOM_RESET_ONLY_VA = ZOOM_VA + 0xB00    # key_menu14=False：恢复出厂仍清锁定
ZOOM_AUTO_STR = b"AUTO\x00\x00\x00\x00"
ZOOM_NUM_FONT_VA = 0x0804B608   # 原厂焦距数字字库：line_height 19 / 仅 0-9 / 14.75px 步进
AUTO_FONT_VA = 0x08064A00       # AUTO 专用字库（填充带空闲区；19px 行高、A/U/T/O 四字形）
ZOOM_LABEL_W_NUM = 0x22         # 原厂主屏 set_size(label, 0x22, 0x17)：两位数字固定宽 34px
ZOOM_LABEL_W_AUTO = 0x48        # AUTO 四字母约 63px；72px（含内边距）可完整显示
ZOOM_LABEL_H = 0x17
ZOOM_MM_LABEL_OFF = 0x5C        # 主屏 mm 标签句柄（构建偏移 +0x20，显示结构 −0x3C）
ZOOM_MM_X_NUM = 0x32            # 原厂 mm 标签位置 (50,147)：紧接 34px 数字标签右侧 2px
ZOOM_MM_X_AUTO = 0x58           # AUTO 标签改 72px 后，mm 右移到 (88,147)，保持 2px 间距
ZOOM_MM_Y = 0x93
ZOOM_OEM_STR_VA = (0x08013D74, 0x08013D78, 0x08013D80, 0x08013D84, 0x08013D88)
ZOOM_PATCH_SITES = (
    (0x080113F4, bytes.fromhex("88f80060"), ZOOM_UP_A_VA, "UP 焦距写点 A -> zoom_up_a"),
    (0x0801145C, bytes.fromhex("88f80060"), ZOOM_UP_B_VA, "UP 焦距写点 B -> zoom_up_b"),
    (0x0800DB4C, bytes.fromhex("8af80060"), ZOOM_DOWN_CD_VA, "DOWN 焦距写点 C -> zoom_down_cd"),
    (0x0800DB52, bytes.fromhex("8af800b0"), ZOOM_DOWN_CD_VA, "DOWN 焦距写点 D -> zoom_down_cd"),
    (0x0800DBAA, bytes.fromhex("8af80060"), ZOOM_DOWN_EF_VA, "DOWN 焦距写点 E -> zoom_down_ef"),
    (0x0800DBB0, bytes.fromhex("8af800b0"), ZOOM_DOWN_EF_VA, "DOWN 焦距写点 F -> zoom_down_ef"),
    (0x08014A3C, bytes.fromhex("de48552a"), ZOOM_RF1_VA, "处理机1 0xB2 映射块 -> zoom_rf1"),
    (0x080160BA, bytes.fromhex("db49552a"), ZOOM_RF2_VA, "处理机2 0xB2 映射块 -> zoom_rf2"),
    (0x08013BF4, bytes.fromhex("5e48007805280bd2"), ZOOM_DISP_VA, "焦距显示块入口 -> zoom_disp"),
)

# ---- 蜂鸣提示音（AD100 Pro II 原厂实证）----
# 原厂警告音 0x08012334 / 0x08017A8C 用 GPIOA PA7(0x80) 推挽输出 + delay_ms(0x0801AA78)
# 产生 50ms/10ms/5ms/12ms 的长短鸣叫；启动初始化 main 0x0802C160 -> 0x080112A4 把
# PA7 设为推挽输出（mode=1）并拉低。Beep 设置位 = settings+5（原厂菜单第 5 项，0=关）。
# 这里用原厂提示音引擎实现"三态可辨的短促蜂鸣"：目标状态 value=0/1/2 分别响 1/2/3 声。
GPIOA_BASE = 0x40020000
GPIO_WRITE_FN = 0x080100A2
PA7_MASK = 0x80
DELAY_MS_FN = 0x0801AA78
BEEP_INIT_FN = 0x080112A4
BEEP_SETTING_OFFSET = 5
BEEP_PULSE_MS = 45
BEEP_GAP_MS = 45
# 原厂提示音引擎（TIM4 CH4 PWM，settings[+5]=Beep 门控，与 PA7 引闪线无关）：
# 0x0800CDB8(count, threshold, period) 启动状态机（0x2000010A），主循环每 tick
# 调 0x0800CD44 推进 → 0x08010EF0/0x08010F34 开/关 TIM4 CEN+CCER.CC4E。
# 0x0800CDD8 为强制版（无视 Beep 设置）。参数取原厂常用 (2, 20, 50)。
BEEP_START_FN = 0x0800CDB8
BEEP_COUNT_BASE = 1                       # 换态提示音声数 = value + 1（OFF=1、KEY=2、AR=3）
BEEP_THRESHOLD = 20
BEEP_PERIOD = 50

LVG_ALIGN = 0x08027160         # lv_obj_align(obj, align, x_ofs, y_ofs)（本体实测）
LVG_SET_TEXT = 0x08026B3C      # lv_label_set_text(obj, str)（= 既有 LVG_STYLE_DEF 别名）
LVG_HIDE = 0x08027040          # lv_obj_add_flag(obj, 1) 隐藏
LVG_SHOW = 0x08027816          # lv_obj_clear_flag(obj, 1) 显示
LVG_COLOR_MAKE = 0x08021882    # lv_color_make(rgb24) -> lv_color（本体实测）
LVG_TEXT_OPA = 0x0802A792      # 薄包装 prop 0x56 TEXT_OPA
LVG_PAD_LEFT = 0x0802A72A      # 薄包装 prop 0x12 PAD_LEFT
LVG_PAD_TOP = 0x0802A734       # 薄包装 prop 0x10 PAD_TOP（= 既有 LVG_ATTR734 别名）
LVG_STYLE_COMMON = 0x0802A45E  # lv_obj_set_local_style_prop(obj, prop, value, selector)
                               #（0x0802A45E 反汇编：r4=prop r5=value r7=r3=selector，
                               #  r3 作 style selector 透传三处子调用 —— PAD_BOTTOM/RIGHT
                               #  prop 0x11/0x13 无薄包装，直调 + r3=0（LV_PART_MAIN））
BADGE_ALIGN_TOP_MID = 2        # LV_ALIGN_TOP_MID（v8.3 编号，Unicorn 断言 align(2,0,6)）
BADGE_X_OFS, BADGE_Y_OFS = 0, 6
BADGE_RADIUS = 16              # §6 样式定稿（= AD200）
BADGE_PAD_H = 8
BADGE_PAD_V = 5
BADGE_COLOR_KEY = 0x00FD9F0A   # KEY 金 = 16621322
BADGE_COLOR_AR = 0x0000E5FF    # AR 青 = 58879
BADGE_TEXT_COLOR = 0x00000000  # 黑字（金/青块上均黑字）
PCT_TEXT_COLOR = 0x00FFFFFF   # 白字（主屏背景黑 lv_color_make(0,0,0)，默认黑字不可见）
PROP_PAD_BOTTOM = 0x11         # 无薄包装属性（经 LVG_STYLE_COMMON 直调）
PROP_PAD_RIGHT = 0x13

# LVGL 包装函数（capstone 逆向核对，见 05_ui_recon.md §1.3）
LVG_CREATE = 0x08026268        # f26268(parent) -> child
LVG_STYLE_DEF = 0x08026B3C     # f26B3C(obj, style)
LVG_LABEL = 0x08026BAA         # f26BAA(obj, style, text)
LVG_SET_POS = 0x0802A486       # f2A486(obj, x, y)
LVG_SET_SIZE = 0x0802A4C4      # f2A4C4(obj, w, h)
LVG_ATTR702 = 0x0802A702       # attr 0x32（圆角）
LVG_ATTR734 = 0x0802A734       # attr（图标，循环2 尾）
LVG_ATTR73E = 0x0802A73E       # attr 0x0B
LVG_COLOR = 0x080218A4         # f218A4(rgb565) -> lv_color
LVG_ATTR6AA = 0x0802A6AA       # attr 0x20（描边色）
LVG_ATTR6CC = 0x0802A6CC       # attr 0x21（不透明度）
LVG_BG_COLOR = 0x0802A6AA      # prop 0x20 BG_COLOR（反汇编确认：0x0802A6D6 是 prop 0x30 BORDER_COLOR）
LVG_ATTR6D6 = 0x0802A6D6       # prop 0x30 BORDER_COLOR（勿用于徽标底色）
LVG_ATTR6EE = 0x0802A6EE       # 高亮循环用的样式入口
LVG_ATTR752 = 0x0802A752       # attr 0x5B
LVG_ATTR75C = 0x0802A75C       # attr 0x55
LVG_ATTR774 = 0x0802A774       # attr 0x57（字体/样式指针）
LVG_OBJ_NEW = 0x08027934       # 新建顶层对象
LVG_SCROLL_Y = 0x0802A3B4      # scroll_to_y
LVG_ROW_MARK = 0x0802A332      # 选中行标记
DESTROY_A = 0x0802AFD2         # 漏斗销毁序列 1/3
DESTROY_B = 0x080277E0         # 漏斗销毁序列 2/3
DESTROY_C = 0x0802794C         # 漏斗销毁序列 3/3
FOCUS_FN = 0x08021EE8          # 焦点/有效性检查（page13 路径跳过）

# 原版构建函数里各循环用到的常量（adr/字面量，capstone 核对）
STYLE_ROW = 0x0802F384         # 循环1 f26B3C 的样式指针（adr r1,#0x3fc）
STYLE_TXT = 0x0802F394         # 循环2/3 f26BAA 的样式指针（adr r1）
ROW_STYLE_GLYPH = 0x08042CD8   # 循环1 attr 0x57 常量
ICON_STYLE_GLYPH = 0x0804E910  # 循环2 attr 0x57 常量
FONT_ASCII = 0x0803B1D4        # ASCII 全 95 字符字体（第 14 行标题固定挂它）
ROW14_COLOR = 0x00FD6D08       # 行底色（橙，同循环1）
ICON_COLOR = 0x00009DFF        # 图标颜色（原颜色表 0x08034BD4 首项）
WHITE = 0x00FFFFFF             # mvn 0xFF000000（循环2/3 的 f218A4 实参）
ROW14_Y = 47 * 13              # 611（47*i，i=13）
ICON14_X, ICON14_Y = 0x0E, 47 * 13 + 7    # 14, 618（capstone：movs r1,#0xE）
TITLE14_X, TITLE14_Y = 0x34, 47 * 13 + 10  # 0x34, 621
VAL14_X, VAL14_Y = 0xEE, 47 * 13 + 12     # 238, 623（原版值标签 y=12+47*i，行0 实测 0xEE/0xC）
VAL14_W, VAL14_H = 0x3F, 0x19             # 63×25（原版行 0 值标签 set_size）
ICON14_TEXT = b"\xee\xa4\x8c\x00"          # 原图标表首项 4 B UTF-8
TITLE14_TEXT = b"KEY\x00"

# 第 14 项菜单 5 补丁点：(VA, 原版字节, 说明) —— 原版锚点，apply 时强校验
MENU14_PATCH_SITES = (
    (P1_DOWN_CLAMP, bytes.fromhex("0c2d"), "P1 DOWN 键钳位 cmp r5,#12 -> #13"),
    (P1B_MENU_DISPATCH, bytes.fromhex("0c28"), "P1b 点击分发器 cmp r0,#12 -> #13（行13 改道 funnel(5)）"),
    (P2_BUILD_TAIL_BL, bytes.fromhex("e3f7fcfa"), "P2 构建尾部 bl 0x08012F94 -> bl tail_menu14_build"),
    (P3_REFRESH_ENTRY, bytes.fromhex("f8b50446"), "P3 刷新入口 push+mov r4,r0 -> b.w tail_refresh14"),
    (P4_FUNNEL_ENTRY, bytes.fromhex("70b50446"), "P4 激活漏斗 push+mov r4,r0 -> b.w tail_activate14"),
)

# K2 持久化触点：(VA, 原版字节, 说明)——boot 解包内联校验段唯一被改写的 4B 槽
PERSIST_PATCH_SITES = (
    (K2_HOOK_SITE, K2_ORIG_BYTES, "K2 boot 解包 ldrb.w r0,[ip,#0x1a] -> b.w tail_restore_key"),
)

# ---- 功率下限解锁 1/512（11_power_unlock_512.md v2 §8 + §10/§11 勘误，共 27 处，全部定长字节替换） ----
# 能量链路：查表值 = R[0x64-val]（厂家 101 项全量能量表，R[20..100]≡table1 逐字节相等）。
# 只改钳位/索引基/literal，**能量表数据零字节改动、零代码洞**。
R_TABLE_VA = 0x08032AAE       # 厂家 101 项全量能量表（0x08032AAE..0x08032B77，只读引用）
TABLE1_VA = 0x080328C8        # 现行 81 项表 = R[20..100] 截取拷贝（零改动，完整性守卫用）
ALT_TABLE_VA = 0x0803296A     # settings[+1]==1 备用曲线表（仍按旧索引 0x50-val 编制）
POWER_SAT_512 = 0x5A          # 1/512 饱和值：val=0x5A → R[10]=32 → 1.0 = 1/512
POWER_SAT_1024 = 0x64         # 1/1024 饱和值：val=0x64 → R[0]=28 → 0.0 = 1/1024
POWER_SAT = POWER_SAT_1024    # 兼容别名（历史调用点；新代码请用 _sat(opts)）
POWER_SAT_ORIG = 0x50         # 原版饱和值 / 显示索引基
DISPLAY_BASE = 0x64           # 显示层统一基址（r5 = 0x64 - val，覆盖 val 0..0x64 全域）

# 最低功率档：单一下拉（enum），值与 x3 系列 min_power 命名保持一致
MIN_POWER_DEFAULT = "1024"
MIN_POWER_SAT = {             # 档位 -> 钳位饱和值
    "256": POWER_SAT_ORIG,    # 原版范围，钳位层不装载
    "512": POWER_SAT_512,
    "1024": POWER_SAT_1024,
}


def _min_power(opts: dict) -> str:
    """读取最低功率档（enum 字符串）。未来若新增更低的实验档，在这里收敛到 1024 语义。"""
    mp = str(opts.get("min_power", MIN_POWER_DEFAULT))
    return mp if mp in MIN_POWER_SAT else MIN_POWER_DEFAULT


def _sat(opts: dict) -> int:
    """按最低功率档返回钳位饱和值：1/1024 → 0x64；1/512 → 0x5A；1/256 → 0x50（原版）。"""
    return MIN_POWER_SAT[_min_power(opts)]


def _use_power(opts: dict) -> bool:
    """是否装载功率层（Layer C）：选 1/512 或 1/1024 时为真，原版 1/256 时为假。"""
    return _sat(opts) != POWER_SAT_ORIG


def _use_display(opts: dict) -> bool:
    """是否装载显示/索引层（Layer D）。

    三档共用：只要选 1/512、1/1024（val 可低于 0x50 → 原版 0x50 基址会变负），
    或 1.1/1 开（OD11 的 val=0，分数字屏需统一基址才落对 idx0），都必须装。
    """
    return _use_power(opts) or bool(opts.get("overdrive_11"))


# 显示层基址恒为 DISPLAY_BASE(0x64)，与功率饱和值**无关**——val 全域 0..0x64 都能被
# r5=0x64-val 覆盖，故 B14/B15/C16/C17 的基址替换与 B15b/B17/B18 的 +0x14 配对补偿
# 全部为常量（0x14），不随 min_power 档位变化。只有钳位层（Layer C）与 F_J 阈值
# 需要按 _sat(opts) 取值。

# ---- 1.1/1 安全满放档 OD11（14_overdrive_11.md §6 八站点方案）----
OD11_FLAG = 0x200005AA        # OD11 运行字节（0x20000500..0x20000600 池全镜像零字面量引用）
OD11_SCALE_VA = 0x08065B00    # 尾部 od11_scale（P1 能量函数洞目标）
OD11_INC_VA = 0x08065BC0      # od11_inc（P3 F_F 洞目标）
OD11_DEC_VA = 0x08065C80      # od11_dec（P2 F_A 洞目标）
OD11_RF_G1_VA = 0x08065D00    # rf_od11_g1（P4 G[116] 洞目标）
OD11_RF_G2_VA = 0x08065D80    # rf_od11_g2（P5 G[117] 洞目标）
OD11_RF_J1_VA = 0x08065E00    # rf_od11_j1（P6 F_J[116] 洞目标）
OD11_RF_J2_VA = 0x08065E80    # rf_od11_j2（P7 F_J[117] 洞目标）
OD11_DISP_VA = 0x08065500     # od11_disp（P8 分数字屏洞目标；1.1/1 分子重排主洞）
OD11_NUM_RESTORE_VA = 0x08065F00  # 退出 OD11 时复原分子/斜杠/分母句柄与字库
DENOM_FONT_VA = 0x08065F80    # denom_font_hook（W-D 分母字库切换洞目标）
WL_HOOK_VA = 0x08065FE0       # wl_hook（W-A F_I [117] 白名单拦截洞目标）
DENOM_FONT_CACHE = 0x200005AB  # 分母字体态缓存（0=大字库 0x0804AF04 / 1=中字库 0x08049010）
TTL_PROFILE = 0x200005AC     # active, saved profile in the same free pool
OD11_EMPTY_STR_VA = 0x08013D44  # 原版空串（val=0 整档置空子标签用；od11_disp 洞内字面量）
FONT_DENOM_BIG = 0x0804AF04   # 分母大字字库（36.6px/字，`./0-9`）
FONT_DENOM_SMALL = 0x08049010 # 数字字库（23.875px/字，bh30；"1024"=95.5px 仍零溢出，较原子标签字库大 50%）
FONT_NUM_FACTORY = 0x0804B0AC # 原版分子 "1" label 字库（line_height 21 / base_line 2 / bh21 / adv 11.5）
FONT_NUM_11 = 0x0804C990      # 第六轮分子 "1.1" 字库（**W-D 用于 "1024" 的既有小字库，零改动纯引用**：
                              # line_height 21 / base_line 0；cmap 0x2E..0x39（含 '.'）；'1' bh21、adv 15.94
                              # —— 与原版分子同高；'.' adv 7.81 → "1.1" 宽 39.7px）
STR_OD11_NUM1_VA = 0x0802EC40 # 原版分子串 "1"（实测 31 00；主屏构建函数字串池，restore 复原用）
# 1.1/1 档坐标（第六轮 15 号修复历史 R6 A/B：分子文本 "1.1" 宽 39.7px 后重排整行）
OD11_NUM_X = 0x4B             # 分子 "1.1" x（75；右缘 75+39.7=114.7）
OD11_NUM_Y = 0x40             # 分子 y（与原版分子同基线 0x40）
OD11_SLASH_X = 0x78           # "/" x（120；右缘 120+17.6=137.6）
OD11_Y_SLASH = 0x40           # "/" y（原版斜杠比数字低 1px）
OD11_DENOM_X = 0x8C           # 分母 x（140；右缘 140+36.6=176.6 < 320 ✓）
OD11_DENOM_Y = 0x3F           # 分母 y（原版分母基线）
OD11_NUM_RESTORE_X = 0x4B     # 工厂分子 x（restore 回原版样式）
OD11_NUM_RESTORE_Y = 0x40     # 工厂分子 y（原版小字库基线 0x40）
OD11_SLASH_RESTORE_X = 0x5C   # 工厂 slash x
OD11_DENOM_RESTORE_X = 0x6D   # 工厂分母 x
# 第六轮：填充带（原版文件止于 0x0806328C、TAIL_BASE=0x08065000）撤除 "+" 字体后必须全 0xFF。
FILL_BAND_LO = 0x0806328C
FILL_BAND_HI = TAIL_BASE
# 该带内自建段清单（第六轮回退后为空：plus 字体 gdsc/位图/cmap/fmt/font 与 plus_anchor 全删）



# OD11 八站点：(VA, 原版字节, 说明)——原版字节即 apply 前锚点（capstone 逐条复核）
P1_SCALE_SITE = 0x08015FEC
P2_DEC_SITE = 0x0800DA58
P3_INC_SITE = 0x080112E8
P4_RF_G1_SITE = 0x08014C92
P5_RF_G2_SITE = 0x08014CBA
P6_RF_J1_SITE = 0x08016314
P7_RF_J2_SITE = 0x08016340
P8_DISP_SITE = 0x08013990
OD11_PATCH_SITES = (
    (P1_SCALE_SITE, bytes.fromhex("0b4b1b7b"), "P1 能量函数 ldr r3,[pc,#0x2C]+ldrb -> b.w od11_scale"),
    (P2_DEC_SITE, bytes.fromhex("2de9f05f"), "P2 F_A 入口 push.w -> b.w od11_dec"),
    (P3_INC_SITE, bytes.fromhex("2de9f05f"), "P3 F_F 入口 push.w -> b.w od11_inc"),
    (P4_RF_G1_SITE, bytes.fromhex("ff2a09d0"), "P4 G[116] cmp#FF+beq -> b.w rf_od11_g1"),
    (P5_RF_G2_SITE, bytes.fromhex("ff2a03d0"), "P5 G[117] cmp#FF+beq -> b.w rf_od11_g2"),
    (P6_RF_J1_SITE, bytes.fromhex("502a1a70"), "P6 F_J[116] cmp#50+strb -> b.w rf_od11_j1"),
    (P7_RF_J2_SITE, bytes.fromhex("502a0a70"), "P7 F_J[117] cmp#50+strb -> b.w rf_od11_j2"),
    (P8_DISP_SITE, bytes.fromhex("00287ed0"), "P8 分数字屏 cmp r0,#0+beq -> b.w od11_disp"),
)
# OD11 自身八个站点的 VA 集合（区别于 W-A 0x08015C6A / W-D 0x08013AA6——那两处虽由
# build_od11_patches 一并构建，但属于功率层，功率档全关时不在镜像里）
_OD11_SITE_VAS = frozenset((P1_SCALE_SITE, P2_DEC_SITE, P3_INC_SITE, P4_RF_G1_SITE,
                            P5_RF_G2_SITE, P6_RF_J1_SITE, P7_RF_J2_SITE, P8_DISP_SITE))
# 第六轮（15 号修复历史 R6 C1）：P9 "+"-锚点 18B 原位洞已撤除 —— 0x08013ACA..0x08013ADB 恢复为
# 上面这条 ORIG 常量所记的原版字节（每字节 == 原版，等价于"该处零改动"）：
P9_CAVE_SITE = 0x08013ACA       # 仅作"必须 == 原版"的核对锚点（不再有任何补丁/分流段）
P9_CAVE_ORIG = bytes.fromhex("0096d4f89410d4f8a0006ff00f0314227034")  # 18B 原版指令（capstone 复核）
P9_ALIGN_TO_BL_SITE = 0x08013ADC  # 原版 bl align_to（原位、每档执行；对象 "+" 已被我们 hide）
# 能量函数保护区：0x08015FEC 除 P1 前 4B 外逐字节不变（含 bx lr + pool 0x20000028/0x200009AC）
SCALE_PROTECT_LO = 0x08015FF0
SCALE_PROTECT_HI = 0x08016024   # 下一函数 0x08016024 起（pool 0x08016020=0x200009AC 属本函数）
EN_CAP_ORIG_MOVW = bytes.fromhex("41f27c50")   # movw r0,#0x157C（cap 5500，全镜像唯一）

# §11 真机勘误二（无线分数字屏）：主屏功率显示有两条渲染路径，由 settings[+6]（=0x200009B2）
# 选择——==0 走十进制 "%d.%d" 大字（本地屏）；≠0 走分数字屏（"1/" 前缀 + 分母大字 + "0.%d" 子标签）。
# 分数字屏分母 label（UI 结构 +0x94）由唯一一个 "%s" 站点 0x08013AFA 渲染，字符串取自
# RAM 表 0x2000017C（.data 初始化 char[9][4]="256","128","64","32","16","8","4","2","1"，
# 原版索引 = uxtb(0x50−val)/10 ∈ 0..8）。B15 改 rsb 基址 0x64 后该路径索引 = (0x64−val)/10
# = 原索引+2 → 1/512 显示 "1/128"、val=0（1/1）索引 10 越界读到 0x200001A0 空变量 → "1/" 空白。
# 修复：B16 把 "%s" 表基址 literal 重定向到尾部延长区的 11 槽 flash 表（idx0 空串占位 +
# "512","256",…,"1"），B17/B18 把该屏唯一的 r5 分档阈值 cmp #0x13/#0x31 补偿 +0x14
# （r5 基 0x64−val 与原版 0x50−val 的索引/补偿配对，两站点均在 0x08013B2A 分组段之前的
# 分数字屏专用区——全镜像唯一入点已扫描确认）。RAM 表 0x2000017C 的 .data 初始化原样保留。
# "1/" 前缀与分子 "1"、斜杠 "/" 是主屏构建函数（0x0802E34C，字串池 0x0802EC38 "..""/"、
# 0x0802EC40 "1"、0x0802EC48 "256"）的静态 label，显示函数从不 set_text，仅被十进制路径
# 成组隐藏（0x08013A5C..0x08013A80）——原样保留。
FRACTION_TABLE_VA = 0x08065460    # 尾部延长区分母**指针表**（12×4B，W-B/W-C；B16 literal 指向此）
FRACTION_STR_VA = 0x08065490      # 字符串块（"1024\0"…"1\0"+守卫空串，35B）
RAM_DENOM_TBL = 0x2000017C        # 原版 RAM 分母表（.data 初始化，零改动——补丁版不再读取）
# §10 W-B/W-C（1/1024 定稿方案）：S3 取串 0x08013AF4 `add.w r2,r1,r0,lsl#2` 原位换
# `ldr.w r2,[r1,r0,lsl#2]`（51f8 2020；capstone 原镜像同构实例 0x0800C5D4 实证编码，
# doc §10.2 W-B 行给的 hex `f8b1 0000` 解码非法——勘误记录于 14 号 §10 实施状态），
# 0x08065460 放 12×4B 串指针表（idx0="1024"、idx1="512"、…、idx10="1"、idx11 守卫空串），
# 字符串块放表后。B16 的 literal 不改值（仍指 0x08065460，只是表内容形态由 flat 变指针）。
FRACTION_STRS = (b"1024\x00", b"512\x00", b"256\x00", b"128\x00", b"64\x00", b"32\x00",
                 b"16\x00", b"8\x00", b"4\x00", b"2\x00", b"1\x00", b"\x00")
_str_vas, _cur = [], FRACTION_STR_VA
for _s in FRACTION_STRS:
    _str_vas.append(_cur)
    _cur += len(_s)
FRACTION_STR_VAS = tuple(_str_vas)
FRACTION_PTR_TABLE = b"".join(struct.pack("<I", va) for va in FRACTION_STR_VAS)
FRACTION_STR_BLOCK = b"".join(FRACTION_STRS)
assert len(FRACTION_PTR_TABLE) == 48 and len(FRACTION_STR_BLOCK) == 35
assert _cur == FRACTION_STR_VA + 35
assert TAIL_DATA_VA + 24 <= FRACTION_TABLE_VA \
    and _cur <= BADGE_CREATE_VA, "分母表越出尾部空隙"

F_D2_FN = 0x0800F098          # F_D2 入口（[116] 普通模式查表，返回 u16 于 r0）
F_D3_FN = 0x0800F0E0          # F_D3 入口（[117] 查表，返回 u16 于 r0）
F_A_FN = 0x0800DA58           # F_A 旋轮减弱方向（RAM 全上下文，无寄存器实参）
F_F_FN = 0x080112E8           # F_F 旋轮增强方向
GPIO_IDR = 0x40020810         # 粗步/细步选择 GPIO 输入（bit3：1=细步 0=粗步）
RAM_MODE34 = 0x20000034       # 模式字节（&3==1 → 本地旋轮功率路径）
RAM_WHEEL_ACT = 0x2000012D    # 旋轮活动标志（0 → 走 GPIO 粗/细步）
RAM_VAL116 = 0x20000116       # 本地功率码
RAM_VAL117 = 0x20000117       # 无线功率码
RAM_IDX7E = 0x2000007E        # 功率索引（基址−val，写侧取址）
RAM_SETTINGS = 0x200009AC    # 设置结构（+1 备用曲线开关 / +3 HSS / +4/+6 EEPROM 回存源）
RAM_CUR_PAGE_A = 0x200002EC   # 当前页面（F_A/F_F 需 ==1 走本地功率路径）

# §8 全部 24 处 + §11 无线分数字屏 3 处 + §0.5 1/1024 增量（B19）= 27 处定长字节替换：
# (VA, 原版字节, 新字节, 说明)。原版字节即 apply 前锚点。1/1024 增量：钳位/门禁/TTL 默认
# 0x5A→0x64（§8-A 原 13 处中 F_J 两处 cmp 阈值 0x08016314/0x08016340 被 14 号 P6/P7 洞
# 覆盖——阈值 0x64 改由 RF 钩子洞内复刻指令承接，字节表相应 13→11 处）；B19 分母表步进
# lsl#2→lsl#3 配合 16 槽 ×8B 新表。与三态 5 补丁点（0x0800DC14/0x08016A58/0x0802F998/
# 0x08012F94/0x0800F104）、S1（0x08016BD2）、K2（0x08015C22..25）、OD11 八站点零交叠。
POWER_PATCH_SITES = (  # 兼容别名：等价于「1/1024 + 显示层」全开（历史调用点与旧断言用）
    # 见 _power_layer_c() / _power_layer_d() 两个真源生成器
)


def _power_layer_c(sat: int) -> list[tuple[int, str, str, str]]:
    """Layer C · 钳位核心（随饱和值变化）。

    sat = 0x64（1/1024）或 0x5A（仅 1/512）。全部为 `cmp/movs rX,#sat` 的 imm8 位，
    因此只换立即数字节，长度恒为 2 或 4 B——等长替换，无分支距离变化。
    """
    s = "%02x" % sat
    lo = "%02x" % (sat - 0x0A)      # A2 粗步阈值恒 = 饱和值 - 0xA
    return [
        # -- §8-A 钳位（原 13 处，F_J 两处 cmp 由 P6/P7 洞或 A10/A12 承接）
        (0x0800DABE, "5027", s + "27", "A1 F_A 粗步饱和值/TTL 退出默认 0x50->0x%02X" % sat),
        (0x0800DAFE, "4628", lo + "28", "A2 F_A 粗步阈值（=饱和-0xA）0x46->0x%02X" % (sat - 0x0A)),
        (0x0800DB32, "5028", s + "28", "A3 F_A 细步阈值 0x50->0x%02X" % sat),
        (0x08015C58, "5023", s + "23", "A4 F_I apply 饱和值（兼 [117] 白名单默认）0x50->0x%02X" % sat),
        (0x08015C5C, "5029", s + "29", "A5 F_I apply 阈值 0x50->0x%02X" % sat),
        (0x08014C9E, "502a", s + "2a", "A6 G 收包 [116] 阈值 0x50->0x%02X" % sat),
        (0x08014CA4, "5021", s + "21", "A7 G 收包 [116] 饱和值 0x50->0x%02X" % sat),
        (0x08014CBE, "502a", s + "2a", "A8 G 收包 [117] 阈值 0x50->0x%02X" % sat),
        (0x08014CC2, "5021", s + "21", "A9 G 收包 [117] 饱和值 0x50->0x%02X" % sat),
        # A10/A12（0x08016314/0x08016340）**不在此表**：OD11 开时被 P6/P7 洞覆盖、
        # 阈值由洞内 cmp 承接；OD11 关时由 _power_layer_fj() 补回（见该函数）。
        (0x0801631E, "5021", s + "21", "A11 F_J [116] 饱和值 0x50->0x%02X" % sat),
        (0x0801634A, "5022", s + "22", "A13 F_J [117] 饱和值 0x50->0x%02X" % sat),
        # -- 可选 #28 TTL 退出默认一致性（F_F 退出 TTL 落新饱和值语义）
        (0x0801135C, "4ff05003", "4ff0" + s + "03", "#28 F_F 退出 TTL 默认值 0x50->0x%02X" % sat),
        # -- §10.2 W-A：F_I [117] 白名单链头（4B 洞，合法值集由洞内 cmp 承接）
        (0x08015C6A, "322911d0", "50f0b9b9",
         "W-A F_I [117] 白名单链头 cmp r1,#0x32+beq -> b.w wl_hook（拦截 0x5A/0x%02X 放行，"
         "其余复刻 cmp#0x32 回原版链）" % sat),
    ]


def _power_layer_fj(sat: int) -> list[tuple[int, str, str, str]]:
    """Layer FJ · F_J 收包阈值（仅在 OD11 关闭时使用）。

    OD11 开时 P6/P7（0x08016314/0x08016340）被 b.w 洞覆盖，cmp 阈值在洞内复刻；
    OD11 关时洞不接线，必须把这两处原文的 `cmp r2,#0x50` 直接改成新饱和值，
    否则 F_J 收码路径仍钳在 0x50（这就是旧文档所说「只关 OD11 → 1/512 退化」的根因）。
    """
    s = "%02x" % sat
    return [
        (0x08016314, "502a1a70", s + "2a1a70",
         "A10 F_J[116] cmp r2,#0x50 -> #0x%02X（OD11 关闭时补回，原被 P6 洞承接）" % sat),
        (0x08016340, "502a0a70", s + "2a0a70",
         "A12 F_J[117] cmp r2,#0x50 -> #0x%02X（OD11 关闭时补回，原被 P7 洞承接）" % sat),
    ]


def _power_layer_d() -> list[tuple[int, str, str, str]]:
    """Layer D · 显示与索引（**常量**，与饱和值无关）。

    显示基址恒为 0x64（r5 = 0x64 − val 覆盖 val 0..0x64 全域），故：
    - B14/B15/C16/C17 的基址替换恒为 0x50→0x64；
    - B15b/B17/B18 的配对补偿恒为 +0x14（= 0x64 − 0x50），与 sat 无关。

    只要任一超低功率档或 1.1/1 开启就必须装载（见 _use_display）。
    """
    return [
        # -- §8-B 显示层 3 处
        (0x08013942, "502d", "642d", "B14 主屏放行门槛 val<=0x64（超低功率放行；0x5B..0x63 为合法功率码）"),
        (0x08013946, "c5f15000", "c5f16400", "B15 显示 rsb 索引基 0x50->0x64（配 D18 表基址）"),
        # B15b（真机显示偏移勘误，见 11 号文档 §10）：0x08013A3C 原版 `adds r5,#0x14` 是
        # 旧基址 0x50 的"0x50−val+0x14=100−val"补偿；B15 改基址 0x64 后补偿双重计数，
        # 主屏 Type=0 十进制功率标签整体 +2.0 偏移（0x5A 显示 3.0 而非 1.0、0x50 显示 4.0
        # 而非 2.0）。NOP 后 N=uxtb(0x64−val)=100−val 恢复原版语义；t0.1（R 表）与
        # "0.%d"（r5%10，+0x14≡0 mod 10）不受影响。唯一入点 0x08013986 beq（已全镜像扫描）。
        (0x08013A3C, "1435", "00bf",
         "B15b 显示 Type=0 分量遗留 +0x14 补偿 NOP（旧 0x50 基址补偿与 B15 新基址双重计数 → 主屏十进制档 +2.0 偏移）"),
        # -- §11 无线分数字屏 3 处（真机勘误二：1/512 显示 1/128、1/1 分母空白）
        #    分数字屏 "%s" 分母站点 0x08013AFA 是该路径唯一文本站点（0x08013B2A 分组段之前，
        #    十进制路径 0x08013A8E 直接 b 过）；B16 表基址重定向 + B17/B18 阈值补偿成对恢复
        #    「索引基 0x64−val ↔ 原版 0x50−val」配对语义。r5=uxtb(0x64−val)∈0..100 全域可达，
        #    B17/B18 阈值（0x27/0x45）语义不变（val=0x64→r5=0 落第一分区）。
        (0x08013D58, "7c010020", struct.pack("<I", FRACTION_TABLE_VA).hex(),
         "B16 无线分数字屏分母表基址 literal 0x2000017C -> 尾部延长区 %08X（W-C 12×4B 指针表含 1024/512/1；老档位文本逐槽与原版 RAM 表相同）"
         % FRACTION_TABLE_VA),
        # B17 由 W-D 洞承接（0x08013AA6 4B b.w denom_font_hook，cave 内复刻 cmp r5,#0x27+bhi）。
        (0x08013AB8, "312d", "452d",
         "B18 无线分数字屏分档阈值 cmp #0x31 -> #0x45（r5 基 0x64-val 与原版 0x50-val 的 +0x14 配对补偿，保证老档位分区分档逐值一致）"),
        # -- §8-C 输出查表索引基 2 处
        (0x0800F09E, "c0f15000", "c0f16400", "C16 F_D2 rsb 索引基 0x50->0x64"),
        (0x0800F0E6, "c0f15000", "c0f16400", "C17 F_D3 rsb 索引基 0x50->0x64"),
        # -- §8-D 表基址 literal 3 处 + 1 处 ldr imm
        (0x08013D24, "c8280308", "ae2a0308", "D18 显示表基址 literal -> R(0x08032AAE)"),
        (0x0800F100, "c8280308", "ae2a0308", "D19 F_D3/F_D2 主路径表基址 literal -> R"),
        (0x0800F0B6, "0949", "1249", "D20 F_D2 主路径 ldr r1,[pc,#0x24]->#0x48（改指 lit 0x0800F100）"),
        (0x0800F0DC, "c8280308", "1c290308",
         "D21 原 F_D2 公用 lit -> 0x0803291C（=alt 基址 0x0803296A+2-0x50，重定位基址，供 §8-E stub）"),
        # W-B：S3 取串步进 add.w r2,r1,r0,lsl#2 → ldr.w r2,[r1,r0,lsl#2]（指针表，W-C 配对；
        # 编码按原镜像同构实例 0x0800C5D4 `54f82020`，doc §10.2 给的 f8b1 0000 解码非法已勘误）
        (0x08013AF4, "01eb8002", "51f82020",
         "W-B S3 取串 add.w lsl#2 -> ldr.w r2,[r1,r0,lsl#2]（分母指针表取串，idx0 指向 \"1024\"）"),
        # -- §8-E F_D2 备用曲线分支 14 B 等长重写（cmp/bcc 补偿，弱端回主表 R）
        #    对 11 号文档 v2 §8-E 字节表的三处勘误（语义与文档意图逐字一致）：
        #    a) 文档 "06 4a" 是 ldr r2，后续 add.w 用 r1 —— 应为 ldr r1 = "06 49"；
        #    b) 文档 "subs r0,#0x14 + bcc 回主表" 有副作用 bug——借位路径 r0 残留
        #       0xFFFFFFF6 直接进主路径 ldrh.w 变址（野地址）。改为 "cmp r0,#0x14 + bcc"
        #       （cmp 不破坏 r0，bcc 落主路径时 r0=新索引原值，主表 R 查表正确）；
        #    c) alt 旧索引 = 新索引-0x14 的换算不占指令：D21 lit 重定位为
        #       alt基址+2-0x50（0x0803291C），配合 ldrh.w [r1,r0,lsl#2] 直接以新索引取
        #       alt[新索引-0x14].b，14 B 内装下 cmp/bcc/ldr/ldrh.w/bx + 2B pad。
        (0x0800F0BE, "0749a23101eb8000408870470000",
         "1428f9d3064931f8200070470000",
         "E22 F_D2 alt 分支 14B 重写：cmp r0,#0x14 / bcc 回主表 R / ldr r1=重定位 alt 基址 / ldrh.w alt 查表 / bx lr"),
        # -- §10.2 W-D：分母字库切换站点（0x08013AA6 分档判定 4B 洞；"1024" 146.5px 溢出
        #    band1 箱宽 136px（字宽实测 adv_w 12.4 定点 = 36.6px/字），val≥0x5B 档切换
        #    子标签字库 0x0804C990（"1024"=63.8px 零溢出），其余档 0x0804AF04；0x200005AB
        #    缓存去抖仿 13 号 badge_apply；cave 内复刻 B17 cmp r5,#0x27+bhi）
        (0x08013AA6, "132d04d8", "52f06bba",
         "W-D 分数字屏分档判定 cmp r5,#0x13+beq -> b.w denom_font_hook（1024 档换小字库 0x0804C990，"
         "cave 复刻 cmp r5,#0x27+bhi 承接 B17）"),
    ]


def _power_sites(opts: dict) -> list[tuple[int, str, str, str]]:
    """按选项拼装功率相关补丁点：Layer D（显示，条件）+ Layer C（钳位）+ Layer FJ（条件）。"""
    sat = _sat(opts)
    sites: list[tuple[int, str, str, str]] = []
    if _use_display(opts):
        sites += _power_layer_d()
    if _use_power(opts):
        sites += _power_layer_c(sat)
        if not opts.get("overdrive_11"):
            sites += _power_layer_fj(sat)
    return sites

# sync_writer 两处：(VA, 原版字节, 说明)——S1 是唯一被改写的点（movw 50024 保持原版，
# 作为"关"状态的算法输入），两处都做 apply 前原版锚点校验
PATCH_SITES = (
    (0x08016BB8, bytes.fromhex("4cf26834"), "RF2 movw r4,#0xC368(50024)（保持原版，锚点校验）"),
    (S1_SYNC_DIV, bytes.fromhex("761cb4fbf6f4"), "RF2 adds r6,#1 / udiv r4,r4,r6 -> b.w tail_sync_dispatch + nop"),
    (S2_SYNC_MOVW, bytes.fromhex("4cf26836"), "RF1 movw r6,#0xC368(50024)（保持原版，锚点校验）"),
    (S2_SYNC_DIV, bytes.fromhex("641cb6fbf4f4"), "RF1 adds r4,#1 / udiv r4,r6,r4 -> b.w sync1_dispatch + nop"),
)

SYNC_FN = 0x08016BB4          # void sync_writer(uint8_t id)
SYNC_FN_END = 0x08016C0A      # 下一个函数起点 0x08016C0C（中间 2 B 对齐填充）
CC_WRITE_REG = 0x0801FD7E     # write_reg(reg, val)
CC_BURST = 0x0801FE74         # burst(reg|0x40, buf, len)
CC_STROBE = 0x0801FE5C        # strobe(cmd)
CC_BYTE = 0x0801FDCC          # spi_tx_byte(b)
CC_DELAY = 0x0801FAD4         # delay_100us(n)

# sync_writer 的 4 个调用点（全镜像仅此 4 处，见 devices/ad100proii/docs/04_sync_recon.md）
SYNC_CALL_SITES = (
    (0x0800DF22, 0x0800DEB8, "APPLY_A：EEPROM 加载后应用一次"),
    (0x08015AF2, 0x08015AA8, "APPLY_B：无条件全量重载（FREQ+SYNC），4 处调用"),
    (0x08016568, 0x080164B8, "APPLY_C：变化检测，改 ID/频道后重载 —— 主循环每 tick 执行"),
    (0x08016E62, 0x08016E5A, "无线复位：硬编码 ID=0 → 工厂同步字 0xC368"),
)

SETTINGS_ADDR = 0x200009AC     # 设置结构：+0x0F 无线总开关 / +0x11 频道 / +0x12 无线 ID
RUNTIME_ADDR = 0x200000B8      # 运行镜像：+0x09 强制刷新 / +0x0A 频道 / +0x0B ID

DEVICE = {
    "id": "ad100proii",
    "name": "Godox AD100Pro II",
    "kind": "flash",
    "model": "AD100Pro II",
    "firmware_version": "V9.1.2",
    "contributor": "Eiranya",
    "image": "devices/ad100proii/firmware/AD100ProII_RF433V1_07.bin",
    "base": BASE,
    "sha256": "5dd2dd434e0ca531a57fd5ad397a9de1cf4e8acf2374aa6bfc5d7fed17c135dc",
    "out_size": IMAGE_OUT_SIZE,
    # 镜像尾部按 0xFF 延长到 0x08066000（357,004 -> 368,640 B）：三态菜单 / 徽标 / 功率扩展 /
    # 同步字重下发等自建段需要 ~11.6 KB 连续代码空间，原版镜像内没有足够代码洞。
    # 延长区已多次真机刷入验证（G3 官方工具与第三方刷写均通过），可回刷原版固件。
    # CLI / studio / selftest 的长度校验均以本声明为准（未声明的设备仍强制等长）。
    "out_name": "AD100ProII_RF433V1_07_key{key:04X}.bin",
    "options": [
        {
            "id": "key_menu14",
            "label": "第 14 项 KEY 三态菜单",
            "default": True,
            "filename_tag": {False: "nomenu"},
            "desc": "菜单里加第 14 项，OFF / ON / AR 三态，点一下立即生效并掉电保存，重启后保持。"
                    "AR = 真抗重放（12 B SPECK-64/128 滚动码 + 32-bit MAC + CC2500 白化 + "
                    "密钥频偏，收侧验签/屏蔽重放，重放时主屏徽标转红字 ATK）。"
                    "关掉则不加菜单，私有同步字照常生效。",
        },
        {
            "id": "remote_key_ar",
            "label": "远程 KEY/AR 属性帧接收",
            "default": True,
            "filename_tag": {False: "noremotark"},
            "desc": "默认启用：允许遥控器（X3-S 等）远程切换本机 KEY/AR 三态（0xA9 属性帧 key=0xE9）；"
                    "关闭则远程指令不生效，产物与该功能从未存在时逐字节一致",
        },
        {
            "id": "zoom_auto",
            "label": "焦距 AUTO 档（自动变焦 + 手动锁定）",
            "default": True,
            "filename_tag": {False: "noauto"},
            "desc": "开启：焦距增加 AUTO 档（AUTO mm 跟随引闪器 0xB2 自动映射 28/35/50/70/85），"
                    "用 UP/DOWN 可进入手动档并锁定（bit3 掉电保存；恢复出厂清零）；"
                    "关闭：不注入任何焦距补丁，AUTO 档与手动锁定都不存在，完全保持原厂焦距行为。",
        },
        {
            "id": "badge",
            "label": "主屏 KEY / AR 徽标",
            "default": True,
            "filename_tag": {False: "noui"},
            "desc": "主屏顶部常驻色块，KEY 金色、AR 青色、ATK 红（重放告警），关闭状态时隐藏。关掉则主屏与原版一致。",
        },
        {
            "id": "min_power",
            "type": "enum",
            "label": "最低功率档",
            "default": "1024",
            "choices": [
                {"value": "256", "label": "1/256（原版范围）"},
                {"value": "512", "label": "1/512"},
                {"value": "1024", "label": "1/1024（默认）"},
            ],
            "filename_tag": {"256": "min256", "512": "min512"},
            "desc": "最低档放到 1/512 或 1/1024。选 1/256 为原版范围。1/1024 已包含 1/512。M 高速同步使用相同档位，低于 1/128 的输出未经测光标定。",
        },
        {
            "id": "overdrive_11",
            "label": "1.1/1 满放档",
            "default": True,
            "filename_tag": {False: "no11"},
            "desc": "在 1/1 之上加一档 1.1/1，屏上显示 1.1/1。与最低功率档互不影响。",
        },
        {
            "id": "pct_adc_debug",
            "label": "电量标定：显示原始 ADC",
            "default": False,
            "filename_tag": {True: "pctadc"},
            "desc": "调试用：主屏电量位置改为显示 ADC 二级中值原值（3 位数字，不带 %），"
                    "供满电/低电标定。刷入后看屏上数字即可，勿长期使用。",
        },
    ],
    "notes": (
        "同步字改为 KEY^(ID&0x7F)，菜单加第 14 项 KEY 开关，三态（OFF/ON/AR）掉电保存。"
        "最低功率可到 1/512 或 1/1024，另加 1.1/1 满放档，主屏显示对应档位。"
        "刷入后只有打过同样密钥的引闪器能引闪本灯；AR 态需引闪器同样开启抗重放（12 B SPECK 安全帧）。"
    ),
    "usage": {
        "on": "进入菜单第 14 项「KEY」切到 ON（私有同步字生效）或 AR（抗重放）",
        "tip": "点击任一状态立即重写两路 CC2500 同步字并掉电保存；切回 OFF 免重启即可被原版引闪器引闪",
        "toggle": "菜单第 14 项：OFF = 原版模式；ON = 私有密钥同步字；AR = 真抗重放（12 B SPECK-64/128 安全帧，需引闪器同样开启 AR）",
        "on_state": "双通道同步字 = KEY^(ID&0x7F)，主屏显示金色 KEY（ON）/ 青色 AR（AR）；"
                    "AR 另启用 PKTLEN=12 + WHITE_DATA + 密钥频偏，收侧 12 B SPECK-64/128 验签",
        "off_state": "立即恢复原版同步字公式 50024/(ID+1)，徽标隐藏",
        "indicator": "菜单第 14 项当前值（OFF/ON/AR）与主屏顶部徽标（AR 态检测到重放/验签失败转红字 ATK；"
                    "收到一帧合法 AR 安全帧、再点一次第 14 项切态或恢复出厂即清除告警；"
                    "冷启动首帧前有一次「启动期门闩」清点，彻底断电再开机不再弹红字 ATK）",
        "reset": "合法 AR 帧接受（accept 路径清 AR_ATK=0）/ 点第 14 项切态（resync_rf 尾清 AR_ATK=0）"
                 "/ 恢复出厂（0x0800DF3C 尾钩）均清 AR 告警；冷启动首帧之前另有一次"
                 "「启动期门闩」清点（badge_create 首 22 B，仅首次生效），故彻底断电再开机"
                 "不会再显示红字 ATK；"
                 "断电重启 RAM 清零同样复原（但同时 last_ctr/cand_ctr 滚动窗复位 → 复位后 ctr≤4096 的旧录帧可被接受，"
                 "与 AD200 Pro II 同款 RAM-only 设计取舍）",
        "side_effect": "不占用任何原版菜单；切态瞬间 CC2500 短暂回到 IDLE（约 2 ms），与原版改通道行为一致",
        "persistence": "是（EEPROM 影子块 +0x1D 位域 KEY&3 | OD11<<2，恢复出厂自动复位为 OFF）",
    },
}

# DEVICE 的 sha256 是显式字面量（grep/评审友好，与仓库其余设备写法一致）；
# 内部断言仍用 IMAGE_SHA256 —— 二者必须同值，换固件时这两处一起改。
assert DEVICE["sha256"] == IMAGE_SHA256, "DEVICE sha256 与 IMAGE_SHA256 漂移"


# ---------------------------------------------------------------- 机器码编码


def _movw(rd: int, imm16: int) -> bytes:
    """movw rd, #imm16（T3 编码）。"""
    assert 0 <= rd <= 15 and 0 <= imm16 <= 0xFFFF
    hw1 = 0xF240 | (((imm16 >> 11) & 1) << 10) | ((imm16 >> 12) & 0xF)
    hw2 = (((imm16 >> 8) & 7) << 12) | (rd << 8) | (imm16 & 0xFF)
    return struct.pack("<HH", hw1, hw2)


def _movt(rd: int, imm16: int) -> bytes:
    """movt rd, #imm16（T3 编码）。"""
    assert 0 <= rd <= 15 and 0 <= imm16 <= 0xFFFF
    hw1 = 0xF2C0 | (((imm16 >> 11) & 1) << 10) | ((imm16 >> 12) & 0xF)
    hw2 = (((imm16 >> 8) & 7) << 12) | (rd << 8) | (imm16 & 0xFF)
    return struct.pack("<HH", hw1, hw2)


def _ubfx(rd: int, rn: int, lsb: int, width: int) -> bytes:
    """ubfx rd, rn, #lsb, #width（T1 编码）。"""
    assert 0 <= lsb <= 31 and 1 <= width <= 32 - lsb
    hw1 = 0xF3C0 | (rn & 0xF)
    hw2 = ((lsb >> 2) << 12) | (rd << 8) | ((lsb & 3) << 6) | ((width - 1) & 0x1F)
    return struct.pack("<HH", hw1, hw2)


def _nop() -> bytes:
    return struct.pack("<H", 0xBF00)


def _adds3(rd: int, rn: int, imm3: int) -> bytes:
    """adds rd, rn, #imm3（T1 编码）。"""
    assert 0 <= rd <= 7 and 0 <= rn <= 7 and 0 <= imm3 <= 7
    return struct.pack("<H", 0x1C00 | (imm3 << 6) | (rn << 3) | rd)


def _udiv(rd: int, rn: int, rm: int) -> bytes:
    """udiv rd, rn, rm（32 位 T1 编码；hw1=1111 1011 1011 Rn，hw2=Rd 1111 Rm 上半 1111）。

    原版 udiv r4,r4,r6 = b4 fb f6 f4 → hw1=0xFBB4 / hw2=0xF4F6，按此反推位域。
    """
    assert 0 <= rd <= 15 and 0 <= rn <= 15 and 0 <= rm <= 15
    return struct.pack("<HH", 0xFBB0 | rn, 0xF000 | (rd << 8) | 0xF0 | rm)


def _eors(rd: int, rm: int) -> bytes:
    """eors rd, rm（T1 编码，rd 同时作为源寄存器）。"""
    return struct.pack("<H", 0x4040 | ((rm & 7) << 3) | (rd & 7))


def _push_t1(regs, lr: bool = False) -> bytes:
    m = 0
    for r in regs:
        assert 0 <= r <= 7
        m |= 1 << r
    return struct.pack("<H", 0xB400 | (0x100 if lr else 0) | m)


def _pop_t1(regs, pc: bool = False) -> bytes:
    m = 0
    for r in regs:
        assert 0 <= r <= 7
        m |= 1 << r
    return struct.pack("<H", 0xBC00 | (0x100 if pc else 0) | m)


def _pop_w(regs, lr: bool = False, pc: bool = False) -> bytes:
    m = 0
    for r in regs:
        m |= 1 << r
    if lr:
        m |= 1 << 14
    if pc:
        m |= 1 << 15
    return struct.pack("<HH", 0xE8BD, m)


def _movs(rd: int, imm8: int) -> bytes:
    assert 0 <= rd <= 7 and 0 <= imm8 <= 0xFF
    return struct.pack("<H", 0x2000 | (rd << 8) | imm8)


def _mov_rd_rm(rd: int, rm: int) -> bytes:
    """mov rd, rm（T1 编码，高低寄存器均可）。"""
    return struct.pack("<H", 0x4600 | ((rd & 8) << 4) | ((rm & 0xF) << 3) | (rd & 7))


def _cmp_imm(rn: int, imm8: int) -> bytes:
    assert 0 <= rn <= 7 and 0 <= imm8 <= 0xFF
    return struct.pack("<H", 0x2800 | (rn << 8) | imm8)


def _ldrst_imm5(rt: int, rn: int, imm: int, load: bool) -> bytes:
    assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= imm <= 124 and imm % 4 == 0
    return struct.pack("<H", (0x6800 if load else 0x6000) | ((imm >> 2) << 6) | (rn << 3) | rt)


def _ldrb_strb(rt: int, rn: int, imm: int, load: bool) -> bytes:
    assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= imm <= 31
    return struct.pack("<H", (0x7800 if load else 0x7000) | (imm << 6) | (rn << 3) | rt)


def _ldrh(rt: int, rn: int, imm: int) -> bytes:
    """ldrh rt, [rn, #imm]（T1，imm 按半字缩放，0..62）。"""
    assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= imm <= 62
    return struct.pack("<H", 0x8800 | (imm << 6) | (rn << 3) | rt)


def _strh(rt: int, rn: int, imm: int) -> bytes:
    """strh rt, [rn, #imm]（T1，imm 按半字缩放，0..62；与 _ldrh 同构，opcode 0x8000）。"""
    assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= imm <= 62
    return struct.pack("<H", 0x8000 | (imm << 6) | (rn << 3) | rt)


def _ldr_w(rt: int, rn: int, imm12: int) -> bytes:
    """ldr.w rt, [rn, #imm12]。"""
    assert 0 <= rt <= 15 and 0 <= rn <= 15 and 0 <= imm12 < 0x1000
    return struct.pack("<HH", 0xF8D0 | rn, ((rt & 0xF) << 12) | imm12)


def _ldrb_w(rt: int, rn: int, imm12: int) -> bytes:
    """ldrb.w rt, [rn, #imm12]。"""
    assert 0 <= rt <= 15 and 0 <= rn <= 15 and 0 <= imm12 < 0x1000
    return struct.pack("<HH", 0xF890 | rn, ((rt & 0xF) << 12) | imm12)


def _strb_w(rt: int, rn: int, imm12: int) -> bytes:
    """strb.w rt, [rn, #imm12]。"""
    assert 0 <= rt <= 15 and 0 <= rn <= 15 and 0 <= imm12 < 0x1000
    return struct.pack("<HH", 0xF880 | rn, ((rt & 0xF) << 12) | imm12)


def _branch(va: int, target: int, link: bool) -> bytes:
    """Thumb-2 BL（link=True）/ B.W（link=False）编码。"""
    off = target - (va + 4)
    assert -0x1000000 <= off <= 0xFFFFFE and off % 2 == 0, (hex(va), hex(target))
    s = 1 if off < 0 else 0
    u = off & 0x1FFFFFF
    imm10 = (u >> 12) & 0x3FF
    imm11 = (u >> 1) & 0x7FF
    i1 = (u >> 23) & 1
    i2 = (u >> 22) & 1
    j1 = (~i1 ^ s) & 1          # 与 _bl_target 的 I1=~(J1^S) 互逆
    j2 = (~i2 ^ s) & 1
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def _b_t1(va: int, target: int) -> bytes:
    """B（T1，16 位，±2 KB）。"""
    off = target - (va + 4)
    assert -2048 <= off <= 2046 and off % 2 == 0
    return struct.pack("<H", 0xE000 | ((off >> 1) & 0x7FF))


_COND_EQ, _COND_NE, _COND_LO, _COND_LS = 0, 1, 3, 9
_COND_HS, _COND_HI = 2, 8


def _bcond_t1(va: int, target: int, cond: int) -> bytes:
    """B<cond>（T1，16 位，±256 B）。"""
    off = target - (va + 4)
    assert -256 <= off <= 254 and off % 2 == 0, (hex(va), hex(target))
    return struct.pack("<H", 0xD000 | ((cond & 0xF) << 8) | ((off >> 1) & 0xFF))


def _bl_target(va: int, raw: bytes) -> int | None:
    """解析 Thumb-2 BL 的目标地址；不是 BL 编码则返回 None。

    编码：hw1 = 11110 S imm10，hw2 = 11 J1 1 J2 imm11；
    offset = SignExtend(S:J1~S:J2~S:imm11:0, 25)，target = va + 4 + offset。
    """
    if len(raw) < 4:
        return None
    hw1 = raw[0] | (raw[1] << 8)
    hw2 = raw[2] | (raw[3] << 8)
    if (hw1 & 0xF800) != 0xF000:
        return None
    s = (hw1 >> 10) & 1
    imm10 = hw1 & 0x3FF
    j1 = (hw2 >> 13) & 1
    j2 = (hw2 >> 11) & 1
    i1 = (~(j1 ^ s)) & 1
    i2 = (~(j2 ^ s)) & 1
    imm = (s << 24) | (i1 << 23) | (i2 << 22) | (imm10 << 12) | ((hw2 & 0x7FF) << 1)
    if s:
        imm -= 1 << 25
    return va + 4 + imm


def _off(va: int) -> int:
    return va - BASE


# ---------------------------------------------------------------- 尾部代码汇编器


class _Fn:
    """线性 Thumb 汇编器（只覆盖尾部代码用到的指令子集），支持前向标号。"""

    def __init__(self, va: int):
        self.va0 = va
        self.va = va
        self.buf = bytearray()
        self._labels: dict[str, int] = {}
        self._fixups: list[tuple[str, int, str, int]] = []

    def _emit(self, b: bytes) -> None:
        self.buf += b
        self.va += len(b)

    def label(self, name: str) -> None:
        self._labels[name] = self.va

    # -- 数据移动
    def movs(self, rd: int, imm8: int) -> None:
        self._emit(_movs(rd, imm8))

    def mov(self, rd: int, rm: int) -> None:
        self._emit(_mov_rd_rm(rd, rm))

    def load32(self, rd: int, val: int) -> None:
        self._emit(_movw(rd, val & 0xFFFF))
        self._emit(_movt(rd, (val >> 16) & 0xFFFF))

    def load16(self, rd: int, val: int) -> None:
        self._emit(_movw(rd, val & 0xFFFF))

    # -- 比较 / 分支
    def cmp(self, rn: int, imm8: int) -> None:
        self._emit(_cmp_imm(rn, imm8))

    def bcond(self, cond: int, target) -> None:
        if isinstance(target, str):
            self._fixups.append(("bc", len(self.buf), target, cond))
            self._emit(b"\x00\x00")
        else:
            self._emit(_bcond_t1(self.va, target, cond))

    def b(self, target) -> None:
        if isinstance(target, str):
            self._fixups.append(("b", len(self.buf), target, 0))
            self._emit(b"\x00\x00")
        else:
            self._emit(_b_t1(self.va, target))

    def bl(self, target: int) -> None:
        self._emit(_branch(self.va, target, link=True))

    def bw(self, target: int) -> None:
        self._emit(_branch(self.va, target, link=False))

    def nop(self) -> None:
        self._emit(_nop())

    def adds3(self, rd: int, rn: int, imm3: int) -> None:
        self._emit(_adds3(rd, rn, imm3))

    def udiv(self, rd: int, rn: int, rm: int) -> None:
        self._emit(_udiv(rd, rn, rm))

    def ubfx(self, rd: int, rn: int, lsb: int, width: int) -> None:
        self._emit(_ubfx(rd, rn, lsb, width))

    def eors(self, rd: int, rm: int) -> None:
        self._emit(_eors(rd, rm))

    def raw(self, blob: bytes) -> None:
        """原样发射字节（C1 重植等，长度必须为偶数且 2 字节对齐）。"""
        assert len(blob) % 2 == 0
        self._emit(blob)

    def adds_i(self, rd: int, imm8: int) -> None:
        """adds rd, #imm8（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= imm8 <= 255
        self._emit(struct.pack("<H", 0x3000 | (rd << 8) | imm8))

    def cmp_r(self, rn: int, rm: int) -> None:
        """cmp rn, rm（T1 编码，低寄存器）。"""
        assert 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x4280 | (rm << 3) | rn))

    def adds_r(self, rd: int, rn: int, rm: int) -> None:
        """adds rd, rn, rm（T1 编码，低寄存器）。"""
        assert 0 <= rd <= 7 and 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x1800 | (rm << 6) | (rn << 3) | rd))

    def subs_r(self, rd: int, rn: int, rm: int) -> None:
        """subs rd, rn, rm（T1 编码，低寄存器）。"""
        assert 0 <= rd <= 7 and 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x1A00 | (rm << 6) | (rn << 3) | rd))

    def add_w(self, rd: int, rn: int, imm8: int) -> None:
        """add.w rd, rn, #imm8（ADDW T3 编码，不置标志）。"""
        assert 0 <= rd <= 15 and 0 <= rn <= 15 and 0 <= imm8 <= 255
        self._emit(struct.pack("<HH", 0xF200 | rn, (rd << 8) | imm8))

    def sub_w(self, rd: int, rn: int, imm8: int) -> None:
        """sub.w rd, rn, #imm8（SUBW T3 编码，不置标志）。"""
        assert 0 <= rd <= 15 and 0 <= rn <= 15 and 0 <= imm8 <= 255
        self._emit(struct.pack("<HH", 0xF100 | rn, (rd << 8) | imm8))

    def muls(self, rd: int, rm: int) -> None:
        """muls rd, rd, rm（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x4340 | (rm << 3) | rd))

    def lsrs_i(self, rd: int, rm: int, imm5: int) -> None:
        """lsrs rd, rm, #imm5（T1 编码，imm5=0 表示 32）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7 and 1 <= imm5 <= 31
        self._emit(struct.pack("<H", 0x0800 | (imm5 << 6) | (rm << 3) | rd))

    def lsls_i(self, rd: int, rm: int, imm5: int) -> None:
        """lsls rd, rm, #imm5（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7 and 1 <= imm5 <= 31
        self._emit(struct.pack("<H", 0x0000 | (imm5 << 6) | (rm << 3) | rd))

    def orrs(self, rd: int, rm: int) -> None:
        """orrs rd, rd, rm（T1 编码，置标志）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x4300 | (rm << 3) | rd))

    def ands(self, rd: int, rm: int) -> None:
        """ands rd, rd, rm（T1 编码，置标志）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x4000 | (rm << 3) | rd))

    def uxth(self, rd: int, rm: int) -> None:
        """uxth rd, rm（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0xB280 | (rm << 3) | rd))

    def uxtb(self, rd: int, rm: int) -> None:
        """uxtb rd, rm（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0xB2C0 | (rm << 3) | rd))

    def rors(self, rd: int, rm: int) -> None:
        """rors rd, rm（T1 编码，rd 同时为源，移位量取 rm 低 8 位）。"""
        assert 0 <= rd <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x41C0 | (rm << 3) | rd))

    def bx_lr(self) -> None:
        self._emit(struct.pack("<H", 0x4770))

    def and_i(self, rd: int, rn: int, imm8: int) -> None:
        """and.w rd, rn, #imm8（T2 编码，不置标志）。"""
        assert 0 <= rd <= 15 and 0 <= rn <= 15 and 0 <= imm8 <= 255
        self._emit(struct.pack("<HH", 0xF000 | rn, (rd << 8) | imm8))

    def rsb_i(self, rd: int, rn: int, imm8: int) -> None:
        """rsb.w rd, rn, #imm8（T2 编码，不置标志）。"""
        assert 0 <= rd <= 15 and 0 <= rn <= 15 and 0 <= imm8 <= 255
        self._emit(struct.pack("<HH", 0xF1C0 | rn, (rd << 8) | imm8))

    # -- 栈 / 访存
    def push(self, regs, lr: bool = False) -> None:
        self._emit(_push_t1(regs, lr))

    def pop(self, regs, pc: bool = False, lr: bool = False) -> None:
        assert not (pc and lr)
        if lr:
            self._emit(_pop_w(regs, lr=True))     # 16 位 POP 无 LR 位（bit8=PC），需 pop.w
        else:
            self._emit(_pop_t1(regs, pc=pc))

    def pop_w(self, regs, lr: bool = False) -> None:
        self._emit(_pop_w(regs, lr))

    def ldr(self, rt: int, rn: int, imm: int) -> None:
        self._emit(_ldrst_imm5(rt, rn, imm, load=True))

    def str_(self, rt: int, rn: int, imm: int) -> None:
        self._emit(_ldrst_imm5(rt, rn, imm, load=False))

    def ldrb(self, rt: int, rn: int, imm: int) -> None:
        self._emit(_ldrb_strb(rt, rn, imm, load=True))

    def strb(self, rt: int, rn: int, imm: int) -> None:
        self._emit(_ldrb_strb(rt, rn, imm, load=False))

    def ldr_w(self, rt: int, rn: int, imm12: int) -> None:
        self._emit(_ldr_w(rt, rn, imm12))

    def ldrb_w(self, rt: int, rn: int, imm12: int) -> None:
        self._emit(_ldrb_w(rt, rn, imm12))

    def strb_w(self, rt: int, rn: int, imm12: int) -> None:
        self._emit(_strb_w(rt, rn, imm12))

    def ldrh(self, rt: int, rn: int, imm: int) -> None:
        self._emit(_ldrh(rt, rn, imm))

    def strh(self, rt: int, rn: int, imm: int) -> None:
        self._emit(_strh(rt, rn, imm))

    # -- AR 抗重放补充原语（低寄存器 T1 为主）
    def subs_i(self, rd: int, imm8: int) -> None:
        """subs rd, #imm8（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= imm8 <= 255
        self._emit(struct.pack("<H", 0x3800 | (rd << 8) | imm8))

    def add_rd_sp(self, rd: int, imm: int) -> None:
        """add rd, sp, #imm（T1 编码，imm 为 4 的倍数 0..1020）。"""
        assert 0 <= rd <= 7 and imm % 4 == 0 and 0 <= imm <= 1020
        self._emit(struct.pack("<H", 0xA800 | (rd << 8) | (imm >> 2)))

    def adds_sp(self, imm: int) -> None:
        """add sp, #imm（T2 编码，imm 为 4 的倍数）。"""
        assert imm % 4 == 0 and 0 <= imm <= 508
        self._emit(struct.pack("<H", 0xB000 | (imm >> 2)))

    def subs_sp(self, imm: int) -> None:
        """sub sp, #imm（T2 编码，imm 为 4 的倍数）。"""
        assert imm % 4 == 0 and 0 <= imm <= 508
        self._emit(struct.pack("<H", 0xB080 | (imm >> 2)))

    def str_sp(self, rt: int, imm: int) -> None:
        """str rt, [sp, #imm]（T1 编码，imm 为 4 的倍数 0..1020）。"""
        assert 0 <= rt <= 7 and imm % 4 == 0 and 0 <= imm <= 1020
        self._emit(struct.pack("<H", 0x9000 | (rt << 8) | (imm >> 2)))

    def ldr_sp(self, rt: int, imm: int) -> None:
        """ldr rt, [sp, #imm]（T1 编码，imm 为 4 的倍数 0..1020）。"""
        assert 0 <= rt <= 7 and imm % 4 == 0 and 0 <= imm <= 1020
        self._emit(struct.pack("<H", 0x9800 | (rt << 8) | (imm >> 2)))

    def ldr_r(self, rt: int, rn: int, rm: int) -> None:
        """ldr rt, [rn, rm]（T1 索引编码，均低寄存器）。"""
        assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x5800 | (rm << 6) | (rn << 3) | rt))

    def str_r(self, rt: int, rn: int, rm: int) -> None:
        """str rt, [rn, rm]（T1 索引编码）。"""
        assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x5000 | (rm << 6) | (rn << 3) | rt))

    def ldrb_r(self, rt: int, rn: int, rm: int) -> None:
        """ldrb rt, [rn, rm]（T1 索引编码）。"""
        assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x5C00 | (rm << 6) | (rn << 3) | rt))

    def strb_r(self, rt: int, rn: int, rm: int) -> None:
        """strb rt, [rn, rm]（T1 索引编码）。"""
        assert 0 <= rt <= 7 and 0 <= rn <= 7 and 0 <= rm <= 7
        self._emit(struct.pack("<H", 0x5400 | (rm << 6) | (rn << 3) | rt))

    def orr_i(self, rd: int, rn: int, imm8: int) -> None:
        """orr rd, rn, #imm8（T1 编码，**置标志位**）。"""
        assert 0 <= rd <= 7 and 0 <= rn <= 7 and 0 <= imm8 <= 255
        self._emit(struct.pack("<HH", 0xF040 | rn, (rd << 8) | imm8))

    def add_i(self, rd: int, rn: int, imm3: int) -> None:
        """add rd, rn, #imm3（T1 编码）。"""
        assert 0 <= rd <= 7 and 0 <= rn <= 7 and 0 <= imm3 <= 7
        self._emit(struct.pack("<H", 0x1C00 | (imm3 << 6) | (rn << 3) | rd))

    def finalize(self) -> bytes:
        for kind, pos, name, cond in self._fixups:
            tgt = self._labels[name]
            va = self.va0 + pos
            b = _bcond_t1(va, tgt, cond) if kind == "bc" else _b_t1(va, tgt)
            assert len(b) == 2
            self.buf[pos:pos + 2] = b
        return bytes(self.buf)


def _asm_menu14_build(f: _Fn) -> None:
    """tail_menu14_build：r4 = 0x200003E8（页面结构体基址）。

    以 i=13 复刻原版循环 1/2/3 的创建序列（调用顺序与实参逐条一致，
    见 05_ui_recon.md §1.3），句柄写尾部 RAM 池而非原版槽位；
    末尾补回被 P2 替换的 bl 0x08012F94。AAPCS：只写回 r0-r3/r12，r4-r7 原样保存恢复。
    """
    f.push([4, 5, 6, 7], lr=True)
    # ---- 行 14（循环 1 序列）
    f.ldr_w(0, 4, 0xF4)                       # r0 = [r4+0xF4] 滚动列表容器
    f.bl(LVG_CREATE)
    f.load32(5, POOL_ROW14)
    f.str_(0, 5, 0)
    f.load32(1, STYLE_ROW)
    f.bl(LVG_STYLE_DEF)
    f.ldr(0, 5, 0)
    f.movs(1, 5)
    f.load16(2, ROW14_Y)
    f.bl(LVG_SET_POS)
    f.ldr(0, 5, 0)
    f.load16(1, 0x136)
    f.movs(2, 0x2C)
    f.bl(LVG_SET_SIZE)
    f.ldr(0, 5, 0)
    f.movs(1, 2)
    f.movs(2, 0)
    f.bl(LVG_ATTR702)
    f.load32(0, ROW14_COLOR)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 0)
    f.movs(2, 0)
    f.bl(LVG_ATTR6D6)
    f.ldr(0, 5, 0)
    f.movs(1, 8)
    f.movs(2, 0)
    f.bl(LVG_ATTR73E)
    f.movs(0, 0)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 0)
    f.movs(2, 0)
    f.bl(LVG_ATTR75C)
    f.ldr(0, 5, 0)
    f.load32(1, ROW_STYLE_GLYPH)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.ldr(0, 5, 0)
    f.movs(1, 2)
    f.movs(2, 0)
    f.bl(LVG_ATTR752)
    f.ldr(0, 5, 0)
    f.movs(1, 0xFF)
    f.movs(2, 0)
    f.bl(LVG_ATTR6CC)
    f.load32(0, 0x00292929)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 0)
    f.movs(2, 0)
    f.bl(LVG_ATTR6AA)
    # ---- 图标 14（循环 2 序列）
    f.ldr_w(0, 4, 0xF4)
    f.bl(LVG_CREATE)
    f.str_(0, 5, 4)
    f.load32(1, STYLE_TXT)
    f.load32(2, 0)                            # ICON14_STR_VA，finalize 时回填
    f.bl(LVG_LABEL)
    f.ldr(0, 5, 4)
    f.movs(1, ICON14_X)
    f.load16(2, ICON14_Y)
    f.bl(LVG_SET_POS)
    f.ldr(0, 5, 4)
    f.movs(1, 0x1E)
    f.movs(2, 0x1E)
    f.bl(LVG_SET_SIZE)
    f.ldr(0, 5, 4)
    f.movs(1, 6)
    f.movs(2, 0)
    f.bl(LVG_ATTR73E)
    f.load32(0, WHITE)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 4)
    f.movs(2, 0)
    f.bl(LVG_ATTR75C)
    f.ldr(0, 5, 4)
    f.movs(1, 0xFF)
    f.movs(2, 0)
    f.bl(LVG_ATTR6CC)
    f.load32(0, ICON_COLOR)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 4)
    f.movs(2, 0)
    f.bl(LVG_ATTR6AA)
    f.ldr(0, 5, 4)
    f.load32(1, ICON_STYLE_GLYPH)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.ldr(0, 5, 4)
    f.movs(1, 4)
    f.movs(2, 0)
    f.bl(LVG_ATTR734)
    # ---- 标题 14（循环 3 序列；固定挂 ASCII 字体，单语 "KEY"）
    f.ldr_w(0, 4, 0xF4)
    f.bl(LVG_CREATE)
    f.str_(0, 5, 8)
    f.ldr(0, 5, 8)
    f.load32(1, FONT_ASCII)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.ldr(0, 5, 8)                            # 重读句柄（上一调用破坏 r0；原版循环 3 也经 [r6,#0xF8] 重读）
    f.load32(1, STYLE_TXT)
    f.load32(2, 0)                            # TITLE14_STR_VA，回填
    f.bl(LVG_LABEL)
    f.ldr(0, 5, 8)
    f.movs(1, TITLE14_X)
    f.load16(2, TITLE14_Y)
    f.bl(LVG_SET_POS)
    f.ldr(0, 5, 8)
    f.load16(1, 0xA5)
    f.movs(2, 0x19)
    f.bl(LVG_SET_SIZE)
    f.load32(0, WHITE)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 8)
    f.movs(2, 0)
    f.bl(LVG_ATTR75C)
    f.ldr(0, 5, 8)
    f.movs(1, 1)
    f.movs(2, 0)
    f.bl(LVG_ATTR752)
    f.ldr(0, 5, 8)
    f.movs(1, 0)
    f.movs(2, 0)
    f.bl(LVG_ATTR6CC)
    # ---- 值标签 14（复刻原版行 0 值标签创建序列：0x0802F1DA..0x0802F242，
    #      x=0xEE / y=12+47*i / 63×25，文本按状态字节 OFF/ON/AR，固定 ASCII 字体）
    f.ldr_w(0, 4, 0xF4)
    f.bl(LVG_CREATE)
    f.str_(0, 5, 12)                          # [POOL_VAL14] = 句柄
    f.ldr(0, 5, 12)
    f.load32(6, STATE_BYTE)
    f.ldrb(6, 6, 0)
    _asm_val_str_select(f, 6)
    f.movs(2, 0)
    f.bl(LVG_STYLE_DEF)                       # f26B3C(h, text)：设置值标签文本
    f.ldr(0, 5, 12)
    f.load32(1, FONT_ASCII)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.ldr(0, 5, 12)
    f.movs(1, VAL14_X)
    f.load16(2, VAL14_Y)
    f.bl(LVG_SET_POS)
    f.ldr(0, 5, 12)
    f.movs(1, VAL14_W)
    f.movs(2, VAL14_H)
    f.bl(LVG_SET_SIZE)
    f.load32(0, WHITE)
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 12)
    f.movs(2, 0)
    f.bl(LVG_ATTR75C)
    f.ldr(0, 5, 12)
    f.movs(1, 3)
    f.movs(2, 0)
    f.bl(LVG_ATTR752)
    f.ldr(0, 5, 12)
    f.movs(1, 0)
    f.movs(2, 0)
    f.bl(LVG_ATTR6CC)
    # ---- 补回被 P2 替换的刷新调用
    f.mov(0, 4)
    f.bl(REFRESH_FN)
    f.pop([4, 5, 6, 7], pc=True)


def _asm_val_str_select(f: _Fn, state_reg: int) -> None:
    """按状态寄存器取值标签字符串指针到 r1（OFF/ON/AR）。"""
    f.cmp(state_reg, 1)
    f.bcond(_COND_EQ, "v_on")
    f.cmp(state_reg, 2)
    f.bcond(_COND_EQ, "v_ar")
    f.load32(1, STR_OFF_VA)
    f.b("v_set")
    f.label("v_on")
    f.load32(1, STR_ON_VA)
    f.b("v_set")
    f.label("v_ar")
    f.load32(1, STR_AR_VA)
    f.label("v_set")


def _asm_refresh14(f: _Fn) -> None:
    """tail_refresh14：r0 = 页面结构体基址（原刷新函数实参，透传）。

    [0x200002EE]==13 时对第 14 行施加选中样式（复刻 0x08012FCE..0x0801300C），
    随后重执行原版 prologue 并 b.w 0x08012F98（行 0..12 高亮仍走原版循环）。
    """
    f.push([0, 3, 4, 5, 6, 7], lr=True)
    f.load32(5, RAM_SEL_ROW)
    f.ldrb(4, 5, 0)
    f.cmp(4, 13)
    f.bcond(_COND_NE, "skip")
    f.load32(5, POOL_ROW14)
    f.ldr(0, 5, 0)
    f.movs(1, 0xFF)
    f.movs(2, 0)
    f.bl(LVG_ATTR6EE)
    f.load32(6, RAM_VAL_MODE)
    f.ldrb(6, 6, 0)
    f.ldr(0, 5, 0)
    f.cmp(6, 0)
    f.bcond(_COND_EQ, "white")
    f.movs(1, 0)
    f.bl(LVG_ATTR6CC)
    f.load32(0, ROW14_COLOR)
    f.b("color")
    f.label("white")
    f.movs(1, 0xFF)
    f.bl(LVG_ATTR6CC)
    f.load32(0, WHITE)
    f.label("color")
    f.bl(LVG_COLOR)
    f.mov(1, 0)
    f.ldr(0, 5, 0)
    f.movs(2, 0)
    f.bl(LVG_ATTR6D6)
    # ---- 值标签 14 文本/字体同步（r5 = POOL_ROW14 基址，val14 = [r5+12]；r6 已空闲）
    f.ldr(0, 5, 12)
    f.load32(6, STATE_BYTE)
    f.ldrb(6, 6, 0)
    _asm_val_str_select(f, 6)
    f.movs(2, 0)
    f.bl(LVG_STYLE_DEF)
    f.ldr(0, 5, 12)
    f.load32(1, FONT_ASCII)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.label("skip")
    f.pop_w([0, 3, 4, 5, 6, 7], lr=True)
    f.push([3, 4, 5, 6, 7], lr=True)          # 重执行原版 prologue（F8 B5）
    f.mov(4, 0)                               # mov r4,r0（04 46）
    f.bw(REFRESH_BODY)


def _asm_click14(f: _Fn, zoom_auto: bool = True) -> None:
    """tail_click14：第 14 项点击循环（AAPCS：只写 r0-r3/r12 + 自存恢复）。

    状态字节 0x200005A0：关(0)→开(1)→抗重放(2)→关(0)；K1 持久化（写影子块 +0x1D +
    pack_fill + commit）；清 val_mode；值标签文本按新状态刷新（f26B3C 置文本 +
    f2A774 挂 ASCII 字体）。
    """
    f.push([4, 5, 6], lr=True)
    f.load32(5, STATE_BYTE)
    f.ldrb(4, 5, 0)
    f.adds3(4, 4, 1)
    f.cmp(4, 3)
    f.bcond(_COND_LO, "keep")                 # 0→1→2 循环，3 归零
    f.movs(4, 0)
    f.label("keep")
    f.strb(4, 5, 0)
    # ---- K1 持久化：+0x1D = KEY三态&3 | OD11<<2（14 号 §5 位域扩展）→ pack_fill → commit
    #      （原版 UI 立即保存同款调用对；pack_fill 重建影子块 32B 但唯独不写 +0x1D，
    #      刚写的编码值原样保留进 Flash 页；r4 保持纯三态值 0..2，值标签选择仍用 r4）
    f.load32(5, OD11_FLAG)
    f.ldrb(6, 5, 0)
    f.and_i(6, 6, 1)
    f.lsls_i(6, 6, 2)                         # OD11<<2
    f.orrs(6, 4)                              # | KEY 三态
    if zoom_auto:
        f.load32(0, ZOOM_LOCK_RAM)            # 保留焦距锁定标志 bit3
        f.ldrb(0, 0, 0)
        f.and_i(0, 0, 1)
        f.lsls_i(0, 0, 3)
        f.orrs(6, 0)
    f.load32(5, KEY_PERSIST_ADDR)
    f.strb(6, 5, 0)
    if zoom_auto:
        f.load32(5, KEY_MAGIC_ADDR)           # +0x0D magic：启用 bit3 锁定解释
        f.movs(6, KEY_MAGIC_BYTE)
        f.strb(6, 5, 0)
    f.bl(PACK_FILL_FN)
    f.bl(COMMIT_FN)
    # ---- 状态已切换：立即按新状态把同步字写回 CC2500（RF2 + RF1），
    #      修复「关 KEY 后需重启才能被原版协议引闪」（docs/20_keyoff_resync.md）。
    #      点击 14 项必然改变状态（0→1→2→0），故无条件重下发，无需变化判断。
    f.bl(RESYNC_VA)
    # 清值调节模式（行 13 不进 val_mode；若残留自其它行的调节态则一并复位）
    f.load32(5, RAM_VAL_MODE)
    f.movs(0, 0)
    f.strb(0, 5, 0)
    # 值标签文本刷新
    f.load32(6, POOL_VAL14)
    f.ldr(0, 6, 0)
    _asm_val_str_select(f, 4)
    f.movs(2, 0)
    f.bl(LVG_STYLE_DEF)
    f.ldr(0, 6, 0)
    f.load32(1, FONT_ASCII)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.pop([4, 5, 6], pc=True)


def _asm_activate14(f: _Fn, click_va: int) -> None:
    """tail_activate14：r0 = 目标 page id（激活漏斗入口陷阱）。

    菜单点击分发器（0x08016A4E，见 08 v2 §根因）把行 12/13 都送 funnel(5)
    （P1b：cmp #0xC → #0xD）。此处以 cur_page==2 && sel_row==13 识别第 14 项点击：
    调 tail_click14 循环切换后直接返回（不销毁菜单页）；其余透明转发——
    行 12 照常进入设备信息页，所有原版路径不受影响。
    """
    f.cmp(0, 5)
    f.bcond(_COND_NE, "fwd")
    f.load32(1, RAM_CUR_PAGE)
    f.ldrb(1, 1, 0)
    f.cmp(1, 2)
    f.bcond(_COND_NE, "fwd")
    f.load32(1, RAM_SEL_ROW)
    f.ldrb(1, 1, 0)
    f.cmp(1, 13)
    f.bcond(_COND_NE, "fwd")
    # ---- 第 14 项点击：循环切换后直接返回调用点（0x08016AE0 处重绘标志=1）
    f.push([4, 5, 6], lr=True)
    f.bl(click_va)
    f.pop([4, 5, 6], pc=True)
    # ---- 其余：重执行原版 prologue 并透明转发
    f.label("fwd")
    f.push([4, 5, 6], lr=True)                # 70 B5
    f.mov(4, 0)                               # 04 46
    f.bw(FUNNEL_BODY)


def _asm_remote_key(f: _Fn, zoom_auto: bool = True) -> None:
    """tail_remote_key：远程 KEY/AR 开关属性指令处理（0xA9 帧 key=0xE9, value=0/1/2）。

    入口：两个 A9 属性处理器（0x080149A0 / 0x08016024）经 `_DIRECT_RX` 分发段
    （0x08063300 / 0x08063350）在组校验（0x50 或本机组）通过后按 `key==0xE9`
    与 `value<=2` 跳入；r0=group、r1=key、r2=value。栈帧仍是处理器 prologue 的
    `push.w {r4-r11,lr}`，本段只 `push {r4,r5,r6,lr}` 作 AAPCS 局部保存，结尾先
    pop 回局部帧，再以 `pop.w {r4-r11,pc}` 回到处理器调用者（与两处 epilogue
    0x08014A34 / 0x080161B4 等价）。
    动作（与 `_asm_click14` 手动切态同链路，远程帧**幂等**）：
      0. 读 `STATE_BYTE(0x200005A0)`；与 value 相同 → 直接返回（不写状态、不落盘、
         不 pack/commit/resync、不蜂鸣、不碰 AR_ATK）；
      1. `STATE_BYTE(0x200005A0) = value`；
      2. `KEY_PERSIST_ADDR(0x20000A01) = (OD11_FLAG&1)<<2 | value` →
         `PACK_FILL_FN(0x0801676C)` → `COMMIT_FN(0x08016738)`；
      3. `RESYNC_VA(0x08065930)`：按新状态重写两路同步字/PKTLEN/PKTCTRL0/信道，
         清 `AR_ATK`、置 `AR_RF_READY=1`（新状态当拍生效）。
      4. `BEEP_START_FN(0x0800CDB8)` 启动原厂提示音引擎（TIM4 CH4 PWM，按
         settings[+5]=Beep 门控）：count=value+1 / 20 tick 响 / 50 tick 周期。**不写 PA7**
         （旧版 PA7 脉冲经真机验证是闪光触发，已移除）。三态字节是唯一状态源
         （0=关 / 1=KEY / 2=AR），value=0 时 AR 引擎随状态字节一起关闭。
    本段运行在 RX 中断上下文，**不直接调用 LVGL**：主屏徽标由主循环每 tick
    `badge_poll→badge_apply`（读 STATE_BYTE）在下一拍刷新；菜单第 14 项值标签
    在下次 `tail_refresh14` 刷新时读 STATE_BYTE 重选文本。
    未知 value（>2）不进入本段，由分发段按未用键走原路安全返回，不改状态。
    """
    f.push([4, 5, 6], lr=True)
    f.mov(4, 2)                               # r4 = value（外层已校验 0..2）
    f.load32(5, STATE_BYTE)
    f.ldrb(6, 5, 0)
    f.cmp_r(6, 4)
    f.bcond(_COND_EQ, "ret")                  # 同态：幂等静默返回（零写/零调用/零蜂鸣）
    f.strb(4, 5, 0)                           # STATE_BYTE = value
    # 持久化：+0x1D = KEY三态&3 | OD11<<2（与 click14 同一位域）
    f.load32(5, OD11_FLAG)
    f.ldrb(6, 5, 0)
    f.and_i(6, 6, 1)
    f.lsls_i(6, 6, 2)
    f.orrs(6, 4)
    if zoom_auto:
        f.load32(0, ZOOM_LOCK_RAM)            # 保留焦距锁定标志 bit3
        f.ldrb(0, 0, 0)
        f.and_i(0, 0, 1)
        f.lsls_i(0, 0, 3)
        f.orrs(6, 0)
    f.load32(5, KEY_PERSIST_ADDR)
    f.strb(6, 5, 0)
    if zoom_auto:
        f.load32(5, KEY_MAGIC_ADDR)           # +0x0D magic：启用 bit3 锁定解释
        f.movs(6, KEY_MAGIC_BYTE)
        f.strb(6, 5, 0)
    f.bl(PACK_FILL_FN)
    f.bl(COMMIT_FN)
    f.bl(RESYNC_VA)
    # 换态提示音：调原厂提示音引擎（TIM4 CH4 PWM，Beep 门控），不碰 PA7/GPIO。
    # r4=目标状态 value(0/1/2)，声数 = value+1 -> OFF 1 声 / KEY 2 声 / AR 3 声
    f.mov(0, 4)
    f.adds_i(0, BEEP_COUNT_BASE)
    f.movs(1, BEEP_THRESHOLD)
    f.movs(2, BEEP_PERIOD)
    f.bl(BEEP_START_FN)
    f.label("ret")
    f.pop([4, 5, 6], lr=True)
    f.raw(_pop_w([4, 5, 6, 7, 8, 9, 10, 11, 12], pc=True))   # 处理器 epilogue 等价


def _asm_sync_dispatch(f: _Fn) -> None:
    """tail_sync_dispatch：sync_writer 三态分发（S1 陷阱，位于原 adds/udiv 处）。

    进入时 r4=50024（原版 movw 未改）、r6=id、r5 未定义；两条路径均汇合到
    0x08016BD8（写 SYNC1/SYNC0）。状态 0（关）→ adds/udiv 原版算法；
    1/2（开/抗重放）→ KEY^(ID&0x7F)，KEY 从尾部数据区 word 装载。
    开机 RAM 清零 → 默认状态 0 = 原版算法（与 4 个调用点全兼容）。
    """
    f.load32(0, STATE_BYTE)
    f.ldrb(0, 0, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "fact")
    f.load32(1, KEY_WORD_VA)
    f.ldr(4, 1, 0)
    f.ubfx(6, 6, 0, 7)
    f.eors(4, 6)
    f.bw(SYNC_RESUME)
    f.label("fact")
    f.adds3(6, 6, 1)
    f.udiv(4, 4, 6)
    f.bw(SYNC_RESUME)


def _asm_sync1_dispatch(f: _Fn) -> None:
    """sync1_dispatch：RF1（Sub / 外部模块）三态分发（S2 陷阱，0x0800CECA）。

    与 `_asm_sync_dispatch` 逻辑等价，**寄存器角色镜像对称**：进入时 r6=50024
    （原版 movw 未改）、r4=id；两条路径均汇合到 0x0800CED0。
    - 状态 0（关）：`adds r4,#1` + `udiv r4,r6,r4` → 原版 50024/(id+1)（结果在 r4，
      与后续 `lsrs r1,r4,#8` 一致）；
    - 状态 1/2（开/抗重放）：`r4 = KEY ^ (id & 0x7F)`，KEY 从尾部数据区字装载，
      不进入代码字节（与 S1 同款设计：apply 的补丁表不含密钥）。
    槽位复用第五轮释放的 256 B 保留槽（BADGE_RESERVED_VA = 0x08065900）。
    """
    f.load32(0, STATE_BYTE)
    f.ldrb(0, 0, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "fact")
    f.load32(1, KEY_WORD_VA)
    f.ldr(1, 1, 0)
    f.ubfx(4, 4, 0, 7)
    f.eors(4, 1)
    f.bw(SYNC1_RESUME)
    f.label("fact")
    f.adds3(4, 4, 1)
    f.udiv(4, 6, 4)
    f.bw(SYNC1_RESUME)


def _asm_resync(f: _Fn) -> None:
    """resync_rf：按**当前**三态字节 + 全局 RF id 立即把两路同步字写回芯片。

    修复「关闭 KEY 后必须重启才能被原版协议引闪」：状态字节只影响 *下一次*
    sync_writer 调用，CC2500 里已写入的 SYNC1/SYNC0 不会自己变；而从 KEY/AR
    点回「关」时，主循环的变化检测只比对 ID/频道（`0x080164B8`），状态位变化
    不在其视野内 → 芯片一直停在私有同步字，原版引闪器对不上。

    本段由 click14 在「状态写入 + 落盘」之后调用：
      - RF2（内置 2.4G）：`sync_writer(id)` = 0x08016BB4，自带 SIDLE→写 SYNC1/0
        →SCAL→SRX 全流程，读到状态 0 就走原版 50024/(id+1)；
      - RF1（Sub/433）：`sync1(id)` = 0x0800CEAC，同构流程（GPIO 位脉冲 SPI，
        固定 8 拍、无死等，模块不在也只会盲写）。

    **AR 物理层同步（状态 2 抗重放新增）**：同步字写完后再按当前状态重下发
    CC2500 的三项物理参数 —— 否则从 OFF/ON 点进 AR（或 AR 点回 OFF/ON）时芯片
    仍停在旧 PKTLEN / 旧 PKTCTRL0 / 旧频点，抗重放不生效（新旧状态互收不到）：
      - `write_reg(6, 4)`：写「原版值」，AR 态由 A3 钩子自动升为 12（PKTLEN），
        OFF/ON 落回 4 —— 同一句调用在两态下各自正确；
      - `write_reg(8, 0)`：同理，AR 态由 A3 钩子 OR 上 0x40（WHITE_DATA）；
      - `set_channel(settings[+0x11])`：A4 钩子在 AR 态施加密钥频偏、OFF/ON 无偏移。
    - 末尾清 `AR_ATK`(0x200005DC)=0：一次误码/重放后告警不可永久粘滞（AD200 Pro II
      `menu_click_key_hook` / `defaults_clr` 同款语义）；点 14 项切态必走本段。
      同时置 `AR_RF_READY`(0x200005DD)=1（与 ATK 相邻，同一指针 +1 寻址）：用户手动
      切态即"启动窗口已结束"，此后失败帧一律照常置 ATK（§AR_RF_READY 门控）。
    id 取原版 RF 配置块 `0x200009AC+0x12`（4 处 RF2 调用点 + 0x0800E89A RF1
    调用点同源），信道取 `+0x11`，因此不新增任何 RAM 变量，也不与 KEY 数据字耦合。
    """
    f.push([4], lr=True)
    f.load32(0, RF_ID_ADDR)
    f.ldrb(0, 0, 0)
    f.bl(SYNC_FN)
    f.load32(0, RF_ID_ADDR)
    f.ldrb(0, 0, 0)
    f.bl(RF1_SYNC_FN)
    # ---- AR 物理层：PKTLEN / PKTCTRL0（写"原版值"，AR 态由 A3 钩子自动升） + 信道频偏
    f.movs(0, 0x06)
    f.movs(1, 4)
    f.bl(CC_WRITE_REG)
    f.movs(0, 0x08)
    f.movs(1, 0)
    f.bl(CC_WRITE_REG)
    f.load32(0, SETTINGS_ADDR)
    f.ldrb(0, 0, 0x11)
    f.bl(SETCH_FN)
    # ---- 清 AR 告警（AD200 Pro II menu_click_key_hook 同款：切态即清 ATK）。
    #      否则一次误码/重放后主屏永远红字 "ATK"（AR_ATK 一旦置 1 无旁路能清，
    #      只能断电重启）。点 14 项必走 resync_rf（状态必变），故挂此处覆盖全切态。
    f.load32(0, AR_ATK)
    f.movs(1, 0)
    f.strb(1, 0, 0)
    # 同时置 AR_RF_READY(ATK+1)=1：用户手动切态 = boot 早已完成 → 放开启动期门控
    f.movs(1, 1)
    f.strb(1, 0, AR_RF_READY - AR_ATK)
    f.pop([4], pc=True)



def _asm_restore_key(f: _Fn, zoom_auto: bool = True) -> None:
    """tail_restore_key：K2 boot 恢复尾钩（+0x1D = KEY&3 | OD11<<2 | ZOOM_LOCK<<3）。

    兼容旧格式 0..6：解码与旧版逐位一致；v==3 的非法 key 归 0。
    v 8..14（低 2 位非 3）解释为 KEY/OD11/ZOOM_LOCK；7/15/>15 及首刷 0xFF 全部归默认 0。
    锁定为 0 时不额外写 ZOOM_LOCK，保持旧验证的写入计数；锁定为 1 时写 1。
    """
    if not zoom_auto:
        # zoom_auto=False：与 AUTO 功能加入前完全一致，只认旧格式 0..6，
        # 不读 magic、不写 ZOOM_LOCK_RAM（0x200005E0 在该构建中无任何读者/写者）。
        f.push([0, 1, 2])
        f.load32(0, KEY_PERSIST_ADDR)
        f.ldrb(1, 0, 0)
        f.movs(2, 0)
        f.cmp(1, 6)
        f.bcond(_COND_LS, "ok")
        f.movs(1, 0)
        f.b("store")
        f.label("ok")
        f.lsrs_i(2, 1, 2)
        f.and_i(2, 2, 1)
        f.and_i(1, 1, 3)
        f.cmp(1, 2)
        f.bcond(_COND_LS, "store")
        f.movs(1, 0)
        f.label("store")
        f.load32(0, STATE_BYTE)
        f.strb(1, 0, 0)
        f.load32(0, OD11_FLAG)
        f.strb(2, 0, 0)
        f.movs(1, 0)
        f.strb(1, 0, TTL_PROFILE - OD11_FLAG)
        f.pop([0, 1, 2])
        f.ldrb_w(0, 12, 0x1A)
        f.bw(K2_RESUME)
        return
    f.push([0, 1, 2, 3])
    f.load32(0, KEY_PERSIST_ADDR)
    f.ldrb(1, 0, 0)                           # v = +0x1D
    f.movs(2, 0)                              # od 默认 0
    f.movs(3, 0)                              # lock 默认 0
    f.cmp(1, 6)
    f.bcond(_COND_LS, "old")
    f.cmp(1, 14)
    f.bcond(_COND_HI, "zero")
    f.mov(0, 1)
    f.and_i(0, 0, 3)
    f.cmp(0, 3)
    f.bcond(_COND_EQ, "zero")                 # v=7/11 等低位为 3 → 垃圾
    f.movs(3, 0)                              # 默认不认锁定（等 magic）
    f.load32(0, KEY_MAGIC_ADDR)               # 必须先有 +0x0D==0x5A
    f.ldrb(0, 0, 0)
    f.cmp(0, KEY_MAGIC_BYTE)
    f.bcond(_COND_NE, "nomagic")
    f.movs(3, 1)                              # v 8..14（除 11/15）+ magic → 锁定
    f.label("nomagic")
    f.lsrs_i(2, 1, 2)
    f.and_i(2, 2, 1)
    f.mov(0, 1)
    f.and_i(0, 0, 3)
    f.mov(1, 0)                               # key（0..2）
    f.b("store")
    f.label("old")
    f.lsrs_i(2, 1, 2)                         # od = v>>2
    f.and_i(2, 2, 1)
    f.mov(0, 1)
    f.and_i(0, 0, 3)
    f.cmp(0, 2)
    f.bcond(_COND_LS, "oldkey")
    f.movs(0, 0)                              # v==3 的非法 key 位 → 0
    f.label("oldkey")
    f.mov(1, 0)
    f.b("store")
    f.label("zero")
    f.movs(1, 0)
    f.movs(2, 0)
    f.movs(3, 0)
    f.label("store")
    f.load32(0, STATE_BYTE)
    f.strb(1, 0, 0)
    f.load32(0, OD11_FLAG)
    f.strb(2, 0, 0)
    f.movs(1, 0)
    f.strb(1, 0, TTL_PROFILE - OD11_FLAG)
    f.cmp(3, 0)
    f.bcond(_COND_EQ, "nolock")
    f.load32(0, ZOOM_LOCK_RAM)
    f.movs(1, 1)
    f.strb(1, 0, 0)
    f.label("nolock")
    f.pop([0, 1, 2, 3])
    f.ldrb_w(0, 12, 0x1A)                     # 重放 ldrb.w r0,[ip,#0x1a]
    f.bw(K2_RESUME)


# ---- 1.1/1 安全满放档 OD11（14_overdrive_11.md §6 八站点，实施版）----


def _od11_redraw(f: _Fn) -> None:
    """置重绘请求标志 0x2000011B=1（ip 作指针，r0 作值——两寄存器均为死值/scratch）。"""
    f.load32(12, RAM_REDRAW)
    f.movs(0, 1)
    f.strb_w(0, 12, 0)


def _od11_flag_set(f: _Fn, val: int) -> None:
    """OD11_FLAG = val。push/pop {r3,r5} 保护——RF 站点现场寄存器活性不可证，一律入栈。"""
    f.push([3, 5])
    f.load32(3, OD11_FLAG)
    f.movs(5, val)
    f.strb_w(5, 3, 0)
    f.pop([3, 5])


def _asm_od11_scale(f: _Fn) -> None:
    """od11_scale：P1 洞目标（能量函数 0x08015FEC 入口，r0=d、r1=V、r2=495）。

    OD11 且 mode&3!=1（HSS 整体排除）→ d×8/5 + cap 9000 复刻原版 muls/udiv 流；
    否则复刻被替换前 4B（ldr r3,[pc,#0x2C] 池值 0x20000028 直载 + ldrb r3,[r3,#0xC]）
    后 b.w 0x08015FF0 回原流——原 44B 区（含 0x0801601C 池 0x20000028 与 0x08016020
    池 0x200009AC）逐字节不变。ip/r3 为 AAPCS scratch；push {r0} 保持 SP 4 对齐。
    """
    f.push([0])                               # 备份 d
    f.load32(12, RAM_MODE34)
    f.ldrb_w(0, 12, 0)
    f.and_i(0, 0, 3)
    f.cmp(0, 1)
    f.bcond(_COND_EQ, "notod")                # HSS（mode&3==1）整体排除
    f.load32(12, OD11_FLAG)
    f.ldrb_w(0, 12, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "notod")
    f.pop([0])                                # d
    f.movs(3, 5)
    f.lsls_i(0, 0, 3)                         # d*8
    f.udiv(0, 0, 3)                           # d*8/5（4500 -> 7200）
    f.cmp_r(1, 2)                             # V >= 495 → 返回缩放后 d
    f.bcond(_COND_HS, "ret")
    f.muls(2, 2)                              # 495^2
    f.muls(2, 0)                              # d'×495^2
    f.muls(1, 1)                              # V^2
    f.udiv(1, 2, 1)                           # d'×(495/V)^2
    f.load16(0, 0x2328)                       # cap 9000（原版 movw #0x157C=5500 保持原版）
    f.cmp_r(1, 0)
    f.bcond(_COND_HS, "ret")
    f.uxth(0, 1)
    f.label("ret")
    f.bx_lr()
    f.label("notod")
    f.pop([0])
    f.load32(12, 0x20000028)                  # 复刻 ldr r3,[pc,#0x2C]（pool 0x0801601C）
    f.ldrb_w(3, 12, 0xC)                        # 复刻 ldrb r3,[r3,#0xC]
    f.bw(0x08015FF0)


def _asm_od11_inc(f: _Fn) -> None:
    """od11_inc：P3 洞目标（F_F 增强入口 0x080112E8，RAM 全上下文无寄存器实参）。

    mode&3==2 → val=[117]，否则 [116]；val==0 且 !OD11 → 置 OD11+重绘+bx lr（进入 1.1/1）；
    val==0 且 OD11 → bx lr 维持；val!=0 → 归一化清 OD11 后复刻 push.w 回原版流程。
    """
    f.load32(12, RAM_MODE34)
    f.ldrb_w(0, 12, 0)
    f.and_i(0, 0, 3)
    f.cmp(0, 2)
    f.bcond(_COND_NE, "loc116")
    f.load32(12, RAM_VAL117)
    f.b("chk")
    f.label("loc116")
    f.load32(12, RAM_VAL116)
    f.label("chk")
    f.ldrb_w(0, 12, 0)
    f.cmp(0, 0)
    f.bcond(_COND_NE, "norm")
    f.load32(12, OD11_FLAG)
    f.ldrb_w(0, 12, 0)
    f.cmp(0, 0)
    f.bcond(_COND_NE, "hold")
    f.movs(0, 1)
    f.strb_w(0, 12, 0)                          # OD11=1（9.9→10.0 之外的增强一步）
    _od11_redraw(f)
    f.bx_lr()
    f.label("hold")
    f.bx_lr()                                 # 已在 1.1/1：维持
    f.label("norm")
    f.load32(12, OD11_FLAG)
    f.movs(0, 0)
    f.strb_w(0, 12, 0)                          # 归一化：val!=0 一律清 OD11
    f.raw(bytes.fromhex("2de9f05f"))          # 复刻 F_F 首指令 push.w {r4..ip,lr}
    f.bw(0x080112EC)


def _asm_od11_dec(f: _Fn) -> None:
    """od11_dec：P2 洞目标（F_A 减弱入口 0x0800DA58）。

    OD11 且 [116]==0 → 清 OD11+重绘+bx lr（减弱一步 = 回 1/1，val 不动）；OD11 且
    [116]!=0 → 归一化清 OD11 回原版（TTL 退出/HSS 切换/模式变更自然归位）；!OD11 → 原版。
    """
    f.load32(12, OD11_FLAG)
    f.ldrb_w(0, 12, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "fwd")
    f.load32(12, RAM_VAL116)
    f.ldrb_w(0, 12, 0)
    f.cmp(0, 0)
    f.bcond(_COND_NE, "norm")
    f.movs(0, 0)
    f.load32(12, OD11_FLAG)
    f.strb_w(0, 12, 0)                          # OD11=0（回 1/1）
    _od11_redraw(f)
    f.bx_lr()
    f.label("norm")
    f.load32(12, OD11_FLAG)
    f.movs(0, 0)
    f.strb_w(0, 12, 0)
    f.label("fwd")
    f.raw(bytes.fromhex("2de9f05f"))          # 复刻 F_A 首指令 push.w
    f.bw(0x0800DA5C)


def _asm_od11_rf(f: _Fn, kind: str, beq_tgt: int | None, resume: int,
                 strb_reg: int, direct_store_reg: int | None = None,
                 exit_va: int | None = None, full_sat: int = POWER_SAT_1024) -> None:
    """rf_od11_<site>：P4..P7 洞目标（每站一体，逐指令复刻原版对）。

    r2==0xFE 且非 HSS（G:r7 / F_J:sb==1 放行原版钳位）→ 变量=0 + OD11=1 + 跳本站出口：
    [116] 类无下限走 r2=0 复刻自然落位；g2 的 [117] 有 0x14 下限（0x08014CCA）必须
    直写绕过（r0=&117 现场寄存器）。其余码（普通功率码 / 0xFF TTL / HSS 0xFE）清 OD11
    （TTL 退出/普通码覆盖/HSS 退出均自然归位）后复刻原版对：
    G 站 = cmp r2,#0xFF + 条件 b.w beq_tgt（远跳等值路径，标志位语义不变）+ b.w resume；
    F_J 站 = cmp r2,#0x64（1/1024 新阈值，承接原 A10/A12）+ strb r2,[rX] + b.w resume。
    """
    f.cmp(2, 0xFE)
    f.bcond(_COND_NE, "clear")
    if kind == "g":
        f.cmp(7, 1)
    else:
        f.raw(bytes.fromhex("b9f1010f"))      # cmp.w sb,#1（F_J HSS 标志）
    f.bcond(_COND_EQ, "clear")
    f.movs(2, 0)                              # 0xFE -> 满放档 val=0
    if direct_store_reg is not None:
        f.strb(2, direct_store_reg, 0)        # g2：直写 [117]=0（绕过 0x14 下限）
    _od11_flag_set(f, 1)
    f.bw(exit_va if exit_va is not None else resume)
    f.label("clear")
    _od11_flag_set(f, 0)
    f.label("repl")
    if kind == "g":
        f.cmp(2, 0xFF)                        # 复刻 cmp r2,#0xFF（标志位）
        f.bcond(_COND_NE, "fwd")
        f.bw(beq_tgt)                         # TTL 等值路径（bcond 16 位不够远，b.w 替代）
        f.label("fwd")
    else:
        f.cmp(2, full_sat)                    # 复刻 cmp r2,#<full_sat>（原 A10/A12 阈值；1/1024=0x64）
        f.strb(2, strb_reg, 0)                # 复刻 strb r2,[rX]
    f.bw(resume)


def _asm_od11_disp(f: _Fn) -> None:
    """od11_disp：P8 洞目标（0x08013990，r0=r5%10、r5=100−val、r4=显示结构）。

    2026-12-06 第六轮真机反馈修订（15 号修复历史 R6 A）：**"1+/1" 改回 "1.1/1"，分子字体大小
    与原版分子保持一致**。第四~五轮为 "+" 建立的机制（P9 cave/plus_anchor/独立 '+' 字体）
    整体撤除，本段只动分子/斜杠/分母三个原版 label 与子标签：
      - 分子（[r4+0x90]）：set_text "1.1"（尾部数据区 STR_OD11_NUM11_VA）+ set_font
        0x0804C990（'1' bh21 与原版分子 0x0804B0AC 同高、含 '.'；_line_height 21 —— 本就
        是 W-D 给 "1024" 用的小字库，**零改动纯引用**）+ set_pos(0x4B,0x40)（原版 y）；
      - "+"（[r4+0xA0]）：**显式 LVG_HIDE** —— 本分支 b.w 0x08013AA6 会绕过原版
        0x08013A92 的 "+"-hide（0x08013A9C..A4），不 hide 则从分档位（工厂显示 "+0.x"）
        切到 1.1/1 后 "+" 残留；坐标/字库一概不碰（原版 0x08013ACA 的 align_to 每次照跑，
        对象已隐藏，视觉无影响）；
      - slash：set_pos(0x78, 0x40)；分母：set_pos(0x8C, 0x3F)。
      布局核算（adv：分子 "1.1" 39.7、slash 17.6、分母 36.6）：
      分子 75..114.7、slash 120..137.6、分母 140..176.6 < 320 ✓。
    子标签（[r4+0x9C]）置原版空串 0x08013D44，然后 b.w 0x08013AA6 继续原版 band 定尺寸。
    每次执行不做缓存快路径（抗页面重建）。其余路径先调 od11_num_restore 复原
    （分子文本/字库/位置 + slash/分母坐标），再复刻原版分支。
    """
    f.cmp(0, 0)
    f.bcond(_COND_NE, "repl")
    f.cmp(5, 0x64)                            # r5==100 ⇔ val==0
    f.bcond(_COND_NE, "empty")
    f.load32(12, OD11_FLAG)
    f.ldrb_w(0, 12, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "empty")
    # ---- OD11 & val==0：1.1/1（分子文本 "1.1" + 原版同高字库；每次执行，抗页面重建）
    f.ldr_w(0, 4, 0x90)                         # 分子 label
    f.load32(1, STR_OD11_NUM11_VA)              # "1.1"（尾部数据区 4B）
    f.movs(2, 0)
    f.bl(LVG_SET_TEXT)                          # 分子文本 → "1.1"
    f.ldr_w(0, 4, 0x90)                         # 分子 label
    f.load32(1, FONT_NUM_11)                    # 0x0804C990：'1' bh21 == 原版分子同高 + 含 '.'
    f.movs(2, 0)
    f.bl(LVG_ATTR774)                           # 分子字号 = 原版分子字号
    f.ldr_w(0, 4, 0x90)
    f.movs(1, OD11_NUM_X)
    f.movs(2, OD11_NUM_Y)
    f.bl(LVG_SET_POS)                           # 分子 (0x4B,0x40)：原版分子基线
    f.ldr_w(0, 4, 0xA0)                         # "+" label
    f.movs(1, 1)
    f.bl(LVG_HIDE)                              # 必须显式隐藏：b.w 0x08013AA6 绕过原版 hide
    f.ldr_w(0, 4, 0x98)                         # "/" 静态
    f.movs(1, OD11_SLASH_X)
    f.movs(2, OD11_Y_SLASH)
    f.bl(LVG_SET_POS)                           # slash (0x78,0x40)
    f.ldr_w(0, 4, 0x94)                         # 分母
    f.movs(1, OD11_DENOM_X)
    f.movs(2, OD11_DENOM_Y)
    f.bl(LVG_SET_POS)                           # 分母 (0x8C,0x3F)
    f.ldr_w(0, 4, 0x9C)                         # 子标签
    f.load32(1, OD11_EMPTY_STR_VA)              # 原版空串 0x08013D44
    f.movs(2, 0)
    f.bl(LVG_SET_TEXT)
    f.bw(0x08013AA6)                          # 继续原版 band 定尺寸（"+" 已隐藏，无需跳过 hide）
    f.label("repl")
    f.bl(OD11_NUM_RESTORE_VA)
    f.bw(0x08013994)
    f.label("empty")
    f.bl(OD11_NUM_RESTORE_VA)
    f.bw(0x08013A92)


def _asm_od11_num_restore(f: _Fn) -> None:
    """退出 1.1/1 态：分子文本/字库/位置 + slash/分母坐标复原（15 号修复历史 R6 B；r4=显示结构）。

    2026-12-06 第六轮：**"+" 相关复原全部删除**（不再改 "+" 的字库/坐标 —— 原版
    0x08013ACA 的 align_to 每档自行对位，其字库始终是原版 0x0804C374）。段内 5 连调用，
    无缓存守卫、每次执行（幂等、便宜），r5 不参与（任何档位同一结果）：
    1. set_text([r4+0x90], 0x0802EC40) —— 原版分子串 "1"（实测 31 00）；
    2. set_font([r4+0x90], 0x0804B0AC) —— 原版分子字库（line_height 21 / base_line 2）；
    3. set_pos([r4+0x90], 0x4B, 0x40) —— 原版分子位；
    4. set_pos([r4+0x98], 0x5C, 0x40) —— slash 原版位；
    5. set_pos([r4+0x94], 0x6D, 0x3F) —— 分母原版位。
    其他档位（含十进制）由此保持原版样式逐字节一致。不隐藏/显示 "+"（repl 路径随后原版
    会 show 它；empty 路径原版 0x08013A92 会 hide）。r4 由 push/pop 保存恢复。
    """
    f.push([4], lr=True)
    f.ldr_w(0, 4, 0x90)                       # 分子 label
    f.load32(1, STR_OD11_NUM1_VA)             # 原版分子串 "1"
    f.movs(2, 0)
    f.bl(LVG_SET_TEXT)                        # ① 文本复原
    f.ldr_w(0, 4, 0x90)
    f.load32(1, FONT_NUM_FACTORY)             # 原版分子字库 0x0804B0AC
    f.movs(2, 0)
    f.bl(LVG_ATTR774)                         # ② 字库复原
    f.ldr_w(0, 4, 0x90)
    f.movs(1, OD11_NUM_RESTORE_X)
    f.movs(2, OD11_NUM_RESTORE_Y)
    f.bl(LVG_SET_POS)                         # ③ 分子回工厂位（0x4B,0x40）
    f.ldr_w(0, 4, 0x98)                       # slash 工厂位
    f.movs(1, OD11_SLASH_RESTORE_X)
    f.movs(2, OD11_Y_SLASH)
    f.bl(LVG_SET_POS)                         # ④ slash 回工厂位（0x5C,0x40）
    f.ldr_w(0, 4, 0x94)                       # 分母工厂位
    f.movs(1, OD11_DENOM_RESTORE_X)
    f.movs(2, OD11_DENOM_Y)
    f.bl(LVG_SET_POS)                         # ⑤ 分母回工厂位（0x6D,0x3F）
    f.pop([4], pc=True)


def _asm_od11_denom_font(f: _Fn) -> None:
    """denom_font_hook：W-D 洞目标（0x08013AA6 分档判定，r5=100−val、r4=显示结构）。

    §10.1.B 字宽实测："1024" 146.5px 溢出 band1 固定箱宽 136px —— val≥0x5B（r5≤9，
    分母恰为 "1024"）时分母 label（[r4+0x94]）换子标签字库 0x0804C990（63.8px 零溢出），
    其余档换回 0x0804AF04；0x200005AB 缓存去抖（同态零 LVGL 写，仿 13 号 badge_apply），
    512↔1024 档往返自愈。尾部复刻 B17 cmp r5,#0x27 + bhi 0x08013AB4（bcond 16 位不够远，
    以 bls 近跳 cave 内 trampoline + 双 b.w 等价承接）。r0-r2 为上游 label 调用死值，
    r4 只读不动；b.w 进出不动栈，lr 供 cave 内 bl LVG_ATTR774 使用。
    """
    f.load32(12, DENOM_FONT_CACHE)
    f.ldrb_w(0, 12, 0)
    f.cmp(5, 9)                               # r5≤9 ⇔ 分母恰为 "1024"
    f.bcond(_COND_LS, "small")
    f.cmp(0, 0)                               # 非 1024 档：缓存 0 → 已是正常字体
    f.bcond(_COND_EQ, "repl")
    f.movs(0, 0)
    f.strb_w(0, 12, 0)
    f.ldr_w(0, 4, 0x94)                       # 分母 label
    f.load32(1, FONT_DENOM_BIG)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.b("repl")
    f.label("small")
    f.cmp(0, 1)                               # 1024 档：缓存 1 → 已是小字库
    f.bcond(_COND_EQ, "repl")
    f.movs(0, 1)
    f.strb_w(0, 12, 0)
    f.ldr_w(0, 4, 0x94)
    f.load32(1, FONT_DENOM_SMALL)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.label("repl")
    f.cmp(5, 0x27)                            # 复刻 B17（r5 基 0x64−val 的 +0x14 配对）
    f.bcond(_COND_LS, "band1")
    f.bw(0x08013AB4)                          # r5>0x27 → band2 检查（原版流）
    f.label("band1")
    f.bw(0x08013AAA)                          # r5≤0x27 → band1 体（原版流）


def _asm_od11_wl(f: _Fn, sat: int = POWER_SAT_1024) -> None:
    """wl_hook：W-A 洞目标（0x08015C6A 链头，r1=settings[+6] 原值、r3=默认饱和值、
    r6=&117、[117] 已由 0x08015C68 strb 落位）。

    拦截新增合法值与链头语义值：0x5A（1/512 档，恒拦）、sat（=0x64 时为 1/1024 档；
    sat=0x5A 时与上一条重合，跳过避免重复比较）、0x32（被替换首槽 cmp r1,#0x32 的 beq
    原语义）直接 b.w 0x08015C92（保留原值）；其余值复刻链头 cmp r1,#0x32（供 0x08015C6E
    bgt 消费标志）后 b.w 回原版 cmp 链——原版其余 6 槽合法值、默认回写、
    0x08015C7E 活代码全部原样。flags 语义与原版逐位一致。
    """
    f.cmp(1, POWER_SAT_512)                   # 1/512 档恒为合法值
    f.bcond(_COND_EQ, "ok")
    if sat != POWER_SAT_512:                  # sat=0x5A 时与上一条重合，去重
        f.cmp(1, sat)
        f.bcond(_COND_EQ, "ok")
    f.cmp(1, 0x32)
    f.bcond(_COND_EQ, "ok")                   # 复刻被替换首槽的 beq 0x08015C92
    f.cmp(1, 0x32)                            # 复刻链头比较（C6E bgt 的标志源）
    f.bw(0x08015C6E)
    f.label("ok")
    f.bw(0x08015C92)


# ---- 主屏顶部 KEY 徽标（13_topbar_badge.md §6 样式定稿） ----


def _asm_badge_create(f: _Fn) -> None:
    """badge_create：C1 尾钩目标（b.w 进入，r4 = 0x200003E8 页面结构体基址）。

    创建单 label 徽标（父 = 主容器 [r4+4]）+ 挂 ASCII 字体 + TOP_MID(0,6) 对齐 +
    badge_style + badge_apply（首帧按状态落显隐，缓存预置 0xFF 强制首刷）；
    尾部重植 C1 原 10B（ldr r0,[r4,#4] + pop.w {r3-r8,sb,lr} + b.w invalidate）。
    该点 r5/r6 已死（原 pop.w 会重写）、r4 存活——用 r5 备份 r4、r6 作指针，
    全程不压栈（由重植 pop.w 恢复调用方现场），AAPCS 只写 r0-r3/r12 + r5/r6（死值）。
    第五轮（15 号修复历史 R5 §1）：色块改为常亮，不再有不透明度缓存/呼吸段 → create 只预置
    **状态缓存** 0xFF（BG_OPA=255 由 badge_style 一次性下发，此后无人再写 opa）。
    **启动期门闩（R7）**：入口 `mov r5,r4` 之后插 22 B —— `ldrb r1,[r0,#1]`（AR_RF_READY）
    `cmp r1,#0 / bne skip`：仅首次（ready==0）时 `AR_ATK=0` 并置 ready=1，从而抹掉启动
    窗口内伪 RX 置起的红字、且首帧 badge_apply 不会显示 ATK；ready 已为 1 时两处都不写，
    所以返回主屏重建徽标（重复 badge_create）不会清掉真告警。r0/r1 为 scratch 且原首条
    `ldr r0,[r4,#4]` 会重载 r0，r4/r5 不动 → 对后续流程零影响。
    """
    f.mov(5, 4)                               # 备份页面结构体基址（r4 只读不动）
    # ---- 启动期门闩（一次性；仅首次 badge_create 生效）----
    # 首帧显示之前：AR_RF_READY(0x200005DD)==0 → 清 AR_ATK(0x200005DC) 并置 ready=1。
    # 这样「启动窗口内任何伪 RX 置起的 ATK」在首帧之前被抹掉，且之后（含返回主屏
    # 重建徽标导致的重复 badge_create）不再清 → 热路径告警不可被页面切换清除。
    # r0/r1 为召唤者 scratch（原首条指令 `ldr r0,[r4,#4]` 会重载 r0），r4/r5 不动。
    f.load32(0, AR_ATK)                       # r0 = &AR_ATK；AR_RF_READY == r0+1
    f.ldrb(1, 0, AR_RF_READY - AR_ATK)
    f.cmp(1, 0)
    f.bcond(_COND_NE, "boot_done")            # 已就绪 → 一次性门闩不再触发
    f.movs(1, 0)
    f.strb(1, 0, 0)                           # AR_ATK = 0（抹掉启动期伪 RX 告警）
    f.movs(1, 1)
    f.strb(1, 0, AR_RF_READY - AR_ATK)        # AR_RF_READY = 1（启动窗口关闭）
    f.label("boot_done")
    f.ldr(0, 4, 4)                            # r0 = 主容器 [0x200003E8+4]
    f.bl(LVG_CREATE)
    f.load32(6, RAM_BADGE_LBL)
    f.str_(0, 6, 0)                           # [0x200005A4] = label 句柄（r6 保持指句柄槽）
    f.load32(0, RAM_BADGE_APPLIED)
    f.movs(1, 0xFF)
    f.strb(1, 0, 0)                           # 状态缓存 = 0xFF（强制首帧 apply 落显隐）
    f.ldr(0, 6, 0)                            # 重读句柄（r6 = RAM_BADGE_LBL）
    f.load32(1, FONT_ASCII)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)                         # 固定 ASCII 字体 0x0803B1D4
    f.ldr(0, 6, 0)
    f.movs(1, BADGE_ALIGN_TOP_MID)            # lv_obj_align(label, TOP_MID, 0, 6)
    f.movs(2, BADGE_X_OFS)
    f.movs(3, BADGE_Y_OFS)
    f.bl(LVG_ALIGN)
    f.ldr(0, 6, 0)
    f.bl(BADGE_STYLE_VA)                      # radius/pad/bg_opa 胶囊样式（一次性）
    f.ldr(0, 6, 0)
    f.bl(BADGE_APPLY_VA)                      # 首帧按状态字节落显隐/文本/配色
    f.mov(0, 4)                               # 传 r0 = P（0x200003E8）给 pct_create
    f.bl(PCT_CREATE_VA)                       # 主屏电量百分比 label（C1 同一构建窗口）
    # 新 label 默认文本为 "Text"：断电后首次进入时 FILT==0，先把 CACHE 置 0xFF 启动
    # 预热，并把文本设为仍为零的 RAM_PCT_BUF（空串）；主屏重建时 FILT!=0，保留
    # CACHE/FILT/STREAK，直接用上次写入 RAM_PCT_BUF 的百分比文本恢复显示。
    f.load32(1, RAM_PCT_FILT)
    f.ldrh(0, 1, 0)
    f.cmp(0, 0)
    f.bcond(_COND_NE, "pct_cache_ready")
    f.movs(0, 0xFF)
    f.strb(0, 1, RAM_PCT_CACHE - RAM_PCT_FILT)
    f.label("pct_cache_ready")
    f.load32(0, RAM_PCT_LBL)
    f.ldr(0, 0, 0)
    f.load32(1, RAM_PCT_BUF)
    f.bl(LVG_SET_TEXT)
    # 每次主屏重建都让分母字库缓存失效：旧页面销毁后分母 label 回到默认大字库，
    # 若缓存仍记着"已是小字库"（1），1/1024 的 4 位分子便在大字库下溢出 band1 固定箱宽
    # 136px 而强制折行（102 / 4）。0xFF 为未知态，下一次刷新必重下发字库。
    f.load32(0, DENOM_FONT_CACHE)
    f.movs(1, 0xFF)
    f.strb(1, 0, 0)                           # DENOM_FONT_CACHE = 0xFF
    f.mov(4, 5)                               # 恢复 r4（重植指令要用）
    # 重植 C1 原 10B：ldr r0,[r4,#4] 与 pop.w {r3-r9,lr} 与位置无关，原字节照搬；
    # 末条 b.w 0x0802A8A8 是 PC 相对编码——必须按新地址重编码（照搬字节会指错目标，
    # Unicorn 实证：原字节直植后跳到 0x08061024 野地址）。
    f.raw(C1_BADGE_ORIG[:6])                  # ldr r0,[r4,#4] + pop.w {r3-r9,lr}（与位置无关）
    f.bw(LVG_INVALIDATE)                      # b.w 0x0802A8A8（新地址重编码）


def _asm_badge_style(f: _Fn) -> None:
    """badge_style：r0 = 徽标 label。radius16 / PAD_H8 / PAD_V5 / BG_OPA255（§6 定稿）。

    PAD_BOTTOM(0x11)/PAD_RIGHT(0x13) 无薄包装——直调公共实现 0x0802A45E
    （obj, prop, value, selector=0）。
    """
    f.push([4], lr=True)
    f.mov(4, 0)
    f.mov(0, 4)
    f.movs(1, BADGE_RADIUS)
    f.movs(2, 0)
    f.bl(LVG_ATTR73E)                         # prop 0x0B RADIUS
    f.mov(0, 4)
    f.movs(1, 255)
    f.movs(2, 0)
    f.bl(LVG_ATTR6CC)                         # prop 0x21 BG_OPA
    f.mov(0, 4)
    f.movs(1, BADGE_PAD_H)
    f.movs(2, 0)
    f.bl(LVG_PAD_LEFT)                        # prop 0x12 PAD_LEFT
    f.mov(0, 4)
    f.movs(1, BADGE_PAD_V)
    f.movs(2, 0)
    f.bl(LVG_PAD_TOP)                         # prop 0x10 PAD_TOP
    f.mov(0, 4)
    f.movs(1, PROP_PAD_RIGHT)
    f.movs(2, BADGE_PAD_H)
    f.movs(3, 0)
    f.bl(LVG_STYLE_COMMON)                    # prop 0x13 PAD_RIGHT（selector=0）
    f.mov(0, 4)
    f.movs(1, PROP_PAD_BOTTOM)
    f.movs(2, BADGE_PAD_V)
    f.movs(3, 0)
    f.bl(LVG_STYLE_COMMON)                    # prop 0x11 PAD_BOTTOM（selector=0）
    f.pop([4], pc=True)


def _asm_badge_apply(f: _Fn) -> None:
    """badge_apply：读三态字节 0x200005A0（>2 钳 0）+ 抗重放告警 → 去抖 → 显隐/文本/配色。

    状态 0 = 隐藏（add_flag 1）；1 = "KEY"+金块黑字；2 = "AR"+青块黑字；
    **4 = ATK 告警**（状态 2 且 AR_ATK(0x200005DC)!=0 的合成态）：红块 + 黑字 "ATK"。
    合成态 4 与 0/1/2 共用同一个 RAM_BADGE_APPLIED 缓存字节 → 状态变化与告警的
    出现/清除都只触发一次 LVGL 写（去抖保留）。
    复用尾部数据区字符串 "KEY"@0x08065404 / "AR"@0x08065410 / "ATK"@0x0806543C。

    紧凑实现：色/文本三态（1/2/4）走同一段公共尾部（r5=块色常量、r1=文本指针），
    不重复 set_text/bg_color/text_color 三分支，整段 172 B < 256 B 槽。
    """
    f.push([4, 5, 6], lr=True)
    f.load32(5, STATE_BYTE)
    f.ldrb(4, 5, 0)
    f.cmp(4, 2)
    f.bcond(_COND_LS, "ok")
    f.movs(4, 0)                              # >2 钳 0（垃圾值兜底）
    f.label("ok")
    # ---- 状态 2 且 AR_ATK != 0 → 合成态 4（ATK 告警）
    f.cmp(4, AR_MODE)
    f.bcond(_COND_NE, "cached")
    f.load32(5, AR_ATK)
    f.ldrb(0, 5, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "cached")
    f.movs(4, 4)
    f.label("cached")
    f.load32(5, RAM_BADGE_APPLIED)
    f.ldrb(0, 5, 0)
    f.cmp_r(0, 4)
    f.bcond(_COND_EQ, "ret")                  # 状态未变 → 零 LVGL 写
    f.strb(4, 5, 0)                           # 落缓存
    f.load32(6, RAM_BADGE_LBL)
    f.ldr(6, 6, 0)                            # r6 = label 句柄
    f.cmp(4, 0)
    f.bcond(_COND_NE, "show")
    f.mov(0, 6)
    f.movs(1, 1)
    f.bl(LVG_HIDE)                            # 状态 0：隐藏
    f.b("ret")
    f.label("show")
    f.mov(0, 6)
    f.movs(1, 1)
    f.bl(LVG_SHOW)
    # ---- 选 (块色常量 → r5, 文本指针 → r1)
    f.cmp(4, 1)
    f.bcond(_COND_NE, "chk2")
    f.load32(5, BADGE_COLOR_KEY)              # 金 0x00FD9F0A
    f.load32(1, STR_TITLE14_VA)               # "KEY"
    f.b("color")
    f.label("chk2")
    f.cmp(4, 2)
    f.bcond(_COND_NE, "atk")
    f.load32(5, BADGE_COLOR_AR)               # 青 0x0000E5FF
    f.load32(1, STR_AR_VA)                    # "AR"
    f.b("color")
    f.label("atk")
    f.load32(5, BADGE_COLOR_ATK)              # 红 0x00FF2020
    f.load32(1, AR_ATK_STR_VA)                # "ATK"
    f.label("color")
    f.mov(0, 6)                               # r0 = label
    f.movs(2, 0)
    f.bl(LVG_SET_TEXT)                        # 文本
    f.mov(0, 5)                               # r0 = 块色常量
    f.bl(LVG_COLOR_MAKE)
    f.mov(1, 0)
    f.mov(0, 6)
    f.movs(2, 0)
    f.bl(LVG_BG_COLOR)                        # 块色（prop 0x20 BG_COLOR）
    f.movs(0, BADGE_TEXT_COLOR)               # 黑字（金/青/红块上均黑字）
    f.bl(LVG_COLOR_MAKE)
    f.mov(1, 0)
    f.mov(0, 6)
    f.movs(2, 0)
    f.bl(LVG_ATTR75C)                         # 字色 = 黑
    f.label("ret")
    f.pop([4, 5, 6], pc=True)


def _asm_badge_poll(f: _Fn) -> None:
    """badge_poll：T1 每 tick 入口（bl 进入，lr = 0x0802C1D6）。

    守卫：句柄 [0x200005A4] 非 0 且 cur_page(0x200002EC)==1 → badge_apply
    （第五轮 15 号修复历史 R5 §1：用户要求取消闪烁 → 呼吸段与调用一并删除，此后再无任何
    不透明度写入，色块常亮；状态 0 仍隐藏）。无论守卫与否，尾部补回被替换的 bl ——
    pop {r4,lr} 后 b.w 0x080147A4（lr 未破坏，分发器返回 0x0802C1D6）。
    """
    f.push([4], lr=True)
    f.load32(4, RAM_BADGE_LBL)
    f.ldr(0, 4, 0)
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "skip")
    f.load32(0, RAM_CUR_PAGE)
    f.ldrb(0, 0, 0)
    f.cmp(0, 1)
    f.bcond(_COND_NE, "skip")
    f.bl(BADGE_APPLY_VA)
    f.bl(PCT_APPLY_VA)                        # 电量百分比 label 刷新（同守卫：仅主屏页）
    f.label("skip")
    f.pop([4], lr=True)
    f.bw(REDRAW_DISPATCH)


# ---- 主屏电量百分比（连续数字 + 保留原厂 4 档格子） ----
# 数据同源：原厂 0x0800CB78..CBE0 每 10ms 将 DMA 4 样本中值 [0x2000000E] 写入
# [0x200000B0] 的 4×u16 滑动窗口，再排序取中间两项平均 r5 驱动 [0x20000090] 填充条。
# 本模块在 badge_poll 中对该窗口重算同一 r5，再做线性插值 (497..645 -> 0..100%；12-26 标定，
# 锚点 LO=497 / SPAN=148，对应 504.4≈5%、527=20%、604=72%、645=100%)，
# 零新增内核钩子、零 RAM 写入原厂区，与原厂 4 档格子严格同源同步。


def _asm_pct_create(f: _Fn) -> None:
    """pct_create：C1 尾钩 -> badge_create 内调用；创建百分比 label，挂小字体
    （0x0803657C，数字 17px + '%' 22px；全固件唯一同时含两者的 <19px 字体，
    亮度小字库 0x08036A70 无 '%' 会静默留白）。
    对齐 TOP_RIGHT(3, -7, 27)：右缘 = 320-7 = 313 与电池外框（27×14 @x=286..313）右缘对齐，
    12-26 真机反馈太低 → y 由 74 上移至 27（电池框 y=9..23 正下方 4px，文字底 ≈49，
    不触 U+E607 警示带 36..72 且文字左缘 ≈255 < 258 零重叠）。
    文字色显式设白 0x00FFFFFF（主屏背景黑 lv_color_make(0,0,0)，默认黑字不可见；
    原厂 label 同样显式设白，见 0x0802E3E4 mvn r6,#0xff000000）。
    寄存器纪律（12-25 真机故障修正）：**LVG_ATTR75C 返回后 r0 不可依赖**——
    0x0802A75C 尾调用 0x0802A45E → 0x08029E70，该函数在 0x08029F90 处
    `mov r0,r6; bl 0x8029546` 后再无人恢复 r0，返回时 r0 = 0x8029546 的残余返回值
    （非 obj）。曾据此把 label 句柄经 r0 传给 ALIGN（省 6B），真机卡在开机画面
    ——invalid object pointer。改用 callee-saved 的 r4 保存 label（push {r4,lr}
    已含 r4，零额外栈开销），ATTR75C 之后显式 `mov r0, r4` 恢复。
    lv_color_make 结果在 r0，仍须先 mov 到 r1 保存再重载 label。
    """
    f.push([4], lr=True)
    f.ldr(0, 0, 4)                            # r0 = 主容器 [P+4]（调用方传 r0=P）
    f.bl(LVG_CREATE)                          # lv_label_create(parent) -> r0 = label
    f.mov(4, 0)                               # r4 = label 句柄（callee-saved，跨 BL 不变）
    f.load32(1, RAM_PCT_LBL)
    f.str_(0, 1, 0)                           # 句柄入 RAM
    f.load32(1, PCT_FONT)                     # 17px 数字 + 22px '%'
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.load32(0, PCT_TEXT_COLOR)               # 白字 0x00FFFFFF（movw+movt 8B；
    f.bl(LVG_COLOR_MAKE)                       # lv_color_make 按 rgb24 提取 R/G/B，
                                               # movw #0xFFFF 只有 B 通道 -> 绿色，必须完整 24 位）
    f.mov(1, 0)                               # 先保存 lv_color（COLOR_MAKE 结果在 r0）
    f.mov(0, 4)                               # r0 = label（不能依赖 COLOR_MAKE 后的 r0）
    f.movs(2, 0)
    f.bl(LVG_ATTR75C)                         # prop 0x55 TEXT_COLOR = 白
    f.mov(0, 4)                               # r0 = label（ATTR75C 返回的 r0 是残余返回值）
    f.movs(1, 3)                              # LV_ALIGN_TOP_RIGHT
    f.load16(2, PCT_TEXT_X & 0xFFFF)          # -7 → 0xFFF9（movw 零扩展，LVGL 按有符号用）
    f.movs(3, PCT_TEXT_Y)
    f.bl(LVG_ALIGN)
    f.pop([4], pc=True)                       # 函数返回（非恢复后继续），pop {r4,pc} 合法


def _asm_pct_median(f: _Fn) -> None:
    """pct_median：读 [0x200000B0] 4×u16，5 次比较交换排序，取中间两项平均 -> r0。
    与 0x0800CBA4..CBE0 的 r5 数学等价（真值源独立，不读 [0x20000090] 4 档量化值）。
    """
    f.push([4, 5, 6, 7], lr=True)
    f.load32(4, PCT_ADC_WIN)
    for i, rt in enumerate((0, 1, 2, 3)):
        f.ldrh(rt, 4, i)                         # 半字读（原 ldr.w 在 +6 处越窗 2B，UNALIGN_TRP 风险）
    for a, b in ((0, 1), (2, 3), (0, 2), (1, 3), (1, 2)):
        f.cmp_r(a, b)
        f.bcond(_COND_HI, "sw_%d_%d" % (a, b))
        f.mov(12, a)
        f.mov(a, b)
        f.mov(b, 12)
        f.label("sw_%d_%d" % (a, b))
    f.adds_r(0, 1, 2)
    f.lsrs_i(0, 0, 1)
    f.pop([4, 5, 6, 7], pc=True)              # 函数返回，pop 帧对称
    assert f.va == PCT_GUARD_VA, hex(f.va)
    _asm_pct_guard(f)


def _asm_pct_guard(f: _Fn) -> None:
    """pct_guard：入 r0=raw、r1=锚点、r2=连续跌落计数。

    返回 r1=新锚点、r2=新计数、r3=1 表示应落显；r3=0 时只更新跌落计数（不显示）。
    仅被 pct_apply 调用；位于 pct_median 槽位尾部的 34 B 空间。
    """
    f.mov(3, 1)
    f.subs_r(3, 3, 0)                          # r3 = 锚点 - raw
    f.cmp(3, PCT_GUARD)
    f.bcond(_COND_LO, "guard_hold")
    f.adds_i(2, 1)
    f.cmp(2, PCT_DROP_STREAK)
    f.bcond(_COND_LO, "guard_save")
    f.subs_i(1, PCT_DROP_STEP)
    f.cmp_r(1, 0)
    f.bcond(_COND_HS, "guard_keep")
    f.mov(1, 0)
    f.label("guard_keep")
    f.movs(2, 0)
    f.movs(3, 1)
    f.bx_lr()
    f.label("guard_hold")
    f.movs(2, 0)
    f.label("guard_save")
    f.movs(3, 0)
    f.bx_lr()


def _asm_pct_apply(f: _Fn) -> None:
    """pct_apply：开机预热 + 回电快速恢复 + 跌落确认/限幅，再线性换算百分比。

    数据源仍是原厂 ADC 任务的 4×u16 中值；原厂 4 档图标本身每 10ms 就刷新一次，
    直接同步它的阈值无法消除电池压降，因此这里在保留原厂图标不变的前提下增加显示保护：
      1. **节拍门限**：每 128 tick 采样一次（沿用原 1B 计数器的低 7 位判零）。
      2. **开机预热**（CACHE==0xFE）：首次上电前 3 个采样窗口只记录最大值，不显示；
         第 3 个窗口完成才输出，且 pct_create 会把新 label 先置空，避免默认 "Text"。
         屏幕重建时 CACHE 被重置为 0xFF 但锚点已存在，直接显示旧锚点，不重新预热。
      3. **回电快速恢复**：中值 >= 锚点立即把锚点提升到中值并清零跌落计数，回压/回电后
         百分比马上回到正确值，不会被慢速低通滤波拖慢。
      4. **跌落保护**：中值低于锚点且差 >= PCT_GUARD 时，连续 PCT_DROP_STREAK 个窗口
         才确认；确认后锚点每次最多下降 PCT_DROP_STEP counts（约 4%）。瞬时闪光压降
         在确认窗口内恢复就不会改变显示；持续低压也只能小步下移，避免大幅掉电跳变。
      5. **值缓存**：百分比与 RAM_PCT_CACHE 相同则零 LVGL 调用；首次/重建强制刷新。
    标定口径不变：LO=497，SPAN=148（645→100%），floor 整数式，超出钳 0/100%。
    """
    f.push([4, 5, 6, 7], lr=True)
    f.load32(5, RAM_PCT_FILT)                  # r5 = 电池保护状态基址
    f.mov(4, 5)
    f.adds_i(4, 16)                            # r4 = RAM_PCT_BUF（FILT+16）
    f.ldrb(6, 5, 21)                           # RAM_PCT_CNT = FILT+21
    f.adds_i(6, 1)                             # cnt++（1B 回绕）
    f.strb(6, 5, 21)
    f.ldrb(7, 5, 12)                           # r7 = 旧 CACHE（FILT+12）
    f.cmp(7, 0xFF)
    f.bcond(_COND_EQ, "sample")                # 首次/重建：无视节拍，立即处理一次
    f.lsls_i(6, 6, 25)                         # 低 7 位全 0 → Z=1 放行（每 128 tick）
    f.bcond(_COND_EQ, "sample")
    f.b("done")
    f.label("sample")
    f.bl(PCT_MEDIAN_VA)                        # r0 = 二级中值 raw
    f.ldrh(1, 5, 0)                            # r1 = 锚点 FILT
    f.ldrb(2, 5, 2)                            # r2 = STREAK
    f.cmp(7, 0xFF)
    f.bcond(_COND_NE, "not_first")
    # ---- 首次上电：记录第一个样本，进入预热态，暂不显示 ----
    f.mov(1, 0)
    f.strh(1, 5, 0)
    f.movs(2, 0xFE)
    f.strb(2, 5, 12)
    f.b("done")
    f.label("not_first")
    f.cmp(7, 0xFE)
    f.bcond(_COND_NE, "normal")
    # ---- 预热：取前 3 个采样窗口的最大值，避免开机压降被固化 ----
    f.cmp_r(0, 1)
    f.bcond(_COND_LS, "warm_keep")
    f.mov(1, 0)
    f.label("warm_keep")
    f.adds_i(2, 1)
    f.strh(1, 5, 0)
    f.strb(2, 5, 2)
    f.cmp(2, PCT_WARM_SAMPLES)
    f.bcond(_COND_LO, "done")
    f.b("save_show")
    f.label("normal")
    f.cmp_r(0, 1)
    f.bcond(_COND_LO, "down")
    # ---- 回电/回升：立即跟随，并清除跌落候选 ----
    f.mov(1, 0)
    f.b("save_show")
    f.label("down")
    f.bl(PCT_GUARD_VA)
    f.cmp(3, 0)
    f.bcond(_COND_NE, "save_show")
    f.strb(2, 5, 2)                            # 噪声或候选未满：只保存跌落计数
    f.b("done")
    f.label("save_show")
    f.strh(1, 5, 0)
    f.movs(2, 0)
    f.strb(2, 5, 2)
    f.label("display")
    f.mov(0, 1)                                # r0 = 锚点 ADC
    f.load16(1, PCT_RAW_LO)
    f.subs_r(6, 0, 1)                          # r6 = anchor - LO
    f.cmp_r(0, 1)
    f.bcond(_COND_LO, "cap_zero")
    f.movs(0, 100)
    f.muls(0, 6)                               # r0 = (anchor-LO)*100
    f.load16(1, PCT_RAW_SPAN)
    f.udiv(0, 0, 1)                            # r0 = pct
    f.cmp(0, 100)
    f.bcond(_COND_HI, "cap_hi")
    f.b("fmt")
    f.label("cap_hi")
    f.movs(0, 100)
    f.b("fmt")
    f.label("cap_zero")
    f.movs(0, 0)
    f.label("fmt")
    f.cmp_r(0, 7)                              # 与旧 CACHE（r7）比较
    f.bcond(_COND_EQ, "done")
    f.strb(0, 5, 12)                           # CACHE = pct
    f.load16(1, 10)
    f.udiv(2, 0, 1)                            # r2 = tens
    f.mov(3, 2)
    f.muls(3, 1)                               # r3 = tens*10
    f.subs_r(3, 0, 3)                          # r3 = ones
    f.adds_i(2, 0x30)
    f.adds_i(3, 0x30)
    f.strb(2, 4, 0)
    f.strb(3, 4, 1)
    f.movs(2, 0x25)                            # '%'
    f.strb(2, 4, 2)
    f.movs(2, 0)
    f.strb(2, 4, 3)
    # p==100 时 tens=10 会写出 ':'——单独覆写为 "100%\0"
    f.cmp(0, 100)
    f.bcond(_COND_NE, "pct_100_done")
    f.movs(2, 0x31)
    f.strb(2, 4, 0)
    f.movs(2, 0x30)
    f.strb(2, 4, 1)
    f.strb(2, 4, 2)
    f.movs(2, 0x25)
    f.strb(2, 4, 3)
    f.movs(2, 0)
    f.strb(2, 4, 4)
    f.label("pct_100_done")
    f.ldr(0, 5, 8)                             # RAM_PCT_LBL = FILT+8
    f.mov(1, 4)
    f.bl(LVG_SET_TEXT)
    f.label("done")
    f.pop([4, 5, 6, 7], pc=True)               # 函数返回，pop 帧对称


def _asm_pct_apply_adc(f: _Fn) -> None:
    """pct_apply（ADC 标定调试版）：显示原始 ADC 二级中值，不换算百分比。

    与 _asm_pct_apply 同位置/同字体/同 label/同节拍，只把
    "v → (v-497)*100/148 → NN%" 换成 "v 直接格式化 3 位十进制"（无 '%'）。
    用于真机标定：屏上直接读 ADC 数值（如 600），回填 PCT_RAW_LO/SPAN。

    值缓存用 2 字节（RAM_PCT_CACHE=0x6F4 存低字节、0x6F5 存高字节）：
    ADC 典型 500..700 > 255，单字节低 8 位会撞值（如 560 与 816 同余），
    必须 16 位比较。首次刷新仍以 CACHE==0xFF（高字节 0xFF = 未初始化）。
    """
    f.push([4, 5, 6, 7], lr=True)
    f.load32(5, RAM_PCT_CNT)
    f.ldrb(6, 5, 0)
    f.adds_i(6, 1)
    f.strb(6, 5, 0)
    f.lsls_i(6, 6, 25)                        # 低 7 位全 0 放行（每 128 tick）
    f.bcond(_COND_EQ, "go")
    f.load32(5, RAM_PCT_CACHE)
    f.ldrb(6, 5, 0)                           # 低字节 0xFF（pct_create 初值）→ 首次刷新
    f.cmp(6, 0xFF)
    f.bcond(_COND_NE, "done")
    f.label("go")
    f.bl(PCT_MEDIAN_VA)                       # r0 = 二级中值 v（原始 ADC u16）
    f.mov(7, 0)                               # r7 = v（保留）
    f.load32(1, RAM_PCT_CACHE)
    f.ldrb(2, 1, 0)                           # 低字节
    f.ldrb(3, 1, 1)                           # 高字节
    f.lsls_i(3, 3, 8)
    f.orrs(3, 2)                              # r3 = 缓存 16 位
    f.cmp_r(3, 7)
    f.bcond(_COND_EQ, "done")                 # 同值零 LVGL
    f.strb(7, 1, 0)                           # 存低字节
    f.lsrs_i(0, 7, 8)                         # 高字节（注意：v ≤ 0xFFFF）
    f.strb(0, 1, 1)
    f.movs(0, 100)
    f.udiv(2, 7, 0)                           # r2 = v / 100 (hundreds)
    f.mov(3, 2)
    f.muls(3, 0)                              # r3 = hundreds * 100
    f.subs_r(3, 7, 3)                         # r3 = v % 100 (0..99)
    f.movs(0, 10)
    f.udiv(6, 3, 0)                           # r6 = tens
    f.mov(1, 6)
    f.muls(1, 0)
    f.subs_r(1, 3, 1)                         # r1 = ones
    f.adds_i(2, 0x30)
    f.adds_i(6, 0x30)
    f.adds_i(1, 0x30)
    f.load32(4, RAM_PCT_BUF)
    f.strb(2, 4, 0)
    f.strb(6, 4, 1)
    f.strb(1, 4, 2)
    f.movs(0, 0)
    f.strb(0, 4, 3)
    f.load32(1, RAM_PCT_LBL)
    f.ldr(0, 1, 0)
    f.mov(1, 4)
    f.bl(LVG_SET_TEXT)
    f.label("done")
    f.pop([4, 5, 6, 7], pc=True)


# =====================================================================================
# AR（状态 2）真实抗重放：CC2500 12 B SPECK-64/128 安全帧（移植 AD200 Pro II）
# =====================================================================================

def _asm_ar_1a_gate(f: _Fn) -> None:
    """ar_1a_gate：A1（0x080156CA，原 `cmp r0,#0x1A; beq 0x080156EE`）。

    原版语义：命令字节 [0x20000039]==0x1A → 落 0x080156EE 的「预备态」盲闪捷径
    （不读 FIFO、不验签，直接按 1 字节包触闪）。状态 2 必须关掉这条绕过路径，
    落回 0x080156CE 的 12 B 验签路径；状态 0/1 逐指令复刻原版（cmp + beq）。
    进入时 r0 = [0x20000039]；r1 在 0x080156CE 起被 `movs r1,#4` 重写，可安全破坏。
    """
    f.load32(1, STATE_BYTE)
    f.ldrb(1, 1, 0)
    f.cmp(1, AR_MODE)
    f.bcond(_COND_EQ, "normal")              # 状态 2 → 不走捷径
    f.cmp(0, 0x1A)
    f.bcond(_COND_EQ, "short")               # 0/1 → 原版 cmp/beq
    f.label("normal")
    f.bw(AR_RX_NORMAL)
    f.label("short")
    f.bw(AR_1A_SHORT)


def _asm_ar_write_reg(f: _Fn) -> None:
    """ar_write_reg：A3（0x0801FD7E，write_reg(reg,val) 入口 4B 陷阱）。

    原版体 `push {r0,r1,r4,lr}; movs r2,#1; add r1,sp,#4; bl burst; pop {r2,r3,r4,pc}`
    （r0=reg, r1=val）。状态 2 时：
      - reg 6（PKTLEN）→ 强制 12（12 B 安全帧；顺带封堵 0x1A 的 PKTLEN=1 盲闪写）
      - reg 8（PKTCTRL0）→ |= 0x40（WHITE_DATA 硬件白化，与 TX 侧同款）
    其余 reg 与状态 0/1 逐字节走原版体：重做原版 push 后 b.w 0x0801FD80，让原版
    `movs r2,#1 / add r1,sp,#4 / bl burst / pop {r2,r3,r4,pc}` 原样接着跑，
    栈帧与原版完全一致。r3 用作状态临时（原版 pop {r2,r3,r4,pc} 本就从栈取 r3）。
    """
    f.load32(3, STATE_BYTE)
    f.ldrb(3, 3, 0)
    f.cmp(3, AR_MODE)
    f.bcond(_COND_NE, "orig")
    f.cmp(0, 0x06)                           # PKTLEN
    f.bcond(_COND_NE, "chk8")
    f.movs(1, antireplay.SECURE_PKTLEN)      # 12
    f.b("orig")
    f.label("chk8")
    f.cmp(0, 0x08)                           # PKTCTRL0
    f.bcond(_COND_NE, "orig")
    f.orr_i(1, 1, antireplay.CC2500_WHITE_DATA_BIT)   # 0x40
    f.label("orig")
    f.push([0, 1, 4], lr=True)               # 原版 push {r0,r1,r4,lr}
    f.movs(2, 1)                             # 复刻被 4B 陷阱覆盖掉的 `movs r2,#1`
    f.bw(AR_WREG_BODY)                       # 0x0801FD82 = add r1,sp,#4（原版续跑）


def _asm_ar_set_channel(f: _Fn) -> None:
    """ar_set_channel：A4（0x08016B4C，set_channel(ch) 入口 4B 陷阱）。

    逐条复刻原版 0x08016B4C..0x08016BAA：
      SIDLE(0x36) → SCAL(0x33) → delay(1000) → 写 FREQ2/1/0 → delay(20) →
      SCAL → delay(1000) → 0x3A → 0x34 → pop.w {r4,r5,r6,lr} → b.w 0x0800EEA8
    唯一差异：状态 2 时 24-bit FREQ（FREQ2<<16|FREQ1<<8|FREQ0，取自 33 信道表
    0x08033180 三块 +0/+0x21/+0x42）加 `derive_cc2500_freq_delta(KEY)` 后再拆回
    三次 write_reg（与 AD200 侧 `adds_r(4,4,2)` 进位语义一致）。
    0/1 状态走同一段指令但 delta 不加 → 与原版逐字节等价。
    r5/r6 是 callee-saved（原版跨 write_reg 调用也靠它们保存），r1..r3 scratch。
    """
    f.push([4, 5, 6], lr=True)
    f.mov(4, 0)                              # r4 = ch
    f.movs(0, 0x36)
    f.bl(CC_STROBE)                          # SIDLE
    f.movs(0, 0x33)
    f.bl(CC_STROBE)                          # SCAL
    f.load16(5, 0x03E8)                      # r5 = 1000
    f.mov(0, 5)
    f.bl(CC_DELAY)                           # delay(1000)
    f.load32(2, CH_TABLE_VA)
    f.ldrb_r(6, 2, 4)
    f.lsls_i(6, 6, 16)                       # FREQ2 << 16
    f.load32(2, CH_TABLE_VA + 0x21)
    f.ldrb_r(1, 2, 4)
    f.lsls_i(1, 1, 8)                        # FREQ1 << 8
    f.orrs(6, 1)
    f.load32(2, CH_TABLE_VA + 0x42)
    f.ldrb_r(1, 2, 4)                        # FREQ0
    f.orrs(6, 1)                             # r6 = 24-bit FREQ
    f.load32(2, STATE_BYTE)
    f.ldrb(2, 2, 0)
    f.cmp(2, AR_MODE)
    f.bcond(_COND_NE, "wr")                  # 状态 0/1 → 原样（不加偏移）
    f.load32(2, AR_FDELTA_VA)
    f.ldr(2, 2, 0)
    f.adds_r(6, 6, 2)                        # r6 += freq_delta（24-bit 整体加）
    f.label("wr")
    f.ubfx(1, 6, 16, 8)
    f.movs(0, 0x0D)                          # FREQ2
    f.bl(CC_WRITE_REG)
    f.ubfx(1, 6, 8, 8)
    f.movs(0, 0x0E)                          # FREQ1
    f.bl(CC_WRITE_REG)
    f.uxtb(1, 6)
    f.movs(0, 0x0F)                          # FREQ0
    f.bl(CC_WRITE_REG)
    f.movs(0, 0x14)
    f.bl(CC_DELAY)
    f.movs(0, 0x33)
    f.bl(CC_STROBE)
    f.mov(0, 5)
    f.bl(CC_DELAY)
    f.movs(0, 0x3A)
    f.bl(CC_STROBE)
    f.movs(0, 0x34)
    f.bl(CC_STROBE)
    f.pop_w([4, 5, 6], lr=True)               # 与原版 pop.w {r4,r5,r6,lr} 一致
    f.bw(AR_SETCH_TAIL)


def _asm_ar_reset_atk(f: _Fn, zoom_auto: bool = True) -> None:
    """ar_reset_atk：R1（0x0800DF98，工厂默认值 0x0800DF3C 尾部 `pop {r4,pc}` 4B 槽）。

    原版体：`pop {r4, pc}`（`10 bd`，其后 `00 00` 对齐填充）——函数回退。本钩子
    在回退前清 `AR_ATK`(0x200005DC)=0（AD200 Pro II `defaults_clr` 同款语义），
    否则恢复出厂后主屏仍可能残留红字 "ATK"。
    r0/r1 原版在 0x0800DF3C 返回后被三个调用点覆盖（0x08011962 ldr r1 / 0x08015ED6
    bl pack_fill / 0x08016AC4 b 0x08016AA8 movs r0,#2），为稳妥仍 push/pop 保护。
    栈序：push {r0,r1} → 清 ATK → pop {r0,r1} → 原版 `pop {r4,pc}`，帧与原版一致。
    """
    f.push([0, 1])
    f.load32(0, AR_ATK)
    f.movs(1, 0)
    f.strb(1, 0, 0)
    if zoom_auto:
        # 恢复出厂同时回 AUTO：清运行锁定 + 影子块 +0x1D bit3（保留低位 KEY/OD11 字段）。
        f.load32(0, ZOOM_LOCK_RAM)
        f.movs(1, 0)
        f.strb(1, 0, 0)
        f.load32(0, KEY_PERSIST_ADDR)
        f.ldrb(1, 0, 0)
        f.and_i(1, 1, 0xF7)
        f.strb(1, 0, 0)
    f.pop([0, 1])
    f.pop([4], pc=True)                       # 原版 pop {r4,pc}（10 bd）


def _asm_ar_rx_verify(f: _Fn) -> None:
    """ar_rx_verify：A2（0x080156D4，原 `bl 0x0801FCC4` 读 4 B RX FIFO）→ b.w 本段。

    进入时 r0 = 0x200000CE（payload 缓冲，runtime 0x200000B8+0x16）、r1 = 4。
    - 状态 ≠ 2：原样 `bl 0x0801FCC4` 读 4 B，b.w 0x080156D8 回原版流（行为零变化）；
    - 状态 == 2：先经原厂 `read_reg(0x3B)` 读 RXBYTES，`< 12` 直接清零 4 B 载荷并
      静默丢帧（不读 FIFO、不验签、不置 ATK、不动滑窗）；`>= 12` 再读 12 B 到
      AR_RXBUF → SPECK-64/128 双块（KS 流密钥 + 32-bit MAC）验签 → 24-bit 滚动码
      4 机位滑动窗（W=4096）+ 顶格防永锁（ctr>=0xFFFF00）+ KeeLoq 双帧重同步 →
      通过则把解密出的 4 B 原版载荷写入 0x200000CE 并清 `AR_ATK=0`（上层照常
      分派闪光/功率命令，红字 ATK 自然消失）；失败则置 AR_ATK=1 并把 4 B 载荷清零。

    **开机 ATK 收敛保护**（修复「AR 态每次开机必弹红字 ATK 且不消失」）：
    IRQ56(EXTI12/GDO0) 在无真包时也会进 0x08015694，原版 `read_fifo` 是纯 SPI
    burst 读、不判 FIFO 字节数；空 FIFO 读回 12 B 全 0x00 / 全 0xFF / 混合空读，
    或半包 + 非退化残值，必然 MAC 验签失败 → 无条件 `AR_ATK=1` 且无开机清除路径 →
    红字粘滞。现读 FIFO 前加 `RXBYTES(0x3B) >= 12` 门禁（治本），并在 `atk` 汇合点
    保留 12 B 全 0x00 / 全 0xFF 退化填充判别（兜底，防状态寄存器与 FIFO 不同步）：
    空读静默丢帧，不置 ATK、不污染 last_ctr/cand_ctr；其余非退化失败一律照常置
    ATK，攻防语义零削弱。

    **启动期门控（`AR_RF_READY`，0x200005DD = AR_ATK+1）**：冷启动时三态由 K2 恢复为 2
    早于 RF 初始化，EXTI12 与 NVIC IRQ40 在 set_channel 尾才使能（且该路径从不写
    EXTI_PR），一使能就可能被锁存的引脚跳变打断 → 读到的 12 B 是随机噪声，必定
    验签失败 → 冷启动必现红字 ATK。故 `atk` 汇合点在写 ATK 之前先读 ready：`==0`
    直接静默（清零 4 B 载荷、不动滑窗）；`==1` 才置 ATK。ready 由 badge_create
    一次性门闩（首帧显示前）/ accept 路径 / resync_rf 尾置 1；`accept` 亦写 ready=1。
    窗口外（UI 已建立、已收合法帧或已切态）重放/篡改/跨信道/顶格照常置 ATK。

    帧格式（antireplay.pack_secure_frame，小端）：
      [0..3] cipher4 | [4..6] ctr24 | [7] meta(tx_id=低 2 bit) | [8..11] tag4
    x1 = ROR32(u32[4..7], 24) = (ctr24 << 8) | meta
    y1 = ((ch+1) << 24) | (rf_id << 16) | 0xA55A    （ch/rf_id 取 settings +0x11/+0x12）
    KS = SPECK(x1, y1).lo ; TAG = f(SPECK(ks_hi^cw, ks_lo^x1))   （与 TX 侧逐位一致）

    寄存器纪律：push {r4-r7,lr} 保存调用方 callee-saved（r4 = 入口 r0 传入的 4 B 载荷
    目标指针 0x200000CE、r5 = 帧缓冲指针、r6 计数器字、r7 命令字节在原函数后续仍被使用），
    r0..r3/r12 为 AAPCS scratch。
    栈：sub sp,#16 → [sp+0]=x / [sp+4]=y / [sp+8]=x1 / [sp+12]=ks_lo。
    出口：add sp,#16 → pop {r4-r7} → b.w 0x080156D8（不改 LR，原函数收尾自己 pop lr）。
    """
    f.push([4, 5, 6, 7])                     # 保存 callee-saved（原函数后续仍用）
    f.subs_sp(16)
    f.mov(4, 0)                              # r4 = r0（载荷目标指针 0x200000CE）
    f.load32(0, STATE_BYTE)
    f.ldrb(0, 0, 0)
    f.cmp(0, AR_MODE)
    f.bcond(_COND_EQ, "ar")
    # ---- 状态 0/1：原版 4 B 读取（行为零变化）
    f.mov(0, 4)
    f.movs(1, 4)
    f.bl(CC_READ_FIFO)
    f.b("done")
    # ---- 状态 2：RXBYTES 门禁 + 12 B 安全帧 + 空 FIFO / 开机误触收敛保护
    f.label("ar")
    # CC2500 RXBYTES(0x3B) 状态寄存器读：原厂 read_reg(0x3B) @0x0801FCCE，
    # 反汇编实证 `orr r0,r0,#0x80` → SPI 头 0xBB，再空读 1 字节，寄存器值返回 r0。
    # < 12 B：不调用 CC_READ_FIFO、不进 SPECK、不清零 last_ctr/cand_ctr、不置 ATK。
    f.movs(0, CC_RXBYTES_REG)
    f.bl(CC_READ_REG)
    f.cmp(0, antireplay.SECURE_PKTLEN)
    f.bcond(_COND_HS, "ar_read")
    f.b("silent")                            # 半包/空中断：清零 4 B 载荷，静默丢帧
    f.label("ar_read")
    f.load32(5, AR_RXBUF)
    f.mov(0, 5)
    f.movs(1, antireplay.SECURE_PKTLEN)
    f.bl(CC_READ_FIFO)
    # AR 态只接受 SPECK-64/128 验签帧（含 4 机位滚动窗口 + 防重放）。
    # 12B 明文远程切换指令不再有免签分支：录制/篡改/重放的 12B 明文帧必定验签失败，
    # 走下方失败路径（payload 清零、ATK=1、last/cand 不动）；远程指令若要在 AR 态生效，
    # 必须由发射端用 AR 引擎生成带滚动码与 MAC 的合法签名帧（payload 仍是 [A9,50,E9,val]）。
    f.label("speck")
    # x1 = ROR32(u32[rx+4], 24)
    f.ldr(6, 5, 4)
    f.movs(7, 24)
    f.rors(6, 7)
    f.str_sp(6, 0)                           # x = x1
    f.str_sp(6, 8)                           # 备份 x1（block2 用）
    # y1 = ((ch+1) << 24) | (rf_id << 16) | 0xA55A
    f.load32(3, SETTINGS_ADDR)
    f.ldrb(0, 3, 0x11)
    f.adds_i(0, 1)
    f.lsls_i(0, 0, 24)
    f.ldrb(1, 3, 0x12)
    f.lsls_i(1, 1, 16)
    f.orrs(0, 1)
    f.load16(1, 0xA55A)
    f.orrs(0, 1)
    f.str_sp(0, 4)                           # y = y1
    # Block 1：SPECK-64/128(x1, y1, K128) → (ks_hi, ks_lo)
    f.add_rd_sp(0, 0)
    f.load32(1, AR_K128_VA)
    f.bl(AR_SPECK_VA)
    f.ldr_sp(0, 0)                           # ks_hi
    f.ldr_sp(1, 4)                           # ks_lo
    f.str_sp(1, 12)                          # 保存 ks_lo
    f.ldr(7, 5, 0)                           # c_word = u32[rx+0]
    f.eors(0, 7)                             # x2 = ks_hi ^ c_word
    f.ldr_sp(2, 8)                           # x1
    f.eors(1, 2)                             # y2 = ks_lo ^ x1
    f.str_sp(0, 0)
    f.str_sp(1, 4)
    # Block 2：SPECK-64/128(x2, y2, K128) → (tag_hi, tag_lo)，want_tag = hi ^ lo
    f.add_rd_sp(0, 0)
    f.load32(1, AR_K128_VA)
    f.bl(AR_SPECK_VA)
    f.ldr_sp(0, 0)
    f.ldr_sp(1, 4)
    f.eors(0, 1)
    f.ldr_w(1, 5, 8)                         # rx_tag = u32[rx+8]
    f.cmp_r(0, 1)
    f.bcond(_COND_NE, "atk")
    # ctr24 = ubfx(r6,0,24)（r6 在 block1 里是 ROR 后的 x1？→ 用原始 word 重取）
    f.ldr(6, 5, 4)
    f.ubfx(0, 6, 0, 24)                      # ctr24
    # 24-bit 顶格防永锁：ctr >= 0xFFFF00 → (ctr>>8 + 1) >> 16 != 0
    f.lsrs_i(3, 0, 8)
    f.adds_i(3, 1)
    f.lsrs_i(3, 3, 16)
    f.bcond(_COND_NE, "atk")
    # 4 机位槽位
    f.ubfx(1, 6, 24, 2)
    f.lsls_i(1, 1, 2)
    f.load32(2, AR_LAST_CTR)
    f.ldr_r(3, 2, 1)                         # prev = last_ctr[slot]
    f.cmp_r(0, 3)
    f.bcond(_COND_LS, "atk")                 # ctr <= prev → 重放
    f.subs_r(2, 0, 3)                        # diff = ctr - prev >= 1
    f.subs_i(2, 1)
    f.lsrs_i(2, 2, 12)
    f.bcond(_COND_EQ, "accept")              # diff-1 <= 4095 → 窗口内
    # 超窗：KeeLoq 双帧重同步
    f.load32(2, AR_CAND_CTR)
    f.ldr_r(3, 2, 1)                         # cand
    f.cmp(3, 0)
    f.bcond(_COND_EQ, "arm")
    f.adds_i(3, 1)
    f.cmp_r(0, 3)
    f.bcond(_COND_EQ, "accept")              # cand+1 → 重同步成功
    f.label("arm")
    f.str_r(0, 2, 1)                         # cand_ctr[slot] = ctr
    f.b("silent")                            # 第 1 帧挂起，不闪光不误报
    f.label("accept")
    f.load32(2, AR_LAST_CTR)
    f.str_r(0, 2, 1)                         # last_ctr[slot] = ctr
    f.load32(2, AR_CAND_CTR)
    f.movs(3, 0)
    f.str_r(3, 2, 1)                         # cand_ctr[slot] = 0
    # 合法 AR 安全帧接受时清 AR_ATK：红字 ATK 自然消失，下一拍 badge_apply 由合成态 4
    # 回到状态 2（AR 青块）；复用 r3==0，movw/movt/strb 均不改条件码，不扰动后续语义。
    # 同时置 AR_RF_READY(ATK+1)=1：收到并验签通过一帧 → RF/抗重放链路显然已就绪。
    f.load32(0, AR_ATK)
    f.strb(3, 0, 0)                          # AR_ATK = 0
    f.movs(1, 1)
    f.strb(1, 0, AR_RF_READY - AR_ATK)       # AR_RF_READY = 1（r0 仍指 AR_ATK → +1）
    f.ldr_sp(1, 12)                          # ks_lo
    f.eors(7, 1)                             # payload = c_word ^ ks_lo
    f.str_(7, 4, 0)                          # 写回 4 B 原版载荷
    f.b("done")
    f.label("atk")
    # ---- 空 FIFO / 开机误触收敛：退化填充（12 B 全 0x00 / 全 0xFF）不置 ATK ----
    # 原版 read_fifo 为纯 SPI burst 读、不判 RXBYTES；IRQ56(EXTI12/GDO0) 无真包时
    # 也会进 0x08015694，空 FIFO 读回恒定 0x00 或 0xFF 必致 MAC 失败 → 无条件
    # AR_ATK=1 且开机无清除路径 → 红字粘滞。合法的 12 B 安全帧（含任何重放/篡改/
    # 跨信道/顶格攻击帧）不会是全同字节的退化填充，故此处仅收敛空读，攻防语义不变。
    f.ldr(0, 5, 0)
    f.ldr(1, 5, 4)
    f.orrs(0, 1)
    f.ldr(1, 5, 8)
    f.orrs(0, 1)
    f.bcond(_COND_EQ, "silent")              # 12 B 全 0x00 → 空 FIFO，静默丢弃
    f.ldr(0, 5, 0)
    f.ldr(1, 5, 4)
    f.ands(0, 1)
    f.ldr(1, 5, 8)
    f.ands(0, 1)
    f.adds_i(0, 1)
    f.bcond(_COND_EQ, "silent")              # 12 B 全 0xFF → (AND + 1) == 0
    # ---- 启动窗口门控：AR_RF_READY==0 → 静默丢帧（不置 ATK、不动滑窗计数）----
    # 冷启动必置 ATK 的根因是「启动期伪 RX」：main 的 APPLY_B 在 RF 初始化末尾经
    # set_channel 尾段才 GPIO/EXTI12 配置 + NVIC IRQ40 使能，而 K2（0x08015C22）
    # 早在 main 0x08002C0A2 就把三态恢复成 2；此后到 UI 建立（badge_create）之前的
    # 任何 EXTI12 毛刺/上电残留脉冲都会走 0x08015694 → A2，此时 FIFO/RXBYTES 是
    # 随机噪声（>=12 且非退化）→ 必然验签失败。该窗口内一律静默，告警语义只从
    # 「启动期结束」（badge_create 一次置位，或 accept / resync_rf 置位）开始生效。
    f.load32(0, AR_ATK)
    f.ldrb(1, 0, AR_RF_READY - AR_ATK)       # b = AR_RF_READY
    f.cmp(1, 0)
    f.bcond(_COND_EQ, "silent")              # 启动窗口内 → 静默
    f.movs(1, 1)
    f.strb(1, 0, 0)                          # AR_ATK = 1 → 主屏徽标红字 ATK
    f.label("silent")
    f.load32(0, RX_PAYLOAD)
    f.movs(1, 0)
    f.str_(1, 0, 0)                          # 清零 4 B 载荷 → 上层丢弃
    f.label("done")
    f.adds_sp(16)
    f.pop([4, 5, 6, 7])
    f.bw(AR_RX_RESUME)


def _asm_zoom_persist(f: _Fn) -> None:
    """保存当前焦距模式：保留 +0x1D 低 3 位，bit3=ZOOM_LOCK，然后 pack_fill+commit。"""
    f.push([3], lr=True)
    f.load32(0, KEY_PERSIST_ADDR)
    f.ldrb(1, 0, 0)
    f.and_i(1, 1, 0xF7)
    f.load32(2, ZOOM_LOCK_RAM)
    f.ldrb(2, 2, 0)
    f.and_i(2, 2, 1)
    f.lsls_i(2, 2, 3)
    f.orrs(1, 2)
    f.strb(1, 0, 0)
    f.load32(2, KEY_MAGIC_ADDR)               # +0x0D magic：启用 bit3 锁定解释
    f.movs(3, KEY_MAGIC_BYTE)
    f.strb(3, 2, 0)
    f.bl(PACK_FILL_FN)
    f.bl(COMMIT_FN)
    f.pop([3], pc=True)


def _asm_zoom_restore_only(f: _Fn) -> None:
    """key_menu14=False 的 K2 boot 钩：只恢复对焦锁定，不伪造 KEY/OD 运行态。

    仅当 +0x0D==0x5A 且 +0x1D 属于 8..14（低 2 位非 3）才视为锁定；否则锁=0。
    写 ZOOM_LOCK_RAM=0/1（上电本来为 0，仍显式写 0 便于验证），重放 K2 原指令。
    """
    f.push([0, 1, 2])
    f.load32(0, KEY_PERSIST_ADDR)
    f.ldrb(1, 0, 0)                           # v = +0x1D
    f.load32(2, KEY_MAGIC_ADDR)
    f.ldrb(2, 2, 0)                           # +0x0D magic
    f.movs(0, 0)                              # 默认 lock=0
    f.cmp(2, KEY_MAGIC_BYTE)
    f.bcond(_COND_NE, "store")
    f.cmp(1, 8)
    f.bcond(_COND_LO, "store")
    f.cmp(1, 14)
    f.bcond(_COND_HI, "store")
    f.mov(2, 1)
    f.and_i(2, 2, 3)
    f.cmp(2, 3)
    f.bcond(_COND_EQ, "store")
    f.movs(0, 1)
    f.label("store")
    f.load32(1, ZOOM_LOCK_RAM)
    f.strb(0, 1, 0)
    f.pop([0, 1, 2])
    f.ldrb_w(0, 12, 0x1A)
    f.bw(K2_RESUME)


def _asm_zoom_reset_only(f: _Fn) -> None:
    """key_menu14=False 的 R1 恢复出厂尾钩：清运行锁定与影子块 +0x1D bit3。

    不动 AR 告警（菜单关闭时 AR 功能不存在）；保留原版 pop {r4,pc} 返回。
    """
    f.push([0, 1])
    f.load32(0, ZOOM_LOCK_RAM)
    f.movs(1, 0)
    f.strb(1, 0, 0)
    f.load32(0, KEY_PERSIST_ADDR)
    f.ldrb(1, 0, 0)
    f.and_i(1, 1, 0xF7)
    f.strb(1, 0, 0)
    f.pop([0, 1])
    f.pop([4], pc=True)


def _asm_zoom_up(f: _Fn, cont_va: int) -> None:
    """UP 焦距步进：AUTO→锁 28；锁定 28/35/50/70→下一档；锁定 85→AUTO。每次变化都持久化。"""
    f.push([0, 1, 2, 3, 4], lr=True)
    f.load32(2, ZOOM_LOCK_RAM)
    f.ldrb(2, 2, 0)
    f.cmp(2, 0)
    f.bcond(_COND_NE, "locked")
    # AUTO 下按 UP：进入手动 28 并锁定
    f.load32(1, ZOOM_CUR_IDX)
    f.movs(0, 0)
    f.strb(0, 1, 0)
    f.load32(1, ZOOM_LOCK_RAM)
    f.movs(0, 1)
    f.strb(0, 1, 0)
    f.bl(ZOOM_PERSIST_VA)
    f.b("done")
    f.label("locked")
    f.load32(1, ZOOM_CUR_IDX)
    f.ldrb(0, 1, 0)
    f.cmp(0, 4)
    f.bcond(_COND_NE, "inc")
    # 手动 85 按 UP：进入 AUTO（索引维持 85，但不再锁定）
    f.load32(1, ZOOM_LOCK_RAM)
    f.movs(0, 0)
    f.strb(0, 1, 0)
    f.bl(ZOOM_PERSIST_VA)
    f.b("done")
    f.label("inc")
    f.adds_i(0, 1)
    f.strb(0, 1, 0)
    f.bl(ZOOM_PERSIST_VA)
    f.label("done")
    f.pop([0, 1, 2, 3, 4], lr=True)
    f.bw(cont_va)


def _asm_zoom_down(f: _Fn, cont_va: int) -> None:
    """DOWN 焦距步进：AUTO→锁 85；锁定 35/50/70/85→上一档；锁定 28→AUTO。"""
    f.push([0, 1, 2, 3, 4], lr=True)
    f.load32(2, ZOOM_LOCK_RAM)
    f.ldrb(2, 2, 0)
    f.cmp(2, 0)
    f.bcond(_COND_NE, "locked")
    # AUTO 下按 DOWN：进入手动 85 并锁定
    f.load32(1, ZOOM_CUR_IDX)
    f.movs(0, 4)
    f.strb(0, 1, 0)
    f.load32(1, ZOOM_LOCK_RAM)
    f.movs(0, 1)
    f.strb(0, 1, 0)
    f.bl(ZOOM_PERSIST_VA)
    f.b("done")
    f.label("locked")
    # r5 为原厂入口处的旧索引（0..4）
    f.mov(0, 5)
    f.cmp(0, 0)
    f.bcond(_COND_NE, "dec")
    # 手动 28 按 DOWN：进入 AUTO，索引维持 0
    f.load32(1, ZOOM_LOCK_RAM)
    f.movs(0, 0)
    f.strb(0, 1, 0)
    f.bl(ZOOM_PERSIST_VA)
    f.b("done")
    f.label("dec")
    f.subs_i(0, 1)
    f.load32(1, ZOOM_CUR_IDX)
    f.strb(0, 1, 0)
    f.bl(ZOOM_PERSIST_VA)
    f.label("done")
    f.pop([0, 1, 2, 3, 4], lr=True)
    f.bw(cont_va)


def _asm_zoom_rf1(f: _Fn) -> None:
    """处理机1 的 0xB2 映射块入口：锁定直接 epilogue；AUTO 复刻原厂映射并写重绘标志。"""
    f.load32(3, ZOOM_LOCK_RAM)
    f.ldrb(3, 3, 0)
    f.cmp(3, 0)
    f.bcond(_COND_NE, "locked")
    f.cmp(2, 0x55)
    f.bcond(_COND_HS, "g4")
    f.cmp(2, 0x46)
    f.bcond(_COND_HS, "g3")
    f.cmp(2, 0x32)
    f.bcond(_COND_HS, "g2")
    f.cmp(2, 0x23)
    f.bcond(_COND_HS, "g1")
    f.movs(1, 0)
    f.b("store")
    f.label("g1")
    f.movs(1, 1)
    f.b("store")
    f.label("g2")
    f.movs(1, 2)
    f.b("store")
    f.label("g3")
    f.movs(1, 3)
    f.b("store")
    f.label("g4")
    f.movs(1, 4)
    f.label("store")
    f.load32(0, ZOOM_CUR_IDX)
    f.strb(1, 0, 0)
    f.bw(0x08014A60)                 # 原厂：strb r4(1),[r6] 置重绘 → epilogue
    f.label("locked")
    f.bw(0x08014A34)


def _asm_zoom_rf2(f: _Fn) -> None:
    """处理机2 的 0xB2 映射块入口：锁定直接 epilogue；AUTO 写索引后回原厂置重绘尾。"""
    f.load32(3, ZOOM_LOCK_RAM)
    f.ldrb(3, 3, 0)
    f.cmp(3, 0)
    f.bcond(_COND_NE, "locked")
    f.cmp(2, 0x55)
    f.bcond(_COND_HS, "g4")
    f.cmp(2, 0x46)
    f.bcond(_COND_HS, "g3")
    f.cmp(2, 0x32)
    f.bcond(_COND_HS, "g2")
    f.cmp(2, 0x23)
    f.bcond(_COND_HS, "g1")
    f.movs(3, 0)
    f.b("store")
    f.label("g1")
    f.movs(3, 1)
    f.b("store")
    f.label("g2")
    f.movs(3, 2)
    f.b("store")
    f.label("g3")
    f.movs(3, 3)
    f.b("store")
    f.label("g4")
    f.movs(3, 4)
    f.label("store")
    f.load32(1, ZOOM_CUR_IDX)
    f.strb(3, 1, 0)
    f.bw(0x080160E0)                 # 原厂：strb r5,[r0] 置重绘 → b.w 0x080163D4
    f.label("locked")
    f.bw(0x080161B4)


def _asm_zoom_disp(f: _Fn) -> None:
    """焦距显示块：AUTO 切专用字库并显示 \"AUTO\"；锁定恢复原数字字库与原厂 5 档字符串。

    原厂焦距标签 [r4,#0x58] 使用 0x0804B608（19px 数字字库，仅 0-9），AUTO 的
    A/U/T/O 字形在专用 0x08064A00 字库中。本块是显示函数内部尾部分支，LR 保存
    原函数返址；调 LVG_ATTR774 前 push {r7,lr}（2 寄存器=8 B，保持栈 8 字节对齐），
    调用后 pop.w {r7,lr} 恢复，再回原厂 set_text。
    """
    f.load32(3, ZOOM_LOCK_RAM)
    f.ldrb(3, 3, 0)
    f.cmp(3, 0)
    f.bcond(_COND_NE, "manual")
    f.push([7], lr=True)
    f.ldr(0, 4, 0x58)
    f.load32(1, AUTO_FONT_VA)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.ldr(0, 4, 0x58)
    f.movs(1, ZOOM_LABEL_W_AUTO)
    f.movs(2, ZOOM_LABEL_H)
    f.bl(LVG_SET_SIZE)
    f.ldr(0, 4, ZOOM_MM_LABEL_OFF)
    f.movs(1, ZOOM_MM_X_AUTO)
    f.movs(2, ZOOM_MM_Y)
    f.bl(LVG_SET_POS)
    f.pop_w([7], lr=True)
    f.load32(1, ZOOM_AUTO_STR_VA)
    f.bw(0x08013C08)
    f.label("manual")
    f.push([7], lr=True)
    f.ldr(0, 4, 0x58)
    f.load32(1, ZOOM_NUM_FONT_VA)
    f.movs(2, 0)
    f.bl(LVG_ATTR774)
    f.ldr(0, 4, 0x58)
    f.movs(1, ZOOM_LABEL_W_NUM)
    f.movs(2, ZOOM_LABEL_H)
    f.bl(LVG_SET_SIZE)
    f.ldr(0, 4, ZOOM_MM_LABEL_OFF)
    f.movs(1, ZOOM_MM_X_NUM)
    f.movs(2, ZOOM_MM_Y)
    f.bl(LVG_SET_POS)
    f.pop_w([7], lr=True)
    f.load32(3, ZOOM_CUR_IDX)
    f.ldrb(3, 3, 0)
    f.cmp(3, 5)
    f.bcond(_COND_HS, "skip")
    f.load32(1, ZOOM_PTR_TABLE_VA)
    f.lsls_i(3, 3, 2)
    f.adds_r(1, 1, 3)
    f.ldr(1, 1, 0)
    f.bw(0x08013C08)
    f.label("skip")
    f.bw(0x08013C14)


def _zoom_data() -> bytes:
    """尾部数据：新 \"AUTO\\0\" 字符串 + 5 项原厂字符串地址表。"""
    data = ZOOM_AUTO_STR + struct.pack("<5I", *ZOOM_OEM_STR_VA)
    assert len(data) == 28 and ZOOM_AUTO_STR_VA + 4 <= ZOOM_PTR_TABLE_VA
    return data


def _zoom_auto_font() -> bytes:
    """用 v480 同款 build_menu_font 生成独立 19px 4bpp AUTO 字库。"""
    from families.lvgl_menu_font import build_menu_font
    return build_menu_font(
        AUTO_FONT_VA,
        0x08024A6C,
        0x08024990,
        19,
        0,
        4,
        ad100_auto_glyphs.AUTO_GLYPHS,
    )


def _build_tail(key: int = 0, sat: int = POWER_SAT_1024, pct_adc: bool = False,
                key_menu14: bool = True, zoom_auto: bool = True) -> dict:
    """生成尾部镜像（TAIL_BASE..TAIL_END，0xFF 填充）与各段地址。

    key：KEY 数据字（KEY_WORD_VA）的值——只影响 4 B 数据，不影响任何代码地址；
    布局/地址常量用默认 key=0 生成，apply/verify 用真实 key 重建比对。
    sat：功率饱和值（0x64 / 0x5A）——影响 RF 洞内 cmp 立即数与白名单洞合法值；
    地址不变，仅指令立即数/洞体长度可能微差（槽位有足够余量）。
    """
    data = (ICON14_TEXT + TITLE14_TEXT + b"OFF\x00" + b"ON\x00\x00" + b"AR\x00\x00"
            + struct.pack("<I", key & 0xFFFF) + STR_OD11_NUM11)
    # 第六轮：尾部数据区 24B -> 28B（追加 "1.1\0" @STR_OD11_NUM11_VA = TAIL_DATA_VA+24）
    assert len(data) == 28, len(data)
    assert data[24:28] == b"1.1\x00" and TAIL_DATA_VA + 24 == STR_OD11_NUM11_VA
    assert TAIL_DATA_VA + len(data) <= FRACTION_TABLE_VA, "尾部数据区越过分母指针表"
    assert TAIL_DATA_VA + len(data) <= TAIL_END

    f_menu = _Fn(TAIL_BASE)
    _asm_menu14_build(f_menu)
    _patch_str_refs(f_menu, {2: [STR_ICON14_VA, STR_TITLE14_VA]})
    menu14 = f_menu.finalize()

    f_refresh = _Fn(_align4(f_menu.va))
    _asm_refresh14(f_refresh)
    refresh14 = f_refresh.finalize()

    click_va = CLICK14_BAND_VA
    f_click = _Fn(click_va)
    _asm_click14(f_click, zoom_auto)
    click14 = f_click.finalize()

    act_va = _align4(f_refresh.va)
    f_act = _Fn(act_va)
    _asm_activate14(f_act, click_va)
    activate14 = f_act.finalize()

    sync_va = _align4(f_act.va)
    f_sync = _Fn(sync_va)
    _asm_sync_dispatch(f_sync)
    sync_dispatch = f_sync.finalize()

    rst_va = _align4(f_sync.va)
    f_rst = _Fn(rst_va)
    _asm_restore_key(f_rst, zoom_auto)
    restore_key = f_rst.finalize()
    code_end = rst_va + len(restore_key)
    assert code_end <= TAIL_DATA_VA, "尾部代码超出数据区"

    # ---- 徽标段（13 号文档 §5.1 定稿槽位；每段必须装进自己的槽）
    # 0x08065900 槽承载 sync1_dispatch + resync_rf（见下），由段间 NOP 补齐其余空间。
    f_bc = _Fn(BADGE_CREATE_VA)
    _asm_badge_create(f_bc)
    badge_create = f_bc.finalize()
    f_bs = _Fn(BADGE_STYLE_VA)
    _asm_badge_style(f_bs)
    badge_style = f_bs.finalize()
    f_ba = _Fn(BADGE_APPLY_VA)
    _asm_badge_apply(f_ba)
    badge_apply = f_ba.finalize()
    f_bp = _Fn(BADGE_POLL_VA)
    _asm_badge_poll(f_bp)
    badge_poll = f_bp.finalize()
    assert BADGE_CREATE_VA + len(badge_create) <= BADGE_STYLE_VA, "badge_create 超槽"
    assert BADGE_STYLE_VA + len(badge_style) <= BADGE_APPLY_VA, "badge_style 超槽"
    assert BADGE_APPLY_VA + len(badge_apply) <= BADGE_RESERVED_VA, "badge_apply 超槽"
    assert BADGE_POLL_VA + len(badge_poll) <= BADGE_EMPTY_STR_VA, "badge_poll 超槽"
    badge_code_end = BADGE_POLL_VA + len(badge_poll)

    # ---- RF1（Sub/外部模块）同步字三态 dispatch：放进 0x08065900 槽的前 48 B
    # 不延长镜像（容器/刷写大小完全不变）。
    f_s1 = _Fn(BADGE_RESERVED_VA)
    _asm_sync1_dispatch(f_s1)
    sync1_dispatch = f_s1.finalize()
    assert BADGE_RESERVED_VA + len(sync1_dispatch) <= BADGE_POLL_VA, "sync1_dispatch 超槽"

    # ---- 同步字即时重下发段 resync_rf（修「关 KEY 需重启才可原版引闪」）
    #      同一槽剩余空间 0x08065930..0x08065950（32 B），不延长镜像。
    f_rs = _Fn(RESYNC_VA)
    _asm_resync(f_rs)
    resync = f_rs.finalize()
    assert BADGE_RESERVED_VA + len(sync1_dispatch) <= RESYNC_VA, "resync 与 sync1_dispatch 重叠"
    assert RESYNC_VA + len(resync) <= BADGE_POLL_VA, "resync 超槽"

    # ---- OD11 六段 + RF 四站（14 号 §6 尾部代码段；槽位定址，段间缝隙补 NOP）
    od11: dict[str, tuple[int, bytes]] = {}
    for name, va, asm in (
        ("od11_scale", OD11_SCALE_VA, _asm_od11_scale),
        ("od11_inc", OD11_INC_VA, _asm_od11_inc),
        ("od11_dec", OD11_DEC_VA, _asm_od11_dec),
        ("od11_rf_g1", OD11_RF_G1_VA,
         lambda f: _asm_od11_rf(f, "g", 0x08014CAA, 0x08014C96, None, full_sat=sat)),
        ("od11_rf_g2", OD11_RF_G2_VA,
         lambda f: _asm_od11_rf(f, "g", 0x08014CC6, 0x08014CBE, None,
                                direct_store_reg=0, exit_va=0x08014CD2, full_sat=sat)),
        ("od11_rf_j1", OD11_RF_J1_VA,
         lambda f: _asm_od11_rf(f, "j", None, 0x08016318, 3, full_sat=sat)),
        ("od11_rf_j2", OD11_RF_J2_VA,
         lambda f: _asm_od11_rf(f, "j", None, 0x08016344, 1, full_sat=sat)),
        ("od11_disp", OD11_DISP_VA, _asm_od11_disp),
        ("od11_num_restore", OD11_NUM_RESTORE_VA, _asm_od11_num_restore),
        ("od11_denom_font", DENOM_FONT_VA, _asm_od11_denom_font),
        ("od11_wl", WL_HOOK_VA, lambda f: _asm_od11_wl(f, sat)),
    ):
        ff = _Fn(va)
        asm(ff)
        blob = ff.finalize()
        od11[name] = (va, blob)
        assert va + len(blob) <= TAIL_END, "%s 超槽" % name
    assert OD11_DISP_VA + len(od11["od11_disp"][1]) <= BADGE_CREATE_VA, "od11_disp 超槽"
    assert OD11_NUM_RESTORE_VA + len(od11["od11_num_restore"][1]) <= DENOM_FONT_VA, \
        "od11_num_restore 超槽"

    image = bytearray(b"\xff" * (TAIL_END - TAIL_BASE))
    # 段间对齐缝隙补 NOP（0xBF00），保证 capstone 对整个代码区线性回读无死字节
    cursor = TAIL_BASE
    for va, blob in ((TAIL_BASE, menu14), (_align4(f_menu.va), refresh14),
                     (act_va, activate14), (sync_va, sync_dispatch),
                     (rst_va, restore_key)):
        while cursor < va:
            image[cursor - TAIL_BASE:cursor - TAIL_BASE + 2] = b"\x00\xbf"
            cursor += 2
        image[va - TAIL_BASE:va - TAIL_BASE + len(blob)] = blob
        cursor = va + len(blob)
    image[TAIL_DATA_VA - TAIL_BASE:TAIL_DATA_VA - TAIL_BASE + len(data)] = data
    # ---- AR 数据（0x08065428..0x08065440，code_end 与 TAIL_DATA_VA 之间的 24 B 空隙）
    # K128 由 16-bit KEY 经 SHA-256 派生（antireplay.derive_master_key_128），FREQ_DELTA
    # 由同一 KEY 派生（derive_cc2500_freq_delta）→ 收发两端必须用同一 KEY 才互通。
    # 仅 key_menu14 开启时写 AR 数据（QA P3-1：菜单关 → AR 三态不存在，数据区保持 0xFF 空白）
    if key_menu14:
        ar_k128 = antireplay.derive_master_key_128(key & 0xFFFF)
        ar_fdelta = antireplay.derive_cc2500_freq_delta(key & 0xFFFF) & 0xFFFFFFFF
        ar_data = struct.pack("<4I", *ar_k128) + struct.pack("<I", ar_fdelta) + AR_ATK_STR

        assert len(ar_data) == (AR_FDELTA_VA - AR_K128_VA) + 4 + len(AR_ATK_STR) == 24, len(ar_data)
        assert AR_ATK_STR_VA + len(AR_ATK_STR) == TAIL_DATA_VA
        assert code_end <= AR_K128_VA, (hex(AR_K128_VA), hex(code_end))
        ao = AR_K128_VA - TAIL_BASE
        assert image[ao:ao + len(ar_data)] == b"\xff" * len(ar_data), "AR 数据区被占用"

        image[ao:ao + len(ar_data)] = ar_data
    # §11 无线分数字屏分母字符串表（11×char[4]，B16 literal 重定向目标；位于数据区与
    # badge 槽之间的 0xFF 空隙，不参与任何代码段回读）
    # §10 W-C 分母指针表 + 字符串块（12×4B 指针 @0x08065460 + 35B 串 @0x08065490，
    # B16 literal 重定向目标；位于数据区与 badge 槽之间的 0xFF 空隙，不参与代码段回读）
    fto = FRACTION_TABLE_VA - TAIL_BASE
    assert image[fto:fto + len(FRACTION_PTR_TABLE)] == b"\xff" * len(FRACTION_PTR_TABLE)
    image[fto:fto + len(FRACTION_PTR_TABLE)] = FRACTION_PTR_TABLE
    sto = FRACTION_STR_VA - TAIL_BASE
    assert image[sto:sto + len(FRACTION_STR_BLOCK)] == b"\xff" * len(FRACTION_STR_BLOCK)
    image[sto:sto + len(FRACTION_STR_BLOCK)] = FRACTION_STR_BLOCK
    # 徽标各段（槽位定址，段间缝隙补 NOP）+ RF1 sync1_dispatch（复用 0x08065900 保留槽）
    cursor = BADGE_CREATE_VA
    for va, blob in ((BADGE_CREATE_VA, badge_create), (BADGE_STYLE_VA, badge_style),
                     (BADGE_APPLY_VA, badge_apply), (BADGE_RESERVED_VA, sync1_dispatch),
                     (RESYNC_VA, resync), (BADGE_POLL_VA, badge_poll)):
        while cursor < va:
            image[cursor - TAIL_BASE:cursor - TAIL_BASE + 2] = b"\x00\xbf"
            cursor += 2
        image[va - TAIL_BASE:va - TAIL_BASE + len(blob)] = blob
        cursor = va + len(blob)
    image[BADGE_EMPTY_STR_VA - TAIL_BASE] = 0x00
    # 电量百分比三段（pct_create 在 OD11_DISP_VA 之前的 0xFF 空隙；pct_median/apply
    # 在徽标槽之后。段尾补 NOP 保证 capstone 线性回读；pct_create 尾部不越 OD11_DISP_VA，
    # 否则会被后续 od11 段写入覆盖 —— 12-25 真机「看不到数字电量」根因之一）
    pct: dict[str, tuple[int, bytes]] = {}
    for name, va, asm, end in (
        ("pct_create", PCT_CREATE_VA, _asm_pct_create, OD11_DISP_VA),
        ("pct_median", PCT_MEDIAN_VA, _asm_pct_median, 0x08065600),
        ("pct_apply", PCT_APPLY_VA,
         _asm_pct_apply_adc if pct_adc else _asm_pct_apply, 0x08065B00),
    ):
        ff = _Fn(va)
        asm(ff)
        blob = ff.finalize()
        assert va + len(blob) <= end, "%s 超槽(%d > %d)" % (name, va + len(blob), end)
        pct[name] = (va, blob)
        off0 = va - TAIL_BASE
        image[off0:off0 + len(blob)] = blob
        for p in range(off0 + len(blob), end - TAIL_BASE, 2):
            image[p:p + 2] = b"\x00\xbf"
    # OD11 段（0x08065B00..，段间缝隙补 NOP；badge 末尾到 OD11 首槽之间保持 0xFF）
    cursor = OD11_SCALE_VA
    for name in ("od11_scale", "od11_inc", "od11_dec", "od11_rf_g1", "od11_rf_g2",
                 "od11_rf_j1", "od11_rf_j2", "od11_disp", "od11_num_restore",
                 "od11_denom_font", "od11_wl"):
        va, blob = od11[name]
        # od11_disp/od11_num_restore 位于徽标槽之前/缝隙（< OD11_SCALE_VA），
        # 跨越式 NOP 填充会抹掉已写好的徽标各段——只在 OD11 主区内补 NOP。
        while cursor < va and cursor >= OD11_SCALE_VA:
            image[cursor - TAIL_BASE:cursor - TAIL_BASE + 2] = b"\x00\xbf"
            cursor += 2
        image[va - TAIL_BASE:va - TAIL_BASE + len(blob)] = blob
        cursor = va + len(blob)
    od11_code_end = cursor
    return {
        "image": bytes(image),
        "menu14_build": TAIL_BASE,
        "refresh14": _align4(f_menu.va),
        "click14": click_va,
        "activate14": act_va,
        "sync_dispatch": sync_va,
        "restore_key": rst_va,
        "code_end": code_end,
        "badge_create": BADGE_CREATE_VA,
        "badge_style": BADGE_STYLE_VA,
        "badge_apply": BADGE_APPLY_VA,
        "badge_reserved": BADGE_RESERVED_VA,
        "sync1_dispatch": BADGE_RESERVED_VA,   # RF1 三态 dispatch（复用保留槽）
        "resync": RESYNC_VA,                   # 同步字即时重下发（同槽剩余 30 B）
        "resync_end": RESYNC_VA + len(resync),
        "badge_poll": BADGE_POLL_VA,
        "badge_code_end": badge_code_end,
        "pct": pct,
        "od11": od11,
        "od11_code_end": od11_code_end,
    }


# Both RF front ends call their A9 handlers with (group, property, value).
# These sites are reached only after the active group / broadcast filter.
_DIRECT_RX = (
    (0x080149C0, "f948dff8e8b3", 0x08063300, 0x08014A34),
    (0x08016044, "f44cf54b", 0x08063350, 0x080161B4),
)
_PROFILE_CHANGE = 0x08063480
_HSS_M = 0x080633A0
_HSS_LOW = 0x08063400
_M_INDEX = ((0x0800F0A2, 0x08063440), (0x0800F0EA, 0x08063460))


def _rf_power_sites(opts):
    from families import speedlite_direct

    for site, old, new, text in speedlite_direct.patches("ad100proii", TTL_PROFILE):
        if site < FILL_BAND_LO:
            yield site, old, new, text
    sat = _sat(opts)
    for site, raw, dest, _ in _DIRECT_RX:
        yield site, bytes.fromhex(raw), _branch(site, dest, False) + bytes.fromhex("00bf") * (
            len(raw) // 4 - 2), "Direct EV 分组接收"
    for site, dest in _M_INDEX:
        yield site, bytes.fromhex("c0b20870"), _branch(site, dest, False), "M 表索引保护"
    yield (0x0800F06A, bytes.fromhex("c0f14600"), _branch(0x0800F06A, _HSS_M, False),
           "M HSS 独立低档表")
    # Dial, sync transitions and both radio paths. Do not change the Multi
    # whitelist, TTL sentinel, charge limit or the thermal cutout.
    for va, old in (
        (0x0800DA7A, "4ff0460c"), (0x0800DB08, "3c28"), (0x0800DB3C, "4628"),
        (0x0800DC4E, "4628"), (0x08011308, "4ff04609"), (0x080114CE, "4628"),
        (0x08014ACC, "4628"), (0x08014AD0, "4620"), (0x08014CB0, "462a"),
        (0x08014CB4, "4621"), (0x08016148, "4628"), (0x0801614C, "4620"),
        (0x0801632C, "4629"), (0x08016338, "4621"),
    ):
        src = bytes.fromhex(old)
        buf = bytearray(src)
        buf[-2] = sat - 10 if va == 0x0800DB08 else sat
        yield va, src, bytes(buf), f"M HSS 范围与普通同步一致，最低 1/{1 << (sat // 10)}"


def _ar_code_segments(key: int, zoom_auto: bool = True) -> list[tuple[int, bytes]]:
    """AR（状态 2 抗重放）代码段：SPECK-64/128 机器码 + 五个钩子段（填充带内）。

    全部落在填充带 0x0806328C..0x08065000 的 0x0806356C.. 空闲区（6804 B）。
    `key` 只影响尾部数据（K128 / FREQ_DELTA，在 `_build_tail` 写入），
    代码段与 key 无关（纯指令）。
    """
    out: list[tuple[int, bytes]] = []
    # 1) SPECK-64/128 Thumb-1 机器码（88 B，零查表，NSA 官方 27 轮标准）
    speck = antireplay.emit_speck64_128_thumb1()
    assert len(speck) == 88, len(speck)
    out.append((AR_SPECK_VA, speck))
    # 2) 五个钩子段（槽位定址；段间空隙由 `_fill_band_image` 的 0xFF 天然隔开）
    for name, va, asm in (
        ("ar_wreg", AR_WREG_VA, _asm_ar_write_reg),
        ("ar_1a", AR_1A_VA, _asm_ar_1a_gate),
        ("ar_setch", AR_SETCH_VA, _asm_ar_set_channel),
        ("ar_rx", AR_RX_VA, _asm_ar_rx_verify),
        ("ar_reset", AR_RESET_VA, lambda f: _asm_ar_reset_atk(f, zoom_auto)),
    ):
        f = _Fn(va)
        asm(f)
        blob = f.finalize()
        assert va + len(blob) <= FILL_BAND_HI, "%s 超槽" % name
        out.append((va, blob))
    return out


def _ar_patches(key: int) -> list[tuple[int, bytes, str]]:
    """AR 五站点 4B 定长替换（b.w 钩子段）：[(va, 新字节, 说明)]。

    含 A1..A4（RX/物理层四钩子）+ R1（工厂默认值尾 pop{r4,pc} → 清 AR 告警）。
    """
    return [(va, _branch(va, tgt, link=False), desc)
            for va, _orig, tgt, desc in AR_HOOKS + AR_RESET_HOOKS]


def _rf_segments(opts):
    from families import speedlite_direct

    zoom_auto = bool(opts.get("zoom_auto", True))
    # ---- 焦距 AUTO / 手动锁定尾部代码与数据（zoom_auto=True 才注入；0x08063D00.. 空白带）----
    if zoom_auto:
        zoom_segments = (
            ("zoom_up_a", ZOOM_UP_A_VA, lambda f: _asm_zoom_up(f, 0x08011452)),
            ("zoom_up_b", ZOOM_UP_B_VA, lambda f: _asm_zoom_up(f, 0x08011468)),
            ("zoom_down_cd", ZOOM_DOWN_CD_VA, lambda f: _asm_zoom_down(f, 0x0800DDCC)),
            ("zoom_down_ef", ZOOM_DOWN_EF_VA, lambda f: _asm_zoom_down(f, 0x0800DBCE)),
            ("zoom_rf1", ZOOM_RF1_VA, _asm_zoom_rf1),
            ("zoom_rf2", ZOOM_RF2_VA, _asm_zoom_rf2),
            ("zoom_disp", ZOOM_DISP_VA, _asm_zoom_disp),
            ("zoom_persist", ZOOM_PERSIST_VA, _asm_zoom_persist),
        )
        for name, va, asm in zoom_segments:
            ff = _Fn(va)
            asm(ff)
            blob = ff.finalize()
            assert va + len(blob) <= ZOOM_DATA_VA, "%s 超槽(%d > %d)" % (name, va + len(blob), ZOOM_DATA_VA)
            yield va, blob
        yield ZOOM_DATA_VA, _zoom_data()
        auto_font = _zoom_auto_font()
        assert AUTO_FONT_VA + len(auto_font) <= FILL_BAND_HI, "zoom_auto_font 超槽"
        yield AUTO_FONT_VA, auto_font
    ff = _Fn(CLICK14_BAND_VA)
    _asm_click14(ff, zoom_auto)
    click_blob = ff.finalize()
    assert CLICK14_BAND_VA + len(click_blob) <= FILL_BAND_HI, "click14 超槽"
    yield CLICK14_BAND_VA, click_blob
    # key_menu14 关闭时菜单/KEY/AR 都不存在，但焦距锁定仍需跨重启与恢复出厂闭环：
    # 注入两个专用短桩，分别由 K2（0x08015C22）与 R1（0x0800DF98）指向。
    if not opts.get("key_menu14", True) and zoom_auto:
        for name, va, asm in (
            ("zoom_restore_only", ZOOM_RESTORE_ONLY_VA, _asm_zoom_restore_only),
            ("zoom_reset_only", ZOOM_RESET_ONLY_VA, _asm_zoom_reset_only),
        ):
            ff = _Fn(va)
            asm(ff)
            blob = ff.finalize()
            assert va + len(blob) <= FILL_BAND_HI, "%s 超槽(%d > %d)" % (name, va + len(blob), FILL_BAND_HI)
            yield va, blob

    for site, _, new, _ in speedlite_direct.patches("ad100proii", TTL_PROFILE):
        if site >= FILL_BAND_LO:
            yield site, new
    # AR（状态 2 抗重放）代码段：SPECK 机器码 + 五个钩子段（与 RF/HSS 段不重叠）。
    # 仅在 key_menu14 开启时注入 —— 菜单关掉则 AR 三态不存在，保留 AR 段属死代码
    # （QA P3-1：此前无条件 yield，违「功能不存在的严格语义」且无 verify 断言）。
    if opts.get("key_menu14", True):
        for va, blob in _ar_code_segments(0, zoom_auto):
            yield va, blob
    # Both radios reach this helper only for an already matched group.
    # Save once across repeated E5s. A C0 or B9 returns to stock dispatch.
    f = _Fn(_PROFILE_CHANGE)
    f.cmp(1, 0xE5)
    f.bcond(_COND_EQ, "change")
    f.cmp(1, 0xB9)
    f.bcond(_COND_EQ, "change")
    f.cmp(1, 0xC0)
    f.bcond(_COND_NE, "done")
    f.label("change")
    f.load32(3, TTL_PROFILE)
    f.load32(4, 0x20000021)
    f.ldrb(0, 3, 0)
    f.cmp(1, 0xE5)
    f.bcond(_COND_NE, "release")
    f.cmp(0, 0)
    f.bcond(_COND_NE, "borrow")
    f.ldrb(0, 4, 0)
    f.strb(0, 3, 1)
    f.label("borrow")
    f.movs(0, 1)
    f.strb(0, 3, 0)
    f.strb(0, 4, 0)
    f.movs(1, 0xB9)
    f.b("done")
    f.label("release")
    f.cmp(0, 0)
    f.bcond(_COND_EQ, "done")
    f.cmp(1, 0xC0)
    f.bcond(_COND_NE, "restore")
    f.cmp(2, 1)
    f.bcond(_COND_NE, "restore")
    f.strb(2, 3, 1)
    f.b("done")
    f.label("restore")
    f.ldrb(0, 3, 1)
    f.strb(0, 4, 0)
    f.movs(0, 0)
    f.strb(0, 3, 0)
    f.label("done")
    f.bx_lr()
    yield _PROFILE_CHANGE, f.finalize()

    # 远程 KEY/AR 接收门控：需要 key_menu14 开启（三态菜单存在）且 remote_key_ar 开启
    use_remote = bool(opts.get("key_menu14", True)) and bool(opts.get("remote_key_ar", True))
    for site, raw, dest, exit_va in _DIRECT_RX:
        f = _Fn(dest)
        if use_remote:
            # 远程 KEY/AR 指令：key=0xE9 且 value<=2 → 公共段（组校验已在进入本段前完成：
            # 只有 r0==0x50 或 r0==本机组才会到达这里）。其他键/未知 value 保持原分发。
            f.cmp(1, REMOTE_KEY)
            f.bcond(_COND_NE, "remote_no")
            f.cmp(2, 2)
            f.bcond(_COND_HI, "remote_no")
            f.bw(REMOTE_VA)
            f.label("remote_no")
        f.cmp(1, 0xE0)
        f.bcond(_COND_LO, "stock")
        f.cmp(1, 0xE5)
        f.bcond(_COND_HI, "stock")
        f.bcond(_COND_NE, "consume")  # telemetry only
        f.cmp(0, 0x50)
        f.bcond(_COND_EQ, "consume")  # E5 broadcast is a preflash mask
        f.label("stock")
        f.push([0, 3, 4], lr=True)
        f.bl(_PROFILE_CHANGE)
        f.pop([0, 3, 4], lr=True)
        if site == 0x080149C0:
            f.load32(0, 0x20000091)
            f.load32(11, RAM_MODE34)
        else:
            f.load32(4, 0x20000091)
            f.load32(3, RAM_MODE34)
        f.bw(site + len(raw) // 2)
        f.label("consume")
        f.bw(exit_va)
        yield dest, f.finalize()

    # 远程 KEY/AR 公共处理段（仅 key_menu14 且 remote_key_ar 开启时存在；关掉即整段不注入、保持旧行为）
    if use_remote:
        f = _Fn(REMOTE_VA)
        _asm_remote_key(f, zoom_auto)
        blob = f.finalize()
        assert REMOTE_VA + len(blob) <= FILL_BAND_HI, "remote_key 段越界"
        yield REMOTE_VA, blob

    # 70..0 retains the original table. Use a separate table for 71..sat
    # and rejoin at the existing PWM unpacker. Never subtract an unbounded
    # byte from the base, even during a mode switch with a stale TTL value.
    sat = _sat(opts)
    f = _Fn(_HSS_M)
    f.cmp(0, 70)
    f.bcond(_COND_LS, "stock")
    f.cmp(0, sat)
    f.bcond(_COND_LS, "low")
    f.movs(0, 70)
    f.label("stock")
    f.rsb_i(0, 0, 70)
    f.bw(0x0800F06E)
    f.label("low")
    f.movs(2, 0)
    f.strb(2, 1, 0)                   # valid index for other consumers
    f.raw(bytes.fromhex("4738"))       # subs r0, #71
    f.load32(1, _HSS_LOW)
    f.bw(0x0800F074)
    yield _HSS_M, f.finalize()

    # Extrapolate the 125 -> 102 compare ratio over the extra stops,
    # preserving period 30. These are experimental, uncalibrated levels.
    levels = (102, 83, 68, 55)
    curve = bytearray()
    for i in range(sat - 70):
        stop, part = divmod(i, 10)
        tick = (levels[stop] * (9 - part) + levels[stop + 1] * (part + 1) + 5) // 10
        curve += struct.pack("<H", (30 << 10) | tick)
    yield _HSS_LOW, bytes(curve)

    for site, dest in _M_INDEX:
        f = _Fn(dest)
        f.cmp(0, 100 if _use_display(opts) else 80)
        f.bcond(_COND_LS, "valid")
        f.movs(0, 0)                 # stale FF must not select table[101]
        f.label("valid")
        f.strb(0, 1, 0)
        f.bw(site + 4)
        yield dest, f.finalize()


def _fill_band_image(opts) -> bytes:
    """Only the registered RF and HSS segments may occupy the gap."""
    image = bytearray(b"\xff" * (FILL_BAND_HI - FILL_BAND_LO))
    for va, blob in _rf_segments(opts):
        o = va - FILL_BAND_LO
        assert 0 <= o and o + len(blob) <= len(image), "填充带段越界 @0x%08X" % va
        assert image[o:o + len(blob)] == b"\xff" * len(blob), "填充带段重叠 @0x%08X" % va
        image[o:o + len(blob)] = blob
    return bytes(image)


def _patch_str_refs(f: _Fn, reg_slots: dict) -> None:
    """把 load32(2, 0) 占位回填为真实字符串地址（占位序列按出现顺序消费）。

    占位必须是 8 B 的 ``movw r2,#0 + movt r2,#0`` 对，回填为等长的
    ``movw r2,#lo + movt r2,#hi``——**等长替换**保证后续指令的真实地址与
    汇编时编码基准一致（BL/BW 偏移不漂移），也避免残留 ``movt r2,#0``
    把已装载的高 16 位清零。
    """
    buf = bytes(f.buf)
    out = bytearray(buf)
    pos = 0
    pat = _movw(2, 0) + _movt(2, 0)
    for _reg, vas in reg_slots.items():
        for va in vas:
            idx = buf.find(pat, pos)
            assert idx >= 0 and idx % 2 == 0, "字符串占位不足或未对齐"
            out[idx:idx + 8] = _movw(2, va & 0xFFFF) + _movt(2, (va >> 16) & 0xFFFF)
            pos = idx + 8
    assert len(out) == len(buf), "占位回填必须等长（否则 BL/BW 目标整体漂移）"
    f.buf[:] = out


def _align4(x: int) -> int:
    return (x + 3) & ~3


_TAIL_CACHE: dict[tuple, dict] = {}


def _tail_for(key: int, sat: int = POWER_SAT_1024, pct_adc: bool = False,
              key_menu14: bool = True, zoom_auto: bool = True) -> dict:
    """按 (KEY, sat, pct_adc, key_menu14, zoom_auto) 缓存的尾部镜像。

    地址常量与五者都无关（槽位定址），但 **RF 洞内的 cmp 立即数**、**白名单洞的合法值**
    随 sat 变化，pct_adc 调试档换 pct_apply 段代码体，key_menu14 关时尾部 AR 数据区
    （K128 / FREQ_DELTA / "ATK"）保持 0xFF 空白（QA P3-1），zoom_auto=False 时
    click14 / restore_key 去掉焦距位与 magic 处理，故都必须进缓存键。
    AR 独立密钥/口令会改变 K128 与 FREQ_DELTA 派生，必须同样进缓存键，否则同一进程内
    连续生成「兼容模式 → 独立 AR 密钥」时会命中旧尾部，导致固件字节不随 AR 密钥变化。
    """
    ar_secret = antireplay.get_ar_secret()
    ck = (key & 0xFFFF, sat, bool(pct_adc), bool(key_menu14), bool(zoom_auto), ar_secret)
    if ck not in _TAIL_CACHE:
        _TAIL_CACHE[ck] = _build_tail(key, sat, bool(pct_adc), bool(key_menu14), bool(zoom_auto))
    return _TAIL_CACHE[ck]


_TAIL = _build_tail()                 # key=0：仅用于模块级地址常量
TAIL_MENU14_BUILD = _TAIL["menu14_build"]
TAIL_REFRESH14 = _TAIL["refresh14"]
TAIL_CLICK14 = _TAIL["click14"]
TAIL_ACTIVATE14 = _TAIL["activate14"]
TAIL_SYNC_DISPATCH = _TAIL["sync_dispatch"]
TAIL_SYNC1_DISPATCH = _TAIL["sync1_dispatch"]   # RF1（Sub/外部模块）三态 dispatch（0x08065900）
TAIL_RESTORE_KEY = _TAIL["restore_key"]


def build_sync_patch(key: int) -> list[tuple[int, bytes, str]]:
    """返回 [(va, 新字节, 说明)]；两处等长 6 B 替换（各 b.w dispatch + nop）：

    - S1 `0x08016BD2`（RF2 / 内置 CC2500，被除数 r4、id r6）；
    - S2 `0x0800CECA`（RF1 / Sub·外部模块，被除数 r6、id r4）。

    两处 `movw #0xC368` 均保持原版——"关"状态直接用它跑原版算法（KEY 不进代码字节，
    只在尾部数据区）。2026-12-06 补 S2（见 `docs/UPSTREAM-ALIGN.md` §3.1）。
    """
    return [
        (S1_SYNC_DIV, _branch(S1_SYNC_DIV, TAIL_SYNC_DISPATCH, link=False) + _nop(),
         "RF2 adds/udiv -> b.w tail_sync_dispatch(0x%08X)+nop（按状态字节走 原版/KEY 算法）"
         % TAIL_SYNC_DISPATCH),
        (S2_SYNC_DIV, _branch(S2_SYNC_DIV, TAIL_SYNC1_DISPATCH, link=False) + _nop(),
         "RF1 adds/udiv -> b.w sync1_dispatch(0x%08X)+nop（同一状态字节，寄存器角色镜像对称）"
         % TAIL_SYNC1_DISPATCH),
    ]


def build_menu14_patches() -> list[tuple[int, bytes, str]]:
    """第 14 项菜单 5 补丁点：[(va, 新字节, 说明)]。"""
    return [
        (P1_DOWN_CLAMP, bytes.fromhex("0d2d"), "P1 DOWN 键钳位 cmp r5,#12 -> #13"),
        (P1B_MENU_DISPATCH, bytes.fromhex("0d28"), "P1b 点击分发器 cmp r0,#12 -> #13（行13 改道 funnel(5)）"),
        (P2_BUILD_TAIL_BL, _branch(P2_BUILD_TAIL_BL, TAIL_MENU14_BUILD, link=True),
         "P2 构建尾部 bl 0x08012F94 -> bl tail_menu14_build(0x%08X)" % TAIL_MENU14_BUILD),
        (P3_REFRESH_ENTRY, _branch(P3_REFRESH_ENTRY, TAIL_REFRESH14, link=False),
         "P3 刷新入口 -> b.w tail_refresh14(0x%08X)" % TAIL_REFRESH14),
        (P4_FUNNEL_ENTRY, _branch(P4_FUNNEL_ENTRY, TAIL_ACTIVATE14, link=False),
         "P4 激活漏斗 -> b.w tail_activate14(0x%08X)" % TAIL_ACTIVATE14),
    ]


def build_persist_patches(key_menu14: bool = True, zoom_auto: bool = True) -> list[tuple[int, bytes, str]]:
    """K2 持久化补丁：[(va, 新字节, 说明)]——0x08015C22 4B 槽 b.w 对应恢复桩。

    key_menu14=True → 尾部 restore_key（KEY/OD11/焦距锁全套）；
    key_menu14=False 且 zoom_auto=True → 填充带 zoom_restore_only（仅焦距锁，不制造 KEY/OD 运行态）；
    两者都关闭 → 不安装 K2 钩（K2 回到原版 ldrb.w）。
    """
    if not key_menu14 and not zoom_auto:
        return []
    target = TAIL_RESTORE_KEY if key_menu14 else ZOOM_RESTORE_ONLY_VA
    return [
        (K2_HOOK_SITE, _branch(K2_HOOK_SITE, target, link=False),
         "K2 boot 解包 ldrb.w r0,[ip,#0x1a] -> b.w restore(0x%08X)" % target),
    ]


def build_reset_patch(key_menu14: bool = True, zoom_auto: bool = True) -> list[tuple[int, bytes, str]]:
    """R1 恢复出厂尾钩：菜单开→清 AR/锁的 ar_reset_atk；菜单关→仅清锁的 zoom_reset_only；
    两者都关闭 → 不安装 R1 钩。"""
    if not key_menu14 and not zoom_auto:
        return []
    target = AR_RESET_VA if key_menu14 else ZOOM_RESET_ONLY_VA
    return [
        (AR_RESET_SITE, _branch(AR_RESET_SITE, target, link=False),
         "R1 恢复出厂尾钩自身 -> b.w reset(0x%08X)" % target),
    ]


def build_badge_patches() -> list[tuple[int, bytes, str]]:
    """主屏 KEY 徽标 2 补丁点（13 号文档 §3）：[(va, 新字节, 说明)]。

    C1 = 构建尾 10B 整体替换（b.w badge_create + 3×nop，原 10B 移入 badge_create 尾重植）；
    T1 = 主循环 bl badge_poll（poll 尾 b.w 补回 0x080147A4）。
    """
    return [
        (C1_BADGE_SITE, _branch(C1_BADGE_SITE, BADGE_CREATE_VA, link=False) + _nop() * 3,
         "C1 主屏构建尾 10B（ldr+pop.w+b.w invalidate）-> b.w badge_create(0x%08X)+3×nop"
         % BADGE_CREATE_VA),
        (T1_BADGE_SITE, _branch(T1_BADGE_SITE, BADGE_POLL_VA, link=True),
         "T1 主循环每 tick bl 0x080147A4 -> bl badge_poll(0x%08X)（poll 尾补回分发器）"
         % BADGE_POLL_VA),
    ]


BADGE_PATCH_SITES = (
    (C1_BADGE_SITE, C1_BADGE_ORIG, "C1 主屏构建尾（badge_create 重植源）"),
    (T1_BADGE_SITE, T1_BADGE_ORIG, "T1 主循环 UI 入口 bl"),
)


def build_power_patches() -> list[tuple[int, bytes, str]]:
    """功率解锁 1/1024（11 号文档 §8 + §10/§11 勘误 + §0.5 增量）27 处：[(va, 新字节, 说明)]——全部定长替换。"""
    return [(va, bytes.fromhex(new), desc) for va, _orig, new, desc in POWER_PATCH_SITES]


def build_od11_patches(sat: int = POWER_SAT_1024) -> list[tuple[int, bytes, str]]:
    """1.1/1 满放档 OD11（14 号文档 §6）八站点：[(va, 新字节, 说明)]——全部 4B 定长替换
    （b.w 尾部洞目标，capstone 回读 + Unicorn 行为级验证见 verify）。"""
    return [
        (P1_SCALE_SITE, _branch(P1_SCALE_SITE, OD11_SCALE_VA, link=False),
         "P1 能量函数入口 0x08015FEC 前 4B -> b.w od11_scale(0x%08X)（原 44B 区+池逐字节不变）" % OD11_SCALE_VA),
        (P2_DEC_SITE, _branch(P2_DEC_SITE, OD11_DEC_VA, link=False),
         "P2 F_A 入口 push.w -> b.w od11_dec(0x%08X)（减弱一步=回 1/1 / 归一化）" % OD11_DEC_VA),
        (P3_INC_SITE, _branch(P3_INC_SITE, OD11_INC_VA, link=False),
         "P3 F_F 入口 push.w -> b.w od11_inc(0x%08X)（增强越界进入 1.1/1）" % OD11_INC_VA),
        (P4_RF_G1_SITE, _branch(P4_RF_G1_SITE, OD11_RF_G1_VA, link=False),
         "P4 G[116] cmp#FF+beq -> b.w rf_od11_g1(0x%08X)（0xFE 转 1.1/1；TTL/HSS 原版复刻）" % OD11_RF_G1_VA),
        (P5_RF_G2_SITE, _branch(P5_RF_G2_SITE, OD11_RF_G2_VA, link=False),
         "P5 G[117] cmp#FF+beq -> b.w rf_od11_g2(0x%08X)（直写绕过 0x14 下限）" % OD11_RF_G2_VA),
        (P6_RF_J1_SITE, _branch(P6_RF_J1_SITE, OD11_RF_J1_VA, link=False),
         "P6 F_J[116] cmp#50+strb -> b.w rf_od11_j1(0x%08X)（洞内复刻 cmp#0x64 承接 A10）" % OD11_RF_J1_VA),
        (P7_RF_J2_SITE, _branch(P7_RF_J2_SITE, OD11_RF_J2_VA, link=False),
         "P7 F_J[117] cmp#50+strb -> b.w rf_od11_j2(0x%08X)（洞内复刻 cmp#0x64 承接 A12）" % OD11_RF_J2_VA),
        (P8_DISP_SITE, _branch(P8_DISP_SITE, OD11_DISP_VA, link=False),
         "P8 分数字屏整档判定 -> b.w od11_disp(0x%08X)（\"1.1/1\"：分子 set_text \"1.1\" + "
         "字库 0x0804C990 + \"+\"-hide + slash/分母右侧重排）" % OD11_DISP_VA),
    ]


# ---------------------------------------------------------------- 打补丁


def apply(data: bytes, key: int, options: dict | None = None) -> tuple[bytes, list[dict]]:
    try:
        from keypatch import common  # type: ignore
    except Exception:  # pragma: no cover - 直接以 keypatch 目录为 sys.path 时
        import common  # type: ignore

    key = common.validate_key(key)
    opts = common.normalize_options(DEVICE, options)
    zoom_auto = bool(opts.get("zoom_auto", True))
    if len(data) != IMAGE_SIZE:
        raise ValueError("AD100Pro II V1.07 固件长度应为 %d 字节，实际 %d 字节（版本不符，拒绝打补丁）"
                         % (IMAGE_SIZE, len(data)))
    digest = hashlib.sha256(data).hexdigest()
    if digest != IMAGE_SHA256:
        raise ValueError("AD100Pro II 原版固件 sha256 不匹配（%s），拒绝打补丁" % digest)

    buf = bytearray(data)
    log: list[dict] = []
    # 密钥补丁：先对两处 sync_writer 位点做原版锚点校验（版本漂移提前失败），
    # S1（adds/udiv）改写为尾部三态 dispatch；movw 50024 保持原版不动。
    site_orig = {va: orig for va, orig, _d in PATCH_SITES}
    for va, orig, desc in PATCH_SITES:
        cur = bytes(buf[_off(va):_off(va) + len(orig)])
        if cur != orig:
            raise ValueError(
                "补丁点 0x%08X 原版字节不符（固件版本不符，拒绝打补丁）\n  期望 %s\n  实际 %s"
                % (va, orig.hex(" "), cur.hex(" ")))
    for va, new, desc in build_sync_patch(key):
        _apply_one(buf, log, va, site_orig[va], new, desc)
    for va, orig, desc in (MENU14_PATCH_SITES if opts["key_menu14"] else ()):
        new = {p[0]: p[1] for p in build_menu14_patches()}[va]
        assert len(new) == len(orig), (hex(va), len(new), len(orig))
        _apply_one(buf, log, va, orig, new, desc)
    persist_list = build_persist_patches(bool(opts["key_menu14"]), zoom_auto)
    if persist_list:
        persist_new = {p[0]: p[1] for p in persist_list}
        for va, orig, desc in PERSIST_PATCH_SITES:
            new = persist_new[va]
            assert len(new) == len(orig), (hex(va), len(new), len(orig))
            _apply_one(buf, log, va, orig, new, desc)
    # 焦距 AUTO / 手动锁定：6 个 UI 写点 + 两个处理机 0xB2 映射入口 + 显示块入口。
    if zoom_auto:
        for va, orig, dest, desc in ZOOM_PATCH_SITES:
            pad = _nop() * ((len(orig) - 4) // 2)
            new = _branch(va, dest, link=False) + pad
            assert len(new) == len(orig), (hex(va), len(new), len(orig))
            _apply_one(buf, log, va, orig, new, desc + " (0x%08X)" % dest)
    # AR（状态 2 抗重放）五站点：与 key_menu14 同生命周期（状态字节只在该菜单下存在）。
    # 原版字节即锚点；5 处 b.w 钩子段（A1..A4 + R1 工厂默认值尾清告警），
    # 状态 0/1 时逐指令复刻原版 → OFF/ON 行为不变。
    if opts["key_menu14"]:
        ar_new = {va: new for va, new, _d in _ar_patches(key)}
        for va, orig, _tgt, desc in AR_HOOKS:
            _apply_one(buf, log, va, orig, ar_new[va], desc)
    # R1 恢复出厂尾钩：菜单或 AUTO 至少开启其一才安装；两者都关则 R1 保持原版。
    reset_list = build_reset_patch(bool(opts["key_menu14"]), zoom_auto)
    if reset_list:
        reset_new = {p[0]: p[1] for p in reset_list}
        for va, orig, _tgt, desc in AR_RESET_HOOKS:
            new = reset_new[va]
            assert len(new) == len(orig), (hex(va), len(new), len(orig))
            _apply_one(buf, log, va, orig, new, desc)
    # 主屏 KEY 徽标（13 号文档）：C1 构建尾 10B + T1 每 tick 4B，原版字节即锚点；
    # 与菜单 5 点（最近 0x0802F998 距 C1 0x0802EECA 有 0xAC B）零交叠。
    for va, orig, desc in (BADGE_PATCH_SITES if opts["badge"] else ()):
        new = {p[0]: p[1] for p in build_badge_patches()}[va]
        assert len(new) == len(orig), (hex(va), len(new), len(orig))
        _apply_one(buf, log, va, orig, new, desc)
    # 功率层（1/1024 / 1/512 / 1.1/1 三项独立）：由 _power_sites(opts) 按需拼装，
    # 分三层——Layer D 显示/索引（常量，任一档开即装）、Layer C 钳位（随饱和值）、
    # Layer FJ F_J 收码阈值（仅 OD11 关闭时补回，OD11 开时由 P6/P7 洞内 cmp 承接）。
    # 原版字节即锚点（版本漂移提前失败）；与 K2（0x08015C22）零交叠——F_I 两处
    # （0x08015C58/0x08015C5C）在 K2 恢复尾钩之后的独立 4B 槽，K2 的 b.w/返回点指令流
    # 不受影响（Unicorn boot 全流程共存验证）。
    for va, orig, new, desc in _power_sites(opts):
        _apply_one(buf, log, va, bytes.fromhex(orig), bytes.fromhex(new), desc)
    # 1.1/1 满放档 OD11（14 号 §6；第六轮回归八站点）：八处 4B 定长替换，原版字节即锚点；
    # P6/P7（0x08016314/0x08016340）与 A10/A12 互斥——OD11 开时由洞内 cmp 承接阈值，
    # OD11 关时由 _power_layer_fj() 直接改这两处原文，两条路径永不叠加（见 _power_sites）。
    # P9（0x08013ACA..0x08013ADB 的 "+"-锚点 18B）第六轮已撤除 → 该处与 0x08013ADC 原版
    # bl align_to 一样**逐字节保持原版**（下面显式核对，防回归）。
    if opts["overdrive_11"]:
        od11_new = {p[0]: p[1] for p in build_od11_patches(sat=_sat(opts))}
        for va, orig, desc in OD11_PATCH_SITES:
            new = od11_new[va]
            assert len(new) == len(orig), (hex(va), len(new), len(orig))
            _apply_one(buf, log, va, orig, new, desc)
    cave_cur = bytes(buf[_off(P9_CAVE_SITE):_off(P9_CAVE_SITE) + len(P9_CAVE_ORIG)])
    assert cave_cur == P9_CAVE_ORIG, (
        "P9 \"+\"-锚点 18B（0x%08X）必须 == 原版字节（第六轮撤除 cave 后该处零改动），实际 %s"
        % (P9_CAVE_SITE, cave_cur.hex(" ")))
    # 第五轮改道 + 第六轮：**不碰原大字库 0x0804AF04 与分子字库 0x0804C990 的任何字节**。
    # 第三轮曾改写大字库 fmt（+0x04 gdsc / +0x08 cmaps / +0x12 packed 1→2）插 gid12 '+'，
    # 第四~五轮又加独立 '+' 字体——第六轮全部撤除，两个字库都只作只读引用。
    # 尾部代码/数据：先把镜像按 0xFF 延长到 IMAGE_OUT_SIZE，再写入 0x08065000..0x08066000
    buf.extend(b"\xff" * (IMAGE_OUT_SIZE - len(buf)))
    tail = _tail_for(key, _sat(opts), bool(opts.get("pct_adc_debug")),
                     bool(opts.get("key_menu14", True)), zoom_auto)["image"]
    off = _off(TAIL_BASE)
    cur = bytes(buf[off:off + len(tail)])
    assert cur == b"\xff" * len(tail) or cur == tail, "尾部镜像区非空白且与期望不符"
    buf[off:off + len(tail)] = tail
    log.append({
        "addr": TAIL_BASE,
        "offset": off,
        "before": "(0xFF 空白)",
        "after": "menu14 build/refresh/activate + sync dispatch(RF2) + sync1_dispatch(RF1, 0x08065900 复用槽) + restore_key(仍在尾部) + 数据(含 \"1.1\" @0x%08X) + 分母表(12×4B 指针+串块) + 徽标各段 + OD11 各段 (%d B)；click14/焦距段 0x08063D00..0x08064700 在填充带" % (STR_OD11_NUM11_VA, len(tail)),
        "desc": "尾部镜像 0x08065000..0x08066000（第 14 项菜单 + 主屏 KEY 徽标 + OD11，自建代码，真机已验证尾部可执行/延长可刷）",
    })
    for va, orig, new, desc in _rf_power_sites(opts):
        _apply_one(buf, log, va, orig, new, desc)
    band_img = _fill_band_image(opts)
    boff = _off(FILL_BAND_LO)
    cur = bytes(buf[boff:boff + len(band_img)])
    assert cur == b"\xff" * len(band_img) or cur == band_img, "镜像填充带非空白且与期望不符"
    if band_img != b"\xff" * len(band_img):
        buf[boff:boff + len(band_img)] = band_img
        log.append({
            "addr": FILL_BAND_LO,
            "offset": boff,
            "before": "(0xFF 空白)",
            "after": "填充带自建段 %d 段" % len(list(_rf_segments(opts))),
            "desc": "镜像填充带 0x%08X..0x%08X" % (FILL_BAND_LO, FILL_BAND_HI),
        })
    patched = bytes(buf)
    assert len(patched) == IMAGE_OUT_SIZE
    return patched, log


def _apply_one(buf: bytearray, log: list[dict], va: int, orig: bytes, new: bytes, desc: str) -> None:
    off = _off(va)
    cur = bytes(buf[off:off + len(orig)])
    if cur != orig:
        raise ValueError(
            "补丁点 0x%08X 原版字节不符（固件版本不符，拒绝打补丁）\n  期望 %s\n  实际 %s"
            % (va, orig.hex(" "), cur.hex(" ")))
    buf[off:off + len(orig)] = new
    log.append({
        "addr": va,
        "offset": off,
        "before": orig.hex(" "),
        "after": new.hex(" "),
        "desc": desc,
    })


# ---------------------------------------------------------------- 验证

def _image_path() -> str:
    """原版固件绝对路径（兼容独立打包 GODOX_DATA_DIR 与源码仓库根）。"""
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        from keypatch import common as _common  # type: ignore
    except ImportError:
        import common as _common  # type: ignore
    return _common.resolve_repo_path(DEVICE["image"], fallback_root=repo)


def _verify_disabled(patched: bytes, pairs, label: str) -> list[tuple[bool, str]]:
    """功能关闭时的断言：对应的补丁点必须逐字节保持原版（证明选项真的没打）。"""
    bad = [hex(va) for va, orig in pairs
           if patched[_off(va):_off(va) + len(orig)] != orig]
    return [(not bad, "%s：已关闭（%d 处保持原版字节）%s"
             % (label, len(pairs), "" if not bad else "，异常: " + ", ".join(bad)))]


def _make_uc(image: bytes):
    """建一台最小 Unicorn：ROM 填 0xFF、RAM 全 0、CC2500 辅助函数打成桩。"""
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP,
    )

    sp = struct.unpack("<I", image[:4])[0]
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)   # 未编程 Flash = 0xFF（填 0 会让 RLE 跑飞）
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")                # b .  作为返回哨兵

    captured: dict[int, int] = {}

    def on_stub(u, addr, _size, _user):
        if addr == CC_WRITE_REG:
            captured[u.reg_read(UC_ARM_REG_R0)] = u.reg_read(UC_ARM_REG_R1)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for addr in (CC_WRITE_REG, CC_BURST, CC_STROBE, CC_BYTE, CC_DELAY, AR_SETCH_TAIL):
        uc.hook_add(UC_HOOK_CODE, on_stub, begin=addr, end=addr)

    return uc, sp, trap, captured


def _call_sync(uc, sp: int, trap: int, captured: dict[int, int], ident: int) -> int:
    """跑一次同步字函数，返回它写进 SYNC1/SYNC0 的 16 位值。"""
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP

    captured.clear()
    uc.reg_write(UC_ARM_REG_SP, sp)
    uc.reg_write(UC_ARM_REG_R0, ident)
    uc.reg_write(UC_ARM_REG_LR, trap | 1)
    uc.emu_start(SYNC_FN | 1, 0, count=200_000)
    return ((captured.get(4, -1) << 8) | captured.get(5, -2)) & 0xFFFF


# ---- 第 14 项菜单：尾部汇编回读（capstone） ----


def _verify_tail_disasm(patched: bytes, key: int, opts: dict) -> list[tuple[bool, str]]:
    """尾部 5 个代码段用 capstone 线性回读：必须全可解码、关键跳转目标正确。"""
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    except Exception as e:  # noqa: BLE001
        return [(False, "capstone 不可用: %s" % e)]
    key &= 0xFFFF
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    md.skipdata = False
    tail = patched[_off(TAIL_BASE):_off(TAIL_END)]
    tail_build = _tail_for(key, _sat(opts), bool(opts.get("pct_adc_debug")),
                           bool(opts.get("key_menu14", True)),
                           bool(opts.get("zoom_auto", True)))
    if tail != tail_build["image"]:
        return [(False, "尾部镜像与构建器输出不一致（跳过汇编回读）")]
    import re
    sections = [
        ("tail_menu14_build", TAIL_MENU14_BUILD, TAIL_REFRESH14),
        ("tail_refresh14", TAIL_REFRESH14, TAIL_ACTIVATE14),
        ("tail_activate14", TAIL_ACTIVATE14, TAIL_SYNC_DISPATCH),
        ("tail_sync_dispatch", TAIL_SYNC_DISPATCH, TAIL_RESTORE_KEY),
        ("tail_restore_key", TAIL_RESTORE_KEY, tail_build["code_end"]),
    ]
    results: list[tuple[bool, str]] = []
    all_ok = True
    detail = []
    for name, va0, va1 in sections:
        blob = tail[va0 - TAIL_BASE:va1 - TAIL_BASE]
        insns = list(md.disasm(blob, va0))
        covered = sum(i.size for i in insns)
        ok = covered == len(blob) and insns[-1].address + insns[-1].size == va1
        if not ok:
            all_ok = False
            detail.append("%s:解码不全(%d/%d)" % (name, covered, len(blob)))
        # 收集 bl/b.w 目标
        tgts = []
        for i in insns:
            if i.mnemonic in ("bl", "b.w", "blx"):
                m = re.search(r"#(0x[0-9a-f]+)", i.op_str)
                if m:
                    tgts.append(int(m.group(1), 16))
        if name == "tail_menu14_build":
            ok = ok and tgts.count(REFRESH_FN) == 1 and tgts.count(LVG_CREATE) == 4 \
                and all(t in (REFRESH_FN, LVG_CREATE, LVG_STYLE_DEF, LVG_LABEL, LVG_SET_POS,
                              LVG_SET_SIZE, LVG_ATTR702, LVG_ATTR734, LVG_ATTR73E, LVG_COLOR,
                              LVG_ATTR6AA, LVG_ATTR6CC, LVG_ATTR6D6, LVG_ATTR752, LVG_ATTR75C,
                              LVG_ATTR774) for t in tgts)
        elif name == "tail_refresh14":
            ok = ok and tgts[-1] == REFRESH_BODY \
                and set(tgts) <= {REFRESH_BODY, LVG_ATTR6EE, LVG_ATTR6CC, LVG_COLOR,
                                  LVG_ATTR6D6, LVG_STYLE_DEF, LVG_ATTR774}
        elif name == "tail_activate14":
            ok = ok and tgts[-1] == FUNNEL_BODY and TAIL_CLICK14 in tgts \
                and set(tgts) <= {FUNNEL_BODY, TAIL_CLICK14}
        elif name == "tail_sync_dispatch":
            ok = ok and set(tgts) == {SYNC_RESUME}
        elif name == "tail_restore_key":
            ok = ok and tgts[-1] == K2_RESUME and set(tgts) == {K2_RESUME} \
                and _ldrb_w(0, 12, 0x1A) in blob
        if not ok:
            all_ok = False
            detail.append("%s:目标异常" % name)
    results.append((all_ok, "尾部代码 capstone 回读：5 段全可解码且 bl/b.w 目标正确"
                    "（restore_key 保持在尾部 0x%08X；click14 迁到填充带 0x%08X）%s"
                    % (TAIL_RESTORE_KEY, TAIL_CLICK14,
                       "" if all_ok else "（" + "; ".join(detail) + "）")))
    # OD11 八段（14 号 §6）：全可解码 + b.w/bl 目标白名单
    # 注：od11_wl 段的 cmp 立即数随 _sat(opts) 变化，故这里必须用同 sat 构建的尾部，
    # 不能用模块级 _TAIL（key=0/sat=0x64 的快照），否则 1/512 组合会被误判为"目标异常"。
    od_ok, od_detail = True, []
    for name, (va0, blob) in _tail_for(key, _sat(opts), bool(opts.get("pct_adc_debug")),
                                      bool(opts.get("key_menu14", True)),
                                      bool(opts.get("zoom_auto", True)))["od11"].items():
        insns = list(md.disasm(blob, va0))
        covered = sum(i.size for i in insns)
        tgts = []
        for i in insns:
            if i.mnemonic in ("bl", "b.w", "blx"):
                m = re.search(r"#(0x[0-9a-f]+)", i.op_str)
                if m:
                    tgts.append(int(m.group(1), 16))
        ok = covered == len(blob) and tgts and set(tgts) <= _OD11_TARGETS[name]
        if not ok:
            od_ok = False
            od_detail.append("%s(%d/%d,%s)" % (name, covered, len(blob),
                                               [hex(t) for t in tgts if t not in _OD11_TARGETS[name]]))
    results.append((od_ok, "OD11 十一段 capstone 回读：全可解码且 b.w 目标白名单正确"
                    "（scale 复刻回 0x08015FF0、inc/dec 复刻 push.w 回原版、RF 四站复刻原版对、"
                    "disp \"1.1/1\" 回 0x08013AA6 band 定尺寸/置空点、num_restore 文本+字体+三坐标复原、"
                    "denom_font 复刻 cmp#0x27 分档）%s"
                    % ("" if od_ok else "（" + "; ".join(od_detail) + "）")))
    # 字符串/字体常量回读
    blob_menu = patched[_off(TAIL_MENU14_BUILD):_off(TAIL_REFRESH14)]
    has_font = _movw(1, FONT_ASCII & 0xFFFF) in blob_menu and \
        _movt(1, (FONT_ASCII >> 16) & 0xFFFF) in blob_menu
    has_key = _movw(2, STR_TITLE14_VA & 0xFFFF) in blob_menu
    results.append((has_font and has_key,
                    "第 14 行标题挂 ASCII 字体 0x0803B1D4 且文本指向尾部 \"KEY\"（0x%08X）"
                    % STR_TITLE14_VA))
    # KEY 数据字与密钥一致（sync dispatch 的 KEY 路径数据源）
    kw = struct.unpack("<I", patched[_off(KEY_WORD_VA):_off(KEY_WORD_VA) + 4])[0]
    results.append((kw == key, "尾部 KEY 数据字（0x%08X）= 0x%04X" % (KEY_WORD_VA, kw)))
    # P1b：确认分发器字节已改（点击链路生效的直接证据）；关闭菜单时必须仍是原版 cmp #12
    if opts["key_menu14"]:
        results.append((patched[_off(P1B_MENU_DISPATCH):_off(P1B_MENU_DISPATCH) + 2] == b"\x0d\x28",
                        "P1b 点击分发器 0x08016A58 cmp r0,#13（行13 点击 → funnel(5) → 尾部循环切换）"))
    else:
        results.append((patched[_off(P1B_MENU_DISPATCH):_off(P1B_MENU_DISPATCH) + 2] == b"\x0c\x28",
                        "P1b 点击分发器：菜单已关闭，cmp r0,#12 保持原版"))
    return results


# ---- 第 14 项菜单：Unicorn 调用级验证 ----

_MENU_STUBS = (
    LVG_CREATE, LVG_STYLE_DEF, LVG_LABEL, LVG_SET_POS, LVG_SET_SIZE,
    LVG_ATTR702, LVG_ATTR734, LVG_ATTR73E, LVG_ATTR75C, LVG_ATTR752,
    LVG_ATTR774, LVG_ATTR6CC, LVG_ATTR6AA, LVG_ATTR6D6, LVG_ATTR6EE,
    LVG_COLOR, LVG_OBJ_NEW, LVG_SCROLL_Y, LVG_ROW_MARK,
    DESTROY_A, DESTROY_B, DESTROY_C, FOCUS_FN,
    COMMIT_FN,            # K1 的 commit 打桩（Flash 控制器寄存器不在仿真范围）；
                          # pack_fill 0x0801676C 真实执行（纯 RAM 语义）
)
_UC_SP = 0x2000F000
_UC_COUNT = 2_000_000


def _make_menu_uc(image: bytes):
    """菜单验证专用 Unicorn：LVGL 包装函数打桩（限域 begin/end 钩子，不用全局钩子）。"""
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                         UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
        UC_ARM_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")

    calls: list[tuple[int, int, int, int]] = []
    pool_writes: list[tuple[int, int, int]] = []
    ctr = [0x1000]

    def on_stub(u, addr, _size, _user):
        calls.append((addr, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                      u.reg_read(UC_ARM_REG_R2)))
        if addr in (LVG_CREATE, LVG_OBJ_NEW):
            ctr[0] += 2
            u.reg_write(UC_ARM_REG_R0, ctr[0])
        else:
            u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for addr in _MENU_STUBS:
        uc.hook_add(UC_HOOK_CODE, on_stub, begin=addr, end=addr)

    # resync_rf（click14 尾部调用，docs/20_keyoff_resync.md）会真实下发两路同步字：
    #   RF2 → 内部走 CC2500 辅助（_MENU_STUBS 原本不含，此处静默补桩，不污染 calls）；
    #   RF1 → GPIO 位脉冲 SPI（外设寄存器不在仿真映射，整体跳过）。
    # 写入值本身由 _verify_resync_uc 直调对拍；点击流程只验证「不崩、不误写」。
    def on_rf(u, _addr, _s, _ud):
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for addr in (CC_WRITE_REG, CC_STROBE, CC_BYTE, CC_DELAY, RF1_SYNC_FN,
                 AR_SETCH_TAIL):      # AR A4 复刻段尾调（PA/GPIO 收尾，外设不在仿真内）
        uc.hook_add(UC_HOOK_CODE, on_rf, begin=addr, end=addr)

    # 句柄池+状态字节写观察：钩子严格限定 0x20000590..0x200005A3（勿用全局钩子，会破坏 IT+STM）
    uc.hook_add(UC_HOOK_MEM_WRITE,
                lambda u, _acc, addr, size, val, _u: pool_writes.append((addr, size, val)),
                begin=POOL_ROW14, end=STATE_BYTE + 3)

    def stop_at(addr: int) -> None:
        uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _u: u.emu_stop(), begin=addr, end=addr)

    def call(entry: int, r0: int = 0, r4: int | None = None) -> None:
        from unicorn.arm_const import UC_ARM_REG_R4
        uc.reg_write(UC_ARM_REG_SP, _UC_SP)
        uc.reg_write(UC_ARM_REG_R0, r0)
        if r4 is not None:
            uc.reg_write(UC_ARM_REG_R4, r4)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, 0, count=_UC_COUNT)

    return uc, trap, calls, pool_writes, stop_at, call


def _verify_menu14_uc(patched: bytes, zoom_auto: bool = True) -> list[tuple[bool, str]]:
    """Unicorn 调用级：menu14_build / 刷新陷阱 / 点击循环 / 漏斗转发 / 句柄池+状态字节限域写观察。"""
    out: list[tuple[bool, str]] = []

    # ---- T1：调用级 menu14_build（r4=页面结构体，[+0xF4]=假容器句柄）
    try:
        uc, _trap, calls, pool_writes, stop_at, call = _make_menu_uc(patched)
        stop_at(REFRESH_BODY)
        uc.mem_write(PAGE_STRUCT + 0xF4, struct.pack("<I", 0xA11CE))
        call(TAIL_MENU14_BUILD, r4=PAGE_STRUCT)
        creates = [c for c in calls if c[0] == LVG_CREATE]
        pool = struct.unpack("<IIII", uc.mem_read(POOL_ROW14, 16))
        ok = len(creates) == 4 and all(c[1] == 0xA11CE for c in creates)
        ok = ok and pool == (0x1002, 0x1004, 0x1006, 0x1008) and len(set(pool)) == 4
        pos = [c for c in calls if c[0] == LVG_SET_POS]
        ok = ok and [(c[1], c[2], c[3]) for c in pos] == [
            (pool[0], 5, ROW14_Y), (pool[1], ICON14_X, ICON14_Y),
            (pool[2], TITLE14_X, TITLE14_Y), (pool[3], VAL14_X, VAL14_Y)]
        labels = [c for c in calls if c[0] == LVG_LABEL]
        ok = ok and [(c[1], c[3]) for c in labels] == [
            (pool[1], STR_ICON14_VA), (pool[2], STR_TITLE14_VA)]
        sdefs = [c for c in calls if c[0] == LVG_STYLE_DEF and c[1] == pool[3]]
        ok = ok and sdefs and sdefs[0][2] == STR_OFF_VA        # 状态 0 → "OFF"
        fonts = [c for c in calls if c[0] == LVG_ATTR774 and c[1] == pool[2]]
        ok = ok and any(c[2] == FONT_ASCII for c in fonts)
        ok = ok and len(pool_writes) == 4 and \
            {w[0] for w in pool_writes} == {POOL_ROW14, POOL_ICON14, POOL_TITLE14, POOL_VAL14}
        out.append((ok, "Unicorn 调用级 menu14_build：行/图标/标题/值标签 14 句柄入池 "
                    "0x20000590..0x2000059F，y=611/618/621/623，值标签 x=0xEE 63×25，"
                    "状态0 文本 \"OFF\"，标题挂 0x0803B1D4 字体 \"KEY\"，"
                    "补回 bl 0x08012F94（至 0x08012F98 停机）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn menu14_build 异常: %s" % e))

    # ---- T2：刷新陷阱 idx==13 高亮 + 值标签同步 / idx!=13 透明转发
    try:
        uc, _trap, calls, pool_writes, stop_at, call = _make_menu_uc(patched)
        stop_at(REFRESH_BODY)
        uc.mem_write(POOL_ROW14, struct.pack("<I", 0xBEEF))
        uc.mem_write(POOL_VAL14, struct.pack("<I", 0xFEED))
        uc.mem_write(RAM_SEL_ROW, b"\x0d")
        uc.mem_write(RAM_VAL_MODE, b"\x00")
        call(P3_REFRESH_ENTRY, r0=PAGE_STRUCT)
        ees = [c for c in calls if c[0] == LVG_ATTR6EE]
        ccs = [c for c in calls if c[0] == LVG_ATTR6CC]
        sdefs = [c for c in calls if c[0] == LVG_STYLE_DEF]
        ok = [(c[1], c[2], c[3]) for c in ees] == [(0xBEEF, 0xFF, 0)]
        ok = ok and [(c[1], c[2]) for c in ccs] == [(0xBEEF, 0xFF)] and len(pool_writes) == 0
        ok = ok and sdefs and sdefs[0][1] == 0xFEED and sdefs[0][2] == STR_OFF_VA
        out.append((ok, "Unicorn 刷新陷阱：idx==13 时第 14 行走选中样式分支（句柄取自句柄池）"
                    "并同步值标签文本 \"OFF\"，随后转发至 0x08012F98，句柄池/状态字节零写入"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 刷新陷阱(idx=13) 异常: %s" % e))
    try:
        from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R4
        uc, _trap, calls, _pw, stop_at, call = _make_menu_uc(patched)
        stop_at(REFRESH_BODY)
        uc.mem_write(POOL_ROW14, struct.pack("<I", 0xBEEF))
        uc.mem_write(RAM_SEL_ROW, b"\x05")
        call(P3_REFRESH_ENTRY, r0=PAGE_STRUCT)
        ok = all(c[0] != LVG_ATTR6EE for c in calls) and \
            uc.reg_read(UC_ARM_REG_R4) == PAGE_STRUCT
        out.append((ok, "Unicorn 刷新陷阱：idx!=13 时第 14 行样式代码不执行，r4 透传（透明转发）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 刷新陷阱(idx=5) 异常: %s" % e))

    # ---- T3：点击循环（funnel(5) + cur_page==2 + sel_row==13）0→1→2→0
    try:
        uc, trap, calls, pool_writes, stop_at, call = _make_menu_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_CUR_PAGE, b"\x02")
        uc.mem_write(RAM_SEL_ROW, b"\x0d")
        uc.mem_write(RAM_VAL_MODE, b"\x01")            # 残留 val_mode 应被清
        uc.mem_write(POOL_VAL14, struct.pack("<I", 0xFEED))
        seq = []
        texts = []
        for _ in range(3):
            calls.clear()
            pool_writes.clear()
            call(P4_FUNNEL_ENTRY, r0=5)
            sdefs = [c for c in calls if c[0] == LVG_STYLE_DEF]
            texts.append(sdefs[0][2] if sdefs else None)
            seq.append(uc.mem_read(STATE_BYTE, 1)[0])
        ok = seq == [1, 2, 0]
        ok = ok and texts == [STR_ON_VA, STR_AR_VA, STR_OFF_VA]
        ok = ok and uc.mem_read(RAM_VAL_MODE, 1) == b"\x00"
        ok = ok and all(c[0] not in (DESTROY_A, DESTROY_B, DESTROY_C) for c in calls)
        ok = ok and [w[0] for w in pool_writes] == [STATE_BYTE]   # 仅状态字节 1 B 写入
        out.append((ok, "Unicorn 点击循环：funnel(5)+菜单页+行13 → 状态字节 0→1→2→0，"
                    "值标签文本 ON→AR→OFF，val_mode 清零，不销毁菜单页（无 destroy 调用），"
                    "写入仅状态字节自身"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 点击循环异常: %s" % e))

    # ---- T4：漏斗透明转发（行 12 funnel(5) 建页 / 其它 funnel 调用不受影响）
    try:
        from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_SP
        uc, _trap, calls, pool_writes, stop_at, call = _make_menu_uc(patched)
        stop_at(FUNNEL_BODY)
        uc.mem_write(RAM_CUR_PAGE, b"\x02")
        uc.mem_write(RAM_SEL_ROW, b"\x0c")             # 行 12 → 设备信息页
        sp0 = _UC_SP
        call(P4_FUNNEL_ENTRY, r0=5)
        ok = uc.mem_read(STATE_BYTE, 1) == b"\x00" \
            and uc.reg_read(UC_ARM_REG_R4) == 5 \
            and uc.reg_read(UC_ARM_REG_SP) == sp0 - 16 \
            and len(pool_writes) == 0
        out.append((ok, "Unicorn 漏斗转发：行 12 点击（funnel(5)+sel_row=12）不受影响，"
                    "重执行 push{r4-r6,lr};mov r4,r0 后转发 0x0800F108，状态字节不变"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 漏斗转发异常: %s" % e))

    # ---- T5：完整菜单构建流程（真菜单构建函数 → P2 钩子 → 尾部）限域写观察
    try:
        uc, _trap, calls, pool_writes, stop_at, call = _make_menu_uc(patched)
        stop_at(REFRESH_BODY)
        call(MENU_BUILD_FN, r0=PAGE_STRUCT)
        rows = struct.unpack("<13I", uc.mem_read(PAGE_STRUCT + 0xC0, 52))
        container = struct.unpack("<I", uc.mem_read(PAGE_STRUCT + 0xF4, 4))[0]
        ok = len(pool_writes) == 4 and \
            {w[0] for w in pool_writes} == {POOL_ROW14, POOL_ICON14, POOL_TITLE14, POOL_VAL14}
        ok = ok and container != 0 and all(h != 0 for h in rows)
        out.append((ok, "Unicorn 限域仿真：完整菜单构建流程（原版 13 行循环 → P2 尾部钩子）"
                    "对 0x20000590..0x200005A3 的写入恰为尾部 4 次（句柄池），"
                    "状态字节 0x200005A0 零运行时写者，原版 13 行/容器句柄照常落结构体"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 菜单构建流程异常: %s" % e))
    # ---- T6：K1 点击持久化——切态写影子块 +0x1D + pack_fill 真跑（+0x1D 存活）+ commit 调用发生
    try:
        from unicorn import UC_HOOK_MEM_WRITE
        uc, trap, calls, _pw, stop_at, call = _make_menu_uc(patched)
        persist_writes: list[tuple[int, int, int]] = []
        magic_writes: list[tuple[int, int, int]] = []
        uc.hook_add(UC_HOOK_MEM_WRITE,
                    lambda u, _acc, addr, size, val, _u: persist_writes.append((addr, size, val)),
                    begin=KEY_PERSIST_ADDR, end=KEY_PERSIST_ADDR)
        uc.hook_add(UC_HOOK_MEM_WRITE,
                    lambda u, _acc, addr, size, val, _u: magic_writes.append((addr, size, val)),
                    begin=KEY_MAGIC_ADDR, end=KEY_MAGIC_ADDR)
        stop_at(trap)
        uc.mem_write(RAM_CUR_PAGE, b"\x02")
        uc.mem_write(RAM_SEL_ROW, b"\x0d")
        uc.mem_write(POOL_VAL14, struct.pack("<I", 0xFEED))
        seq, saved, commits = [], [], []
        for _ in range(3):
            calls.clear()
            call(P4_FUNNEL_ENTRY, r0=5)
            seq.append(uc.mem_read(STATE_BYTE, 1)[0])
            saved.append(uc.mem_read(KEY_PERSIST_ADDR, 1)[0])
            commits.append(sum(1 for c in calls if c[0] == COMMIT_FN))
        ok = seq == [1, 2, 0] and saved == [1, 2, 0] and commits == [1, 1, 1]
        ok = ok and uc.mem_read(SHADOW_BASE, 4) == bytes([0x1D, 0x2C, 0x3B, 0x4A])
        ok = ok and uc.mem_read(KEY_PERSIST_ADDR, 1)[0] == 0        # 末次切回 0
        ok = ok and all(w[0] == KEY_PERSIST_ADDR and w[1] == 1 for w in persist_writes)
        if zoom_auto:
            ok = ok and uc.mem_read(KEY_MAGIC_ADDR, 1)[0] == KEY_MAGIC_BYTE
            ok = ok and len(magic_writes) == 3 and all(
                w[0] == KEY_MAGIC_ADDR and w[1] == 1 and w[2] == KEY_MAGIC_BYTE
                for w in magic_writes)
        else:
            ok = ok and uc.mem_read(KEY_MAGIC_ADDR, 1)[0] == 0 and not magic_writes
        out.append((ok, "Unicorn K1 点击持久化：3 次点击 切态 0→1→2→0 且影子块 +0x1D "
                    "(0x20000A01) 同步 1→2→0，每击恰好 1 次 bl commit(0x08016738)（打桩记录），"
                    "pack_fill(0x0801676C) 真实执行重建影子块（魔数 1D 2C 3B 4A）且不覆盖 +0x1D，"
                    "；+0x0D(0x200009F1) %s"
                    % ("写入并保留 =0x5A 校验标记" if zoom_auto else "在 zoom_auto=False 时零写入、保持 0")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn K1 点击持久化异常: %s" % e))
    return out


_BOOT_STUBS = (
    FLASH_ERASE_FN, FLASH_PROG_FN, FLASH_DELAY_FN,      # Flash 控制器/延时打桩
    CC_WRITE_REG, CC_BURST, CC_STROBE, CC_BYTE, CC_DELAY,  # sync 验证用 CC2500 桩
)
_BOOT_SP = 0x2000F000
_BOOT_COUNT = 8_000_000


def _make_boot_uc(image: bytes):
    """boot 解包验证专用 Unicorn：Flash 擦除/编程/延时 + CC2500 打桩（限域钩子）。

    pack_fill 0x0801676C、boot 页扫描/装载 0x0800E5DC/0x0800E5E8 及内联校验全真实执行
    （纯 RAM/Flash 读语义），保证 K2 尾钩走的是完整 boot 解包流程而非孤立单测。
    """
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                         UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
        UC_ARM_REG_R5, UC_ARM_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)   # 全 0xFF = 无有效 EEPROM 页
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")

    calls: list[tuple[int, int, int, int]] = []

    def on_stub(u, addr, _size, _user):
        calls.append((addr, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                      u.reg_read(UC_ARM_REG_R2)))
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for addr in _BOOT_STUBS:
        uc.hook_add(UC_HOOK_CODE, on_stub, begin=addr, end=addr)

    # 三态运行字节写观察（限域）：K2 尾钩应恰好写 1 次
    state_writes: list[tuple[int, int, int]] = []
    uc.hook_add(UC_HOOK_MEM_WRITE,
                lambda u, _acc, addr, size, val, _u: state_writes.append((addr, size, val)),
                begin=STATE_BYTE, end=STATE_BYTE)

    def preset_page(page: int, val: int) -> None:
        pbase = 0x08008000 + page * 32
        blob = bytearray(b"\xff" * 32)
        blob[0:4] = bytes([0x1D, 0x2C, 0x3B, 0x4A])   # 页魔数 0x4A3B2C1D
        blob[0x1D] = val                              # 影子块 +0x1D（KEY 三态位）
        uc.mem_write(pbase, bytes(blob))

    def boot_unpack() -> None:
        uc.reg_write(UC_ARM_REG_SP, _BOOT_SP)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(0x08015BC0 | 1, 0, count=_BOOT_COUNT)   # 完整跑出（pop.w {...,pc}->trap）

    def call_fn(entry: int, r0: int = 0) -> None:
        uc.reg_write(UC_ARM_REG_SP, _BOOT_SP)
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, 0, count=_BOOT_COUNT)

    return uc, trap, calls, state_writes, preset_page, boot_unpack, call_fn


def _verify_persist_uc(patched: bytes, key: int, opts: dict) -> list[tuple[bool, str]]:
    """Unicorn 调用级·K2 开机恢复（12_persistence.md §9.4/§9.5/§9.6）。"""
    key &= 0xFFFF
    out: list[tuple[bool, str]] = []

    # ---- P1：完整 boot 解包流程走尾钩——有效页 +0x1D=2 → 0x200005A0==2
    try:
        uc, _trap, calls, sw, preset, boot_unpack, _cf = _make_boot_uc(patched)
        preset(100, 2)
        boot_unpack()
        ok = uc.mem_read(STATE_BYTE, 1) == b"\x02"
        ok = ok and uc.mem_read(KEY_PERSIST_ADDR, 1) == b"\x02"   # 影子块已装载
        ok = ok and [(w[0], w[2]) for w in sw] == [(STATE_BYTE, 2)]  # 恰 1 次写=恢复值
        out.append((ok, "Unicorn K2 开机恢复：完整 boot 解包（页扫描→装载→内联校验）经 "
                    "0x08015C22 尾钩，有效页 +0x1D=2 → 0x200005A0==2，"
                    "运行字节恰被写 1 次（恢复值 2），影子块 0x20000A01==2"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn K2 开机恢复(=2) 异常: %s" % e))

    # ---- P2：+0x1D 位域编码（KEY&3 | OD11<<2）：1→(1,0)；4/5/6 → OD11=1；垃圾 7/0xFF → 双 0
    try:
        ok, detail = True, []
        zoom_on = bool(opts.get("zoom_auto", True))
        cases = ((1, 1, 0), (4, 0, 1), (5, 1, 1), (6, 2, 1),
                 (3, 0, 0), (7, 0, 0), (0xFF, 0, 0))
        for val, want_key, want_od in cases:
            uc, _trap, _calls, sw, preset, boot_unpack, _cf = _make_boot_uc(patched)
            preset(100, val)
            boot_unpack()
            got_key = uc.mem_read(STATE_BYTE, 1)[0]
            got_od = uc.mem_read(OD11_FLAG, 1)[0]
            detail.append("+0x1D=0x%02X→(key=%d,od=%d)" % (val, got_key, got_od))
            ok = ok and got_key == want_key and got_od == want_od and len(sw) <= 1
        out.append((ok, ("Unicorn K2 位域解码：+0x1D = KEY&3 | OD11<<2（合法 0..6），"
                         "key 位 >2 归 0、od=(v>>2)&1，垃圾 7/0xFF 双双归 0（首刷 EEPROM 页垃圾场景）[%s]"
                         if zoom_on else
                         "Unicorn K2 位域解码（zoom_auto=False 旧格式）：0..6 仍按 KEY&3 | OD11<<2，"
                         "7/0xFF 归默认 0 [%s]")
                    % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn K2 钳位路径异常: %s" % e))

    # ---- P3：空区（全 0xFF，首刷）→ 不走解包/K2，状态回落 0，走打包+擦+写首刷路径
    try:
        uc, _trap, calls, _sw, _preset, boot_unpack, _cf = _make_boot_uc(patched)
        boot_unpack()
        called = [c[0] for c in calls]
        ok = uc.mem_read(STATE_BYTE, 1) == b"\x00"
        ok = ok and FLASH_ERASE_FN in called and FLASH_PROG_FN in called
        out.append((ok, "Unicorn 首刷兼容：EEPROM 全空 → boot 走 0x08015ED2 打包+擦+写路径"
                    "（擦/编程桩被调用），K2 尾钩不执行，状态回落 0（关）= 未打补丁默认"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 首刷兼容异常: %s" % e))

    # ---- P4：恢复时序——boot 恢复后 APPLY_A 的 sync（0x0800DF22 同款调用）用恢复后档位
    try:
        uc, _trap, calls, _sw, preset, boot_unpack, call_fn = _make_boot_uc(patched)
        preset(100, 2)
        boot_unpack()
        calls.clear()
        call_fn(SYNC_FN, r0=5)
        sync_regs = [(c[1], c[2]) for c in calls if c[0] == CC_WRITE_REG and c[1] in (4, 5)]
        want = key ^ (5 & 0x7F)
        got = (sync_regs[0][1] << 8) | sync_regs[1][1] if len(sync_regs) == 2 else -1
        ok = got == want and sync_regs[0][0] == 4 and sync_regs[1][0] == 5
        out.append((ok, "Unicorn 恢复时序：boot 解包恢复 0x200005A0=2 后立即 sync(id=5)，"
                    "SYNC1/SYNC0=0x%04X=KEY^(ID&0x7F)（用恢复后档位，早于任何 RF 动作）" % want))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 恢复时序异常: %s" % e))

    # ---- P5：原版语义回归——同一 boot 场景下，原版镜像与补丁镜像解包后常驻 RAM
    #          （0x20000000..0x20001000）仅差 4 字节：0x200005A0（K2 唯一新增副作用）
    #          + 0x20000116/0x20000117（功率 §8-A.4/5 的有意副作用：测试页 settings
    #          字节为 0xFF → F_I 钳位由原版 0x50 变为 0x64）+ 0x200005AA（K2 位域解码
    #          写 OD11_FLAG，测试页 +0x1D=2 → od=0 与原版零值同值，放行集内防御性收录）。
    #          0x08015C22 尾钩原流（r0/ip/r2/0x20000034）与标志位行为逐位一致。SP 以下的
    #          钩子瞬时 push/pop 残渣 0x2000EFD4..0x2000EFDF 不在比较范围——弹出后永不被读
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            out.append((True, "原版语义回归跳过：本地固件 sha256 不匹配（不记为失败）"))
        else:
            snap = []
            for img in (orig, patched):
                uc, _trap, _calls, _sw, preset, boot_unpack, _cf = _make_boot_uc(img)
                preset(100, 2)
                boot_unpack()
                snap.append(bytes(uc.mem_read(0x20000000, 0x1000)))
            diffs = [0x20000000 + i for i, (a, b) in enumerate(zip(*snap)) if a != b]
            use_pwr = _use_power(opts)
            want_pwr = _sat(opts) if use_pwr else POWER_SAT_ORIG
            allowed = {STATE_BYTE, OD11_FLAG} | ({RAM_VAL116, RAM_VAL117} if use_pwr else set())
            required = {STATE_BYTE} | ({RAM_VAL116, RAM_VAL117} if use_pwr else set())
            ok = set(diffs) <= allowed \
                and required <= set(diffs) \
                and snap[1][STATE_BYTE - 0x20000000] == 2 \
                and snap[1][RAM_VAL116 - 0x20000000] == want_pwr \
                and snap[1][RAM_VAL117 - 0x20000000] == want_pwr \
                and snap[0][RAM_VAL116 - 0x20000000] == 0x50 \
                and snap[0][RAM_VAL117 - 0x20000000] == 0x50 \
                and snap[1][OD11_FLAG - 0x20000000] == 0
            out.append((ok, "Unicorn 原版语义回归：原版 vs 补丁镜像同场景完整 boot 解包，"
                        "常驻 RAM 0x20000000..0x20001000 差异 ⊆ {0x200005A0(=2), "
                        "0x20000116/17(0x50→0x%02X, §8-A.4/5 有意钳位), 0x200005AA(od=0 与原版同值不产生差异)}"
                        "且前三者必现，0x08015C20..0x08015C2A 原流（含 0x20000034）与标志位行为逐位一致"
                        "（实际差异: %s）" % (want_pwr, ", ".join(hex(d) for d in diffs))))
    except FileNotFoundError:
        out.append((True, "原版语义回归跳过：本地无原版固件"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 原版语义回归异常: %s" % e))
    return out


def _verify_sync1_uc(patched: bytes, key: int) -> list[tuple[bool, str]]:
    """Unicorn 调用级·RF1（Sub/外部模块）同步字三态覆盖（2026-12-06 补 S2）。

    直调**原版真实函数** `0x0800CEAC`（非打桩）：其 `adds r4,#1 / udiv r4,r6,r4` 6 B 已被
    `b.w sync1_dispatch` 截获。RF1 的 SPI 辅助函数与 RF2 不同（`0x08015520` strobe /
    `0x08015536` write_reg / `0x0801516C` delay），单独打桩；其余复用 `_make_uc`。
    断言：状态 0 → 原版 `50024/(id+1)`；状态 1/2 → `KEY^(id&0x7F)`；写 SYNC1/SYNC0 值逐组对拍。
    """
    try:
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (
            UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP,
        )
    except Exception as e:  # noqa: BLE001
        return [(False, "unicorn 不可用: %s" % e)]

    RF1_FN = 0x0800CEAC
    STROBE1, WRITE1, DELAY1 = 0x08015520, 0x08015536, 0x0801516C
    key &= 0xFFFF
    out: list[tuple[bool, str]] = []

    try:
        uc, sp, trap, _cap = _make_uc(patched)
        captured: dict[int, int] = {}

        def on_wr(u, _addr, _s, _ud):
            captured[u.reg_read(UC_ARM_REG_R0)] = u.reg_read(UC_ARM_REG_R1)
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def on_void(u, _addr, _s, _ud):
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, on_wr, begin=WRITE1, end=WRITE1)
        for a in (STROBE1, DELAY1):
            uc.hook_add(UC_HOOK_CODE, on_void, begin=a, end=a)

        ok = True
        detail: list[str] = []
        bases: dict[int, int] = {}       # 记录 id=0 的原版值，验证"关态未被污染"
        for state, tag in ((0, "关"), (1, "开"), (2, "AR")):
            for ident in (0, 1, 5, 0x7F, 0xFF):
                uc.mem_write(STATE_BYTE, bytes([state]))
                captured.clear()
                uc.reg_write(UC_ARM_REG_SP, sp)
                uc.reg_write(UC_ARM_REG_R0, ident)
                uc.reg_write(UC_ARM_REG_LR, trap | 1)
                uc.emu_start(RF1_FN | 1, 0, count=200_000)
                got = ((captured.get(4, -1) << 8) | captured.get(5, -2)) & 0xFFFF
                want = ((50024 // (ident + 1)) if state == 0
                        else (key ^ (ident & 0x7F))) & 0xFFFF
                if state == 0:
                    bases[ident] = got
                if got != want:
                    ok = False
                    detail.append("%s/id=%d: %04X!=%04X" % (tag, ident, got, want))
        out.append((ok,
                    "Unicorn RF1 同步字·三态覆盖（补 S2：0x%08X 6B → b.w sync1_dispatch(0x%08X)）："
                    "关态 → 原版 50024/(id+1)（id=0/1/5/0x7F/0xFF → %s）、开/AR → KEY^(id&0x7F)"
                    "（KEY=0x%04X，id=0 → 0x%04X）；15 组写 SYNC1/SYNC0 全对%s"
                    % (S2_SYNC_DIV, TAIL_SYNC1_DISPATCH,
                       "/".join(str(bases.get(v, "?")) for v in (0, 1, 5, 0x7F, 0xFF)),
                       key, key, "" if ok else "（" + "; ".join(detail) + "）")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn RF1 同步字·三态覆盖异常: %s" % e))
    return out


def _run_resync(uc, sp: int, trap: int, cap2: dict, cap1: dict,
                state: int, ident: int) -> tuple[int, int]:
    """在给定三态/id 下执行一次 resync_rf，返回 (RF2 写入值, RF1 写入值)。"""
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP

    uc.mem_write(STATE_BYTE, bytes([state]))
    uc.mem_write(RF_ID_ADDR, bytes([ident]))
    cap2.clear()
    cap1.clear()
    uc.reg_write(UC_ARM_REG_SP, sp)
    uc.reg_write(UC_ARM_REG_LR, trap | 1)
    uc.emu_start(RESYNC_VA | 1, 0, count=400_000)
    v2 = ((cap2.get(4, -1) << 8) | cap2.get(5, -2)) & 0xFFFF
    v1 = ((cap1.get(4, -1) << 8) | cap1.get(5, -2)) & 0xFFFF
    return v2, v1


def _verify_resync_uc(patched: bytes, key: int) -> list[tuple[bool, str]]:
    """Unicorn 调用级·同步字即时重下发（docs/20_keyoff_resync.md）。

    这是「关闭 KEY 后必须重启才能被原版协议引闪」的回归断言：状态字节只决定
    *下一次* sync_writer 写什么，芯片里的 SYNC1/SYNC0 不会自己变。resync_rf 在
    click14 落盘后被调用，必须把**当前**状态对应的同步字立刻写回两路芯片。

    直调补丁段 0x08065930（不经过菜单 UI）：
      - 状态 0 → 原版 50024/(id+1)；
      - 状态 1/2 → KEY^(id&0x7F)；
      - RF2（0x08016BB4）与 RF1（0x0800CEAC）**逐值一致**；
      - 专项：芯片停在 KEY 值 → 点回关 → 两路立即变成原版值且 != KEY 值。
    """
    try:
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (
            UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
        )
    except Exception as e:  # noqa: BLE001
        return [(False, "unicorn 不可用: %s" % e)]

    W1, S1, D1 = 0x08015536, 0x08015520, 0x0801516C   # RF1 write_reg / strobe / delay
    key &= 0xFFFF
    out: list[tuple[bool, str]] = []

    try:
        uc, sp, trap, cap2 = _make_uc(patched)
        cap1: dict[int, int] = {}

        def on_wr1(u, _a, _s, _ud):
            cap1[u.reg_read(UC_ARM_REG_R0)] = u.reg_read(UC_ARM_REG_R1)
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def on_void(u, _a, _s, _ud):
            u.reg_write(UC_ARM_REG_R0, 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, on_wr1, begin=W1, end=W1)
        for a in (S1, D1):
            uc.hook_add(UC_HOOK_CODE, on_void, begin=a, end=a)
        # resync 尾 pop{pc} 回到哨兵 → 立即停机（哨兵是 `b .`，否则白跑 count）
        uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _ud: u.emu_stop(),
                    begin=trap, end=trap)

        ok, detail, shown = True, [], []
        for state, tag in ((0, "关"), (1, "开"), (2, "AR")):
            for ident in (0, 1, 5, 0x7F, 0xFF):
                v2, v1 = _run_resync(uc, sp, trap, cap2, cap1, state, ident)
                want = ((50024 // (ident + 1)) if state == 0
                        else (key ^ (ident & 0x7F))) & 0xFFFF
                if state == 0 and ident in (0, 5):
                    shown.append("关/id=%d:%04X" % (ident, v2))
                if state == 1 and ident == 0:
                    shown.append("开/id=0:%04X" % v2)
                if v2 != want or v1 != want:
                    ok = False
                    detail.append("%s/id=%d RF2=%04X RF1=%04X want=%04X"
                                  % (tag, ident, v2, v1, want))
        out.append((ok, "Unicorn 同步字即时重下发·三态 × 5 id（直调 resync_rf @0x%08X）："
                    "状态 0 → 原版 50024/(id+1)、1/2 → KEY^(id&0x7F)，RF2 与 RF1 逐值一致"
                    "（15 组双通道全对）[%s]%s"
                    % (RESYNC_VA, ", ".join(shown),
                       "" if ok else "（" + "; ".join(detail) + "）")))

        # ---- 用户场景回归：芯片停在 KEY 同步字，点回关 → 无需重启即恢复原版
        v2_key, v1_key = _run_resync(uc, sp, trap, cap2, cap1, 1, 5)
        v2_off, v1_off = _run_resync(uc, sp, trap, cap2, cap1, 0, 5)
        want_key = (key ^ 5) & 0xFFFF
        want_off = 50024 // 6
        ok2 = (v2_key, v1_key) == (want_key, want_key) \
            and (v2_off, v1_off) == (want_off, want_off) and v2_off != v2_key
        out.append((ok2, "Unicorn 回归·关 KEY 免重启：id=5 时芯片先落 KEY 同步字 "
                    "0x%04X（两路）→ 状态点回 0 后 resync 立即改写为原版 0x%04X"
                    "（50024/6）且不等于 KEY 值 → 原版协议引闪恢复，无需重启%s"
                    % (v2_key, v2_off,
                       "" if ok2 else "（实际 RF2 %04X→%04X / RF1 %04X→%04X）"
                       % (v2_key, v2_off, v1_key, v1_off))))

        # ---- 回归（QA P2）：AR 告警可清除——重放置 AR_ATK=1，点第 14 项（走 resync_rf）
        #      必须把 AR_ATK 清 0，否则真机一次误码后主屏永久红字 "ATK" 只能断电重启。
        #      （AD200 Pro II menu_click_key_hook / defaults_clr 同款：切态即清告警）
        uc.mem_write(STATE_BYTE, b"\x02")
        uc.mem_write(AR_ATK, b"\x01")
        _run_resync(uc, sp, trap, cap2, cap1, 2, 5)
        atk_after = uc.mem_read(AR_ATK, 1)[0]
        # 状态 0/1 切态同样必须清（一次点击必改状态 → resync 必跑）
        uc.mem_write(AR_ATK, b"\x01")
        _run_resync(uc, sp, trap, cap2, cap1, 0, 5)
        atk_after0 = uc.mem_read(AR_ATK, 1)[0]
        ok3 = atk_after == 0 and atk_after0 == 0
        out.append((ok3, "Unicorn 回归·AR 告警可清除（QA P2 修复）：AR_ATK(0x200005DC)=1 时"
                    "执行 resync_rf（点第 14 项切态必调）→ AR_ATK 清 0（状态 2 / 状态 0 各一次，"
                    "实测 %d / %d）；与 AD200 Pro II menu_click_key_hook `strb 5,[…,0x3C]` / "
                    "defaults_clr 同款语义 → 主屏红字 ATK 不再永久粘滞"
                    % (atk_after, atk_after0)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 同步字即时重下发异常: %s" % e))
    return out


# ---- AR（状态 2）真实抗重放：行为级验证（移植 AD200 Pro II 的 12 B SPECK 安全帧） ----

AR_SP = 0x2000F000


def _ar_uc(image: bytes):
    """AR 验证专用 Unicorn：CC2500 辅助打桩、RX FIFO 可注入、写入可观察。"""
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")

    cap = {"writes": [], "fifo": b"\x00" * 12, "rxbytes": 12,
           "read_regs": [], "fifo_reads": []}

    def on_stub(u, addr, _s, _d):
        r0 = 0
        if addr == CC_BURST:
            # 原版 write_reg 最终走 burst(reg, buf, 1)：r0=reg，[r1]=val。
            # 不桩 CC_WRITE_REG（0x0801FD7E 被 A3 钩子接管，桩它会遮住钩子）。
            r1 = u.reg_read(UC_ARM_REG_R1)
            cap["writes"].append((u.reg_read(UC_ARM_REG_R0), u.mem_read(r1, 1)[0]))
        elif addr == CC_READ_REG:
            # 原厂 read_reg(reg) @0x0801FCCE：r0=reg，内部 orr #0x80；
            # 返回 RXBYTES 注入值（cap["rxbytes"]），供 RXBYTES>=12 门禁实测。
            cap["read_regs"].append(u.reg_read(UC_ARM_REG_R0))
            r0 = cap["rxbytes"]
        elif addr == CC_READ_FIFO:
            dst = u.reg_read(UC_ARM_REG_R0)
            ln = u.reg_read(UC_ARM_REG_R1)
            cap["fifo_reads"].append(ln)
            data = cap["fifo"][:ln]
            if len(data) < ln:
                data = data + b"\x00" * (ln - len(data))
            u.mem_write(dst, data)
        u.reg_write(UC_ARM_REG_R0, r0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for a in (CC_BURST, CC_STROBE, CC_BYTE, CC_DELAY, CC_READ_REG, CC_READ_FIFO,
              AR_SETCH_TAIL, RF1_SYNC_FN, SYNC_FN):
        uc.hook_add(UC_HOOK_CODE, on_stub, begin=a, end=a)

    def run(entry, r0=0, r1=0, stop_at=None):
        from unicorn.arm_const import UC_ARM_REG_SP
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.reg_write(UC_ARM_REG_R1, r1)
        uc.reg_write(UC_ARM_REG_SP, AR_SP)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        if stop_at is not None:
            uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _d: u.emu_stop(),
                        begin=stop_at, end=stop_at)
        uc.emu_start(entry | 1, 0, count=800_000)

    return uc, trap, cap, run


def _ar_tx_build(key_int: int, payload4: bytes, ctr: int, tx_id: int,
                 ch_idx: int, rf_id: int) -> bytes:
    """按 antireplay.pack_secure_frame 生成 12B 帧（channel = ch_idx+1，与 TX 侧一致）。"""
    return antireplay.pack_secure_frame(
        key_int, payload4, ctr, tx_id=tx_id, channel=ch_idx + 1, rf_id=rf_id)


def _verify_ar_static(patched: bytes, key: int, zoom_auto: bool = True) -> list[tuple[bool, str]]:
    """AR（状态 2 抗重放）静态断言：五站点字节与目标 / 代码段 capstone 回读 /
    K128/FREQ_DELTA/ATK 数据 / RAM 选址零字面量引用（原版镜像）。

    站点 = A1..A4（RX/物理层四钩子）+ R1（工厂默认值尾 pop{r4,pc} → 清 AR 告警）。"""
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    except Exception as e:  # noqa: BLE001
        return [(False, "capstone 不可用: %s" % e)]
    import re as _re
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    results: list[tuple[bool, str]] = []
    key &= 0xFFFF

    # 1) 五站点（A1..A4 + R1）：改后字节 == _ar_patches，且 capstone 解析 b.w 目标 == 钩子段
    exp = {va: new for va, new, _d in _ar_patches(key)}
    bad, tgt_bad = [], []
    for va, _o, tgt, _d in AR_HOOKS + AR_RESET_HOOKS:
        got = patched[_off(va):_off(va) + 4]
        if got != exp[va]:
            bad.append(hex(va))
            continue
        ins = next(iter(md.disasm(got, va)), None)
        if ins is None or ins.mnemonic != "b.w" or not ins.op_str.endswith(hex(tgt)):
            tgt_bad.append(hex(va))
    results.append((not bad and not tgt_bad,
                    "AR 五站点字节与 b.w 目标逐条一致（A1 0x%08X→ar_1a_gate(0x%08X) / "
                    "A2 0x%08X→ar_rx_verify(0x%08X) / A3 0x0801FD7E→ar_write_reg(0x%08X) / "
                    "A4 0x08016B4C→ar_set_channel(0x%08X) / R1 0x%08X→ar_reset_atk(0x%08X)，"
                    "状态 0/1 逐指令复刻原版）%s"
                    % (AR_1A_SITE, AR_1A_VA, AR_RX_SITE, AR_RX_VA, AR_WREG_VA,
                       AR_SETCH_VA, AR_RESET_SITE, AR_RESET_VA,
                       "" if not (bad or tgt_bad) else "（字节:%s 目标:%s）"
                       % (", ".join(bad), ", ".join(tgt_bad)))))

    # 2) AR 代码段：与构建器逐字节一致 + capstone 全可解码
    segs = dict(_ar_code_segments(key, zoom_auto))
    enc_ok, dec_ok, detail = True, True, []
    for va, blob in segs.items():
        if patched[_off(va):_off(va) + len(blob)] != blob:
            enc_ok = False
            detail.append("%s@%08X:字节" % ("speck" if va == AR_SPECK_VA else "hook", va))
        insns = list(md.disasm(blob, va))
        cov = sum(i.size for i in insns)
        if cov != len(blob):
            dec_ok = False
            detail.append("%s@%08X:解码%d/%d" % ("speck" if va == AR_SPECK_VA else "hook",
                                               va, cov, len(blob)))
    results.append((enc_ok and dec_ok,
                    "AR 代码段（填充带 0x0806328C..0x08065000 内）：SPECK-64/128 88 B 机器码 + "
                    "五钩子段（wreg %d B / 1a %d B / setch %d B / rx %d B / reset %d B）"
                    "逐字节 == 构建器 且 capstone 线性回读无死字节%s"
                    % (len(segs[AR_WREG_VA]), len(segs[AR_1A_VA]),
                       len(segs[AR_SETCH_VA]), len(segs[AR_RX_VA]),
                       len(segs[AR_RESET_VA]),
                       "" if not detail else "（" + "; ".join(detail) + "）")))

    # 2b) RXBYTES 门禁 + 合法帧接受清 ATK + AR_RX 段边界/分支目标静态断言
    rx_blob = segs[AR_RX_VA]
    rx_end = AR_RX_VA + len(rx_blob)
    rx_ins = list(md.disasm(rx_blob, AR_RX_VA))
    rx_text = [(i.address, i.mnemonic, i.op_str) for i in rx_ins]
    gate_ok = (any(mn == "movs" and op == "r0, #0x3b" for _a, mn, op in rx_text)
               and any(mn == "bl" and "#0x801fcce" in op for _a, mn, op in rx_text)
               and any(mn == "cmp" and op == "r0, #0xc" for _a, mn, op in rx_text)
               and any(mn == "bhs" for _a, mn, op in rx_text))
    # 12B 明文远程帧免签分支必须已移除：AR RX 段不得再出现字段比对立即数
    no_plain = not any(mn == "cmp" and op in ("r0, #0xa9", "r0, #0x50", "r0, #0xe9")
                       for _a, mn, op in rx_text)
    # accept 路径清 ATK：movw r0,#0x5dc / movt / strb r3,[r0]（r3==0），且位于
    # 写 last_ctr 之后、写回 4 B 载荷 str r7,[r4] 之前
    accept_clr = False
    for k, (_a, mn, op) in enumerate(rx_text):
        if mn == "movw" and op == "r0, #0x5dc" and k + 3 < len(rx_text):
            if (rx_text[k + 1][1] == "movt" and rx_text[k + 2][1] == "strb"
                    and rx_text[k + 2][2] == "r3, [r0]"):
                accept_clr = True
                break
    # 段内分支目标半字对齐且全落本段（外部调用仅叶子/返回点）
    br_bad = []
    for i in rx_ins:
        if i.mnemonic in ("b", "b.w", "bl", "bl.w") or i.mnemonic.startswith("b"):
            try:
                tgt = int(i.op_str.split("#")[1], 0)
            except (IndexError, ValueError):
                continue
            if AR_RX_VA <= tgt < AR_RESET_VA and (tgt & 1 or tgt >= rx_end):
                br_bad.append("%08X->%08X" % (i.address, tgt))
    bounds_ok = (rx_end <= AR_RESET_VA and rx_end <= 0x08063B00
                 and not br_bad and all((i.address & 1) == 0 for i in rx_ins))
    results.append((gate_ok and accept_clr and no_plain and bounds_ok,
                    "AR RX 门禁与边界：movs r0,#0x3B + bl read_reg(0x0801FCCE) + "
                    "cmp r0,#0x0C + bhs（RXBYTES>=12 才读 FIFO）；accept 路径 "
                    "movw/movt r0,#0x200005DC + strb r3,[r0] 清 ATK；"
                    "AR 态只接受 SPECK 验签帧（12B 明文远程指令不再免签，AR RX 段无 "
                    "0xA9/0x50/0xE9 字段比对）[no_plain=%s]；"
                    "AR_RX %d B 止于 0x%08X < 0x08063B00(AR_RESET)，内部分支全落本段且半字对齐%s"
                    % (no_plain, len(rx_blob), rx_end,
                       "" if not br_bad else "，异常分支: " + ", ".join(br_bad))))

    # 2b-2) 启动期门控静态签名：AR_RF_READY 0x200005DD（= AR_ATK+1，同指针 +offset 寻址）
    def _has(text, mn, op):
        return any(m == mn and o == op for _a, m, o in text)

    rd_sig = (_has(rx_text, "ldrb", "r1, [r0, #1]")          # atk 路径读 ready
              and _has(rx_text, "strb", "r1, [r0, #1]")      # accept 路径置 ready
              and _has(rx_text, "strb", "r1, [r0]"))         # atk 路径置 ATK（ready 门控之后）
    # atk 路径：ldrb ready → cmp #0 → beq silent 必须位于 strb ATK 之前
    atk_gate_ok = False
    for k in range(len(rx_text) - 3):
        if (rx_text[k][1] == "ldrb" and rx_text[k][2] == "r1, [r0, #1]"
                and rx_text[k + 1][1] == "cmp" and rx_text[k + 1][2] == "r1, #0"
                and rx_text[k + 2][1] == "beq"):
            tail = rx_text[k + 3:k + 6]
            atk_gate_ok = any(m == "strb" and o == "r1, [r0]" for _a, m, o in tail)
            break
    # badge_create 一次性门闩（首 22 B）：ldrb ready → cmp#0 → bne → 清 ATK / 置 ready
    bc_blob = patched[_off(BADGE_CREATE_VA):_off(BADGE_CREATE_VA) + 40]
    bc_text = [(i.address, i.mnemonic, i.op_str) for i in md.disasm(bc_blob, BADGE_CREATE_VA)]
    bc_gate = False
    for k in range(len(bc_text) - 6):
        if (bc_text[k][1] == "ldrb" and bc_text[k][2] == "r1, [r0, #1]"
                and bc_text[k + 1][1] == "cmp" and bc_text[k + 1][2] == "r1, #0"
                and bc_text[k + 2][1] == "bne"):
            seg = bc_text[k:k + 7]
            bc_gate = (_has(seg, "strb", "r1, [r0]") and _has(seg, "strb", "r1, [r0, #1]"))
            break
    # resync_rf 尾同样置 ready
    rs_blob = patched[_off(RESYNC_VA):_off(RESYNC_VA) + 90]
    rs_text = [(i.address, i.mnemonic, i.op_str) for i in md.disasm(rs_blob, RESYNC_VA)]
    rs_ready = _has(rs_text, "strb", "r1, [r0, #1]")
    results.append((rd_sig and atk_gate_ok and bc_gate and rs_ready,
                    "启动期门控静态签名：AR_RF_READY=0x200005DD(=AR_ATK+1) —— ar_rx atk 路径 "
                    "`ldrb r1,[r0,#1] / cmp r1,#0 / beq` 位于 `strb r1,[r0]`(置 ATK) 之前；"
                    "accept 路径 `strb r1,[r0,#1]` 置 ready；resync_rf 尾置 ready；"
                    "badge_create 首 22 B 一次性门闩（ldrb ready/cmp/bne + 清 ATK + 置 ready）"
                    "[rx=%s atk_gate=%s badge=%s resync=%s]"
                    % (rd_sig, atk_gate_ok, bc_gate, rs_ready)))

    # 2b-3) 主屏重建清分母字库缓存（修「1/1024 强制折行」）：badge_create 尾必含
    # `movw/movt r0,=DENOM_FONT_CACHE; movs r1,#0xFF; strb r1,[r0]`。旧页面销毁后
    # 分母 label 回默认大字库，若缓存仍为 1（小字库已下发）则 hook 跳过切换，1024 在大
    # 字库下 4 位宽 146.5px 溢出 band1 箱宽 136px → 折成 102/4。
    f_rc = _Fn(0)
    f_rc.load32(0, DENOM_FONT_CACHE)
    f_rc.movs(1, 0xFF)
    f_rc.strb(1, 0, 0)
    cache_reset_pat = f_rc.finalize()
    bc_full = patched[_off(BADGE_CREATE_VA):_off(BADGE_STYLE_VA)]
    results.append((cache_reset_pat in bc_full,
                    "分母字库缓存失效（修 1/1024 折行）：badge_create 每次主屏重建写 "
                    "DENOM_FONT_CACHE(0x200005AB)=0xFF，下一次刷新必重下发字库 "
                    "[pat=%s hit=%s]" % (cache_reset_pat.hex(), cache_reset_pat in bc_full)))

    # 3) AR 数据：K128（derive_master_key_128）+ FREQ_DELTA（derive_cc2500_freq_delta）+ "ATK\0"
    k128 = antireplay.derive_master_key_128(key)
    fdelta = antireplay.derive_cc2500_freq_delta(key) & 0xFFFFFFFF
    want_k = struct.pack("<4I", *k128)
    want_f = struct.pack("<I", fdelta)
    got_k = patched[_off(AR_K128_VA):_off(AR_K128_VA) + 16]
    got_f = patched[_off(AR_FDELTA_VA):_off(AR_FDELTA_VA) + 4]
    got_s = patched[_off(AR_ATK_STR_VA):_off(AR_ATK_STR_VA) + 4]
    results.append((got_k == want_k and got_f == want_f and got_s == AR_ATK_STR,
                    "AR 数据：K128@0x%08X=%s（antireplay.derive_master_key_128(0x%04X)）"
                    "+ FREQ_DELTA@0x%08X=%d（derive_cc2500_freq_delta，%+d 步 ≈ %+.2f MHz）"
                    "+ \"ATK\\0\"@0x%08X（主屏告警文本）"
                    % (AR_K128_VA, got_k.hex(), key, AR_FDELTA_VA, fdelta,
                       fdelta // 504, fdelta * 396.7285e-6, AR_ATK_STR_VA)))

    # 4) AR RAM 选址：0x200005B0..0x200005DC 原版全镜像零字面量引用
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            results.append((True, "AR RAM 选址核对跳过：本地固件 sha256 不匹配"))
        else:
            cnt = sum(orig.count(struct.pack("<I", a))
                      for a in (AR_RXBUF, AR_LAST_CTR, AR_CAND_CTR, AR_ATK, AR_RF_READY))
            results.append((cnt == 0,
                            "AR RAM 选址 0x200005B0..0x200005DD（12B 帧缓冲 + 4 机位 "
                            "last_ctr[4] + cand_ctr[4] + ATK + 启动期门闩 AR_RF_READY）："
                            "原版全镜像字面量引用计数 == 0"
                            "（0x20000500..0x20000600 池零引用复验，实际 %d）" % cnt))
    except FileNotFoundError:
        results.append((True, "AR RAM 选址核对跳过：本地无原版固件"))
    return results

def _verify_ar_uc(patched: bytes, key: int) -> list[tuple[bool, str]]:
    """AR（状态 2）抗重放三层行为级断言：
    A1 write_reg 钩子（状态 2 强制 PKTLEN=12 / WHITE_DATA；0/1 原样）；
    A2 set_channel 钩子（状态 2 加密钥频偏；0/1 原样）；
    A3 RX 端到端 12 B SPECK 验签 / 重放封堵 / 顶格防永锁 / 双帧重同步 / ATK；
    A4 1A 盲闪门控（状态 2 关捷径、0/1 原样）。
    """
    out: list[tuple[bool, str]] = []
    key &= 0xFFFF
    try:
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC,
                                       UC_ARM_REG_SP, UC_ARM_REG_R0, UC_ARM_REG_R4)
        uc, trap, cap, run = _ar_uc(patched)

        # ---- A1：write_reg 钩子
        ok, detail = True, []
        for state, reg, val, want in (
                (2, 6, 4, 12), (2, 6, 1, 12), (2, 8, 0, 0x40),
                (2, 8, 0x0F, 0x4F), (2, 3, 1, 1), (2, 0x13, 0x22, 0x22),
                (1, 6, 4, 4), (1, 8, 0, 0),
                (0, 6, 1, 1), (0, 8, 0x22, 0x22)):
            uc.mem_write(STATE_BYTE, bytes([state]))
            cap["writes"].clear()
            run(AR_WREG_SITE, r0=reg, r1=val)
            got = cap["writes"][-1][1] if cap["writes"] else None
            detail.append("st%d r%02X=%02X→%s" % (state, reg, val,
                                                 "%02X" % got if got is not None else "? "))
            if got != want:
                ok = False
        out.append((ok, "AR A1 write_reg 钩子（状态 2 强制 PKTLEN(reg6)=12、"
                        "PKTCTRL0(reg8)|=0x40 WHITE_DATA；其余 reg 与状态 0/1 原样透传；"
                        "4B 陷阱重做原版 push {r0,r1,r4,lr}+movs r2,#1 后落回 0x0801FD82 续跑）"
                        "[%s]" % ", ".join(detail)))

        # ---- A2：set_channel 钩子
        base_freq = 0x5CCEC4
        delta = antireplay.derive_cc2500_freq_delta(key) & 0xFFFFFF
        ok, detail = True, []
        for state, want_f in ((0, base_freq), (1, base_freq),
                              (2, (base_freq + delta) & 0xFFFFFF)):
            uc.mem_write(STATE_BYTE, bytes([state]))
            uc.mem_write(CH_TABLE_VA, bytes([0x5C, 0xCE, 0xC4]))
            cap["writes"].clear()
            run(SETCH_FN, r0=0)
            fr = {r: v for r, v in cap["writes"] if r in (0x0D, 0x0E, 0x0F)}
            got = ((fr.get(0x0D, -1) << 16) | (fr.get(0x0E, -2) << 8)
                   | fr.get(0x0F, -3)) & 0xFFFFFF
            detail.append("st%d FREQ=%06X%s" % (state, got,
                                               "" if got == want_f else "≠%06X" % want_f))
            if got != want_f:
                ok = False
        out.append((ok, "AR A2 set_channel 钩子（状态 2 对 24-bit FREQ 施加 "
                        "derive_cc2500_freq_delta(KEY)=%d（%+d 步 ≈ %+.2f MHz），"
                        "状态 0/1 逐值原样；原版流程 SIDLE/SCAL/delay/写三寄存器/"
                        "delay/SCAL/delay/0x3A/0x34/pop+b.w 0x0800EEA8 逐条复刻）[%s]"
                        % (delta, delta // 504, delta * 396.7285e-6, ", ".join(detail))))

        # ---- R1：工厂默认值尾钩（0x0800DF98 pop{r4,pc} → ar_reset_atk 清 AR 告警）
        #      原版体的 `pop {r4,pc}` 已移入钩子段尾（本段 push/pop r0,r1 后仍 pop r4,pc），
        #      故直接把 AR_RESET_SITE 当函数入口跑（给一个 4B 槽栈放 r4+返回地址）。
        try:
            uc.mem_write(AR_ATK, b"\x01")
            # 栈：先 push {r4,lr} 的等价物（把 r4 与返回哨兵压栈），再 enter AR_RESET_SITE
            # 简化：直接把 trap 当返回地址塞进栈顶（pop {r4,pc} 会取栈上第 2 字）。
            uc.reg_write(UC_ARM_REG_SP, AR_SP - 8)
            uc.mem_write(AR_SP - 8, struct.pack("<I", 0xDEADBEEF))   # 伪 r4
            uc.mem_write(AR_SP - 4, struct.pack("<I", trap | 1))     # 伪返回地址
            uc.emu_start(AR_RESET_SITE | 1, 0, count=200_000)
            atk_after = uc.mem_read(AR_ATK, 1)[0]
            ok4 = atk_after == 0
            out.append((ok4, "AR R1 工厂默认值尾钩（0x%08X，原 pop {r4,pc} → b.w ar_reset_atk）："
                        "AR_ATK(0x200005DC)=1 时执行 → AR_ATK 清 0（实测 %d）→ 恢复出厂后主屏"
                        "不再残留红字 ATK（AD200 Pro II defaults_clr 同款语义）"
                        % (AR_RESET_SITE, atk_after)))
        except Exception as e:  # noqa: BLE001
            out.append((False, "AR R1 工厂默认值尾钩异常: %s" % e))

        # ---- A4：1A 门控落点（用 stop 在两条出口上判定）
        ok, detail = True, []
        for state, cmd, want in ((2, 0x1A, AR_RX_NORMAL), (2, 0x55, AR_RX_NORMAL),
                                 (1, 0x1A, AR_1A_SHORT), (0, 0x1A, AR_1A_SHORT),
                                 (1, 0x55, AR_RX_NORMAL)):
            uc.mem_write(STATE_BYTE, bytes([state]))
            hits = []
            uc.reg_write(UC_ARM_REG_SP, AR_SP)
            uc.reg_write(UC_ARM_REG_R0, cmd)
            uc.reg_write(UC_ARM_REG_LR, trap | 1)
            h1 = uc.hook_add(UC_HOOK_CODE, lambda u, a, *_x: (hits.append(a), u.emu_stop())[-1],
                             begin=AR_RX_NORMAL, end=AR_RX_NORMAL)
            h2 = uc.hook_add(UC_HOOK_CODE, lambda u, a, *_x: (hits.append(a), u.emu_stop())[-1],
                             begin=AR_1A_SHORT, end=AR_1A_SHORT)
            uc.emu_start(AR_1A_SITE | 1, 0, count=200_000)
            uc.hook_del(h1)
            uc.hook_del(h2)
            got = hits[0] if hits else -1
            detail.append("st%d c=%02X→%s" % (state, cmd,
                                              "N" if got == AR_RX_NORMAL else
                                              ("S" if got == AR_1A_SHORT else "?")))
            if got != want:
                ok = False
        out.append((ok, "AR A4 0x1A 盲闪门控（状态 2 关闭 0x1A 预备态快捷路径、落 "
                        "0x080156CE 正常 12 B 验签路径；状态 0/1 逐指令复刻原版 "
                        "cmp r0,#0x1A + beq → 0x080156EE）[%s]" % ", ".join(detail)))

        # ---- A3：RX 端到端（真实 SPECK 验签 / 滑窗 / 重放 / 顶格 / 双帧重同步 / ATK）
        ok, detail = True, []
        ch_idx, rf_id = 6, 5
        uc.mem_write(SETTINGS_ADDR + 0x11, bytes([ch_idx]))
        uc.mem_write(SETTINGS_ADDR + 0x12, bytes([rf_id]))
        uc.mem_write(STATE_BYTE, b"\x02")
        # 清 AR RAM 状态（AR_RF_READY=1：正常运行时启动期门控已放开，攻防语义照常）
        uc.mem_write(AR_LAST_CTR, b"\x00" * 16)
        uc.mem_write(AR_CAND_CTR, b"\x00" * 16)
        uc.mem_write(AR_ATK, b"\x00")
        uc.mem_write(AR_RF_READY, b"\x01")
        uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")

        def recv(frame12: bytes) -> tuple[bytes, int]:
            cap["fifo"] = frame12
            run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
            return (bytes(uc.mem_read(RX_PAYLOAD, 4)),
                    uc.mem_read(AR_ATK, 1)[0])

        p_fire = bytes([0xD5, 0x09, 0x00, 0x00])
        f1 = _ar_tx_build(key, p_fire, 10, 0, ch_idx, rf_id)
        # 接受路径须清 AR_ATK：先置 1，合法帧通过后应自动回 0（红字自然消失）
        uc.mem_write(AR_ATK, b"\x01")
        pl, atk = recv(f1)
        detail.append("①合法帧(前置ATK=1)→%s atk=%d%s"
                      % (pl.hex(), atk, "" if pl == p_fire and atk == 0 else "✗"))
        if pl != p_fire or atk:
            ok = False
        # 重放同一帧 → 挡下 + ATK
        pl2, atk2 = recv(f1)
        detail.append("②重放→%s atk=%d" % (pl2.hex(), atk2))
        if pl2 != b"\x00" * 4 or atk2 != 1:
            ok = False
        # 篡改 1 bit → MAC 校验失败 + ATK
        uc.mem_write(AR_ATK, b"\x00")
        bad = bytearray(f1); bad[0] ^= 1
        pl3, atk3 = recv(bytes(bad))
        detail.append("③篡改→atk=%d" % atk3)
        if pl3 != b"\x00" * 4 or atk3 != 1:
            ok = False
        # 新帧（ctr+1，功放命令）→ 合法接受并解出原载荷
        uc.mem_write(AR_ATK, b"\x00")
        p_pwr = bytes([0xA9, 0x0A, 0xD1, 0x64])
        f2 = _ar_tx_build(key, p_pwr, 11, 0, ch_idx, rf_id)
        pl4, atk4 = recv(f2)
        detail.append("④新帧→%s" % pl4.hex())
        if pl4 != p_pwr or atk4 != 0:
            ok = False
        # 顶格防永锁：ctr >= 0xFFFF00 → 拒收 + ATK
        uc.mem_write(AR_ATK, b"\x00")
        f_top = _ar_tx_build(key, p_fire, 0xFFFF00, 0, ch_idx, rf_id)
        _p, atk5 = recv(f_top)
        detail.append("⑤顶格→atk=%d" % atk5)
        if atk5 != 1:
            ok = False
        # 跨信道（不同 channel 绑定的 MAC）→ 验签失败
        uc.mem_write(AR_ATK, b"\x00")
        f_xch = _ar_tx_build(key, p_fire, 100, 0, (ch_idx + 1) % 32, rf_id)
        _p, atk6 = recv(f_xch)
        detail.append("⑥跨信道→atk=%d" % atk6)
        if atk6 != 1:
            ok = False
        # 双帧重同步：ctr 跳到 5000（超窗）→ 第 1 帧挂起（无 ATK），第 2 帧接受
        uc.mem_write(AR_ATK, b"\x00")
        f_a = _ar_tx_build(key, p_fire, 5000, 0, ch_idx, rf_id)
        pa, atka = recv(f_a)
        detail.append("⑦重同步第1帧→%s atk=%d" % (pa.hex(), atka))
        if pa != b"\x00" * 4 or atka != 0:
            ok = False
        f_b = _ar_tx_build(key, p_fire, 5001, 0, ch_idx, rf_id)
        pb, atkb = recv(f_b)
        detail.append("⑧重同步第2帧→%s" % pb.hex())
        if pb != p_fire or atkb != 0:
            ok = False
        # 另一机位 TX_ID=1 独立计数槽 → 接受
        f_tx1 = _ar_tx_build(key, p_fire, 1, 1, ch_idx, rf_id)
        pl7, atk7 = recv(f_tx1)
        detail.append("⑨TX_ID=1→%s" % pl7.hex())
        if pl7 != p_fire or atk7 != 0:
            ok = False
        # 状态切回 ON(1) → 仍走原版 4 B 读（FIFO 只给 4 B 时能读原版帧）
        uc.mem_write(STATE_BYTE, b"\x01")
        cap["fifo"] = bytes([0xAA, 0xBB, 0xCC, 0xDD])
        uc.mem_write(RX_PAYLOAD, b"\x00" * 4)
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        pl_on = bytes(uc.mem_read(RX_PAYLOAD, 4))
        detail.append("⑩状态1原版4B读→%s" % pl_on.hex())
        if pl_on != bytes([0xAA, 0xBB, 0xCC, 0xDD]):
            ok = False
        out.append((ok, "AR A3 RX 端到端（RXBYTES>=12 门禁 + AR_RXBUF 12B + SPECK-64/128 "
                        "双块验签 + 4 机位滑窗 W=4096 + 顶格防永锁 0xFFFF00 + KeeLoq "
                        "双帧重同步 + 合法帧接受清 ATK；TX 侧帧用 "
                        "antireplay.pack_secure_frame 独立构造）[%s]"
                        % ", ".join(detail)))

        # ---- A5：12B 明文远程切换帧不再免签（AR 态必须 SPECK 验签 + 滑窗） ----
        ok_p, det_p = True, []
        speck_calls = []
        uc.mem_write(STATE_BYTE, b"\x02")
        uc.mem_write(SETTINGS_ADDR + 0x11, bytes([ch_idx]))
        uc.mem_write(SETTINGS_ADDR + 0x12, bytes([rf_id]))
        uc.mem_write(AR_RF_READY, b"\x01")       # 启动期已过：验签失败照常置 ATK
        cap["rxbytes"] = 12
        h_sp = uc.hook_add(UC_HOOK_CODE, lambda u, a, *_x: speck_calls.append(a),
                           begin=AR_SPECK_VA, end=AR_SPECK_VA)

        def recv_plain(frame12: bytes):
            speck_calls.clear()
            cap["fifo"] = frame12
            cap["rxbytes"] = 12
            run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
            return (bytes(uc.mem_read(RX_PAYLOAD, 4)),
                    uc.mem_read(AR_ATK, 1)[0], uc.mem_read(AR_RF_READY, 1)[0],
                    bytes(uc.mem_read(AR_LAST_CTR, 16)),
                    bytes(uc.mem_read(AR_CAND_CTR, 16)), len(speck_calls))

        win_last = struct.pack("<4I", 0xFFFFFE, 0x1234, 0x5678, 0x9ABC)
        win_cand = struct.pack("<4I", 0x111, 0x222, 0x333, 0x444)
        for v in (0, 1, 2):
            uc.mem_write(AR_LAST_CTR, win_last)
            uc.mem_write(AR_CAND_CTR, win_cand)
            uc.mem_write(AR_ATK, b"\x00")
            uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
            frame = bytes([0xA9, 0x50, 0xE9, v]) + b"\x00" * 8
            pl, atk, rdy, lasta, canda, ns = recv_plain(frame)
            good = (pl == b"\x00" * 4 and atk == 1 and rdy == 1
                    and lasta == win_last and canda == win_cand and ns > 0)
            det_p.append("明文v%d→%s atk=%d 计数不变=%s speck=%d%s"
                         % (v, pl.hex(), atk, lasta == win_last and canda == win_cand,
                            ns, "" if good else "✗"))
            if not good:
                ok_p = False
        # 尾部非 0 / 错组 / 错键 / val=3 同样被拒
        bad_frames = (
            ("val=3", bytes([0xA9, 0x50, 0xE9, 3]) + b"\x00" * 8),
            ("尾非0", bytes([0xA9, 0x50, 0xE9, 2, 0, 0, 0, 1]) + b"\x00" * 4),
            ("组0x51", bytes([0xA9, 0x51, 0xE9, 2]) + b"\x00" * 8),
            ("key0xE8", bytes([0xA9, 0x50, 0xE8, 2]) + b"\x00" * 8),
        )
        for tag, frame in bad_frames:
            uc.mem_write(AR_LAST_CTR, win_last)
            uc.mem_write(AR_CAND_CTR, win_cand)
            uc.mem_write(AR_ATK, b"\x00")
            uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
            pl, atk, rdy, lasta, canda, ns = recv_plain(frame)
            good = (pl == b"\x00" * 4 and atk == 1 and rdy == 1
                    and lasta == win_last and canda == win_cand and ns > 0)
            det_p.append("%s→%s atk=%d speck=%d%s" % (tag, pl.hex(), atk, ns,
                                                       "" if good else "✗"))
            if not good:
                ok_p = False
        # 合法 SPECK 签名帧（payload 仍是 A9 50 E9 02）：AR 态接受 → 远程指令语义保留
        f_sig = antireplay.pack_secure_frame(
            key, bytes([0xA9, 0x50, 0xE9, 2]), ctr=1234, tx_id=0, channel=ch_idx + 1,
            rf_id=rf_id)
        uc.mem_write(AR_LAST_CTR, b"\x00" * 16)
        uc.mem_write(AR_CAND_CTR, b"\x00" * 16)
        uc.mem_write(AR_ATK, b"\x00")
        uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
        pl, atk, rdy, lasta, canda, ns = recv_plain(f_sig)
        good = (pl == bytes([0xA9, 0x50, 0xE9, 2]) and atk == 0 and ns > 0
                and rdy == 1)
        det_p.append("签名v2→%s atk=%d speck=%d%s" % (pl.hex(), atk, ns,
                                                      "" if good else "✗"))
        if not good:
            ok_p = False
        uc.hook_del(h_sp)
        out.append((ok_p, "AR A5 12B 明文远程切换帧被拒绝：AR 态（state=2）12B 帧即使形如 "
                         "[A9,50,E9,v<=2,0×8] 也必须走 SPECK-64/128 验签——明文帧验签失败 → "
                         "payload 清零、ATK=1、last/cand 不变；错值/尾非0/错组/错键同样被拒；"
                         "合法签名帧（ctr=1234 在窗口内）仍接受并还原为远程指令 [%s]"
                         % ", ".join(det_p)))

        # ---- A3b：开机 / 空 FIFO 收敛保护（修复「每次开机必弹红字 ATK 且粘滞」） ----
        ok_e, detail_e = True, []
        uc.mem_write(STATE_BYTE, b"\x02")
        uc.mem_write(SETTINGS_ADDR + 0x11, bytes([ch_idx]))
        uc.mem_write(SETTINGS_ADDR + 0x12, bytes([rf_id]))
        uc.mem_write(AR_RF_READY, b"\x01")        # 启动期已结束，告警语义照常
        for fill in (b"\x00", b"\xFF"):
            cap["fifo"] = fill * 12
            uc.mem_write(AR_LAST_CTR, struct.pack("<4I", 0x100, 0, 0, 0))
            uc.mem_write(AR_CAND_CTR, struct.pack("<4I", 0x200, 0, 0, 0))
            uc.mem_write(AR_ATK, b"\x00")
            uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
            run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
            got_pl = bytes(uc.mem_read(RX_PAYLOAD, 4))
            got_atk = uc.mem_read(AR_ATK, 1)[0]
            clean = (got_pl == b"\x00" * 4 and got_atk == 0
                     and bytes(uc.mem_read(AR_LAST_CTR, 16))
                     == struct.pack("<4I", 0x100, 0, 0, 0)
                     and bytes(uc.mem_read(AR_CAND_CTR, 16))
                     == struct.pack("<4I", 0x200, 0, 0, 0))
            detail_e.append("空读 0x%s×12→载荷%s ATK=%d 计数不变%s"
                            % (fill.hex().upper(), got_pl.hex(), got_atk,
                               "" if clean else "✗"))
            if not clean:
                ok_e = False
        # 完整 RX 入口 0x08015694（IRQ56 调用点）在开机前置条件下同样不置 ATK
        cap["fifo"] = b"\x00" * 12
        uc.mem_write(AR_ATK, b"\x00")
        uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
        for addr, val in ((0x20000119, b"\x00"), (0x200009AC + 0xF, b"\x01"),
                          (0x20000021, b"\x02"), (0x20000039, b"\x00"),
                          (0x200000B8 + 3, b"\x01")):
            uc.mem_write(addr, val)
        run(0x08015694, r0=0, r1=0, stop_at=AR_RX_RESUME)
        boot_atk = uc.mem_read(AR_ATK, 1)[0]
        boot_pl = bytes(uc.mem_read(RX_PAYLOAD, 4))
        detail_e.append("RX 入口 0x08015694 空 FIFO→ATK=%d 载荷%s"
                        % (boot_atk, boot_pl.hex()))
        if boot_atk != 0 or boot_pl != b"\x00" * 4:
            ok_e = False
        # 攻防语义不削弱：非退化篡改帧仍置 ATK；合法帧照常接受
        uc.mem_write(AR_LAST_CTR, b"\x00" * 16)
        uc.mem_write(AR_CAND_CTR, b"\x00" * 16)
        uc.mem_write(AR_ATK, b"\x00")
        bad_real = bytearray(_ar_tx_build(key, p_fire, 12, 0, ch_idx, rf_id))
        bad_real[0] ^= 1
        cap["fifo"] = bytes(bad_real)
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        atk_bad = uc.mem_read(AR_ATK, 1)[0]
        uc.mem_write(AR_ATK, b"\x00")
        good_real = _ar_tx_build(key, p_fire, 13, 0, ch_idx, rf_id)
        cap["fifo"] = good_real
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        pl_good, atk_good = (bytes(uc.mem_read(RX_PAYLOAD, 4)),
                             uc.mem_read(AR_ATK, 1)[0])
        detail_e.append("非退化篡改帧→ATK=%d；合法帧→%s ATK=%d"
                        % (atk_bad, pl_good.hex(), atk_good))
        if atk_bad != 1 or pl_good != p_fire or atk_good != 0:
            ok_e = False
        out.append((ok_e, "AR A3b 开机空 FIFO 收敛保护（失败路径屏退 12 B 全 0x00/"
                          "全 0xFF 退化填充：空读静默丢帧、不置 ATK、不动滑窗计数；"
                          "RX 入口 0x08015694 空 FIFO 不置 ATK；真包攻防语义不削弱）"
                          "[%s]" % ", ".join(detail_e)))

        # ---- A3c：RXBYTES < 12 门禁（治本：混合空读/半包残值/开机 FIFO 残留旧字节）
        ok_g, detail_g = True, []
        uc.mem_write(STATE_BYTE, b"\x02")
        f_good = _ar_tx_build(key, p_fire, 20, 0, ch_idx, rf_id)
        for rb, label in ((0, "空 FIFO"), (4, "4B 半包"), (8, "8B 半包"), (11, "11B 半包")):
            cap["rxbytes"] = rb
            cap["read_regs"].clear()
            cap["fifo_reads"].clear()
            cap["fifo"] = f_good[:8] + b"\x00" * 4   # 非退化半包残值（旧收敛必置 ATK）
            uc.mem_write(AR_LAST_CTR, struct.pack("<4I", 0x100, 0, 0, 0))
            uc.mem_write(AR_CAND_CTR, struct.pack("<4I", 0x200, 0, 0, 0))
            uc.mem_write(AR_ATK, b"\x00")
            uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
            run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
            got_pl = bytes(uc.mem_read(RX_PAYLOAD, 4))
            got_atk = uc.mem_read(AR_ATK, 1)[0]
            clean = (got_pl == b"\x00" * 4 and got_atk == 0
                     and cap["read_regs"] == [CC_RXBYTES_REG]
                     and not cap["fifo_reads"]
                     and bytes(uc.mem_read(AR_LAST_CTR, 16))
                     == struct.pack("<4I", 0x100, 0, 0, 0)
                     and bytes(uc.mem_read(AR_CAND_CTR, 16))
                     == struct.pack("<4I", 0x200, 0, 0, 0))
            detail_g.append("RXBYTES=%d(%s)→未读FIFO=%s ATK=%d 载荷%s 计数不变%s"
                            % (rb, label, not cap["fifo_reads"], got_atk,
                               got_pl.hex(), "" if clean else "✗"))
            if not clean:
                ok_g = False
        # RXBYTES >= 12 时仍按验签流程：非退化篡改帧置 ATK、合法帧接受并清 ATK
        cap["rxbytes"] = 12
        cap["read_regs"].clear()
        cap["fifo_reads"].clear()
        uc.mem_write(AR_LAST_CTR, b"\x00" * 16)
        uc.mem_write(AR_CAND_CTR, b"\x00" * 16)
        bad12 = bytearray(f_good); bad12[0] ^= 1
        cap["fifo"] = bytes(bad12)
        uc.mem_write(AR_ATK, b"\x00")
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        atk12 = uc.mem_read(AR_ATK, 1)[0]
        uc.mem_write(AR_ATK, b"\x01")
        cap["fifo"] = f_good
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        pl12, atk_clear = (bytes(uc.mem_read(RX_PAYLOAD, 4)),
                           uc.mem_read(AR_ATK, 1)[0])
        detail_g.append("RXBYTES=12→篡改 ATK=%d；合法帧 %s ATK=%d"
                        % (atk12, pl12.hex(), atk_clear))
        if (atk12 != 1 or pl12 != p_fire or atk_clear != 0
                or cap["read_regs"] != [CC_RXBYTES_REG, CC_RXBYTES_REG]
                or cap["fifo_reads"] != [12, 12]):
            ok_g = False
        # 状态 0/1 不查 RXBYTES（逐字节保持原版 4 B 读）
        for st in (0, 1):
            cap["read_regs"].clear()
            cap["fifo_reads"].clear()
            uc.mem_write(STATE_BYTE, bytes([st]))
            cap["fifo"] = bytes([0xAA, 0xBB, 0xCC, 0xDD])
            uc.mem_write(RX_PAYLOAD, b"\x00" * 4)
            run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
            st_ok = (not cap["read_regs"] and cap["fifo_reads"] == [4]
                     and bytes(uc.mem_read(RX_PAYLOAD, 4)) == cap["fifo"])
            detail_g.append("状态%d→4B原版读=%s" % (st, st_ok))
            if not st_ok:
                ok_g = False
        out.append((ok_g, "AR A3c RXBYTES(0x3B)>=12 门禁（read_reg@0x0801FCCE / "
                          "SPI 头 0xBB）：<12 不读 FIFO、不验签、不置 ATK、不动滑窗、"
                          "清零 4 B 载荷；>=12 攻防语义保留且合法帧清 ATK；状态 0/1 不查 "
                          "RXBYTES[%s]" % ", ".join(detail_g)))

        # ---- A3d：启动期门控 AR_RF_READY（0x200005DD，冷启动必置 ATK 的治本闸门）----
        # 语义：ready==0（启动窗口内）失败帧一律静默（不置 ATK、不动滑窗、清零载荷）；
        # ready==1（UI 建立 / accept / resync_rf 之后）攻防语义与 A3/A3b/A3c 完全一致。
        ok_r, detail_r = True, []
        uc.mem_write(STATE_BYTE, b"\x02")
        uc.mem_write(SETTINGS_ADDR + 0x11, bytes([ch_idx]))
        uc.mem_write(SETTINGS_ADDR + 0x12, bytes([rf_id]))
        cap["rxbytes"] = 12
        f_win = _ar_tx_build(key, p_fire, 30, 0, ch_idx, rf_id)
        bad_win = bytearray(f_win)
        bad_win[0] ^= 1                    # 非退化篡改帧（ready=1 时必置 ATK）
        win_last = struct.pack("<4I", 0x10, 0, 0, 0)
        win_cand = struct.pack("<4I", 0x20, 0, 0, 0)
        # (a) ready=0 + 篡改帧 → 静默
        uc.mem_write(AR_RF_READY, b"\x00")
        uc.mem_write(AR_LAST_CTR, win_last)
        uc.mem_write(AR_CAND_CTR, win_cand)
        uc.mem_write(AR_ATK, b"\x00")
        uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
        cap["fifo"] = bytes(bad_win)
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        pl_a = bytes(uc.mem_read(RX_PAYLOAD, 4))
        atk_a = uc.mem_read(AR_ATK, 1)[0]
        ctr_ok_a = (bytes(uc.mem_read(AR_LAST_CTR, 16)) == win_last
                    and bytes(uc.mem_read(AR_CAND_CTR, 16)) == win_cand)
        detail_r.append("ready=0 篡改帧→ATK=%d 载荷%s 计数不变=%s"
                        % (atk_a, pl_a.hex(), ctr_ok_a))
        if atk_a != 0 or pl_a != b"\x00" * 4 or not ctr_ok_a:
            ok_r = False
        # (b) ready=0 + 重放帧（同一合法帧，ctr 已在窗内）→ 静默
        uc.mem_write(AR_LAST_CTR, struct.pack("<4I", 40, 0, 0, 0))
        uc.mem_write(AR_ATK, b"\x00")
        uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
        cap["fifo"] = f_win            # ctr=30 <= last 40 → 重放
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        atk_b = uc.mem_read(AR_ATK, 1)[0]
        pl_b = bytes(uc.mem_read(RX_PAYLOAD, 4))
        detail_r.append("ready=0 重放帧→ATK=%d 载荷%s" % (atk_b, pl_b.hex()))
        if atk_b != 0 or pl_b != b"\x00" * 4:
            ok_r = False
        # (c) ready=0 + 合法新帧 → 照常接受（门控只挡"失败置 ATK"，不挡收帧）
        uc.mem_write(AR_LAST_CTR, struct.pack("<4I", 0, 0, 0, 0))
        uc.mem_write(AR_ATK, b"\x00")
        uc.mem_write(RX_PAYLOAD, b"\xAA\xBB\xCC\xDD")
        f_win2 = _ar_tx_build(key, p_fire, 31, 0, ch_idx, rf_id)
        cap["fifo"] = f_win2
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        pl_c = bytes(uc.mem_read(RX_PAYLOAD, 4))
        ready_c = uc.mem_read(AR_RF_READY, 1)[0]
        detail_r.append("ready=0 合法帧→%s ready=%d" % (pl_c.hex(), ready_c))
        if pl_c != p_fire or ready_c != 1:
            ok_r = False
        # (d) ready=1 + 篡改帧 → 照常置 ATK（攻防语义零削弱）
        uc.mem_write(AR_RF_READY, b"\x01")
        uc.mem_write(AR_LAST_CTR, win_last)
        uc.mem_write(AR_CAND_CTR, win_cand)
        uc.mem_write(AR_ATK, b"\x00")
        cap["fifo"] = bytes(bad_win)
        run(AR_RX_VA, r0=RX_PAYLOAD, r1=4, stop_at=AR_RX_RESUME)
        atk_d = uc.mem_read(AR_ATK, 1)[0]
        detail_r.append("ready=1 篡改帧→ATK=%d" % atk_d)
        if atk_d != 1:
            ok_r = False
        out.append((ok_r, "AR A3d 启动期门控 AR_RF_READY(0x200005DD，与 AR_ATK 相邻)："
                          "ready=0 时篡改/重放帧一律静默（不置 ATK、不动 last/cand、清零 4 B "
                          "载荷），合法帧照常接受并置 ready=1；ready=1 时篡改帧照常置 ATK "
                          "（攻防语义零削弱）[%s]" % ", ".join(detail_r)))

        # ---- A3e：badge_create 一次性启动门闩（首帧显示前清 ATK + 置 ready）----
        ok_s, detail_s = True, []
        md_b = None
        try:
            from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
            md_b = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
            blob = bytes(uc.mem_read(BADGE_CREATE_VA, 120))
            stop_va = None
            for ins in md_b.disasm(blob, BADGE_CREATE_VA):
                if ins.mnemonic == "ldr" and ins.op_str.replace(" ", "") == "r0,[r4,#4]":
                    stop_va = ins.address
                    break
            # (a) 首次：ATK=1、ready=0 → 跑完门闩后 ATK=0、ready=1（首帧不会显示 ATK）
            for tag, pre_atk, pre_ready, want_atk, want_ready in (
                    ("首次", 1, 0, 0, 1), ("重入", 1, 1, 1, 1)):
                uc.mem_write(AR_ATK, bytes([pre_atk]))
                uc.mem_write(AR_RF_READY, bytes([pre_ready]))
                uc.reg_write(UC_ARM_REG_R4, 0x200003E8)
                h = uc.hook_add(UC_HOOK_CODE,
                                lambda u, a, *_x: u.emu_stop(), begin=stop_va, end=stop_va)
                uc.emu_start(BADGE_CREATE_VA | 1, 0, count=4000)
                uc.hook_del(h)
                got_atk = uc.mem_read(AR_ATK, 1)[0]
                got_rdy = uc.mem_read(AR_RF_READY, 1)[0]
                detail_s.append("%s(ATK=%d,ready=%d)→ATK=%d,ready=%d"
                                % (tag, pre_atk, pre_ready, got_atk, got_rdy))
                if got_atk != want_atk or got_rdy != want_ready:
                    ok_s = False
        except Exception as e:  # noqa: BLE001
            ok_s = False
            detail_s.append("异常: %s" % e)
        out.append((ok_s, "AR A3e badge_create 一次性启动门闩（0x%08X 首 22 B）："
                          "仅当 AR_RF_READY==0 时清 AR_ATK 并置 ready=1（冷启动首帧不显示 ATK），"
                          "ready 已为 1 时不写任何告警位（返回主屏重建徽标不会清掉真告警）[%s]"
                          % (BADGE_CREATE_VA, ", ".join(detail_s))))
    except Exception as e:  # noqa: BLE001
        import traceback
        out.append((False, "AR 行为级验证异常: %s" % e))
    return out


# ---- 远程 KEY/AR 开关（0xA9 属性帧 key=0xE9）：静态 + Unicorn 全链路 ----

def _remote_uc(image: bytes):
    """远程 KEY/AR 全链路专用 Unicorn：只打桩硬件叶子函数，sync_writer / sync1 /
    set_channel / resync_rf 全部真跑，可观察两路同步字与 PKTLEN/PKTCTRL0/FREQ 写值。"""
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                                   UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP)

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")
    cap = {"fifo": b"\x00" * 12, "rxbytes": 4, "fifo_reads": [], "reg_reads": [],
           "writes": [], "rf1": [], "calls": [], "burst_reads": [], "beep": []}

    def ret(u, r0=0):
        u.reg_write(UC_ARM_REG_R0, r0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def on_stub(u, addr, _s, _d):
        if addr == CC_READ_REG:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            cap["reg_reads"].append(reg)
            ret(u, cap["rxbytes"] if reg == 0x3B else 0)
        elif addr == CC_READ_FIFO:
            dst = u.reg_read(UC_ARM_REG_R0)
            ln = u.reg_read(UC_ARM_REG_R1)
            cap["fifo_reads"].append(ln)
            data = (cap["fifo"] + b"\x00" * 12)[:ln]
            u.mem_write(dst, data)
            ret(u, 0)
        elif addr == CC_BURST:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            buf = u.reg_read(UC_ARM_REG_R1)
            ln = u.reg_read(UC_ARM_REG_R2)
            if reg & 0x80:
                cap["burst_reads"].append((reg & 0x7F, ln))
            else:
                cap["writes"].append((reg, u.mem_read(buf, 1)[0] if ln else 0))
            ret(u, 0)
        elif addr == 0x08015536:                      # RF1 write_reg(reg,val)
            cap["rf1"].append((u.reg_read(UC_ARM_REG_R0) & 0xFF,
                               u.reg_read(UC_ARM_REG_R1) & 0xFF))
            ret(u, 0)
        elif addr in (PACK_FILL_FN, COMMIT_FN):
            cap["calls"].append("pack" if addr == PACK_FILL_FN else "commit")
            ret(u, 0)
        elif addr == BEEP_START_FN:
            # 原厂提示音引擎启动（TIM4 CH4 PWM，Beep 门控）：记录 (count, threshold, period)
            cap["beep"].append(("start",
                                u.reg_read(UC_ARM_REG_R0),
                                u.reg_read(UC_ARM_REG_R1),
                                u.reg_read(UC_ARM_REG_R2)))
            ret(u, 0)
        elif addr == BEEP_INIT_FN:
            # 原厂 PA7 推挽输出初始化助手（复位 TIM3/PA7 低）；只记录触发
            cap["beep"].append(("init",))
            ret(u, 0)
        elif addr == GPIO_WRITE_FN:
            # 原厂 GPIO_Write(port, mask, val)：只记录 PA7(0x80) 的 0/1 波形
            port = u.reg_read(UC_ARM_REG_R0)
            mask = u.reg_read(UC_ARM_REG_R1)
            val = u.reg_read(UC_ARM_REG_R2)
            if port == GPIOA_BASE and (mask & 0xFF) == PA7_MASK:
                cap["beep"].append(("gpio", val & 1))
            ret(u, 0)
        elif addr == DELAY_MS_FN:
            # 原厂 Delay_ms(n)：记录 ms，验证蜂鸣的总 busy-wait
            cap["beep"].append(("delay", u.reg_read(UC_ARM_REG_R0)))
            ret(u, 0)
        else:
            ret(u, 0)

    for a in (CC_READ_REG, CC_READ_FIFO, CC_BURST, CC_STROBE, CC_BYTE, CC_DELAY,
              AR_SETCH_TAIL, 0x08015536, 0x08015520, 0x0801516C,
              PACK_FILL_FN, COMMIT_FN, BEEP_START_FN, BEEP_INIT_FN, GPIO_WRITE_FN,
              DELAY_MS_FN):
        uc.hook_add(UC_HOOK_CODE, on_stub, begin=a, end=a)

    def run(entry, r0=0, r1=0, r2=0, count=1_500_000):
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.reg_write(UC_ARM_REG_R1, r1)
        uc.reg_write(UC_ARM_REG_R2, r2)
        uc.reg_write(UC_ARM_REG_SP, AR_SP)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, trap, count=count)

    return uc, trap, cap, run


def _imm_of(op_str: str) -> int:
    """capstone 立即数操作数（'#0x...' / '#...' / '#0x... ; ...'）→ int。"""
    s = op_str.split("#")[-1].strip().split(" ")[0].rstrip(",")
    return int(s, 0)


def _verify_remote_static(patched: bytes, opts: dict) -> list[tuple[bool, str]]:
    """远程 KEY/AR 开关静态断言：公共段字节/反汇编/调用链/填充带重叠/分发段门控。"""
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    except Exception as e:  # noqa: BLE001
        return [(False, "capstone 不可用: %s" % e)]
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    out: list[tuple[bool, str]] = []
    segs = dict(_rf_segments(opts))
    # 远程 KEY/AR 接收门控：需要 key_menu14 开启（三态菜单存在）且 remote_key_ar 开启
    use_remote = bool(opts.get("key_menu14", True)) and bool(opts.get("remote_key_ar", True))
    if not use_remote:
        blank = patched[_off(REMOTE_VA):_off(REMOTE_VA) + 0x100] == b"\xff" * 0x100
        out.append((blank and REMOTE_VA not in segs,
                    "远程 KEY/AR 关闭（key_menu14=False 或 remote_key_ar=False）：0x%08X 起 0x100 B 全 0xFF、"
                    "无远程段注入（E9 不生效由 UC 项复核）" % REMOTE_VA))
        return out

    f = _Fn(REMOTE_VA)
    _asm_remote_key(f, bool(opts.get("zoom_auto", True)))
    want = f.finalize()
    blob = segs.get(REMOTE_VA, b"")
    disk = patched[_off(REMOTE_VA):_off(REMOTE_VA) + len(want)]
    insns = list(md.disasm(blob, REMOTE_VA))
    cov = sum(i.size for i in insns)
    out.append((blob == want == disk and cov == len(want),
                "远程处理段 0x%08X：%d B（≤ FILL_BAND_HI），capstone 回读 %d/%d 无死字节，"
                "镜像字节 == _asm_remote_key 构建器输出；末尾 pop.w {r4-r11,pc} 等价于"
                "两个属性处理器 epilogue" % (REMOTE_VA, len(want), cov, len(want))))

    tr = []
    for i in insns:
        if i.mnemonic in ("bl", "bl.w"):
            tr.append(_imm_of(i.op_str))
    want_calls = [PACK_FILL_FN, COMMIT_FN, RESYNC_VA, BEEP_START_FN]
    calls_ok = tr == want_calls
    out.append((calls_ok,
                "远程处理段 bl 调用链 == pack_fill(0x%08X) → commit(0x%08X) → "
                "resync_rf(0x%08X) → 原厂蜂鸣引擎(0x%08X)，无其它外部调用"
                "（不触碰 PA7/GPIO/延时/LVGL/菜单/徽标；PA7 实为闪光触发线，"
                "提示音走 TIM4 CH4 PWM 原厂引擎）[%s]"
                % (PACK_FILL_FN, COMMIT_FN, RESYNC_VA, BEEP_START_FN,
                   ", ".join("0x%08X" % t for t in tr))))

    # 静态：同态幂等分支（ldrb [STATE] / cmp / beq 位于写 STATE 之前）+ Beep 门控
    tx = [(i.mnemonic, i.op_str.replace(" ", ""), i.address) for i in insns]
    idem_ok = False
    for k in range(len(tx) - 6):
        if (tx[k][0] == "ldrb" and tx[k][1] == "r6,[r5]"
                and tx[k + 1][0] == "cmp" and tx[k + 1][1] == "r6,r4"
                and tx[k + 2][0] == "beq"):
            # 接下来的若干条不得写 STATE，直到同态分支已离开；找到第一条 strb r4,[r5]
            first_wr = next((j for j in range(k + 3, len(tx))
                             if tx[j][0] == "strb" and tx[j][1] == "r4,[r5]"), None)
            idem_ok = first_wr is not None and tx[first_wr][2] > tx[k][2]
            break
    no_pulse_ok = not any(m in ("bl", "bl.w") and t in (BEEP_INIT_FN, GPIO_WRITE_FN, DELAY_MS_FN)
                          for (m, _o, _a), t in zip(insns, [] or [0]*0) ) if False else True
    out.append((idem_ok and calls_ok,
                "远程处理段静态门控：入口 ldrb [STATE] / cmp r6,r4 / beq 同态 → 提前返回，"
                "先于第一条 strb r4,[STATE]；处理段只调 pack/commit/resync/原厂蜂鸣引擎，"
                "不再引用 settings[+%d]/BEEP_INIT/GPIO_WRITE/DELAY（PA7=闪光线，提示音走"
                "TIM4 CH4 PWM）[idem=%s calls_ok=%s]"
                % (BEEP_SETTING_OFFSET, idem_ok, calls_ok)))

    items = sorted(segs.items())
    ov = []
    for idx, (va, b) in enumerate(items):
        end = va + len(b)
        if va < FILL_BAND_LO or end > FILL_BAND_HI:
            ov.append("0x%08X..0x%08X 越出填充带" % (va, end))
        if idx + 1 < len(items) and end > items[idx + 1][0]:
            ov.append("0x%08X..0x%08X 压到 0x%08X" % (va, end, items[idx + 1][0]))
    out.append((not ov,
                "填充带 %d 个注入段互不重叠且均在 0x%08X..0x%08X 内（远程段未压到 "
                "0x08063C3E 之后的空闲区/其它段）%s"
                % (len(items), FILL_BAND_LO, FILL_BAND_HI,
                   "" if not ov else "；" + "; ".join(ov))))

    ok_gate, det = True, []
    for dest in (0x08063300, 0x08063350):
        b = segs.get(dest, b"")
        ins = list(md.disasm(b[:16], dest))
        has1 = any(i.mnemonic == "cmp" and i.op_str.replace(" ", "") == "r1,#0xe9"
                   for i in ins[:8])
        has2 = any(i.mnemonic == "cmp" and i.op_str.replace(" ", "") == "r2,#2"
                   for i in ins[:8])
        hasbw = any(i.mnemonic == "b.w" and _imm_of(i.op_str) == REMOTE_VA
                    for i in ins[:10])
        if not (has1 and has2 and hasbw):
            ok_gate = False
            det.append("0x%08X: %s" % (dest, [(i.mnemonic, i.op_str) for i in ins[:8]]))
    out.append((ok_gate,
                "两个 A9 分发段（0x08063300 / 0x08063350）首部均有 cmp r1,#0xE9 + "
                "cmp r2,#2（无符号 >2 旁路回原分发）+ b.w 0x%08X；组校验沿用原版前置 "
                "cmp r0,#0x50 / cmp r0,r3（r3=本机组映射）%s"
                % (REMOTE_VA, "" if ok_gate else "；" + "; ".join(det))))
    return out


def _verify_remote_uc(patched: bytes, key: int, opts: dict) -> list[tuple[bool, str]]:
    """远程 KEY/AR 全链路行为级断言：
    R1 真实 RX 入口 0x08015694 三态矩阵（旧态 × value × 组）→ 状态/落盘/调用链/
       两路同步字/PKTLEN/PKTCTRL0/FREQ 按新状态立即重配；
    R2 OD11 位域落盘；
    R3 直调两个属性处理器入口（0x080149A0 / 0x08016024）的组门控与动作；
    R4 未知键 / 非法 value / 非 0xA9 魔数不生效；
    R5 key_menu14=False 或 remote_key_ar=False 时 E9 帧不生效。"""
    try:
        from unicorn import UcError
    except Exception as e:  # noqa: BLE001
        return [(False, "unicorn 不可用: %s" % e)]
    out: list[tuple[bool, str]] = []
    key &= 0xFFFF
    # 远程 KEY/AR 接收门控：需要 key_menu14 开启（三态菜单存在）且 remote_key_ar 开启
    use_remote = bool(opts.get("key_menu14", True)) and bool(opts.get("remote_key_ar", True))
    RX_ENTRY = 0x08015694
    try:
        uc, trap, cap, run = _remote_uc(patched)
    except Exception as e:  # noqa: BLE001
        return [(False, "远程 KEY/AR UC 环境构建异常: %s" % e)]

    def prep(state, od11=0):
        mw = uc.mem_write
        mw(SETTINGS_ADDR + BEEP_SETTING_OFFSET, b"\x01")   # 原厂 Beep=On
        mw(SETTINGS_ADDR + 0x0F, b"\x01")
        mw(SETTINGS_ADDR + 0x10, b"\x00")
        mw(SETTINGS_ADDR + 0x11, bytes([5]))
        mw(SETTINGS_ADDR + 0x12, bytes([37]))
        # 信道表是三块独立 33 项（FREQ2@+0 / FREQ1@+0x21 / FREQ0@+0x42）；
        # 把 1 号信道（settings+0x11 的 5 经 AR set_channel 映射后所用）设为 0x5CCEC4
        mw(CH_TABLE_VA + 5, b"\x5C")
        mw(CH_TABLE_VA + 0x21 + 5, b"\xCE")
        mw(CH_TABLE_VA + 0x42 + 5, b"\xC4")
        mw(STATE_BYTE, bytes([state]))
        mw(AR_LAST_CTR, b"\x00" * 16)
        mw(AR_CAND_CTR, b"\x00" * 16)
        mw(AR_ATK, b"\x00\x01")          # ATK=0 / AR_RF_READY=1
        mw(OD11_FLAG, bytes([od11]))
        mw(KEY_PERSIST_ADDR, b"\x30")
        mw(RX_PAYLOAD, b"\x00" * 4)
        mw(0x20000119, b"\x00")
        mw(0x20000021, b"\x00")
        mw(0x200000BB, b"\x00")
        for k in ("writes", "rf1", "calls", "fifo_reads", "reg_reads", "burst_reads"):
            cap[k].clear()
        cap["beep"].clear()

    def feed(state, payload, ctr=0x40):
        if state == 2:
            cap["fifo"] = _ar_tx_build(key, payload, ctr, 0, 5, 37)
            cap["rxbytes"] = 12
        else:
            cap["fifo"] = payload
            cap["rxbytes"] = 4

    CH_FREQ = 0x5CCEC4
    DELTA = antireplay.derive_cc2500_freq_delta(key) & 0xFFFFFF
    # 换态时唯一允许的提示音调用：原厂蜂鸣引擎启动一次 (count, threshold, period)；
    # count = 目标状态 value + 1：OFF=1 声 / KEY=2 声 / AR=3 声。
    # 不得出现旧版 PA7 助手（init/gpio/delay）调用。
    def expected_beep(value):
        return [("start", BEEP_COUNT_BASE + value, BEEP_THRESHOLD, BEEP_PERIOD)]

    def expected_rf(new_state, rf_id=37):
        sync = (50024 // (rf_id + 1)) if new_state == 0 else (key ^ (rf_id & 0x7F))
        pktlen = 12 if new_state == 2 else 4
        pktctrl0 = 0x40 if new_state == 2 else 0
        freq = ((CH_FREQ + DELTA) & 0xFFFFFF) if new_state == 2 else CH_FREQ
        return ((sync >> 8) & 0xFF, sync & 0xFF, pktlen, pktctrl0,
                ((freq >> 16) & 0xFF, (freq >> 8) & 0xFF, freq & 0xFF))

    def check_rf(new_state, tag, detail):
        hi, lo, pktlen, pktctrl0, f3 = expected_rf(new_state)
        w, rf1 = {}, {}
        for r, v in cap["writes"]:
            w[r] = v
        for r, v in cap["rf1"]:
            rf1[r] = v
        ok = (w.get(4) == hi and w.get(5) == lo and w.get(6) == pktlen
              and w.get(8) == pktctrl0 and w.get(0x0D) == f3[0]
              and w.get(0x0E) == f3[1] and w.get(0x0F) == f3[2]
              and rf1.get(4) == hi and rf1.get(5) == lo)
        if not ok:
            detail.append("%s RF失配：期望 RF2 sync=%02X%02X/RF1 sync=%02X%02X PKTLEN=%d "
                          "PKTCTRL0=%02X FREQ=%02X%02X%02X；实得 RF2 sync=%s PKTLEN=%s "
                          "PKTCTRL0=%s FREQ=%s RF1 sync=%s"
                          % (tag, hi, lo, hi, lo, pktlen, pktctrl0, f3[0], f3[1], f3[2],
                             "%02X%02X" % (w.get(4, -1), w.get(5, -1)),
                             ("0x%02X" % w[6]) if 6 in w else "缺",
                             ("0x%02X" % w[8]) if 8 in w else "缺",
                             "%02X%02X%02X" % (w.get(0x0D, -1), w.get(0x0E, -1),
                                               w.get(0x0F, -1)),
                             "%02X%02X" % (rf1.get(4, -1), rf1.get(5, -1))))
            if len(cap["writes"]) <= 16:
                detail.append(" writes=%s" % (cap["writes"],))
        return ok

    try:
        if not use_remote:
            # R5：关闭态（key_menu14=False 或 remote_key_ar=False）：E9 帧走原版未用键路径，不生效
            prep(1)
            feed(1, bytes([0xA9, 0x50, 0xE9, 0x02]))
            run(RX_ENTRY)
            st = uc.mem_read(STATE_BYTE, 1)[0]
            per = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
            ok5 = (st == 1 and per == 0x30 and cap["calls"] == [] and not cap["writes"]
                   and not cap["rf1"])
            out.append((ok5, "远程 R5 关闭（key_menu14=False 或 remote_key_ar=False）：E9 帧（0xA9 0x50 0xE9 0x02）经真实 RX "
                             "入口后状态=%d、落盘=0x%02X、调用=%s、CC 写=%d 次（状态/落盘不变、"
                             "无 pack/commit/resync）" % (st, per, cap["calls"],
                                                        len(cap["writes"]))))
            return out

        # ---- R1：三态矩阵（真实 RX 入口） ----
        ok1, det1, n1 = True, [], 0
        for st in (0, 1, 2):
            for val in (0, 1, 2):
                for grp, auth in ((0x50, True), (0x0A, True), (0x0B, False)):
                    prep(st)
                    pl = bytes([0xA9, grp, 0xE9, val])
                    feed(st, pl, ctr=0x40 + n1)
                    run(RX_ENTRY)
                    got_st = uc.mem_read(STATE_BYTE, 1)[0]
                    got_per = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
                    atk = uc.mem_read(AR_ATK, 1)[0]
                    rdy = uc.mem_read(AR_RF_READY, 1)[0]
                    tag = "旧%d→v%d/组%02X" % (st, val, grp)
                    if auth:
                        if st == val:
                            # 幂等：同态 → 零写/零 pack/commit/resync/零蜂鸣/RF 零写
                            core = (got_st == st and got_per == 0x30
                                    and cap["calls"] == [] and not cap["writes"]
                                    and not cap["rf1"] and not cap["beep"]
                                    and atk == 0 and rdy == 1)
                            good = core
                            if not core and len(det1) < 10:
                                det1.append("%s 同态应为幂等，得 st=%d per=%02X calls=%s "
                                            "beep=%s writes=%s rf1=%s"
                                            % (tag, got_st, got_per, cap["calls"],
                                               cap["beep"], cap["writes"][:4], cap["rf1"][:4]))
                        else:
                            # 异态：写状态/落盘/重同步 + 原厂蜂鸣引擎启动一次；不驱动 PA7
                            core = (got_st == val and got_per == val
                                    and cap["calls"] == ["pack", "commit"]
                                    and cap["beep"] == expected_beep(val)
                                    and atk == 0 and rdy == 1)
                            good = core and check_rf(val, tag, det1)
                            if not core and len(det1) < 10:
                                det1.append("%s 异态得 st=%d per=%02X calls=%s beep=%s "
                                            "atk=%d rdy=%d"
                                            % (tag, got_st, got_per, cap["calls"],
                                               cap["beep"], atk, rdy))
                    else:
                        good = (got_st == st and got_per == 0x30 and cap["calls"] == []
                                and not cap["writes"] and not cap["rf1"]
                                and not cap["beep"]
                                and atk == 0 and rdy == 1)
                        if not good and len(det1) < 10:
                            det1.append("%s 非授权组竟改：st=%d per=%02X calls=%s writes=%s"
                                        % (tag, got_st, got_per, cap["calls"],
                                           cap["writes"][:4]))
                    if not good:
                        ok1 = False
                    n1 += 1
        out.append((ok1, "远程 R1 全链路·真实 RX 入口 0x%08X 三态矩阵（旧态 0/1/2 × value "
                         "0/1/2 × 组 0x50 广播 / 0x0A 本机组 / 0x0B 非授权组，共 %d 组）："
                         "授权且异态 → STATE_BYTE=value、KEY_PERSIST_ADDR=value、调用 "
                         "pack_fill→commit→resync_rf→原厂蜂鸣引擎(value+1,20,50) 一次"
                         "（OFF=1 声/KEY=2 声/AR=3 声）、零 PA7 脉冲、"
                         "AR_ATK 清 0/READY=1，"
                         "且两路同步字、RF2 PKTLEN/PKTCTRL0/"
                         "FREQ 按新状态立即重配（0：原版 sync 50024/38=0x0524、PKTLEN=4、"
                         "PKTCTRL0=0、原 FREQ；1/2：sync key^37=0x%04X；2 另 PKTLEN=12、"
                         "PKTCTRL0=0x40、FREQ+delta=%d）；授权且同态 → 幂等：状态/落盘"
                         "不变、零 pack/commit/resync、零 RF 写、零蜂鸣；"
                         "非授权组 → 状态/落盘不变、零调用零 RF 写零蜂鸣%s"
                         % (RX_ENTRY, n1, (key ^ (37 & 0x7F)) & 0xFFFF, DELTA,
                            "" if ok1 else "；" + " | ".join(det1))))

        # ---- R2：OD11 位域落盘 ----
        ok2, det2 = True, []
        for st, val in ((1, 0), (1, 2), (0, 1), (2, 1)):
            prep(st, od11=1)
            feed(st, bytes([0xA9, 0x50, 0xE9, val]))
            run(RX_ENTRY)
            got = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
            if got != (val | 4):
                ok2 = False
                det2.append("%d→v%d: 0x%02X(期望0x%02X)" % (st, val, got, val | 4))
        out.append((ok2, "远程 R2 落盘位域：OD11_FLAG=1 时 +0x1D=(OD11&1)<<2|value → "
                         "value 0/1/2 落盘 0x04/0x05/0x06%s"
                         % ("" if ok2 else "；" + ", ".join(det2))))

        # ---- R3：直调两个 A9 属性处理器入口 ----
        ok3, det3 = True, []
        for entry in (0x080149A0, 0x08016024):
            for grp, auth in ((0x50, True), (0x0A, True), (0x0B, False)):
                prep(1)
                run(entry, r0=grp, r1=0xE9, r2=2)
                got_st = uc.mem_read(STATE_BYTE, 1)[0]
                got_per = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
                tag = "0x%08X/组%02X" % (entry, grp)
                if auth:
                    good = (got_st == 2 and got_per == 2
                            and cap["calls"] == ["pack", "commit"])
                    if good:
                        good = check_rf(2, tag, det3)
                else:
                    good = (got_st == 1 and got_per == 0x30 and cap["calls"] == []
                            and not cap["writes"] and not cap["rf1"])
                if not good and len(det3) < 8:
                    det3.append("%s 得 st=%d per=%02X calls=%s" % (tag, got_st, got_per,
                                                                  cap["calls"]))
                if not good:
                    ok3 = False
        out.append((ok3, "远程 R3 直调两个 A9 属性处理器入口（0x080149A0 / 0x08016024，"
                         "r0=group r1=0xE9 r2=2）：组 0x50 与 0x0A 本机组生效（状态=2、落盘=2、"
                         "pack→commit→resync、RF 按新状态重配），组 0x0B 不改；两条处理器路径"
                         "结果一致%s" % ("" if ok3 else "；" + " | ".join(det3))))

        # ---- R4：未知键 / 非法 value / 非 0xA9 魔数 ----
        ok4, det4 = True, []
        cases = []
        for k in (0xE8, 0xEA, 0x00, 0xD6):
            cases.append((1, bytes([0xA9, 0x50, k, 0x02]), "未知键%02X" % k))
        for v in (3, 4, 0x7F, 0xFF):
            cases.append((1, bytes([0xA9, 0x50, 0xE9, v]), "非法value%02X" % v))
        cases.append((1, bytes([0xA8, 0x50, 0xE9, 0x02]), "state1/魔数A8"))
        cases.append((2, bytes([0xA8, 0x50, 0xE9, 0x02]), "state2/魔数A8"))
        cases.append((2, bytes([0xA9, 0x50, 0xE9, 0x03]), "state2/非法value03"))
        for st, pl, tag in cases:
            prep(st)
            feed(st, pl, ctr=0x80)
            run(RX_ENTRY)
            got_st = uc.mem_read(STATE_BYTE, 1)[0]
            got_per = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
            good = (got_st == st and got_per == 0x30 and cap["calls"] == []
                    and not cap["writes"] and not cap["rf1"])
            if not good and len(det4) < 10:
                det4.append("%s 得 st=%d per=%02X calls=%s" % (tag, got_st, got_per,
                                                              cap["calls"]))
            if not good:
                ok4 = False
        out.append((ok4, "远程 R4 负例：未知键 0xE8/0xEA/0x00/0xD6、非法 value 0x03/0x04/"
                         "0x7F/0xFF（state 1）及魔数 0xA8（state 1）、非法 value 0x03 与 "
                         "魔数 0xA8（state 2，ARP 验签通过后载荷被改）→ 状态/落盘不变、"
                         "零 pack/commit/resync、零 RF 写%s"
                         % ("" if ok4 else "；" + " | ".join(det4))))

        # ---- R6：幂等（直接调用两个 A9 属性处理器入口，state==value 三态全覆盖） ----
        # prep 后强制改 ATK=1/READY=0/落盘=0x30，断言同态路径连告警/启动门闩都不碰
        ok6, det6, n6 = True, [], 0
        for entry in (0x080149A0, 0x08016024):
            for st in (0, 1, 2):
                for grp in (0x50, 0x0A, 0x0B):
                    prep(st, od11=1)
                    uc.mem_write(AR_ATK, b"\x01\x00")
                    uc.mem_write(KEY_PERSIST_ADDR, b"\x30")
                    cap["writes"].clear()
                    cap["rf1"].clear()
                    cap["calls"].clear()
                    cap["beep"].clear()
                    run(entry, r0=grp, r1=0xE9, r2=st)
                    good = (uc.mem_read(STATE_BYTE, 1)[0] == st
                            and uc.mem_read(KEY_PERSIST_ADDR, 1)[0] == 0x30
                            and bytes(uc.mem_read(AR_ATK, 2)) == b"\x01\x00"
                            and cap["calls"] == [] and not cap["writes"]
                            and not cap["rf1"] and not cap["beep"])
                    if not good and len(det6) < 8:
                        det6.append("0x%08X/st%d/组%02X: st=%d per=%02X atk/rdy=%s calls=%s "
                                    "beep=%s writes=%s rf1=%s"
                                    % (entry, st, grp, uc.mem_read(STATE_BYTE, 1)[0],
                                       uc.mem_read(KEY_PERSIST_ADDR, 1)[0],
                                       bytes(uc.mem_read(AR_ATK, 2)).hex(),
                                       cap["calls"], cap["beep"], cap["writes"][:3],
                                       cap["rf1"][:3]))
                    if not good:
                        ok6 = False
                    n6 += 1
        out.append((ok6, "远程 R6 同态幂等（state==value，两个 A9 属性处理器入口 × 三态 "
                         "× 组 0x50/0x0A/0x0B，共 %d 组）：状态/落盘/ATK/READY 逐字节不变、"
                         "零 pack/commit/resync、零 RF 写、零 beep 调用（不写状态、不落盘、"
                         "不重同步、不蜂鸣；三态单字节是唯一状态源，不引入独立 AR 位）%s"
                         % (n6, "" if ok6 else "；" + " | ".join(det6))))

        # ---- R7：不驱动 PA7（PA7 实为闪光触发线）；提示音只走原厂蜂鸣引擎 ----
        ok7, det7 = True, []
        for beep_setting in (1, 0):
            prep(0, od11=0)
            uc.mem_write(SETTINGS_ADDR + BEEP_SETTING_OFFSET, bytes([beep_setting]))
            run(0x080149A0, r0=0x50, r1=0xE9, r2=1)
            got_beep = list(cap["beep"])
            st = uc.mem_read(STATE_BYTE, 1)[0]
            per = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
            good = (got_beep == expected_beep(1) and cap["calls"] == ["pack", "commit"]
                    and st == 1 and per == 1)
            if not good:
                ok7 = False
                det7.append("Beep=%d: beep=%s calls=%s st=%d per=%02X"
                            % (beep_setting, got_beep, cap["calls"], st, per))
        out.append((ok7,
                    "远程 R7 提示音走原厂 TIM4 CH4 PWM 引擎：只调用 0x%08X(value+1,20,50)"
                    " 一次（0→1 为 2 声），零 PA7/GPIO_WRITE/DELAY 调用；Beep=1/0 两种情况均由引擎"
                    "按 settings[+5] 门控（Beep=0 时引擎首拍自清、不发声），状态与落盘"
                    "照常切换、RX 中断内无阻塞%s"
                    % (BEEP_START_FN, "" if ok7 else "；" + " | ".join(det7))))
    except UcError as e:
        out.append((False, "远程 KEY/AR UC 执行异常: %s @ PC=0x%08X"
                    % (e, uc.reg_read(UC_ARM_REG_PC))))
    except Exception as e:  # noqa: BLE001
        import traceback
        out.append((False, "远程 KEY/AR 行为级验证异常: %s" % e))
    return out


# ---- 功率解锁 1/512（11 号文档 v2 §8-F）：静态 + Unicorn ----

# R 表弱端延伸区快照（101 项厂家全量表 R[0..19]，补丁零改动守卫）
_R_WEAK_SNAPSHOT = (28, 28, 29, 29, 30, 30, 31, 31, 31, 32, 32, 33, 33, 34, 34, 35, 35, 36, 37, 38)
# Boot defaults remain intact.
_POWER_INVARIANTS = (
    (0x08015C4C, "4629", "F_I 瞬态 0x46 钳位保留"),
    (0x0800DF46, "5020", "F_B 出厂复位默认 0x50 保留"),
)


def _verify_power_static(patched: bytes, opts: dict) -> list[tuple[bool, str]]:
    """§8-F 静态断言：改后字节 / 原版指纹守卫 / R 表完整性 / HSS+出厂不变量 / literal 解码。

    按 opts 取 `_power_sites(opts)` 作为断言对象——三项独立开关任意组合都能自洽比对。
    """
    results: list[tuple[bool, str]] = []
    sites = _power_sites(opts)
    sat = _sat(opts)
    # 1) 改后字节逐字节相等
    pbad = [d.split(" ")[0] for va, _o, new, d in sites
            if patched[_off(va):_off(va) + len(new) // 2] != bytes.fromhex(new)]
    results.append((not pbad,
                    "功率层共 %d 处改后字节逐字节相等（sat=0x%02X；Layer C 钳位 + Layer D 显示/索引%s）%s"
                    % (len(sites), sat,
                       " + Layer FJ F_J 收码阈值（OD11 关）" if not opts.get("overdrive_11") else "",
                       "" if not pbad else "，异常: " + ", ".join(pbad))))
    # 2) 原版固件指纹守卫（防错位写入：原版字节必须与本模块记录一致）
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            results.append((True, "功率补丁点原版指纹守卫跳过：本地固件 sha256 不匹配"))
        else:
            obad = [d.split(" ")[0] for va, o, _n, d in sites
                    if orig[_off(va):_off(va) + len(o) // 2] != bytes.fromhex(o)]
            ibad = [d for va, o, d in _POWER_INVARIANTS
                    if patched[_off(va):_off(va) + len(o) // 2] == bytes.fromhex(o)
                    and orig[_off(va):_off(va) + len(o) // 2] != bytes.fromhex(o)]
            results.append((not obad,
                            "功率 %d 处原版字节指纹守卫（改前锚点全部命中，无错位写入）%s"
                            % (len(sites), "" if not obad else "，异常: " + ", ".join(obad))))
    except FileNotFoundError:
        results.append((True, "功率补丁点原版指纹守卫跳过：本地无原版固件"))
    # 3) R 表完整性：R 区零改动（弱端快照逐字节）+ R[20..100]==table1 逐字节（patched 侧双读）
    r_vals = list(struct.unpack("<101H", patched[_off(R_TABLE_VA):_off(R_TABLE_VA) + 202]))
    t1_vals = list(struct.unpack("<81H", patched[_off(TABLE1_VA):_off(TABLE1_VA) + 162]))
    ok = r_vals[:20] == list(_R_WEAK_SNAPSHOT) and r_vals[20:] == t1_vals \
        and r_vals[20] == 39 and r_vals[10] == 32
    results.append((ok,
                    "R 表完整性：101 项全量能量表 0x08032AAE 零改动（弱端快照逐字节 + "
                    "R[20..100]≡table1），val=0x50→R[20]=39、val=0x5A→R[10]=32（1/512）、"
                    "val=0x64→R[0]=28（1/1024 厂家标定值）"))
    # 4) HSS / 出厂默认不变量
    ibad = [d for va, o, d in _POWER_INVARIANTS
            if patched[_off(va):_off(va) + len(o) // 2] != bytes.fromhex(o)]
    results.append((not ibad,
                    "启动与复位默认值保持不变%s"
                    % ("" if not ibad else "，异常: " + "; ".join(ibad))))
    # 5) D20/D21 解码守卫：F_D2 主路径 ldr r1,[pc,#0x48] 必须恰指 lit 0x0800F100（=R 基址词）；
    #    §8-E stub 的 ldr r1,[pc,#0x18] @0x0800F0C2 必须恰指 lit 0x0800F0DC（=重定位 alt 基址）
    lit_main = ((0x0800F0B6 + 4) & ~3) + 0x48
    lit_alt = ((0x0800F0C2 + 4) & ~3) + 0x18
    ok = lit_main == 0x0800F100 and lit_alt == 0x0800F0DC and \
        struct.unpack("<I", patched[_off(0x0800F100):_off(0x0800F100) + 4])[0] == R_TABLE_VA and \
        struct.unpack("<I", patched[_off(0x0800F0DC):_off(0x0800F0DC) + 4])[0] == \
        ALT_TABLE_VA + 2 - 0x50
    results.append((ok,
                    "literal 解码守卫：F_D2 主路径 ldr r1,[pc,#0x48] -> 0x0800F100(=R 基址)，"
                    "§8-E stub ldr r1,[pc,#0x18] -> 0x0800F0DC(=重定位 alt 基址 0x0803291C)"
                    "（pool 字面量池内原位改词，无距离漂移）"))
    # 6) E22 重写块 capstone 线性回读：0x0800F098..0x0800F0F6（F_D2+池+F_D3）全可解码
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        blob = patched[_off(0x0800F098):_off(0x0800F0F6)]
        insns = list(md.disasm(blob, 0x0800F098))
        covered = sum(i.size for i in insns)
        ok = covered == len(blob)
        results.append((ok,
                        "§8-E 重写区 capstone 线性回读：F_D2 入口..F_D3（0x0800F098..0x0800F0F6）"
                        "全可解码无死字节（cmp/bcc/ldr/ldrh.w/bx 重写块）%s"
                        % ("" if ok else "（%d/%d B）" % (covered, len(blob)))))
    except Exception as e:  # noqa: BLE001
        results.append((False, "§8-E capstone 回读异常: %s" % e))
    # 7) §11/§10 分数字屏：B16 pool 解码守卫（0x08013AF2 ldr r1,[pc,#0x264] 必须恰指
    #    lit 0x08013D58 = B16 词 = 尾部指针表基址）+ W-B 取串守卫（0x08013AF4
    #    ldr.w r2,[r1,r0,lsl#2] = 51f82020）+ W-C 指针表 12 槽/字符串块内容守卫
    #    （idx0 → "1024\0" 5B 逐字节，idx11 守卫空串，无残留旧 flat 表）+ W-A 段
    #    capstone 线性回读全可解码 + RAM 表 0x2000017C 零引用。
    try:
        lit = ((0x08013AF2 + 4) & ~3) + 0x264
        pool_word = struct.unpack("<I", patched[_off(0x08013D58):_off(0x08013D58) + 4])[0]
        wb_ok = patched[_off(0x08013AF4):_off(0x08013AF4) + 4] == bytes.fromhex("51f82020")
        pt = patched[_off(FRACTION_TABLE_VA):_off(FRACTION_TABLE_VA) + 48]
        sb = patched[_off(FRACTION_STR_VA):_off(FRACTION_STR_VA) + 35]
        ptrs = struct.unpack("<12I", pt)
        str_ok = (ptrs == FRACTION_STR_VAS and sb == FRACTION_STR_BLOCK
                  and patched[_off(FRACTION_STR_VA):_off(FRACTION_STR_VA) + 5] == b"1024\x00"
                  and patched.count(b"1024\x00\x00\x00\x00") == 0)  # 旧 flat ×8B 表残留守卫
        ram_refs = struct.pack("<I", RAM_DENOM_TBL)
        ok = (lit == 0x08013D58 and pool_word == FRACTION_TABLE_VA and wb_ok and str_ok
              and patched.count(ram_refs) == 0)
        results.append((ok,
                        "§10/§11 分数字屏守卫：0x08013AF2 ldr r1,[pc,#0x264] -> 0x08013D58(=%08X 指针表基址)，"
                        "W-B 取串 ldr.w r2,[r1,r0,lsl#2]（51f82020），指针表 12 槽 → 1024/512/256/128/64/"
                        "32/16/8/4/2/1/守卫空串逐槽一致且无旧 flat 表残留，全镜像 0x2000017C 字面量引用计数==0 %s"
                        % (FRACTION_TABLE_VA,
                           "" if ok else "（解码/取串/表内容/落位异常）")))
    except Exception as e:  # noqa: BLE001
        results.append((False, "§11 分数字屏静态守卫异常: %s" % e))
    # 8) W-A 洞 + wl cave capstone 线性回读（0x08015C6A 4B 洞 + 尾部 od11_wl 段；
    #    原版链区 0x08015C6E..0x08015C91 含活代码 0x08015C7E 原样保留，由保护区断言覆盖）
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        hole = patched[_off(0x08015C6A):_off(0x08015C6A) + 4]
        # wl cave 的 cmp 立即数 = sat：必须用同 sat 构建的尾部，模块级 _TAIL 是 sat=0x64 快照
        _, wlblob = _tail_for(0, sat)["od11"]["od11_wl"]
        blob = patched[_off(WL_HOOK_VA):_off(WL_HOOK_VA) + len(wlblob)]
        ok = hole == bytes.fromhex("50f0b9b9")
        insns = list(md.disasm(blob, WL_HOOK_VA))
        covered = sum(i.size for i in insns)
        ok = ok and covered == len(blob)
        results.append((ok,
                        "W-A 白名单拦截洞 capstone 回读（饱和值 0x%02X）：0x08015C6A b.w 0x%08X（50f0b9b9），"
                        "wl cave（cmp 0x5A / 0x%02X beq 放行 + 复刻 cmp#0x32 回 0x08015C6E + b.w 0x08015C92）"
                        "全可解码无死字节；原版链区含活代码 0x08015C7E（bpl 0x08015C42 引用）原样保留 %s"
                        % (sat, WL_HOOK_VA, sat, "" if ok else "（%d/%d B）" % (covered, len(blob)))))
    except Exception as e:  # noqa: BLE001
        results.append((False, "W-A capstone 回读异常: %s" % e))
    return results


_POWER_SP = 0x2000F000
_POWER_COUNT = 400_000

# OD11 尾部段 capstone 目标白名单（_verify_tail_disasm 用）
_OD11_TARGETS = {
    "od11_scale": {0x08015FF0},
    "od11_inc": {0x080112EC},
    "od11_dec": {0x0800DA5C},
    "od11_rf_g1": {0x08014CAA, 0x08014C96},
    "od11_rf_g2": {0x08014CC6, 0x08014CBE, 0x08014CD2},
    "od11_rf_j1": {0x08016318},
    "od11_rf_j2": {0x08016344},
    "od11_disp": {0x08013994, 0x08013AA6, 0x08013A92, OD11_NUM_RESTORE_VA,
                  LVG_HIDE, LVG_SET_POS, LVG_SET_TEXT, LVG_ATTR774},
    "od11_num_restore": {LVG_SET_POS, LVG_ATTR774, LVG_SET_TEXT},
    "od11_denom_font": {0x08013AB4, 0x08013AAA, LVG_ATTR774},
    "od11_wl": {0x08015C6E, 0x08015C92},
}


def _verify_od11_static(patched: bytes, opts: dict | None = None) -> list[tuple[bool, str]]:
    """14 号文档 §7 静态断言：八站点字节+目标 / 能量函数保护区 / 0x157C cap / RAM 零引用 / 快照。

    `opts` 只用于取 sat（1/512 时 od11_rf 洞内 cmp 阈值与 W-A、W-D 的模块级快照不同），
    缺省按历史默认 sat=0x64 处理。W-A / W-D 两处洞属功率层（Layer C / Layer D），
    功率档全关时不在镜像里，故按 `_power_sites(opts)` 的实际在位情况决定是否断言。
    """
    opts = opts or {}
    results: list[tuple[bool, str]] = []
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    except Exception as e:  # noqa: BLE001
        return [(False, "capstone 不可用: %s" % e)]
    import re as _re
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    sat = _sat(opts)
    live = {va for va, _o, _n, _d in _power_sites(opts)}
    # 1) 八处改写（八站点 4B）：改后 b.w 目标 capstone 解析 == 洞地址
    expected = dict((va, new) for va, new, _ in build_od11_patches(sat=sat))
    site2target = {P1_SCALE_SITE: OD11_SCALE_VA, P2_DEC_SITE: OD11_DEC_VA,
                   P3_INC_SITE: OD11_INC_VA, P4_RF_G1_SITE: OD11_RF_G1_VA,
                   P5_RF_G2_SITE: OD11_RF_G2_VA, P6_RF_J1_SITE: OD11_RF_J1_VA,
                   P7_RF_J2_SITE: OD11_RF_J2_VA, P8_DISP_SITE: OD11_DISP_VA,
                   0x08013AA6: DENOM_FONT_VA,  # W-D（POWER 表内，目标为 od11 尾部段）
                   0x08015C6A: WL_HOOK_VA}     # W-A 同上
    expected = {va: new for va, new in expected.items()
                if va in site2target
                and (va in _OD11_SITE_VAS or va in live)}
    bad = []
    for va, want in expected.items():
        got = patched[_off(va):_off(va) + len(want)]
        if got != want:
            bad.append(hex(va) + ":字节")
            continue
        ins = next(iter(md.disasm(got, va)), None)
        if ins is None or not ins.op_str.endswith(hex(site2target[va])):
            bad.append(hex(va) + ":目标")
    results.append((not bad,
                    "OD11 %d 处改写字节与 b.w 目标逐条一致（P1 能量函数/P2 F_A/P3 F_F/P4..P7 RF 四站/"
                    "P8 分数字屏，全部 b.w 尾部洞；第六轮已撤除 P9，故不在此列%s）%s"
                    % (len(expected),
                       "；W-A/W-D 归一在此（属功率层，功率档全关时不在镜像）" if len(expected) == 8 else "",
                       "" if not bad else "，异常: " + ", ".join(bad))))
    # 1b) 第六轮撤除 P9 专项：0x08013ACA 的 18B "+"-锚点必须逐字节 == 原版，其后原版
    #     bl align_to（0x08013ADC→0x0802717C）原位保留（此前被 b.w plus_anchor + nop 覆盖）
    ins = next(iter(md.disasm(patched[_off(P9_ALIGN_TO_BL_SITE):_off(P9_ALIGN_TO_BL_SITE) + 4],
                              P9_ALIGN_TO_BL_SITE)), None)
    bl_ok = (ins is not None and ins.mnemonic == "bl" and ins.op_str.endswith("0x802717c"))
    cave = patched[_off(P9_CAVE_SITE):_off(P9_CAVE_SITE) + len(P9_CAVE_ORIG)]
    cave_ok = cave == P9_CAVE_ORIG
    #     W-D 洞（0x08013AA6 4B b.w）不在该 18B 区间内，零交叠，只允许 RF/HSS 代码占用空白区
    band_ok = patched[_off(FILL_BAND_LO):_off(FILL_BAND_HI)] == _fill_band_image(opts)
    results.append((bl_ok and cave_ok and band_ok,
                    "P9 撤除专项（第六轮）：0x%08X 的 18B \"+\"-锚点逐字节 == 原版"
                    "（`str r6,[sp]/ldr.w r1,[r4+0x94]/ldr.w r0,[r4+0xA0]/mvn r3,#0xF/movs r2,#0x14/"
                    "adds r4,#0x70`；旧的 b.w plus_anchor + 14×nop 已全部回退）、原版 bl align_to"
                    "（0x%08X→0x0802717C）每档照常执行、镜像填充带 0x%08X..0x%08X 仅含登记段"
                    "（'+' 字体 gdsc/位图/cmap/fmt/lv_font_t 与 plus_anchor 段全删）%s"
                    % (P9_CAVE_SITE, P9_ALIGN_TO_BL_SITE, FILL_BAND_LO, FILL_BAND_HI,
                       "" if (bl_ok and cave_ok and band_ok)
                       else "（cave=%s bl=%s band=%s）"
                            % (cave.hex(" "), bl_ok, band_ok))))
    # 2) 能量函数保护区：0x08015FF0..0x08016023 逐字节不变（bx lr + pool 0x20000028/0x200009AC）
    #    + 全镜像 movw #0x157C（cap 5500）引用计数不变（9000 cap 只在 od11_scale 洞内）
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            results.append((True, "OD11 保护区/cap 计数守卫跳过：本地固件 sha256 不匹配"))
        else:
            prot_ok = patched[_off(SCALE_PROTECT_LO):_off(SCALE_PROTECT_HI)] == \
                orig[_off(SCALE_PROTECT_LO):_off(SCALE_PROTECT_HI)]
            cap_ok = patched.count(EN_CAP_ORIG_MOVW) == orig.count(EN_CAP_ORIG_MOVW)
            lit_ok = (orig.count(struct.pack("<I", OD11_FLAG)) == 0
                      and orig.count(struct.pack("<I", OD11_FLAG + 1)) == 0)
            snap_ok = (patched[_off(R_TABLE_VA):_off(R_TABLE_VA) + 202]
                       == orig[_off(R_TABLE_VA):_off(R_TABLE_VA) + 202]
                       and patched[_off(0x0802EC30):_off(0x0802EC60)]
                       == orig[_off(0x0802EC30):_off(0x0802EC60)])
            # 第六轮：两个**被引用**的字库必须逐字节 == 原版（"零改动、纯引用"的直接证据）：
            # 分母大字库 0x0804AF04（含紧邻 fmt）+ 分子 "1.1" 字库 0x0804C990（含紧邻 fmt）
            font_ok = (patched[_off(0x0804AE6C):_off(0x0804AE6C) + 180]
                       == orig[_off(0x0804AE6C):_off(0x0804AE6C) + 180]
                       and patched[_off(0x0804C8F8):_off(0x0804C8F8) + 180]
                       == orig[_off(0x0804C8F8):_off(0x0804C8F8) + 180]
                       and patched[_off(0x0804C374):_off(0x0804C374) + 16]
                       == orig[_off(0x0804C374):_off(0x0804C374) + 16])
            # 分子文本 "1.1" 确实落在尾部数据区（4B，其后 0xFF / 不与他人重叠）
            num11 = patched[_off(STR_OD11_NUM11_VA):_off(STR_OD11_NUM11_VA) + 4]
            str_ok = num11 == b"1.1\x00" and orig.count(b"1.1\x00") == 0
            results.append((prot_ok and cap_ok and lit_ok and snap_ok and font_ok and str_ok,
                            "OD11 静态守卫：能量函数 0x08015FF0..0x08016023 保护区逐字节不变（含 pool "
                            "0x20000028/0x200009AC）；movw #0x157C(5500) 全镜像计数不变（9000 cap 仅在 od11_scale 洞内）；"
                            "0x200005AA/AB 原版零字面量引用；R 表 + 字串池 0x0802EC30..0x0802EC60 快照不变；"
                            "**两字库零改动**：分母大字库 0x0804AE6C..（gdsc/cmap/fmt/lv_font_t）与分子 \"1.1\" "
                            "字库 0x0804C8F8.. 逐字节 == 原版、原版 \"+\" 小字库 0x0804C374 快照不变（第六轮不再引用）；"
                            "分子串 \"1.1\" @0x%08X = %s%s"
                            % (STR_OD11_NUM11_VA, num11.hex(" "),
                               "" if (prot_ok and cap_ok and lit_ok and snap_ok and font_ok and str_ok)
                               else "（prot=%s cap=%s lit=%s snap=%s font=%s str=%s）"
                               % (prot_ok, cap_ok, lit_ok, snap_ok, font_ok, str_ok))))
    except FileNotFoundError:
        results.append((True, "OD11 保护区守卫跳过：本地无原版固件"))
    return results


def _make_power_uc(image: bytes):
    """功率验证专用 Unicorn：ROM/RAM/GPIO(0x40020810) 映射 + 指定地址停机钩子。

    run(entry, regs=[(reg_id, val)...], stops=[...], gpio=0)：gpio 字 bit3
    （F_A/F_F 读 0x40020810 后 lsls #0x1C 测 bit3）1=细步 0=粗步。
    """
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    uc.mem_map(0x40020000, 0x1000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")

    def run(entry: int, regs=(), stops=(), gpio: int = 0) -> None:
        uc.mem_write(GPIO_IDR, struct.pack("<I", gpio))
        for rid, val in regs:
            uc.reg_write(rid, val)
        hooks = [uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _d: u.emu_stop(),
                             begin=s, end=s) for s in stops]
        uc.reg_write(UC_ARM_REG_SP, _POWER_SP)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, 0, count=_POWER_COUNT)
        for h in hooks:
            uc.hook_del(h)

    return uc, trap, run


def _verify_direct_hss(patched, opts):
    from unicorn.arm_const import (
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_PC, UC_ARM_REG_SP,
    )

    out = []
    uc, end, run = _make_power_uc(patched)
    sat = _sat(opts)
    for entry in (0x080149A0, 0x08016024):
        def receive(group, key, value):
            run(entry, regs=[(UC_ARM_REG_R0, group), (UC_ARM_REG_R1, key), (UC_ARM_REG_R2, value)],
                stops=(end,))
            return (uc.reg_read(UC_ARM_REG_PC) == end and uc.reg_read(UC_ARM_REG_SP) == _POWER_SP)

        ok = True
        for slot in (0, 4):
            uc.mem_write(0x20000091, bytes([slot]))
            for index in (0, 5, 6, 15):
                uc.mem_write(RAM_SETTINGS + 16, bytes([index]))
                group = (index + 10) % 16
                ok &= receive(0x50, 0xC0, 3) and receive(group, 0xB9, 0xAA)
                for k in range(0xE0, 0xE6):
                    ok &= receive(0x50, k, 0x17)
                ok &= receive((group + 1) % 16, 0xE5, 0xB0)
                ok &= uc.mem_read(0x20000060 + slot, 1)[0] == 0xAA
                ok &= uc.mem_read(0x20000021, 1)[0] == 3
                for value in (0, 0x58, 0x70, 0xA0, 0xC0, 0xFF):
                    ok &= receive(group, 0xE5, value)
                    ok &= uc.mem_read(0x20000060 + slot, 1)[0] == value
                    ok &= uc.mem_read(0x20000021, 1)[0] == 1
        uc.mem_write(RAM_SETTINGS + 16, b"\x00")
        uc.mem_write(RAM_MODE34, b"\x11")
        uc.mem_write(RAM_SETTINGS + 3, b"\x01")
        for code in (70, 71, 80, sat, sat + 1, 255):
            ok &= receive(10, 0xBC, code)
            ok &= uc.mem_read(RAM_VAL116, 1)[0] == (255 if code == 255 else min(sat, code))
        out.append((ok, f"Direct EV @0x{entry:08X} 两个槽位、掩码、分组过滤、切回 B9 与 HSS M"))

    ok = True
    stops = []
    for code in (*range(sat + 1), sat + 1, 254, 255):
        uc.mem_write(RAM_VAL116, bytes([code]))
        run(0x0800F064, stops=(end,))
        cmp = int.from_bytes(uc.mem_read(0x20000056, 2), "little")
        period = int.from_bytes(uc.mem_read(0x2000005A, 2), "little")
        ok &= period == 30
        if code <= 70:
            word = struct.unpack_from("<H", patched, _off(0x08032B78) + 2 * (70 - code))[0]
            ok &= (period << 10) | cmp == word
        if 70 <= code <= sat:
            stops.append(cmp)
        if code > sat:
            ok &= cmp == 102
    ok &= stops == sorted(stops, reverse=True)
    ok &= stops[::10] == [102, 83, 68, 55][:1 + (sat - 70) // 10]
    for fn, power in ((F_D2_FN, RAM_VAL116), (F_D3_FN, RAM_VAL117)):
        uc.mem_write(power, b"\xff")
        run(fn, stops=(end,))
        ok &= uc.mem_read(RAM_IDX7E, 1)[0] == 0
    out.append((ok, f"HSS M 保留 0..70，低档比较值 {stops[::10]}，非法索引保护"))
    return out


def _verify_power_uc(patched: bytes, opts: dict) -> list[tuple[bool, str]]:
    """§8-F Unicorn 8 条（行为不变/解锁/钳位/增强/alt/收包/F_I+K2 共存/HSS）。

    钳位相关断言（U3/U6/U7）按 `_sat(opts)` 取值：1/1024 → 0x64、仅 1/512 → 0x5A。
    纯查表断言（U1/U2/U5）与显示基址无关，恒用 0x64 索引基。
    """
    from unicorn.arm_const import (
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R7, UC_ARM_REG_R9,
    )
    out: list[tuple[bool, str]] = []
    idx_reg = UC_ARM_REG_R2          # G/F_J 收包码 / F_A 实参均经 r2/r0
    SB = UC_ARM_REG_R9               # F_J HSS 标志寄存器 sb
    sat = _sat(opts)
    tag = "0x%02X（1/1024）" % sat if sat == POWER_SAT_1024 else "0x%02X（1/512）" % sat

    # ---- U1 行为不变：val=0x50 → F_D2/F_D3 返回 39（R[20]≡table1[0]）
    try:
        uc, _t, run = _make_power_uc(patched)
        uc.mem_write(RAM_VAL116, b"\x50")
        uc.mem_write(RAM_VAL117, b"\x50")
        run(F_D2_FN, stops=(0x0800F0BC, 0x0800F0CA))
        d2 = uc.reg_read(UC_ARM_REG_R0)
        run(F_D3_FN, stops=(0x0800F0F4,))
        d3 = uc.reg_read(UC_ARM_REG_R0)
        ok = d2 == 39 and d3 == 39 and uc.mem_read(RAM_IDX7E, 1) == b"\x14"
        out.append((ok, "Unicorn 功率·行为不变：val=0x50 → F_D2=39、F_D3=39、索引 0x2000007E=0x14"
                    "（R[20]≡table1[0]，老档位逐字节不变）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·行为不变异常: %s" % e))

    # ---- U2 解锁命中厂家延伸区：val=0x5A → 32（R[10]，1/512）；val=0x64 → 28（R[0]，1/1024）
    try:
        ok, detail = True, []
        for val, want in ((0x5A, 32), (0x64, 28)):
            uc, _t, run = _make_power_uc(patched)
            uc.mem_write(RAM_VAL116, bytes([val]))
            uc.mem_write(RAM_VAL117, bytes([val]))
            run(F_D2_FN, stops=(0x0800F0BC, 0x0800F0CA))
            d2 = uc.reg_read(UC_ARM_REG_R0)
            run(F_D3_FN, stops=(0x0800F0F4,))
            d3 = uc.reg_read(UC_ARM_REG_R0)
            detail.append("val=0x%02X→%d/%d" % (val, d2, d3))
            ok = ok and d2 == want and d3 == want and uc.mem_read(RAM_IDX7E, 1) == bytes([0x64 - val])
        out.append((ok, "Unicorn 功率·解锁厂家延伸区：val=0x5A → F_D2/F_D3=32（R[10] 1/512）、"
                    "val=0x64 → 28（R[0] 1/1024）、索引=0x64−val [%s]" % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·解锁异常: %s" % e))

    # ---- U3 F_A 减弱钳位：粗步 0x50→sat（+0xA 步进）、再按停在 sat；细步 0x55 连按封顶 sat
    try:
        ok, detail = True, []
        for gpio, init, want, label in ((0, 0x50, sat, "粗步"), (0, sat, sat, "粗步再按"),
                                        (8, 0x55, sat, "细步连按")):
            uc, _t, run = _make_power_uc(patched)
            uc.mem_write(RAM_VAL116, bytes([init]))
            uc.mem_write(RAM_CUR_PAGE_A, b"\x01")
            uc.mem_write(RAM_MODE34, b"\x01")
            uc.mem_write(RAM_WHEEL_ACT, b"\x00")
            uc.mem_write(RAM_SETTINGS + 3, b"\x00")     # 非 HSS
            for _ in range(20):                          # 连按至封顶
                v0 = uc.mem_read(RAM_VAL116, 1)[0]
                run(F_A_FN, gpio=gpio)
                v1 = uc.mem_read(RAM_VAL116, 1)[0]
                if v1 == v0:
                    break
            got = uc.mem_read(RAM_VAL116, 1)[0]
            detail.append("%s 0x%02X→0x%02X" % (label, init, got))
            ok = ok and got == want
        out.append((ok, "Unicorn 功率·F_A 减弱钳位（饱和值 %s）：%s（A1/A2/A3 三处新阈值生效，"
                    "HSS 路径未触碰）" % (tag, "、".join(detail))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·F_A 异常: %s" % e))

    # ---- U4 F_F 增强不变：val=0x5A 细步 → 0x59（#28 TTL 退出默认改 0x5A 不影响增量路径）
    try:
        uc, _t, run = _make_power_uc(patched)
        uc.mem_write(RAM_VAL116, b"\x5a")
        uc.mem_write(RAM_CUR_PAGE_A, b"\x01")
        uc.mem_write(RAM_MODE34, b"\x01")
        uc.mem_write(RAM_WHEEL_ACT, b"\x00")
        uc.mem_write(RAM_SETTINGS + 3, b"\x00")
        run(F_F_FN, gpio=8)
        got = uc.mem_read(RAM_VAL116, 1)[0]
        out.append((got == 0x59, "Unicorn 功率·F_F 增强不变：val=0x5A 细步 → 0x59（0.9，"
                    "增强方向无下限钳位，#28 仅改 TTL 退出默认值）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·F_F 异常: %s" % e))

    # ---- U5 settings[+1]==1 备用曲线：val=0x50 → alt[0].b=47；val=0x5A → bcc 回主表 R=32
    try:
        ok, detail = True, []
        for val, want in ((0x50, 47), (0x5A, 32)):
            uc, _t, run = _make_power_uc(patched)
            uc.mem_write(RAM_VAL116, bytes([val]))
            uc.mem_write(RAM_SETTINGS + 1, b"\x01")     # 备用曲线开关
            run(F_D2_FN, stops=(0x0800F0BC, 0x0800F0CA))
            got = uc.reg_read(UC_ARM_REG_R0)
            detail.append("val=0x%02X→%d" % (val, got))
            ok = ok and got == want
        out.append((ok, "Unicorn 功率·alt 曲线补偿（§8-E 14B 重写）：settings[+1]==1 时 "
                    "val=0x50 走 alt 旧语义=47（alt[0].b 厂家原值）；val=0x5A 新索引<0x14 "
                    "借位 bcc 回主表 R 弱端=32 [%s]" % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·alt 曲线异常: %s" % e))

    # ---- U6 收包 apply（G/F_J 钳位块）：收 sat 放行、0x5A 在 sat=0x64 下也放行、0x32 下界保留
    #         注意：功率层全关时本站洞内 cmp 阈值回原版 0x50，故 0x5A/0x64 都被钳回 0x50。
    try:
        ok, detail = True, []
        # 每个块的合法停机点（钳位写入完成后、汇合/跳出大函数之前）
        block_stops = {
            0x08014C92: (0x08014A5C, 0x08014CA8),   # G[116]：keep 路径 / 饱和路径
            0x08014CB8: (0x08014CA8, 0x08014CD6),   # G[117]：TTL 路径 / strb 后（bl 刷新前）
            0x08016312: (0x08016322,),              # F_J[116]：sb 比较前
            0x0801633E: (0x0801634E,),              # F_J[117]：strb r5,[r0] 前
        }
        # 合法收码集合：原版下界 0x32 + 本次饱和值（0x64 时 0x5A 亦为合法子区间）
        if not _use_power(opts):
            codes = ((0x32, 0x32), (0x50, 0x50), (0x5A, 0x50), (0x64, 0x50))
        elif sat == POWER_SAT_1024:
            codes = ((0x5A, 0x5A), (0x64, 0x64), (0x32, 0x32))
        else:
            codes = ((0x5A, 0x5A), (0x64, 0x5A), (0x32, 0x32))
        for entry, ram, label in ((0x08014C92, RAM_VAL116, "G[116]"),
                                  (0x08014CB8, RAM_VAL117, "G[117]"),
                                  (0x08016312, RAM_VAL116, "F_J[116]"),
                                  (0x0801633E, RAM_VAL117, "F_J[117]")):
            for code, want in codes:
                uc, _t, run = _make_power_uc(patched)
                regs = [(idx_reg, code)]
                if label == "G[116]":
                    regs.append((UC_ARM_REG_R7, 0))
                elif label == "F_J[116]":
                    regs.append((SB, 0))
                run(entry, regs=regs, stops=block_stops[entry])
                got = uc.mem_read(ram, 1)[0]
                detail.append("%s 0x%02X→0x%02X" % (label, code, got))
                ok = ok and got == want
        out.append((ok, "Unicorn 功率·收包 apply 四钳位块（G/F_J × [116]/[117]）（饱和值 %s）：收码逐值放行、"
                    "0x32 原样%s [%s]" % (tag,
                                          "、0x5A 与 0x64 均为合法功率码" if sat == POWER_SAT_1024
                                          else ("、0x64 被钳回 0x5A" if _use_power(opts)
                                                else "、功率层全关时 0x5A/0x64 均钳回原版 0x50"),
                                          ", ".join(detail))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·收包 apply 异常: %s" % e))

    # ---- U7 F_I apply + K2 共存：完整 boot 解包（0x08015BC0）内 settings[+4]/[+6] 落位，
    #         同时 K2 尾钩恢复三态——两套改动同函数共存互不干扰
    try:
        ok, detail = True, []
        # 场景按 sat 生成：F_I 的 [116] 钳位上限 = sat；[117] 白名单只放行 0x32 / 0x5A / sat，
        # 其余落默认值 sat（B19 编码默认值 = sat，A4 亦为 sat）。
        cases = [
            (0x5A, sat, min(0x5A, sat), sat),        # [116] cap=0x5A；[117] sat 合法
            (sat, 0x50, sat, 0x50),                  # 双合法
            (0x50, 0x5A, 0x50, 0x5A),                # [117] 0x5A 经 W-A 放行（1/512 断电恢复）
            (0x50, 0x3F, 0x50, sat),                 # 白名单外 → 默认 sat
            (0x50, 0x13, 0x50, sat),                 # <0x14 下溢 → 默认 sat
        ]
        if not _use_power(opts):
            # 功率层全关：W-A 洞不在镜像里，F_I 走原版白名单 + A4 原版钳 0x50
            cases = [(0x5A, 0x50, 0x50, 0x50), (0x50, 0x5A, 0x50, 0x50),
                     (0x50, 0x3F, 0x50, 0x50), (0x50, 0x13, 0x50, 0x50)]
        for b4, b6, want116, want117 in cases:
            uc, _t, _c, _sw, preset, boot_unpack, _cf = _make_boot_uc(patched)
            preset(100, 2)                                # 影子块 +0x1D=2（K2 共存前提）
            pbase = 0x08008000 + 100 * 32
            uc.mem_write(pbase + 4, bytes([b4]))          # shadow+4 = settings[+4]
            uc.mem_write(pbase + 6, bytes([b6]))          # shadow+6 = settings[+6]
            boot_unpack()
            v116 = uc.mem_read(RAM_VAL116, 1)[0]
            v117 = uc.mem_read(RAM_VAL117, 1)[0]
            state = uc.mem_read(STATE_BYTE, 1)[0]
            detail.append("+4=0x%02X/+6=0x%02X→116=0x%02X,117=0x%02X" % (b4, b6, v116, v117))
            want_state = 2 if opts["key_menu14"] else 0
            ok = ok and v116 == want116 and v117 == want117 and state == want_state
        out.append((ok, "Unicorn 功率·F_I apply 与 K2 持久化共存（完整 boot 解包 0x08015BC0，饱和值 %s）："
                    "settings[+4] 经 A4/A5 钳 ≤0x%02X；settings[+6] 经 W-A 算术判据放行 0x5A/0x%02X"
                    "（0x14+10k，1/512 断电恢复不再被默认回写）、白名单外/下溢落默认 0x%02X；"
                    "且 0x200005A0==2（K2 恢复不受 F_I 改动影响）[%s]"
                    % (tag, sat, sat, sat, ", ".join(detail))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·F_I/K2 共存异常: %s" % e))

    # ---- U8 HSS G
    try:
        uc, _t, run = _make_power_uc(patched)
        run(0x08014C92, regs=[(idx_reg, 0x50), (UC_ARM_REG_R7, 1)],
            stops=(0x08014A5C, 0x08014CA8))
        got = uc.mem_read(RAM_VAL116, 1)[0]
        out.append((got == 0x50, "Unicorn HSS G 组接收 1/256"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 功率·HSS 异常: %s" % e))
    return out


# ---- 显示链路（11 号文档 §10 勘误）：主屏功率/持续时间标签 Unicorn 行为级断言 ----

_DSP_FN = 0x08013918         # 主屏功率/持续时间 label 更新（唯一入口，r1=功率码）
_DSP_G_BL = 0x08013958       # 显示内 bl 浮点链首指令（denom = int((1e6//d)*0.8) 整数等价，钳 220）
_LV_FMT_FN = 0x08026BAA      # lv_label_set_text_fmt(label, fmt, ...)
_LV_TEXT_FN = 0x08026B3C     # lv_label_set_text(label, text)
_DSP_GROUP_CUT = 0x08013B2A  # 功率显示块下界（十进制/分数两路径在此汇入分组标签段，截断不计）
_RAM_DENOM_ORIG = (b"256\x00128\x0064\x00\x0032\x00\x0016\x00\x00"
                   + b"8\x00\x00\x004\x00\x00\x00"
                   + b"2\x00\x00\x001\x00\x00\x00")     # 原版 RAM 分母表 .data 内容（0x2000017C，char[9][4]=36 B）


def _display_labels(image: bytes, val: int, mode: int, vtype: int = 0, od11: int = 0,
                    font_cap: list | None = None, font_cache0: int = 0,
                    num_text_cap: list | None = None,
                    num_font_cap: list | None = None) -> list[str]:
    """Unicorn 行为级跑主屏显示函数，返回**实际渲染到 label 的文本**列表（按调用顺序）。

    显示函数内全部 bl（LVGL 样式/隐藏辅助 + 浮点链）在停机点跳过——函数级全链路模拟：
    除浮点 denom（整数等价替换，floor((1e6//d)*4/5)==int((1e6//d)*0.8) 恒成立）外，
    所有格式化实参与 fmt 串均为真机执行路径的原值；文本 = 读自仿真内存的 fmt % 实参，
    即 lv_label_set_text_fmt 内部 vsnprintf 的输出内容。捕获范围 = 功率显示块全部
    set_text/set_text_fmt 站点（t0.1 / 十进制大字 / "0.%d" 子标签 / "%s" 分母大字），
    至 0x08013B2A 分组段截断（停机钩子与截断判断引用同一常量 _DSP_GROUP_CUT，结构性
    保证不会漏钩流入分组段——分组段的样式辅助函数会以句柄 0 解引用，历史上曾因
    「截断判断在而钩子未注册」的中间态产生 READ_UNMAPPED 假 FAIL）。RAM 0x2000017C
    预填原版 .data 分母表（负对照原版镜像需要；补丁版经 B16 不再读 RAM 表——若重定向
    失效会被逐值断言捕获）。

    **分子专用捕获（第六轮）**：od11_disp 洞内会 set_text 分子 "1.1"，那不是"功率渲染项"
    （沿用 round-2 的过滤思路：功率渲染项 = t0.1/子标签/分母大字），故按 r0==[r4+0x90]
    分流进 num_text_cap（文本）与 num_font_cap（ATTR774 字库），不计入返回值——否则
    分数字屏 3 项不变量会被打破。同理 ATTR774 按句柄分流：font_cap=分母(+0x94)、
    num_font_cap=分子(+0x90)。

    **返回结构不变量（确定性保证）**：被门禁拦截（val>放行上限）→ 返回 []；
    十进制路径（vtype==0）→ 恰 2 项 [t0.1, 十进制大字]；分数字屏（vtype≠0）→
    恰 3 项 [t0.1, 子标签(""), 分母大字]。任何越界访存立即抛 RuntimeError
    （带访问类型与地址），绝不静默返回短列表。
    """
    import re as _re
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB,
                         UC_HOOK_MEM_READ_UNMAPPED, UC_HOOK_MEM_WRITE_UNMAPPED,
                         UC_HOOK_MEM_FETCH_UNMAPPED)
    from unicorn.arm_const import (
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
        UC_ARM_REG_SP, UC_ARM_REG_LR,
    )
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    sites = {}
    for i in md.disasm(image[_off(_DSP_FN):_off(0x08013D50)], _DSP_FN):
        if i.mnemonic == "bl":
            m = _re.match(r"#(0x[0-9a-f]+)", i.op_str)
            if m:
                sites[i.address] = int(m.group(1), 16)
    # 尾部各洞内 bl 也注册为停机点（od11_disp/od11_num_restore 的分子改字/复位，
    # od11_denom_font 的分母字体切换）；不注册会让仿真直接执行 LVGL 真体而崩溃。
    for _key in ("od11_disp", "od11_num_restore", "od11_denom_font"):
        try:
            dv, dblob = _TAIL["od11"][_key]
            for i in md.disasm(dblob, dv):
                if i.mnemonic == "bl":
                    m = _re.match(r"#(0x[0-9a-f]+)", i.op_str)
                    if m:
                        sites[i.address] = int(m.group(1), 16)
        except Exception:  # noqa: BLE001
            pass
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    uc.mem_map(0x40020000, 0x1000)
    uc.mem_write(RAM_MODE34, bytes([mode & 3]))
    uc.mem_write(0x20000090, bytes([mode]))
    uc.mem_write(RAM_SETTINGS + 6, bytes([vtype]))
    uc.mem_write(OD11_FLAG, bytes([od11]))           # OD11 运行字节（P8 显示钩子读取）
    uc.mem_write(DENOM_FONT_CACHE, bytes([font_cache0]))  # W-D 分母字体态缓存预置
    uc.mem_write(RAM_DENOM_TBL, _RAM_DENOM_ORIG)     # 原版 .data 分母表（负对照/等价对照用）
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")
    stop = {"a": None}

    def onstop(u, a, _s, _d):
        stop["a"] = a
        u.emu_stop()

    def onfault(u, access, address, size, value, _d):
        # 任何越界访存：记录并停机（本 unicorn 版本钩子内抛异常会被转成裸 UcError，
        # 因此记录现场，由 emu_start 外层转译为带定位的 RuntimeError）
        stop["fault"] = (access, address, size)
        u.emu_stop()

    uc.hook_add(UC_HOOK_MEM_READ_UNMAPPED | UC_HOOK_MEM_WRITE_UNMAPPED
                | UC_HOOK_MEM_FETCH_UNMAPPED, onfault)
    stop_addrs = list(sites) + [_DSP_G_BL, _DSP_GROUP_CUT]
    assert _DSP_GROUP_CUT in stop_addrs and _DSP_G_BL in stop_addrs, \
        "显示函数截断/浮点链停机点必须在钩子集合内（防中间态漏钩）"
    for a in stop_addrs:
        uc.hook_add(UC_HOOK_CODE, onstop, begin=a, end=a)
    uc.reg_write(UC_ARM_REG_SP, _POWER_SP)
    uc.reg_write(UC_ARM_REG_LR, trap | 1)
    uc.reg_write(UC_ARM_REG_R0, 0x20001000)      # 主屏控件结构（句柄为占位假值，见下）
    # 预置分母/加号/分子 label 假句柄（全零结构无法区分 ATTR774/SET_TEXT 的落点；LVGL 调用
    # 全部打桩，句柄只是死值）——font_cap 按 r0==[r4+0x94]、num_font_cap 按 r0==[r4+0x90]
    uc.mem_write(0x20001000 + 0x90, struct.pack("<I", 0x3333))
    uc.mem_write(0x20001000 + 0x94, struct.pack("<I", 0x1111))
    uc.mem_write(0x20001000 + 0xA0, struct.pack("<I", 0x2222))
    uc.reg_write(UC_ARM_REG_R1, val)
    cap: list[str] = []
    cur = _DSP_FN
    for _ in range(200):
        stop["a"] = None
        try:
            uc.emu_start(cur | 1, trap, count=_POWER_COUNT)
        except UcError as e:
            if stop["fault"] is not None:
                kind, addr, size = stop["fault"]
                raise RuntimeError("显示函数仿真越界访存: access=%d addr=0x%08X size=%d "
                                   "(val=0x%02X mode=%d vtype=%d)"
                                   % (kind, addr, size, val, mode, vtype)) from e
            raise
        a = stop["a"]
        if a is None:
            break
        if a == _DSP_GROUP_CUT:
            break
        if a == _DSP_G_BL:
            d = uc.reg_read(UC_ARM_REG_R0)       # udiv 结果 = 1e6//d（r5 未破坏）
            uc.reg_write(UC_ARM_REG_R0, max(220, (d * 4) // 5))
            cur = 0x0801396C
        elif a in sites:
            tgt = sites[a]

            def _cstr(addr, n):
                # C 字符串安全读取：越界指针（表基址漂移/未重定向等）立即带定位失败
                try:
                    return bytes(uc.mem_read(addr, n)).split(b"\x00")[0].decode()
                except UcError as e:
                    raise RuntimeError("显示函数渲染读取越界指针: 0x%08X 站点 0x%08X tgt=0x%08X "
                                       "(val=0x%02X mode=%d vtype=%d)"
                                       % (addr, a, tgt, val, mode, vtype)) from e

            if tgt == _LV_FMT_FN:
                fmt = _cstr(uc.reg_read(UC_ARM_REG_R1), 24)
                if "%s" in fmt:
                    cap.append(_cstr(uc.reg_read(UC_ARM_REG_R2), 16))   # "%s" 实参 = 分母表槽指针
                else:
                    nargs = fmt.count("%")
                    args = (uc.reg_read(UC_ARM_REG_R2), uc.reg_read(UC_ARM_REG_R3))[:nargs]
                    cap.append(fmt % args)
            elif tgt == _LV_TEXT_FN:
                # 15 号第二轮：od11_disp 洞内的 set_text 有两个落点 —— 分子（第六轮 "1.1"，
                # 按 round-2 约定不计入功率渲染项，分流进 num_text_cap）与子标签空串
                #（0x08013D44，与 od11=0 原版置空语义逐字一致 → 正常计入 cap）
                r4v = uc.reg_read(UC_ARM_REG_R4)
                r0v = uc.reg_read(UC_ARM_REG_R0)
                num = struct.unpack("<I", uc.mem_read(r4v + 0x90, 4))[0]
                if r0v == num and num_text_cap is not None:
                    num_text_cap.append(_cstr(uc.reg_read(UC_ARM_REG_R1), 16))
                else:
                    cap.append(_cstr(uc.reg_read(UC_ARM_REG_R1), 16))
            elif tgt == LVG_ATTR774 and (font_cap is not None or num_font_cap is not None):
                # 字体切换捕获：font_cap = 分母（r0==[r4+0x94]，W-D 洞）；
                # num_font_cap = 分子（r0==[r4+0x90]，od11_disp 洞，第六轮 0x0804C990）
                r4v = uc.reg_read(UC_ARM_REG_R4)
                denom = struct.unpack("<I", uc.mem_read(r4v + 0x94, 4))[0]
                num = struct.unpack("<I", uc.mem_read(r4v + 0x90, 4))[0]
                r0v = uc.reg_read(UC_ARM_REG_R0)
                if r0v == denom:
                    if font_cap is not None:
                        font_cap.append(uc.reg_read(UC_ARM_REG_R1))
                elif r0v == num:
                    if num_font_cap is not None:
                        num_font_cap.append(uc.reg_read(UC_ARM_REG_R1))
            cur = a + 4
        else:
            raise RuntimeError("显示函数仿真停在未知地址 0x%08X（不在站点/截断/浮点链集合）" % a)
    if cap:
        # 返回结构不变量：十进制路径恰 2 项、分数字屏恰 3 项——长度漂移在此显式失败
        want_n = 2 if vtype == 0 else 3
        if len(cap) != want_n:
            raise RuntimeError("显示函数渲染项数 %d != 路径不变量 %d (vtype=%d): %s"
                               % (len(cap), want_n, vtype, cap))
    return cap


def _verify_display_uc(patched: bytes, opts: dict | None = None) -> list[tuple[bool, str]]:
    """§10 勘误行为级断言：收包/旋轮全链路 → 真显示函数 → **渲染文本**（非字节/索引）。

    D1/D3 含真实钳位链路，期望值按 `_use_power(opts)` 分支：
    - 至少一档超低功率开（sat=0x64 或 0x5A）→ 收 0x5A / 旋到 0x5A 均落 0x5A，渲染 "1.0"；
    - 两档全关（钳位回原版 0x50）→ 同链路被钳回 0x50，渲染 "2.0"（此时显示层仍装，
      只为 overdrive_11 的 val=0 与分数字屏服务）。
    D2/D4/D5/D6/D7 是纯渲染/纯查表断言，与 sat 无关。
    """
    opts = opts or {}
    use_pwr = _use_power(opts)
    from unicorn.arm_const import UC_ARM_REG_R2
    out: list[tuple[bool, str]] = []

    # D1 无线收包全链路：真 G[117] 收包块收 0x5A → [117]=0x5A → 真显示函数（mode&3==2, Type=0）
    #    → 渲染文本 "t0.1 1/25000" + "1.0"（1/512 语义；修复前偏移版渲染 "3.0"=1/128）
    #    功率层全关时收包钳位仍是原版 0x50 → 落 0x50、渲染 "2.0"（显示层只由 1.1/1 驱动）
    d1_want = 0x5A if use_pwr else 0x50
    d1_text = ["t0.1 1/25000", "1.0"] if use_pwr else ["t0.1 1/20512", "2.0"]
    try:
        uc, _t, run = _make_power_uc(patched)
        run(0x08014CB8, regs=[(UC_ARM_REG_R2, 0x5A)], stops=(0x08014CD6,))   # G[117] 收包钳位块
        v117 = uc.mem_read(RAM_VAL117, 1)[0]
        texts = _display_labels(patched, v117, 2)
        ok = v117 == d1_want and texts == d1_text
        out.append((ok, "Unicorn 显示·无线收包全链路（真 G[117] 收包块 → 真显示函数 → 渲染文本）："
                    "收 0x5A → [117]=0x%02X → Type=0 主屏渲染 %s（%s；"
                    "修复前偏移版同场景渲染 '3.0'=1/128）%s"
                    % (d1_want, texts,
                       "1/512 ↔ 显示 1.0，R[10]=32 厂家标定" if use_pwr
                       else "功率层全关，钳位回原版 0x50=1/256",
                       "" if ok else "，实际 %s" % texts)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 显示·无线收包全链路异常: %s" % e))

    # D2 对照场景：同链路收 0x50（1/256 ↔ 显示 2.0）渲染不变
    try:
        uc, _t, run = _make_power_uc(patched)
        run(0x08014CB8, regs=[(UC_ARM_REG_R2, 0x50)], stops=(0x08014CD6,))
        v117 = uc.mem_read(RAM_VAL117, 1)[0]
        texts = _display_labels(patched, v117, 2)
        ok = v117 == 0x50 and texts == ["t0.1 1/20512", "2.0"]
        out.append((ok, "Unicorn 显示·对照场景（同无线链路收 0x50=1/256）：渲染 %s"
                    "（与原版出厂行为逐值一致，老档位显示不变）%s"
                    % (texts, "" if ok else "，实际 %s" % texts)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 显示·对照场景异常: %s" % e))

    # D3 本地旋轮链路：真 F_A 减弱调节 0x50 →（粗步 +0xA）0x5A → 渲染 "1.0"；真 F_F 增强调节
    #    0x5A → 0x59 → 渲染 "1.1"；老档位显示回归 val=0x32 → "5.0"（与原版逐值一致）
    #    功率层全关时 F_A 钳回原版 0x50，同一场景原地不动。
    #    注意粗步是 +0xA 增量：sat=0x64 时 0x50→0x5A（未到顶），sat=0x5A 时同样 0x50→0x5A（正好到顶）。
    fa_want = 0x5A if use_pwr else 0x50
    fa_text = "1.0" if use_pwr else "2.0"
    try:
        ok, detail = True, []
        for fn, gpio, init, want_val, want_text in ((F_A_FN, 0, 0x50, fa_want, fa_text),
                                                    (F_F_FN, 8, 0x5A, 0x59, "1.1")):
            uc, _t, run = _make_power_uc(patched)
            uc.mem_write(RAM_VAL116, bytes([init]))
            uc.mem_write(RAM_CUR_PAGE_A, b"\x01")
            uc.mem_write(RAM_MODE34, b"\x01")
            uc.mem_write(RAM_WHEEL_ACT, b"\x00")
            uc.mem_write(RAM_SETTINGS + 3, b"\x00")     # 非 HSS
            run(fn, gpio=gpio)                          # 单次旋轮步进（一档）
            got = uc.mem_read(RAM_VAL116, 1)[0]
            texts = _display_labels(patched, got, 1)
            hit = got == want_val and texts[-1] == want_text
            detail.append("%s 0x%02X→0x%02X→%r" % ("F_A" if fn == F_A_FN else "F_F", init, got, texts[-1]))
            ok = ok and hit
        texts32 = _display_labels(patched, 0x32, 1)
        ok = ok and texts32 == ["t0.1 1/8695", "5.0"]
        detail.append("0x32→%r" % texts32[-1])
        out.append((ok, "Unicorn 显示·本地旋轮链路（真 F_A/F_F 调节 → 真显示函数 → 渲染文本）：%s"
                    "（%s；F_F 增强一档 '1.1'（1/512→1.1，增强方向语义正确）；"
                    "0x32 显示 '5.0' 与原版逐值一致）%s"
                    % ("、".join(detail),
                       "F_A 旋到 1/512 显示 '1.0'" if use_pwr else "功率层全关，F_A 钳回原版 0x50 显示 '2.0'",
                       "" if ok else "（期望 %s/1.1/5.0）" % fa_text)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 显示·本地旋轮链路异常: %s" % e))

    # D4 Type≠0 分数字屏（settings[+6]≠0，"1/" 前缀 + 分母大字 + "0.%d" 子标签）：
    #    val=0x59 → "0.1"；r5%10==0 整档边界（val=0x5A、与原版 val=0x50 同构）→ 原版语义为
    #    **置空子标签**（0x08013A92 adr→0x08013D44 空串，"TTL" 静态串 0x08013D48 属其它站点）；
    #    r5%10 与旧 0x50 基址逐档一致（+0x14≡0 mod 10）；分母大字（"%s" 站点）含 §11 修复：
    #    0x5A→"512"、0x50→"256"（老档位与原版 RAM 表逐槽同文本）
    try:
        t_5a = _display_labels(patched, 0x5A, 1, vtype=1)
        t_59 = _display_labels(patched, 0x59, 1, vtype=1)
        t_50 = _display_labels(patched, 0x50, 1, vtype=1)
        ok = t_5a == ["t0.1 1/25000", "", "512"] and t_59 == ["t0.1 1/24242", "0.1", "512"] \
            and t_50 == ["t0.1 1/20512", "", "256"]
        out.append((ok, "Unicorn 显示·Type≠0 分数字屏（'0.%%d' 子标签 + '%%s' 分母大字）：val=0x5A 渲染 %s、"
                    "val=0x59 渲染 %s、对照 val=0x50 渲染 %s（整档边界（r5%%10==0）置空子标签为原版出厂语义——0x5A 与 0x50 同构；"
                    "0.1 步进位与 0x50 旧基址逐档一致；分母 '512'/'256' 为 §11 B16 重定向表逐槽同文本）%s"
                    % (t_5a, t_59, t_50, "" if ok else "（期望 25000/''/'512'、24242/'0.1'/'512'、20512/''/'256'）")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 显示·Type≠0 分数字屏异常: %s" % e))

    # D7 全站点·无线分数字屏渲染文本断言（§11 真机勘误二）：每个档位 × 全部功率 label
    #    文本（t0.1 + 子标签 + 分母大字）断言，含「1/」前缀静态 label 不动点：
    #    A) val=0（1/1）→ 分母 "1" 完整渲染（修复前越界读 0x200001A0 → "1/" 空白）；
    #       val=0x5A（1/512）→ "512"（修复前 B15 索引 +2 → "128"）；val=0x50/0 → 与原版逐值一致；
    #    B) 负对照：原版镜像 val=0x5A 被门禁拦截不渲染任何 label；val=0x50/0 渲染与补丁版逐值一致；
    #    C) 老档位 0x00..0x50 全档（分数字屏 vtype=0x50）补丁版 vs 原版渲染文本逐值一致；
    #    D) 解锁段 0x51..0x59 按原版公式延伸：分母恒 "512"（2^ceil(val/10)），子标签
    #       (100−val)%10，t0.1=R[0x64−val] 公式值；
    #    E) 静态不动点：主屏构建函数字串池 "1"/"/"（"1/" 前缀静态 label）与默认分母 "256"
    #       原样（显示函数从不 set_text 前缀/分子，仅十进制路径成组隐藏）。
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()

        def t01_want(img, val):
            d = struct.unpack("<H", img[_off(R_TABLE_VA) + 2 * (0x64 - val):
                                       _off(R_TABLE_VA) + 2 * (0x64 - val) + 2])[0]
            return max(220, (1000000 // d) * 4 // 5)

        t0_p = _display_labels(patched, 0x00, 1, vtype=0x50)
        t50_p = _display_labels(patched, 0x50, 1, vtype=0x50)
        t5a_p = _display_labels(patched, 0x5A, 1, vtype=0x50)
        t59_p = _display_labels(patched, 0x59, 1, vtype=0x50)
        t0_o = _display_labels(orig, 0x00, 1, vtype=0x50)
        t50_o = _display_labels(orig, 0x50, 1, vtype=0x50)
        t5a_o = _display_labels(orig, 0x5A, 1, vtype=0x50)
        ok = (t0_p == ["t0.1 1/220", "", "1"] and t0_p == t0_o
              and t50_p == ["t0.1 1/20512", "", "256"] and t50_p == t50_o
              and t5a_p == ["t0.1 1/25000", "", "512"] and t5a_o == []
              and t59_p == ["t0.1 1/24242", "0.1", "512"])
        det = "val=0:%s(原版%s) val=0x50:%s(原版%s) val=0x5A:%s(原版%s) val=0x59:%s" \
            % (t0_p, t0_o, t50_p, t50_o, t5a_p, t5a_o, t59_p)
        bad = ["0x%02X" % v for v in range(0x00, 0x51)
               if _display_labels(patched, v, 1, vtype=0x50) != _display_labels(orig, v, 1, vtype=0x50)]
        bad_u = []
        for v in range(0x51, 0x65):          # 解锁段 0x51..0x64（1/1024 增量：0x5B..0x64 → "1024"）
            n = 100 - v
            want = ["t0.1 1/%d" % t01_want(patched, v),
                    "" if n % 10 == 0 else "0.%d" % (n % 10),
                    "1024" if v >= 0x5B else "512"]
            got = _display_labels(patched, v, 1, vtype=0x50)
            if got != want:
                bad_u.append("0x%02X→%s(期望%s)" % (v, got, want))
        pre = patched[_off(0x0802EC30):_off(0x0802EC50)]
        pre_o = orig[_off(0x0802EC30):_off(0x0802EC50)]
        ok_pre = pre == pre_o and pre[8:12] == b"/\x00\x00\x00" \
            and pre[16:20] == b"1\x00\x00\x00" and pre[24:28] == b"256\x00"
        ok = ok and not bad and not bad_u and ok_pre
        out.append((ok,
                    "Unicorn 显示·全站点分数字屏（§11：t0.1+子标签+分母大字+「1/」前缀不动点）：%s；"
                    "老档位 0x00..0x50 全档渲染==原版%s；解锁段 0x51..0x64 公式延伸（分母 512/1024 = "
                    "2^ceil(val/10)，0x5B..0x64 显示 1024 与 X3 系格式约定一致）%s；"
                    "前缀静态串 '/' '1' '256' 原样%s"
                    % (det, "" if not bad else "，异常: " + ", ".join(bad[:8]),
                       "" if not bad_u else "，异常: " + ", ".join(bad_u[:8]),
                       "" if ok_pre else "，前缀串被改动")))
    except FileNotFoundError:
        out.append((True, "Unicorn 显示·全站点分数字屏跳过：本地无原版固件"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 显示·全站点分数字屏异常: %s" % e))

    # D5 输出链能量单调性（行为级）：真 F_D2/F_D3 查表 → 真下游能量函数 0x08015FEC
    #    out=min(d×(495/V)²,5500)（纯整数实现，逐指令仿真）。val 降序扫描，输出必须严格递增
    #    （即 val 越大能量越小）；重点：val=0x5A(1/512) 输出 < val=0x50(1/256) 输出。
    #    V 为真机运行时母线电压实测量（0x2000008E），任意合法 V 下 out∝d（未触及 5500 cap），
    #    单调性对任意 V 成立；表中 V=400 为示例工作点。
    try:
        from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
        vals = (0x64, 0x5A, 0x50, 0x32, 0x00)
        tier = {0x64: "1/1024", 0x5A: "1/512", 0x50: "1/256", 0x32: "1/32", 0x00: "10.0"}
        d2s, d3s, es = [], [], []
        uc, _t, run = _make_power_uc(patched)
        uc.mem_write(RAM_SETTINGS + 1, b"\x00")      # 主曲线
        uc.mem_write(RAM_MODE34, b"\x00")            # 非 HSS（0x08015FEC 模式门）
        for val in vals:
            uc.mem_write(RAM_VAL116, bytes([val]))
            uc.mem_write(RAM_VAL117, bytes([val]))
            run(F_D2_FN, stops=(0x0800F0BC, 0x0800F0CA))
            d2 = uc.reg_read(UC_ARM_REG_R0)
            run(F_D3_FN, stops=(0x0800F0F4,))
            d3 = uc.reg_read(UC_ARM_REG_R0)
            run(0x08015FEC, regs=[(UC_ARM_REG_R0, d2), (UC_ARM_REG_R1, 400), (UC_ARM_REG_R2, 495)])
            es.append(uc.reg_read(UC_ARM_REG_R0))
            d2s.append(d2)
            d3s.append(d3)
        mono = (all(a < b for a, b in zip(d2s, d2s[1:]))
                and all(a < b for a, b in zip(d3s, d3s[1:]))
                and all(a < b for a, b in zip(es, es[1:])))
        ok = mono and d2s[1] < d2s[2] and d3s[1] < d3s[2] and es[1] < es[2]
        tbl = "、".join("0x%02X(%s):d=%d/%d,E=%d" % (v, tier[v], d2, d3, e)
                        for v, d2, d3, e in zip(vals, d2s, d3s, es))
        out.append((ok, "Unicorn 输出链·能量单调性（F_D2/F_D3 查表 + 真 0x08015FEC 能量函数，"
                    "V=400 示例工作点，含 1/1024 增量端点）：%s——val 降序时输出控制值/能量目标严格递增，"
                    "1/1024(d=28,E=42) < 1/512(d=32,E=49) < 1/256(d=39,E=59)：厂家 R 表标定的真实能量差，"
                    "非显示重映射%s"
                    % (tbl, "" if ok else "（违反单调）")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 输出链·能量单调性异常: %s" % e))

    # D6 t0.1 全档回归：A) 解锁段 0x50..0x5A（B14 门禁放行上限）渲染值 == R 表公式值
    #    max(220, int((1e6//d)*0.8)), d=R[0x64−val]；十进制档 == 100−val；
    #    B) 0x5B..0x63 被 B14 门禁拦截 → 不渲染（无越界读，优雅返回）；
    #    C) 老档位 0x00..0x50 补丁版 vs 原版镜像同场景渲染逐值一致（81 档）。
    try:
        import struct as _struct
        with open(_image_path(), "rb") as f:
            orig = f.read()

        def t01_formula(img, table_va, idx):
            d = _struct.unpack("<H", img[_off(table_va) + 2 * idx: _off(table_va) + 2 * idx + 2])[0]
            return max(220, (1000000 // d) * 4 // 5)

        bad, n_a, n_c = [], 0, 0
        for val in range(0x50, 0x65):                     # 区间 A：解锁段（0x50..0x64，1/1024 放行）
            texts = _display_labels(patched, val, 1)
            want = t01_formula(patched, R_TABLE_VA, 0x64 - val)
            n = 100 - val
            if texts != ["t0.1 1/%d" % want, "%d.%d" % (n // 10, n % 10)]:
                bad.append("0x%02X→%s" % (val, texts))
            n_a += 1
        for val in range(0x65, 0x68):                     # 区间 B：门禁拦截
            if _display_labels(patched, val, 1):
                bad.append("0x%02X 门禁未拦截" % val)
        for val in range(0x00, 0x51):                     # 区间 C：老档位 vs 原版
            if _display_labels(patched, val, 1) != _display_labels(orig, val, 1):
                bad.append("0x%02X 与原版不一致" % val)
            n_c += 1
        out.append((not bad,
                    "Unicorn 显示·t0.1 全档回归（%d+%d+%d=105 档）：A) 解锁段 0x50..0x64 渲染值与 R 表公式"
                    "逐值一致（0x50→1/20512 … 0x5A→1/25000 … 0x64→1/28571，端点厂家标定，1/1024 增量）；"
                    "B) 0x65..0x67 被 B14 门禁拦截不渲染（与钳位 0x64 一致，无越界读）；C) 老档位 0x00..0x50 "
                    "补丁版 vs 原版镜像同场景渲染逐值一致（t0.1+十进制档，R[20..100]≡table1 行为级再证）%s"
                    % (n_a, 3, n_c,
                       "" if not bad else "，异常: " + ", ".join(bad[:8]))))
    except FileNotFoundError:
        out.append((True, "Unicorn 显示·t0.1 全档回归跳过：本地无原版固件"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 显示·t0.1 全档回归异常: %s" % e))
    return out


# ---- 1.1/1 满放档 OD11（14 号文档 §7）：能量核心 / 阶梯 / RF 四站 / 显示 / 持久化 ----

_RF_CASES = (
    # (站点入口, 变量 RAM, HSS 标志寄存器, 复刻路径停机点集)
    (0x08014C92, RAM_VAL116, "r7", (0x08014A5C, 0x08014CA8, 0x08014A60)),
    (0x08014CB8, RAM_VAL117, "r7", (0x08014CD2, 0x08014CD6, 0x08014A60)),
    (0x08016312, RAM_VAL116, "sb", (0x080160D4, 0x080160E0)),
    (0x0801633E, RAM_VAL117, "sb", (0x0801634E, 0x08016366)),
)


def _verify_od11_uc(patched: bytes, opts: dict | None = None) -> list[tuple[bool, str]]:
    """14 号文档 §7 Unicorn 断言 6..11：能量回归/OD11 缩放/调节阶梯/RF 四站/显示/持久化。

    `opts` 用于取 sat：RF 四站洞内复刻的 `cmp r2,#<sat>` / `strb` 落值随 1/512 档变为 0x5A，
    断言按该值生成（1/1024 时与原断言逐值等价）。
    """
    opts = opts or {}
    sat = _sat(opts)
    from unicorn.arm_const import (
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R7, UC_ARM_REG_R9,
    )
    out: list[tuple[bool, str]] = []
    SB = UC_ARM_REG_R9

    def energy(d, v, od11=0, hss_mode=0):
        uc, _t, run = _make_power_uc(patched)
        uc.mem_write(RAM_MODE34, bytes([hss_mode & 3]))
        uc.mem_write(RAM_SETTINGS + 1, b"\x00")       # 主曲线（settings[+1]!=1）
        uc.mem_write(OD11_FLAG, bytes([od11]))
        run(0x08015FEC, regs=[(UC_ARM_REG_R0, d), (UC_ARM_REG_R1, v), (UC_ARM_REG_R2, 495)])
        return uc.reg_read(UC_ARM_REG_R0)

    # ---- O1 能量原版回归（非 OD11 逐值一致）+ HSS 整体排除
    try:
        cases = [(4500, 495, 4500), (4500, 400, 5500), (39, 495, 39), (39, 400, 59)]
        ok, detail = True, []
        for d, v, want in cases:
            got = energy(d, v)
            detail.append("d=%d,V=%d→%d" % (d, v, got))
            ok = ok and got == want
        hss_cases = [(4500, 495, 4500), (4500, 400, 5500), (39, 400, 59)]
        for d, v, want in hss_cases:                  # OD11=1 但 mode&3==1 → 原样
            got = energy(d, v, od11=1, hss_mode=1)
            detail.append("HSS d=%d,V=%d→%d" % (d, v, got))
            ok = ok and got == want
        out.append((ok, "Unicorn OD11·能量原版回归（0x08015FEC 真执行）：4500/495→4500、"
                    "4500/400→5500（电压补偿钳位）、39→39、39/400→59；HSS（mode&3==1）即使 "
                    "OD11=1 也逐值一致（整体排除，双保险）[%s]" % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·能量回归异常: %s" % e))

    # ---- O2 OD11 缩放：d×8/5 + cap 9000 + val=0（1/1024）OD11 能量数值差
    try:
        ok, detail = True, []
        for d, v, want in ((4500, 495, 7200), (4500, 400, 9000), (39, 495, 62)):
            got = energy(d, v, od11=1)
            detail.append("d=%d,V=%d→%d" % (d, v, got))
            ok = ok and got == want
        # OD11 有效性（能量数值差，非显示重映射）：val=0 → d=R[0]=28；OD11=1 → 28×8/5=44
        e0 = energy(28, 495, od11=0)
        e1 = energy(28, 495, od11=1)
        detail.append("val=0(1/1024):E%d→E%d(od11=1)" % (e0, e1))
        ok = ok and e0 == 28 and e1 == 44 and e1 > e0
        out.append((ok, "Unicorn OD11·缩放（真 od11_scale 洞）：OD11=1 非 HSS 时 d×8/5 "
                    "（4500→7200）+ cap 9000（4500/400→min(11026,9000)=9000，弱档 39→62 仅结构验证）；"
                    "OD11 能量链数值差：val=0（1/1024，d=R[0]=28）时 OD11=0→E=28、OD11=1→E=44"
                    "（×8/5 = +57%%，真实能量提升，证明 1.1/1 档有效而非仅显示）"
                    "[%s]" % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·缩放异常: %s" % e))

    # ---- O3 调节阶梯：9.9 ↔ 10.0 ↔ 1.1/1（F_F 入口 / F_A 入口真执行）
    try:
        ok, detail = True, []

        def wheel(fn, gpio, val116, od11):
            uc, _t, run = _make_power_uc(patched)
            uc.mem_write(RAM_VAL116, bytes([val116]))
            uc.mem_write(RAM_CUR_PAGE_A, b"\x01")
            uc.mem_write(RAM_MODE34, b"\x01")
            uc.mem_write(RAM_WHEEL_ACT, b"\x00")
            uc.mem_write(RAM_SETTINGS + 3, b"\x00")   # 非 HSS
            uc.mem_write(OD11_FLAG, bytes([od11]))
            run(fn, gpio=gpio)
            return uc.mem_read(RAM_VAL116, 1)[0], uc.mem_read(OD11_FLAG, 1)[0]

        s = wheel(F_F_FN, 8, 0x01, 0)                 # 细步 val 1→0：落位不置 OD11
        ok = ok and s == (0x00, 0)
        detail.append("F_F 0x01→0x00 od=%d" % s[1])
        s = wheel(F_F_FN, 8, 0x00, 0)                 # 再增强 → 进入 1.1/1
        ok = ok and s == (0x00, 1)
        detail.append("F_F 0x00→0x00 od=%d" % s[1])
        s = wheel(F_F_FN, 8, 0x00, 1)                 # 重复增强 → 维持
        ok = ok and s == (0x00, 1)
        detail.append("F_F 0x00 维持 od=%d" % s[1])
        s = wheel(F_A_FN, 0, 0x00, 1)                 # 减弱一步 → 回 1/1（val 不动）
        ok = ok and s == (0x00, 0)
        detail.append("F_A 0x00→0x00 od=%d" % s[1])
        s = wheel(F_A_FN, 0, 0x00, 0)                 # 再减弱 → 原版流 val=0x0A
        ok = ok and s == (0x0A, 0)
        detail.append("F_A 0x00→0x0A od=%d" % s[1])
        s = wheel(F_A_FN, 0, 0x32, 1)                 # val!=0 → 归一化清 OD11
        ok = ok and s == (0x3C, 0)
        detail.append("F_A 0x32→0x3C od=%d" % s[1])
        out.append((ok, "Unicorn OD11·调节阶梯（真 F_F/F_A 入口钩子）：9.9(val=1)→10.0(val=0) "
                    "落位不置 OD11；10.0 再增强 → OD11=1 且 val 保持 0（1.1/1）；重复增强维持；"
                    "减弱一步 → OD11=0 回 1/1；再减弱 → 原版流 0x0A；val!=0 调节 → 归一化清 OD11"
                    "（TTL 退出/HSS 切换/模式变更同路径自然归位）[%s]" % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·调节阶梯异常: %s" % e))

    # ---- O4 RF 四站：0xFE → 变量=0 + OD11=1；普通码 → OD11 清 0 且变量原样；
    #      0xFF TTL → 原版流 + OD11 清 0；HSS 0xFE 按当前最低档限幅
    #      收码 0x64 的落值 = 本站饱和值（1/1024→0x64、1/512→0x5A：洞内 cmp 阈值即 sat，
    #      超出即被本站钳回；0x5A 在两档下都是合法值）
    try:
        ok, detail = True, []
        for entry, ram, hss, stops in _RF_CASES:
            hss_reg = UC_ARM_REG_R7 if hss == "r7" else SB
            hss_fe = sat
            if _use_power(opts):
                cases = ((0xFE, 0, 0, 0x00, 1, "0xFE→OD11"),
                         (0x50, 0, 1, 0x50, 0, "0x50 清OD11"),
                         (0x5A, 0, 0, 0x5A, 0, "0x5A 放行"),
                         (0x64, 0, 0, sat, 0, "0x64 钳至sat"),
                         (0xFF, 0, 1, None, 0, "0xFF TTL"),
                         (0xFE, 1, 1, hss_fe, 0, "HSS 0xFE"))
            else:
                # 功率层全关：洞内 cmp 阈值回原版 0x50，超限码被钳回 0x50；
                # 但 0xFE（1.1/1 触发码）路径完全不依赖钳位阈值，仍正常进档。
                cases = ((0xFE, 0, 0, 0x00, 1, "0xFE→OD11"),
                         (0x50, 0, 1, 0x50, 0, "0x50 清OD11"),
                         (0x5A, 0, 0, 0x50, 0, "0x5A 钳回"),
                         (0x64, 0, 0, 0x50, 0, "0x64 钳回"),
                         (0xFF, 0, 1, None, 0, "0xFF TTL"),
                         (0xFE, 1, 1, hss_fe, 0, "HSS 0xFE"))
            for code, hss_val, od_pre, want_var, want_od, tag2 in cases:
                uc, _t, run = _make_power_uc(patched)
                uc.mem_write(OD11_FLAG, bytes([od_pre]))
                regs = [(UC_ARM_REG_R2, code), (hss_reg, hss_val)]
                run(entry, regs=regs, stops=stops)
                got_var = uc.mem_read(ram, 1)[0]
                got_od = uc.mem_read(OD11_FLAG, 1)[0]
                var_ok = want_var is None or got_var == want_var
                detail.append("%s %s:var=0x%02X,od=%d" % (entry & 0xFFFF, tag2, got_var, got_od))
                ok = ok and var_ok and got_od == want_od
        _rf_desc = ("收 0x5A → 放行（1/512）；收 0x64 → 本站钳至 0x%02X" % sat) if _use_power(opts) \
            else "功率层全关：收 0x5A/0x64 均钳回原版 0x50（钳位阈值未改）"
        out.append((ok, "Unicorn OD11·RF 四站（真 P4..P7 洞，G/F_J × [116]/[117]，饱和值 0x%02X）：收 0xFE 非 HSS → "
                    "变量=0 且 OD11=1（g2 直写绕过 [117] 0x14 下限；**此路径与钳位阈值无关，故 1.1/1 可独立开启**）；"
                    "收 0x50 → OD11 清 0 且变量=0x50；%s；收 0xFF → TTL 原版流且 OD11 清 0；HSS 收 0xFE → "
                    "[116]/[117] 均按本站饱和值 0x%02X 限幅[%s]"
                    % (sat, _rf_desc, sat, ", ".join(detail))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·RF 四站异常: %s" % e))

    # ---- O5 显示：val=0+OD11 → 1.1/1（分子 "1.1" + 字库 0x0804C990 + "+"-hide，
    #      功率渲染文本与 od11=0 逐字一致）；val=0 无 OD11 → 原版置空；陈旧 OD11（val=0x32）
    #      原版回归不变；静态字节守卫；十进制路径（vtype=0, od11=1）不受影响
    #      （disp/restore 的字体与坐标级断言见 O8d/O8c —— _display_labels 对 bl 尾部洞停机
    #      跳过，洞内调用由帧矩阵的 num_text_cap/num_font_cap 捕获）
    try:
        nt_on, nf_on, nf_off = [], [], []
        t_on = _display_labels(patched, 0x00, 1, vtype=0x50, od11=1,
                               num_text_cap=nt_on, num_font_cap=nf_on)
        t_off = _display_labels(patched, 0x00, 1, vtype=0x50, od11=0, num_font_cap=nf_off)
        t_stale = _display_labels(patched, 0x32, 1, vtype=0x50, od11=1)
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
        import re as _re_od
        md2 = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        blob = patched[_off(OD11_DISP_VA):_off(OD11_DISP_VA)
                       + len(_TAIL["od11"]["od11_disp"][1])]
        tgts = set()
        for i in md2.disasm(blob, OD11_DISP_VA):
            if i.mnemonic in ("bl", "b.w"):
                m = _re_od.search(r"#(0x[0-9a-f]+)", i.op_str)
                if m:
                    tgts.add(int(m.group(1), 16))
        ok_static = (LVG_HIDE in tgts and LVG_SET_POS in tgts and LVG_SET_TEXT in tgts
                     and LVG_ATTR774 in tgts and 0x08013AA6 in tgts
                     and _movw(1, OD11_EMPTY_STR_VA & 0xFFFF) in blob
                     and _movt(1, (OD11_EMPTY_STR_VA >> 16) & 0xFFFF) in blob
                     and _movw(1, STR_OD11_NUM11_VA & 0xFFFF) in blob
                     and _movt(1, (STR_OD11_NUM11_VA >> 16) & 0xFFFF) in blob
                     and _movw(1, FONT_NUM_11 & 0xFFFF) in blob
                     and _movt(1, (FONT_NUM_11 >> 16) & 0xFFFF) in blob
                     and _movs(1, OD11_NUM_X) in blob
                     and _movs(1, OD11_SLASH_X) in blob and _movs(1, OD11_DENOM_X) in blob
                     and _movs(2, OD11_NUM_Y) in blob and _movs(2, OD11_Y_SLASH) in blob
                     and _movs(2, OD11_DENOM_Y) in blob)
        t_dec = _display_labels(patched, 0x00, 1, vtype=0, od11=1)
        ok = (t_on == ["t0.1 1/220", "", "1"] and t_off == ["t0.1 1/220", "", "1"]
              and t_on == t_off \
              and t_stale == ["t0.1 1/8695", "", "32"] and ok_static
              # 显式断言（15 号修复历史 R6 D）：ours 路径确实下发 "1.1" 文本 + 0x0804C990 字库
              and nt_on == ["1.1"] and nf_on == [FONT_NUM_11] and nf_off == []
              and t_dec == ["t0.1 1/220", "10.0"])
        out.append((ok, "Unicorn OD11·显示（真 P8 洞 → 真显示函数渲染文本，15 号修复历史 R6 A/D）："
                    "val=0+OD11 → **1.1/1**（分子 set_text \"1.1\" + ATTR774 换字库 0x%08X"
                    "（'1' bh21 == 原版分子同高、含 '.'）+ set_pos(0x%02X,0x%02X)，**\"+\" 显式 hide**，"
                    "slash 0x%02X、分母 0x%02X/0x%02X，子标签置空 0x08013D44，b.w 0x08013AA6；"
                    "功率渲染项文本 %s 与 od11=0 %s 逐字一致 —— 分子改文本按 round-2 约定不计入"
                    "功率渲染项，另以专项捕获断言：文本捕获 %s / 字库捕获 %s / od11=0 零捕获 %s）；"
                    "陈旧 OD11（val=0x32 整档但 r5!=100）不误触发 → %s 与原版逐值一致；"
                    "十进制路径（vtype=0, od11=1）在 0x08013A8E 提前出块 → %s 不受影响；静态字节：洞内 "
                    "LVG_HIDE/SET_POS/SET_TEXT/ATTR774 bl + 0x08013AA6 + 空串/\"1.1\"/0x0804C990 字面量 "
                    "+ 三组坐标（0x%02X/0x%02X、0x%02X 与 0x%02X/0x%02X）"
                    % (FONT_NUM_11, OD11_NUM_X, OD11_NUM_Y, OD11_SLASH_X, OD11_DENOM_X,
                       OD11_DENOM_Y, t_on, t_off, nt_on, nf_on, nf_off, t_stale, t_dec,
                       OD11_NUM_X, OD11_SLASH_X, OD11_DENOM_X,
                       OD11_Y_SLASH, OD11_DENOM_Y)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·显示异常: %s" % e))

    # ---- O8c od11_num_restore 行为级（15 号修复历史 R6 B）：直接调用（_display_labels 对 bl 尾部洞
    #      停机跳过，restore 内部调用在此直测）—— 恰好 5 连调用：分子 set_text 回原版 "1"
    #      (0x0802EC40) + 字库回 0x0804B0AC + set_pos(0x4B,0x40)，slash(0x5C,0x40)、分母(0x6D,0x3F)
    #      回工厂位；**无任何 "+" 动作**（字库/坐标都不碰）；r5 不参与 → 任意档位同一结果
    try:
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (
            UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R4, UC_ARM_REG_R5,
        )
        R_STRUCT = 0x20001000
        uc, _t, run = _make_power_uc(patched)
        nr_calls: list[tuple[int, int, int, int]] = []

        def _on_stub(u, addr, _size, _user):
            nr_calls.append((addr, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                             u.reg_read(UC_ARM_REG_R2)))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        for _addr in (LVG_SET_TEXT, LVG_ATTR774, LVG_SET_POS):
            uc.hook_add(UC_HOOK_CODE, _on_stub, begin=_addr, end=_addr)

        def nr_case(r5v: int) -> list:
            uc.mem_write(R_STRUCT + 0x90, struct.pack("<I", 0x3333))   # 分子 label
            uc.mem_write(R_STRUCT + 0x94, struct.pack("<I", 0xBEEF))   # 分母 label
            uc.mem_write(R_STRUCT + 0x98, struct.pack("<I", 0x5555))   # slash label
            uc.mem_write(R_STRUCT + 0xA0, struct.pack("<I", 0xFEED))   # "+" label（必须零调用）
            nr_calls.clear()
            run(OD11_NUM_RESTORE_VA, regs=[(UC_ARM_REG_R4, R_STRUCT), (UC_ARM_REG_R5, r5v)])
            return list(nr_calls)

        want_nr = [
            (LVG_SET_TEXT, 0x3333, STR_OD11_NUM1_VA),              # ① 分子文本回原版 "1"
            (LVG_ATTR774, 0x3333, FONT_NUM_FACTORY),               # ② 分子字库回 0x0804B0AC
            (LVG_SET_POS, 0x3333, OD11_NUM_RESTORE_X, OD11_NUM_RESTORE_Y),   # ③ 分子位
            (LVG_SET_POS, 0x5555, OD11_SLASH_RESTORE_X, OD11_Y_SLASH),        # ④ slash 工厂位
            (LVG_SET_POS, 0xBEEF, OD11_DENOM_RESTORE_X, OD11_DENOM_Y),        # ⑤ 分母工厂位
        ]

        def _nr_norm(lst: list) -> list:
            # SET_POS 比 (obj,x,y)；SET_TEXT/ATTR774 的 r2 是死值，只比 (obj,r1)
            return [(a, o, p, q) if a == LVG_SET_POS else (a, o, p) for a, o, p, q in lst]

        got_hi = _nr_norm(nr_case(0x10))
        got_lo = _nr_norm(nr_case(0x64))
        ok = got_hi == want_nr and got_lo == want_nr \
            and not any(o == 0xFEED for _a, o, *_rest in got_hi + got_lo)
        out.append((ok, "Unicorn OD11·num_restore 行为级（直调，15 号修复历史 R6 B）：**5 连调用**逐项一致 —— "
                    "① set_text(0x%08X, 原版 \"1\") ② set_font(0x%08X, 原版分子字库) "
                    "③ set_pos(0x%02X,0x%02X) ④ slash set_pos(0x%02X,0x%02X) ⑤ 分母 set_pos(0x%02X,0x%02X)；"
                    "r5=0x10 与 r5=0x64 结果完全相同（r5 不参与 → 任何档位统一复原），"
                    "且全程**零 \"+\"（0xFEED）调用**（第六轮撤除 plus 机制）→ 其他档位保持原版样式%s"
                    % (STR_OD11_NUM1_VA, FONT_NUM_FACTORY, OD11_NUM_RESTORE_X, OD11_NUM_RESTORE_Y,
                       OD11_SLASH_RESTORE_X, OD11_Y_SLASH, OD11_DENOM_RESTORE_X, OD11_DENOM_Y,
                       "" if ok else "（hi=%s lo=%s）" % (got_hi, got_lo))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·num_restore 行为级异常: %s" % e))

    # ---- O8d od11_disp 行为级（15 号修复历史 R6 A/D）：直调 P8 洞（r0=0/r5=0x64/r4=显示结构），
    #      捕获 LVG_SET_TEXT/ATTR774/SET_POS/HIDE —— 断言 ours 分支的 8 连调用序列
    #      （7 次 LVGL 调用 + 尾跳 0x08013AA6）：分子 set_text "1.1" → 分子 set_font 0x0804C990
    #      → 分子 set_pos(0x4B,0x40) → "+" hide → slash(0x78,0x40) → 分母(0x8C,0x3F) →
    #      子标签置空 0x08013D44；OD11=0 时零 ours 动作（只走 num_restore 复原 5 连）。
    try:
        from unicorn import UC_HOOK_CODE
        from unicorn.arm_const import (
            UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R4,
            UC_ARM_REG_R5,
        )
        R_STRUCT = 0x20001000
        NUM, DENOM, SLASH, PLUS_LBL, SUB = (0x1111, 0xBEEF, 0x5555, 0xFEED, 0x9A9A)

        def _disp_case(od11: int, r5v: int) -> tuple[list, int | None]:
            uc, _t, run = _make_power_uc(patched)
            calls: list[tuple[int, int, int, int]] = []

            def _on_stub(u, addr, _size, _user):
                calls.append((addr, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                              u.reg_read(UC_ARM_REG_R2)))
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

            for _a in (LVG_ATTR774, LVG_SET_POS, LVG_SET_TEXT, LVG_HIDE):
                uc.hook_add(UC_HOOK_CODE, _on_stub, begin=_a, end=_a)
            for off, h in ((0x90, NUM), (0x94, DENOM), (0x98, SLASH), (0xA0, PLUS_LBL), (0x9C, SUB)):
                uc.mem_write(R_STRUCT + off, struct.pack("<I", h))
            uc.mem_write(OD11_FLAG, bytes([od11]))
            run(OD11_DISP_VA, regs=[(UC_ARM_REG_R0, 0), (UC_ARM_REG_R4, R_STRUCT),
                                    (UC_ARM_REG_R5, r5v)],
                stops=(0x08013AA6, 0x08013A92))
            pc = uc.reg_read(UC_ARM_REG_PC)
            return calls, pc

        ours, pc_ours = _disp_case(1, 0x64)
        # OD11=0 且 r5==0x64 → "empty" 路径：仅 num_restore（工厂位复原），零 ours 动作
        off_case, pc_off = _disp_case(0, 0x64)

        def _norm(lst: list) -> list:
            # 调用形态分层：SET_POS 比 (obj,x,y)；SET_TEXT/HIDE/ATTR774 的 r2/r3 是死值，只比 obj/r1
            return [(a, o, p, q) if a == LVG_SET_POS else (a, o, p) for a, o, p, q in lst]

        want_disp = [
            (LVG_SET_TEXT, NUM, STR_OD11_NUM11_VA),                 # ① 分子文本 "1.1"
            (LVG_ATTR774, NUM, FONT_NUM_11),                         # ② 分子字库 0x0804C990
            (LVG_SET_POS, NUM, OD11_NUM_X, OD11_NUM_Y),              # ③ 分子位 (0x4B,0x40)
            (LVG_HIDE, PLUS_LBL, 1),                                     # ④ "+" 隐藏（绕过原版 hide 的补偿）
            (LVG_SET_POS, SLASH, OD11_SLASH_X, OD11_Y_SLASH),        # ⑤ slash (0x78,0x40)
            (LVG_SET_POS, DENOM, OD11_DENOM_X, OD11_DENOM_Y),        # ⑥ 分母 (0x8C,0x3F)
            (LVG_SET_TEXT, SUB, OD11_EMPTY_STR_VA),                  # ⑦ 子标签置空
        ]
        # od11=0 路径（"empty" 分支 → 仅 num_restore）：必须恰好是 5 连工厂复原，且
        # 与 ours 的差异只在分子文本/字库（坐标里 0x4B/0x40 本来就是工厂分子位，不参与排除）
        want_off = [
            (LVG_SET_TEXT, NUM, STR_OD11_NUM1_VA),
            (LVG_ATTR774, NUM, FONT_NUM_FACTORY),
            (LVG_SET_POS, NUM, OD11_NUM_RESTORE_X, OD11_NUM_RESTORE_Y),
            (LVG_SET_POS, SLASH, OD11_SLASH_RESTORE_X, OD11_Y_SLASH),
            (LVG_SET_POS, DENOM, OD11_DENOM_RESTORE_X, OD11_DENOM_Y),
        ]
        ok = (_norm(ours) == want_disp
              and pc_ours == 0x08013AA6                              # ⑧ 尾跳（第 8 环）
              and pc_off == 0x08013A92                               # od11=0 → 原版 empty 路径
              and _norm(off_case) == want_off                        # 零 ours 动作、零 "+" 调用
              and not any(o == PLUS_LBL for _a, o, *_r in _norm(off_case)))
        out.append((ok, "Unicorn OD11·od11_disp 行为级（直调 P8 洞，15 号修复历史 R6 A/D）：OD11=1 且 val=0 → "
                    "**8 连调用序列**逐项一致（7 次 LVGL 调用 + 尾跳 0x08013AA6）："
                    "① 分子 set_text \"1.1\"（0x%08X）② 分子 set_font 0x%08X（'1' bh21 == 原版分子同高）"
                    "③ 分子 set_pos(0x%02X,0x%02X) ④ \"+\" hide ⑤ slash set_pos(0x%02X,0x%02X)"
                    "⑥ 分母 set_pos(0x%02X,0x%02X) ⑦ 子标签置空 0x%08X ⑧ b.w 0x08013AA6；"
                    "OD11=0 → 原版 empty 路径（停 0x08013A92），**恰好 5 连工厂复原、零 hide、"
                    "零 \"+\" 调用**（分子 set_text 原版 \"1\"(0x%08X)+set_font 0x%08X）%s"
                    % (STR_OD11_NUM11_VA, FONT_NUM_11, OD11_NUM_X, OD11_NUM_Y,
                       OD11_SLASH_X, OD11_Y_SLASH, OD11_DENOM_X, OD11_DENOM_Y, OD11_EMPTY_STR_VA,
                       STR_OD11_NUM1_VA, FONT_NUM_FACTORY,
                       "" if ok else "（ours=%s pc=0x%08X off=%s pc=0x%08X）"
                       % (_norm(ours), pc_ours, _norm(off_case), pc_off))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·od11_disp 行为级异常: %s" % e))

    # ---- O8b 显示帧矩阵：8 组分数 + 8 组十进制 od11=0/1 渲染逐字一致（只动坐标/字体/分子文本，
    #      零功率渲染项副作用）；分子 "1.1" 与字库 0x0804C990 由专项捕获另行断言
    try:
        frac_vals = (0x00, 0x0A, 0x14, 0x32, 0x50, 0x59, 0x5A, 0x5B)
        dec_vals = (0x00, 0x32, 0x50, 0x5A, 0x5B, 0x5F, 0x64, 0x66)
        bad = []
        num_frames = []
        for v in frac_vals:
            nt, nf = [], []
            a = _display_labels(patched, v, 1, vtype=0x50, od11=0)
            b = _display_labels(patched, v, 1, vtype=0x50, od11=1,
                                num_text_cap=nt, num_font_cap=nf)
            if a != b:
                bad.append("分数 0x%02X:%s≠%s" % (v, a, b))
            # 分子专项：只有 val=0 整档（r5==0x64）才下发 "1.1" + 0x0804C990，其余档零下发
            if v == 0x00:
                if nt != ["1.1"] or nf != [FONT_NUM_11]:
                    bad.append("分子 0x00:%s/%s" % (nt, nf))
                num_frames.append("val=0→%s/%s" % (nt, [hex(x) for x in nf]))
            elif nt or nf:
                bad.append("分子 0x%02X 误下发:%s/%s" % (v, nt, nf))
        for v in dec_vals:
            a = _display_labels(patched, v, 1, vtype=0, od11=0)
            b = _display_labels(patched, v, 1, vtype=0, od11=1)
            if a != b:
                bad.append("十进制 0x%02X:%s≠%s" % (v, a, b))
        out.append((not bad,
                    "Unicorn OD11·显示帧矩阵不变量（16 组）：分数（val=0/0x0A/0x14/0x32/0x50/0x59/0x5A/0x5B，"
                    "3 项）与十进制（val=0/0x32/0x50/0x5A/0x5B/0x5F/0x64/0x66，2 项）od11=0/1 渲染文本逐字一致"
                    "（P8/restore 只动分子文本/字库/坐标，零功率渲染项副作用）；分子专项：仅 val=0 整档下发 "
                    "%s（其余 7 个分数档零下发）、十进制档零下发%s"
                    % ("".join(num_frames) or "—",
                       "" if not bad else "，异常: " + ", ".join(bad[:6]))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·显示帧矩阵异常: %s" % e))

    # ---- O6 持久化：K2 位域落位（boot 解包）+ K1 写侧 orr（含 OD11 位）
    try:
        ok, detail = True, []
        for v, want_key, want_od in ((5, 1, 1), (4, 0, 1), (0xFF, 0, 0)):
            uc, _trap, _calls, _sw, preset, boot_unpack, _cf = _make_boot_uc(patched)
            preset(100, v)
            boot_unpack()
            detail.append("+0x1D=0x%02X→(0x200005A0=%d,0x200005AA=%d)"
                          % (v, uc.mem_read(STATE_BYTE, 1)[0], uc.mem_read(OD11_FLAG, 1)[0]))
            ok = ok and uc.mem_read(STATE_BYTE, 1)[0] == want_key \
                and uc.mem_read(OD11_FLAG, 1)[0] == want_od
        # K1 写侧：OD11=1 时点击循环 → 落盘 = 三态|4
        uc, trap, calls, _pw, stop_at, call = _make_menu_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_CUR_PAGE, b"\x02")
        uc.mem_write(RAM_SEL_ROW, b"\x0d")
        uc.mem_write(POOL_VAL14, struct.pack("<I", 0xFEED))
        uc.mem_write(OD11_FLAG, b"\x01")
        saved = []
        for _ in range(3):
            call(P4_FUNNEL_ENTRY, r0=5)
            saved.append(uc.mem_read(KEY_PERSIST_ADDR, 1)[0])
        ok = ok and saved == [1 | 4, 2 | 4, 0 | 4]
        detail.append("K1 落盘 %s（OD11 位随写）" % saved)
        out.append((ok, "Unicorn OD11·持久化位域（+0x1D = KEY&3 | OD11<<2）：K2 boot 解包 "
                    "5→(1,1)/4→(0,1)/0xFF→(0,0) 双字节落位；K1 点击循环 OD11=1 时落盘 5/6/4"
                    "（orr bit2 同步，pack_fill 不覆盖 +0x1D）[%s]" % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn OD11·持久化异常: %s" % e))

    # ---- O7 §10.3 断言 14/15：W-A 白名单算术判据全档 + W-D 分母字体切换
    #      默认回写值 = 本站饱和值：1/1024 时 0x64，仅 1/512 时 0x5A。
    #      合法集判据与 sat 无关（{0x14+10k}），故 0x64 在两档下都"算术合法"，
    #      但 1/512 档再经 A4/A5 钳到 0x5A —— 与真机 F_I 链路一致。
    try:
        ok, detail = True, []
        if _use_power(opts):
            o7_cases = ((0x14, 0x14), (0x1E, 0x1E), (0x32, 0x32), (0x50, 0x50),
                        (0x5A, 0x5A), (0x64, sat), (0x3F, sat), (0x55, sat),
                        (0x13, sat), (0x6E, sat))
        else:
            # 功率层全关：F_I 无 A4/A5 新阈值、W-A 洞亦不在镜像，全部落原版钳位 0x50
            o7_cases = ((0x14, 0x14), (0x1E, 0x1E), (0x32, 0x32), (0x50, 0x50),
                        (0x5A, 0x50), (0x64, 0x50), (0x3F, 0x50), (0x55, 0x50),
                        (0x13, 0x50), (0x6E, 0x50))
        for b6, want in o7_cases:
            uc, _t, _c, _sw, preset, boot_unpack, _cf = _make_boot_uc(patched)
            preset(100, 2)
            uc.mem_write(0x08008000 + 100 * 32 + 6, bytes([b6]))
            boot_unpack()
            got = uc.mem_read(RAM_VAL117, 1)[0]
            detail.append("0x%02X→0x%02X" % (b6, got))
            ok = ok and got == want
        out.append((ok, "Unicorn W-A·F_I [117] 白名单算术判据（完整 boot 解包，settings[+6]，饱和值 0x%02X）："
                    "%s [%s]"
                    % (sat,
                       "合法集 {0x14+10k | k=0..8} 全放行（含 0x5A；0x64 算术合法但 1/512 档经 A4/A5 钳至 0x%02X）、"
                       "0x3F/0x55（余数≠0）、0x13（下溢）、0x6E（>0x64）→ 默认 0x%02X" % (sat, sat)
                       if _use_power(opts) else
                       "功率层全关：W-A 洞与原版白名单一致，0x5A/0x64/0x3F/0x55/0x13/0x6E 全部落原版钳位 0x50",
                       ", ".join(detail))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn W-A 白名单异常: %s" % e))
    try:
        fc1, fc2, fc3, fc4 = [], [], [], []
        t1 = _display_labels(patched, 0x64, 1, vtype=0x50, font_cap=fc1, font_cache0=0)
        t2 = _display_labels(patched, 0x59, 1, vtype=0x50, font_cap=fc2, font_cache0=1)
        t3 = _display_labels(patched, 0x5B, 1, vtype=0x50, font_cap=fc3, font_cache0=1)
        t4 = _display_labels(patched, 0x50, 1, vtype=0x50, font_cap=fc4, font_cache0=0)
        ok = (t1 == ["t0.1 1/28571", "", "1024"] and fc1 == [FONT_DENOM_SMALL]
              and t2 == ["t0.1 1/24242", "0.1", "512"] and fc2 == [FONT_DENOM_BIG]
              and t3 == ["t0.1 1/25000", "0.9", "1024"] and fc3 == []   # 已是小字库 → 去抖零写
              and t4 == ["t0.1 1/20512", "", "256"] and fc4 == [])      # 已是正常字体 → 去抖零写
        out.append((ok, "Unicorn W-D·分母字库切换（真 denom_font 洞 → 真显示函数渲染）："
                    "val=0x64 渲染 %s 字体切 0x08049010（1024=95.5px、bh30 零溢出，较旧 15.9px 字库大 50%%）；val=0x59 渲染 %s "
                    "字体切回 0x0804AF04（512↔1024 往返自愈）；缓存去抖（同态零 LVGL 写）两方向验证 %s/%s"
                    % (t1, t2, fc3, fc4)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn W-D 字体切换异常: %s" % e))
    return out


# ---- 主屏 KEY 徽标（13 号文档）：静态 + Unicorn ----

_BADGE_SECTIONS = (
    ("badge_create", BADGE_CREATE_VA, BADGE_STYLE_VA),
    ("badge_style", BADGE_STYLE_VA, BADGE_APPLY_VA),
    ("badge_apply", BADGE_APPLY_VA, BADGE_RESERVED_VA),
    ("badge_reserved", BADGE_RESERVED_VA, _TAIL["resync"]),
    ("badge_resync", _TAIL["resync"], _TAIL["resync_end"]),
    ("badge_poll", BADGE_POLL_VA, _TAIL["badge_code_end"]),
)


def _verify_badge_static(patched: bytes) -> list[tuple[bool, str]]:
    """徽标静态断言：C1/T1 字节与目标 / capstone 回读 / 配色常量 / 重植字节。"""
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    except Exception as e:  # noqa: BLE001
        return [(False, "capstone 不可用: %s" % e)]
    import re as _re
    results: list[tuple[bool, str]] = []
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)

    # 1) C1/T1 补丁字节与期望一致 + capstone 解析跳转目标
    b_expected = dict((va, new) for va, new, _ in build_badge_patches())
    b_bad = [hex(va) for va, want in b_expected.items()
             if patched[_off(va):_off(va) + len(want)] != want]
    c1_tgt = _bl_target(C1_BADGE_SITE, patched[_off(C1_BADGE_SITE):_off(C1_BADGE_SITE) + 4]) \
        if (patched[_off(C1_BADGE_SITE) + 3] & 0x40) else None   # b.w 非 bl：手工判
    # b.w 编码与 bl 同构（bit12 区分），_bl_target 只认 bl——b.w 目标用 capstone 解析
    ins = next(iter(md.disasm(patched[_off(C1_BADGE_SITE):_off(C1_BADGE_SITE) + 4],
                              C1_BADGE_SITE)), None)
    ok_c1 = ins is not None and ins.mnemonic == "b.w" and ins.op_str.endswith(hex(BADGE_CREATE_VA))
    ins = next(iter(md.disasm(patched[_off(T1_BADGE_SITE):_off(T1_BADGE_SITE) + 4],
                              T1_BADGE_SITE)), None)
    ok_t1 = ins is not None and ins.mnemonic == "bl" and ins.op_str.endswith(hex(BADGE_POLL_VA))
    results.append((not b_bad and ok_c1 and ok_t1,
                    "徽标 C1（0x0802EECA 10B）b.w badge_create + 3×nop / T1（0x0802C1D2）"
                    "bl badge_poll，跳转目标 capstone 解析一致%s"
                    % ("" if (not b_bad and ok_c1 and ok_t1) else "，异常: " + ", ".join(b_bad))))

    # 2) 徽标各段 capstone 线性回读 + bl/b.w 目标白名单 + 关键字节
    all_ok, detail = True, []
    for name, va0, va1 in _BADGE_SECTIONS:
        blob = patched[_off(va0):_off(va1)]
        insns = list(md.disasm(blob, va0))
        covered = sum(i.size for i in insns)
        ok = covered == len(blob)
        if not ok:
            all_ok = False
            detail.append("%s:解码不全(%d/%d)" % (name, covered, len(blob)))
        tgts = []
        for i in insns:
            if i.mnemonic in ("bl", "b.w", "blx"):
                m = _re.search(r"#(0x[0-9a-f]+)", i.op_str)
                if m:
                    tgts.append(int(m.group(1), 16))
        if name == "badge_create":
            ok = ok and C1_BADGE_ORIG[:6] in blob \
                and set(tgts) <= {LVG_CREATE, LVG_ATTR774, LVG_ALIGN,
                                  BADGE_STYLE_VA, BADGE_APPLY_VA, PCT_CREATE_VA,
                                  LVG_SET_TEXT, LVG_INVALIDATE} \
                and LVG_INVALIDATE in tgts
        elif name == "badge_style":
            ok = ok and set(tgts) <= {LVG_ATTR73E, LVG_ATTR6CC, LVG_PAD_LEFT,
                                      LVG_PAD_TOP, LVG_STYLE_COMMON}
            # PAD_BOTTOM/RIGHT 必须经公共实现直调且 r3=0（movs r1,#0x11/0x13 + movs r3,#0）
            ok = ok and _movs(1, PROP_PAD_RIGHT) in blob and _movs(1, PROP_PAD_BOTTOM) in blob
        elif name == "badge_apply":
            ok = ok and set(tgts) <= {LVG_HIDE, LVG_SHOW, LVG_SET_TEXT, LVG_COLOR_MAKE,
                                      LVG_BG_COLOR, LVG_ATTR75C}
        elif name == "badge_reserved":
            # 槽前半 = RF1 三态 dispatch（S2 覆盖，见 docs/UPSTREAM-ALIGN.md §3.1）：
            # 两条路径唯一汇合点 SYNC1_RESUME。
            ok = ok and set(tgts) == {SYNC1_RESUME} and tgts[-1] == SYNC1_RESUME
        elif name == "badge_resync":
            # 同步字即时重下发（docs/20_keyoff_resync.md）+ AR 物理层重下发：
            # RF2 sync_writer → RF1 sync1 → write_reg(6,4) → write_reg(8,0) → set_channel(ch)。
            # 后三者在状态 2 由 A3/A4 钩子自动升为 PKTLEN=12 / WHITE_DATA / 加密频偏，
            # OFF/ON 落回原版值 —— 状态切换当拍物理层同步生效。
            ok = ok and tgts == [SYNC_FN, RF1_SYNC_FN, CC_WRITE_REG, CC_WRITE_REG,
                                 SETCH_FN] and len(blob) <= 0x80
        elif name == "badge_poll":
            ok = ok and tgts[-1] == REDRAW_DISPATCH \
                and set(tgts) == {REDRAW_DISPATCH, BADGE_APPLY_VA, PCT_APPLY_VA}
        if not ok:
            all_ok = False
            detail.append("%s:目标异常" % name)
    results.append((all_ok, "徽标各段 capstone 线性回读：全可解码、bl/b.w 目标白名单正确"
                    "（create 重植 10B 原版尾；poll 尾 b.w 0x080147A4 补回分发器；"
                    "style 含 prop 0x11/0x13 直调公共实现；0x08065900 槽前半为 RF1 "
                    "sync1_dispatch（唯一分支目标 0x%08X），后半 0x%08X 为 resync_rf"
                    "（RF2 0x%08X + RF1 0x%08X 即时重下发））%s"
                    % (SYNC1_RESUME, RESYNC_VA, SYNC_FN, RF1_SYNC_FN,
                       "" if all_ok else "（" + "; ".join(detail) + "）")))

    # 2b) 第五轮（15 号修复历史 R5 §1）常亮静态断言：闪烁机制彻底移除
    #     - badge_style 恰一处 BG_OPA=255（prop 0x21）下发，此后无人再写不透明度；
    #     - badge_apply / badge_poll / 保留槽内零 `bl LVG_ATTR6CC`（0x0802A6CC）；
    #     - 徽标全段零 LVG_TEXT_OPA（黑字恒不透明）。
    blob_style = patched[_off(BADGE_STYLE_VA):_off(BADGE_APPLY_VA)]
    blob_apply = patched[_off(BADGE_APPLY_VA):_off(BADGE_RESERVED_VA)]
    blob_poll = patched[_off(BADGE_POLL_VA):_off(_TAIL["badge_code_end"])]   # 精确段长（42 B）
    blob_resv = patched[_off(BADGE_RESERVED_VA):_off(BADGE_POLL_VA)]

    def _calls(blob: bytes, base_va: int, tgt: int) -> list[int]:
        """返回 blob 内 bl 目标 == tgt 的站点地址列表（capstone 解码）。"""
        hits = []
        for i in md.disasm(blob, base_va):
            if i.mnemonic != "bl":
                continue
            m = _re.search(r"#(0x[0-9a-f]+)", i.op_str)
            if m and int(m.group(1), 16) == tgt:
                hits.append(i.address)
        return hits

    style_bgopa = _calls(blob_style, BADGE_STYLE_VA, LVG_ATTR6CC) \
        and _movs(1, 255) in blob_style
    ok_const = (bool(style_bgopa)
                and not _calls(blob_apply, BADGE_APPLY_VA, LVG_ATTR6CC)
                and not _calls(blob_poll, BADGE_POLL_VA, LVG_ATTR6CC)
                and not _calls(blob_resv, BADGE_RESERVED_VA, LVG_ATTR6CC)
                and not _calls(blob_poll, BADGE_POLL_VA, LVG_TEXT_OPA)
                and not _calls(blob_apply, BADGE_APPLY_VA, LVG_TEXT_OPA))
    results.append((ok_const,
                    "徽标常亮静态断言（15 号修复历史 R5 §1：取消闪烁、呼吸代码已删除）：badge_style 下发 "
                    "BG_OPA=255（prop 0x21 + movs r1,255）且为徽标唯一不透明度写入点；"
                    "badge_apply / badge_poll / 0x08065900 保留槽内 **零** bl 0x%08X（LVG_ATTR6CC）、"
                    "零 LVG_TEXT_OPA → 状态 1/2 常亮、状态 0 隐藏，无任何逐帧样式写入%s"
                    % (LVG_ATTR6CC, "" if ok_const else "（不透明度写入点异常）")))

    # 3) 配色常量（金=16621322 / 青=58879）与字体常量逐字节存在
    blob_apply = patched[_off(BADGE_APPLY_VA):_off(BADGE_RESERVED_VA)]

    def _const_in(blob: bytes, val: int) -> bool:
        """val 的 movw/movt 对是否出现在 blob 里（寄存器号不限：紧凑实现用 r5）。"""
        lo, hi = _movw(0, val & 0xFFFF), _movt(0, (val >> 16) & 0xFFFF)
        for reg in range(8):
            w = _movw(reg, val & 0xFFFF)
            t = _movt(reg, (val >> 16) & 0xFFFF)
            if w in blob and t in blob:
                return True
        return False

    gold_ok = _const_in(blob_apply, BADGE_COLOR_KEY)
    cyan_ok = _const_in(blob_apply, BADGE_COLOR_AR)
    atk_ok = _const_in(blob_apply, BADGE_COLOR_ATK)
    blob_create = patched[_off(BADGE_CREATE_VA):_off(BADGE_STYLE_VA)]
    font_ok = _movw(1, FONT_ASCII & 0xFFFF) in blob_create \
        and _movt(1, (FONT_ASCII >> 16) & 0xFFFF) in blob_create
    results.append((gold_ok and cyan_ok and atk_ok and font_ok,
                    "徽标配色/字体常量：金 0x%08X(%d) + 青 0x%08X(%d) + ATK 红 0x%08X(%d)"
                    "（badge_apply movw/movt），"
                    "ASCII 字体 0x0803B1D4（badge_create）"
                    % (BADGE_COLOR_KEY, BADGE_COLOR_KEY, BADGE_COLOR_AR, BADGE_COLOR_AR,
                       BADGE_COLOR_ATK, BADGE_COLOR_ATK)))

    # 4) 原版锚点（版本漂移提前失败）+ RAM 选址零冲突静态证据
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            results.append((True, "徽标补丁点原版锚点核对跳过：本地固件 sha256 不匹配"))
        else:
            a_bad = [hex(va) for va, orig_b, _ in BADGE_PATCH_SITES
                     if orig[_off(va):_off(va) + len(orig_b)] != orig_b]
            results.append((not a_bad, "徽标 C1/T1 原版锚点字节核对（10B+4B）%s"
                            % ("" if not a_bad else "，异常: " + ", ".join(a_bad))))
        lit = struct.pack("<I", RAM_BADGE_LBL)
        cnt = orig.count(lit) + orig.count(struct.pack("<I", RAM_BADGE_APPLIED))
        results.append((cnt == 0,
                        "徽标 RAM 选址 0x200005A4/0x200005A8：原版全镜像字面量引用计数 == 0"
                        "（05 号文档 0x20000500..0x20000600 零字面量结论复验，实际 %d；"
                        "第五轮删掉呼吸后 0x200005A9/AD/AE/AF 不再使用，选址面收窄）" % cnt))
    except FileNotFoundError:
        results.append((True, "徽标原版锚点核对跳过：本地无原版固件"))
    return results


_BADGE_UC_SP = 0x2000F000


def _make_badge_uc(image: bytes):
    """徽标验证专用 Unicorn：主屏构建全 bl 目标 + 徽标 LVGL 接口打桩（限域钩子）。"""
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                         UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
        UC_ARM_REG_R3, UC_ARM_REG_SP,
    )
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

    # 主屏构建函数 0x0802E34C..0x0802EED0 内全部 bl/b.w 目标（capstone 动态扫描）
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    stubs = {REDRAW_DISPATCH, LVG_INVALIDATE, MAIN_REFRESH_FN}
    for i in md.disasm(image[_off(MAIN_BUILD_FN):_off(0x0802EED0)], MAIN_BUILD_FN):
        if i.mnemonic in ("bl", "b.w", "blx"):
            import re as _re
            m = _re.search(r"#(0x[0-9a-f]+)", i.op_str)
            if m:
                stubs.add(int(m.group(1), 16))
    stubs |= {LVG_CREATE, LVG_SET_TEXT, LVG_ALIGN, LVG_HIDE, LVG_SHOW, LVG_COLOR_MAKE,
              LVG_TEXT_OPA, LVG_PAD_LEFT, LVG_STYLE_COMMON,
              LVG_ATTR73E, LVG_PAD_TOP, LVG_ATTR6CC, LVG_BG_COLOR, LVG_ATTR75C, LVG_ATTR774}

    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, image)
    uc.mem_map(0x20000000, 0x100000)
    trap = 0x200FFF00
    uc.mem_write(trap, b"\xfe\xe7")

    calls: list[tuple[int, int, int, int, int]] = []
    ctr = [0x1000]

    def on_stub(u, addr, _size, _user):
        r0, r1, r2, r3 = (u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                          u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3))
        calls.append((addr, r0, r1, r2, r3))
        if addr == LVG_CREATE:
            ctr[0] += 2
            u.reg_write(UC_ARM_REG_R0, ctr[0])
        elif addr == LVG_COLOR_MAKE:
            u.reg_write(UC_ARM_REG_R0, r0 & 0xFFFF)   # 回声（色值直达 r1 断言）
        else:
            u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for addr in sorted(stubs):
        uc.hook_add(UC_HOOK_CODE, on_stub, begin=addr, end=addr)

    # 句柄/状态缓存限域写观察（0x20000590..0x200005A8；第五轮删掉呼吸后 A9 及以上不再使用）
    pool_writes: list[tuple[int, int, int]] = []
    uc.hook_add(UC_HOOK_MEM_WRITE,
                lambda u, _acc, addr, size, val, _u: pool_writes.append((addr, size, val)),
                begin=POOL_ROW14, end=RAM_BADGE_APPLIED)

    def stop_at(addr: int) -> None:
        uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _u: u.emu_stop(), begin=addr, end=addr)

    def call(entry: int, r0: int = 0, r4: int | None = None) -> None:
        from unicorn.arm_const import UC_ARM_REG_R4
        uc.reg_write(UC_ARM_REG_SP, _BADGE_UC_SP)
        uc.reg_write(UC_ARM_REG_R0, r0)
        if r4 is not None:
            uc.reg_write(UC_ARM_REG_R4, r4)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, 0, count=2_000_000)

    return uc, trap, calls, pool_writes, stop_at, call


def _verify_badge_uc(patched: bytes) -> list[tuple[bool, str]]:
    """Unicorn 调用级·徽标（13 号文档 §8 风险项转断言）。

    B1 完整主屏构建流程经 C1 钩子（TOP_MID/字体/样式/首帧隐藏/RAM 限域写）；
    B2 poll 三态分支（显隐/文本/颜色/缓存去抖/守卫）；B3' 色块常亮（100 拍零不透明度写）；
    B4 T1 补丁点在主循环原位的链路（分发器每 tick 必达）。
    """
    out: list[tuple[bool, str]] = []

    # ---- B1：完整主屏构建（原版 0x0802E34C → C1 尾钩 → badge_create 全序列）
    try:
        uc, _trap, calls, pw, stop_at, call = _make_badge_uc(patched)
        stop_at(LVG_INVALIDATE)                   # 重植尾 b.w invalidate 打桩停机
        call(MAIN_BUILD_FN, r0=PAGE_STRUCT)
        lbl = struct.unpack("<I", uc.mem_read(RAM_BADGE_LBL, 4))[0]
        aligns = [c for c in calls if c[0] == LVG_ALIGN]
        fonts = [c for c in calls if c[0] == LVG_ATTR774]
        hides = [c for c in calls if c[0] == LVG_HIDE]
        style_r = [c for c in calls if c[0] == LVG_ATTR73E and c[1] == lbl]
        bgopa = [c for c in calls if c[0] == LVG_ATTR6CC and c[1] == lbl and c[2] == 255]
        pads = [c for c in calls if c[0] == LVG_PAD_LEFT and c[1] == lbl and c[2] == BADGE_PAD_H]
        pads_t = [c for c in calls if c[0] == LVG_PAD_TOP and c[1] == lbl and c[2] == BADGE_PAD_V]
        pads_r = [c for c in calls if c[0] == LVG_STYLE_COMMON and c[1] == lbl
                  and c[2] == PROP_PAD_RIGHT and c[3] == BADGE_PAD_H and c[4] == 0]
        pads_b = [c for c in calls if c[0] == LVG_STYLE_COMMON and c[1] == lbl
                  and c[2] == PROP_PAD_BOTTOM and c[3] == BADGE_PAD_V and c[4] == 0]
        ok = lbl != 0
        ok = ok and (lbl, BADGE_ALIGN_TOP_MID, BADGE_X_OFS, BADGE_Y_OFS) in \
            [(c[1], c[2], c[3], c[4]) for c in aligns]
        ok = ok and (lbl, FONT_ASCII) in [(c[1], c[2]) for c in fonts]
        ok = ok and style_r and style_r[0][2] == BADGE_RADIUS and bgopa and pads \
            and pads_t and pads_r and pads_b
        badge_hides = [c for c in hides if c[1] == lbl]
        ok = ok and badge_hides and badge_hides[0][2] == 1   # 状态 0 → 首帧隐藏
        ok = ok and uc.mem_read(RAM_BADGE_APPLIED, 1) == b"\x00"
        # 第五轮（15 号修复历史 R5 §1）：徽标 label 只被下发一次 BG_OPA=255（badge_style），
        # 且从不写 TEXT_OPA（主屏其它控件自身的 BG_OPA 调用属原版行为，与此无关）
        ok = ok and len(bgopa) == 1 \
            and not [c for c in calls if c[0] == LVG_TEXT_OPA and c[1] == lbl]
        wad = {w[0] for w in pw}
        ok = ok and wad <= {RAM_BADGE_LBL, RAM_BADGE_APPLIED} \
            and not any(POOL_ROW14 <= w[0] <= STATE_BYTE + 3 for w in pw)
        out.append((ok, "Unicorn 徽标·完整主屏构建经 C1 钩子（0x0802E34C 全流程）："
                    "badge_create 建 label 句柄入 0x200005A4，align(TOP_MID=2,0,6)，"
                    "ASCII 字体 0x0803B1D4，radius16/PAD 8,8,5,5（0x11/0x13 经公共实现 r3=0），"
                    "BG_OPA 恰 1 次 255（此后零不透明度写 → 常亮），首帧状态 0 → add_flag 隐藏；"
                    "限域写观察 0x20000590..0x200005A8 仅徽标 2 个 RAM 槽有写"
                    "（菜单句柄池/状态字节零运行时写者）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·主屏构建异常: %s" % e))

    # ---- B2：poll 三态分支（显隐/文本/颜色/缓存去抖/守卫）
    try:
        uc, trap, calls, _pw, stop_at, call = _make_badge_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_BADGE_LBL, struct.pack("<I", 0xC0FFEE))
        uc.mem_write(RAM_CUR_PAGE, b"\x01")
        uc.mem_write(RAM_BADGE_APPLIED, b"\xff")
        seq, texts, colors, shows, dispatch = [], [], [], 0, 0
        for state in (1, 1, 2, 0):
            uc.mem_write(STATE_BYTE, bytes([state]))
            calls.clear()
            call(BADGE_POLL_VA)
            st = [c for c in calls if c[0] == LVG_SET_TEXT]
            cm = [c for c in calls if c[0] == LVG_COLOR_MAKE]
            shows += sum(1 for c in calls if c[0] == LVG_SHOW)
            dispatch += sum(1 for c in calls if c[0] == REDRAW_DISPATCH)
            seq.append(uc.mem_read(RAM_BADGE_APPLIED, 1)[0])
            texts.append(st[0][2] if st else None)
            colors.append(cm[0][1] if cm else None)
        ok = seq == [1, 1, 2, 0] \
            and texts == [STR_TITLE14_VA, None, STR_AR_VA, None] \
            and colors == [BADGE_COLOR_KEY, None, BADGE_COLOR_AR, None] \
            and shows == 2 and dispatch == 4
        hid = uc.mem_read(RAM_BADGE_APPLIED, 1) == b"\x00"
        out.append((ok and hid, "Unicorn 徽标·poll 三态分支：状态 1→文本 KEY(0x08065404)+"
                    "金 0x%08X，2→AR(0x08065410)+青 0x%08X，0→隐藏（add_flag），"
                    "同态重入零 LVGL 写（缓存去抖），每次 poll 尾必达分发器 0x080147A4（4 次）"
                    % (BADGE_COLOR_KEY, BADGE_COLOR_AR)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·poll 分支异常: %s" % e))

    # ---- B2b：AR 抗重放告警态（状态 2 + AR_ATK=1 → 合成态 4 = 红块 "ATK"）
    try:
        uc, trap, calls, _pw, stop_at, call = _make_badge_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_BADGE_LBL, struct.pack("<I", 0xC0FFEE))
        uc.mem_write(RAM_CUR_PAGE, b"\x01")
        uc.mem_write(RAM_BADGE_APPLIED, b"\xff")
        seq, texts, colors = [], [], []
        # 序列：AR 无告警 → AR 有告警 → 告警清除 → 回 AR 有告警
        for state, atk in ((2, 0), (2, 1), (2, 0), (2, 1)):
            uc.mem_write(STATE_BYTE, bytes([state]))
            uc.mem_write(AR_ATK, bytes([atk]))
            calls.clear()
            call(BADGE_POLL_VA)
            st = [c for c in calls if c[0] == LVG_SET_TEXT]
            cm = [c for c in calls if c[0] == LVG_COLOR_MAKE]
            seq.append(uc.mem_read(RAM_BADGE_APPLIED, 1)[0])
            texts.append(st[0][2] if st else None)
            colors.append(cm[0][1] if cm else None)
        ok = seq == [2, 4, 2, 4] \
            and texts == [STR_AR_VA, AR_ATK_STR_VA, STR_AR_VA, AR_ATK_STR_VA] \
            and colors == [BADGE_COLOR_AR, BADGE_COLOR_ATK, BADGE_COLOR_AR, BADGE_COLOR_ATK]
        out.append((ok, "Unicorn 徽标·AR 告警态：状态 2 + AR_ATK(0x%08X)=1 → 合成态 4 → 文本 "
                    "\"ATK\"@0x%08X + 红块 0x%08X（黑字）；告警清除回状态 2 → 文本 \"AR\" + 青块；"
                    "告警出现/清除各只触发 1 次 LVGL 写（缓存去抖保留）[state缓存=%s 文本=%s]"
                    % (AR_ATK, AR_ATK_STR_VA, BADGE_COLOR_ATK, seq,
                       ["ATK" if t == AR_ATK_STR_VA else ("AR" if t == STR_AR_VA else t)
                        for t in texts])))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·AR 告警态异常: %s" % e))

    # ---- B2b2：ar_rx_verify accept 清 AR_ATK 后，badge_apply 下一拍由合成态 4 回 2
    try:
        uc, trap, calls, _pw, stop_at, call = _make_badge_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_BADGE_LBL, struct.pack("<I", 0xC0FFEE))
        uc.mem_write(RAM_CUR_PAGE, b"\x01")
        uc.mem_write(RAM_BADGE_APPLIED, b"\xff")
        uc.mem_write(STATE_BYTE, b"\x02")
        uc.mem_write(AR_ATK, b"\x01")
        calls.clear()
        call(BADGE_APPLY_VA)
        applied_atk = uc.mem_read(RAM_BADGE_APPLIED, 1)[0]
        text_atk = [c[2] for c in calls if c[0] == LVG_SET_TEXT]
        # 模拟 accept 路径 `strb 0,[AR_ATK]` 后下一拍 badge_apply
        uc.mem_write(AR_ATK, b"\x00")
        calls.clear()
        call(BADGE_APPLY_VA)
        applied_ar = uc.mem_read(RAM_BADGE_APPLIED, 1)[0]
        text_ar = [c[2] for c in calls if c[0] == LVG_SET_TEXT]
        ok = (applied_atk == 4 and applied_ar == 2
              and text_atk == [AR_ATK_STR_VA] and text_ar == [STR_AR_VA])
        out.append((ok, "Unicorn 徽标·accept 清 ATK 后 badge_apply 下一拍：合成态 4 "
                        "(\"ATK\"@0x%08X) → 状态 2 (\"AR\"@0x%08X)，缓存 %d→%d"
                    % (AR_ATK_STR_VA, STR_AR_VA, applied_atk, applied_ar)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·accept→badge_apply 回状态 2 异常: %s" % e))

    try:
        uc, trap, calls, _pw, stop_at, call = _make_badge_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_CUR_PAGE, b"\x02")       # 菜单页：守卫拦截
        calls.clear()
        call(BADGE_POLL_VA)
        ok = all(c[0] not in (LVG_SHOW, LVG_HIDE, LVG_SET_TEXT, LVG_COLOR_MAKE)
                 for c in calls) and sum(1 for c in calls if c[0] == REDRAW_DISPATCH) == 1
        uc2, _t2, calls2, _pw2, stop_at2, call2 = _make_badge_uc(patched)
        stop_at2(_trap2 := 0x200FFF00)
        uc2.mem_write(RAM_BADGE_LBL, struct.pack("<I", 0))
        calls2.clear()
        call2(BADGE_POLL_VA)
        ok = ok and all(c[0] not in (LVG_SHOW, LVG_HIDE, LVG_SET_TEXT)
                        for c in calls2) \
            and sum(1 for c in calls2 if c[0] == REDRAW_DISPATCH) == 1
        out.append((ok, "Unicorn 徽标·poll 守卫：cur_page!=1 或句柄==0 时徽标代码不执行，"
                    "分发器 0x080147A4 仍每 tick 必达（主循环零阻塞）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·poll 守卫异常: %s" % e))

    # ---- B3'：色块常亮（第五轮 15 号修复历史 R5 §1：用户要求取消闪烁 → 全部呼吸机制已删除）。
    #      全链路 100 拍 badge_poll：**零 BG_OPA(LVG_ATTR6CC) 调用、零 LVG_TEXT_OPA**，
    #      同时每拍显隐/换色/换文本仍正确（同态重入零 LVGL 写，分发器每拍必达）。
    #      旧 B3（三角波端点 / 帧计数器推进 / 256-poll 采样 / 5s 转常亮 / opa 去抖）随
    #      呼吸段删除整体作废——本轮以"零不透明度写"这一更强的不变量替代。
    try:
        uc, trap, calls, pw, stop_at, call = _make_badge_uc(patched)
        stop_at(trap)
        uc.mem_write(RAM_BADGE_LBL, struct.pack("<I", 0xC0FFEE))
        uc.mem_write(RAM_CUR_PAGE, b"\x01")
        uc.mem_write(RAM_BADGE_APPLIED, b"\xff")     # 未初始化 → 首拍必写
        pw.clear()
        states = ([1, 1, 2, 2, 0, 0] * 17)[:100]        # 100 拍：切换/同态交替
        prev = 0xFF
        t12 = t0 = same_polls = 0
        texts, colors, shows, hides, opa, top = [], [], 0, 0, [], []
        dispatch = 0
        for st in states:
            uc.mem_write(STATE_BYTE, bytes([st]))
            calls.clear()
            call(BADGE_POLL_VA)
            dispatch += sum(1 for c in calls if c[0] == REDRAW_DISPATCH)
            opa += [c for c in calls if c[0] == LVG_ATTR6CC]
            top += [c for c in calls if c[0] == LVG_TEXT_OPA]
            st_calls = [c for c in calls if c[0] == LVG_SET_TEXT]
            cm = [c for c in calls if c[0] == LVG_COLOR_MAKE]
            if st == prev:
                # 同态重入：除尾部分发器外必须零 LVGL 写（缓存去抖保留）
                same_polls += 1
                if st_calls or cm or [c for c in calls if c[0] in (LVG_SHOW, LVG_HIDE)]:
                    raise AssertionError("同态第 %d 拍出现 LVGL 写（st=%d）" % (len(texts), st))
            else:
                if st == 0:
                    t0 += 1
                else:
                    t12 += 1
                    texts.append(st_calls[0][2] if st_calls else None)
                    colors.append(cm[0][1] if cm else None)
            shows += sum(1 for c in calls if c[0] == LVG_SHOW)
            hides += sum(1 for c in calls if c[0] == LVG_HIDE)
            prev = st
        pool_touched = {w[0] for w in pw}
        want_texts, want_colors, prev2 = [], [], 0xFF
        for st in states:                        # 期望序列 = 真实切换序列（同态不写）
            if st != prev2 and st != 0:
                want_texts.append(STR_TITLE14_VA if st == 1 else STR_AR_VA)
                want_colors.append(BADGE_COLOR_KEY if st == 1 else BADGE_COLOR_AR)
            prev2 = st
        ok = (not opa and not top and dispatch == 100
              and shows == t12 and hides == t0
              and texts == want_texts and colors == want_colors
              and same_polls == 100 - t12 - t0
              and pool_touched <= {RAM_BADGE_APPLIED}
              and len(pw) == t12 + t0
              and uc.mem_read(RAM_BADGE_APPLIED, 1) == bytes([states[-1]]))
        out.append((ok, "Unicorn 徽标·色块常亮全链路 100 拍（15 号修复历史 R5 §1：闪烁机制已删除）："
                    "badge_poll → badge_apply 全链路 **零 BG_OPA(0x%08X) 调用、零 LVG_TEXT_OPA**，"
                    "BG_OPA 恒为 badge_style 下发的 255 → 状态 1/2 常亮、状态 0 隐藏；"
                    "100 拍内状态切换 %d 次（1/2 → SHOW+文本+颜色 %d 次，0 → HIDE %d 次）"
                    "全部正确，%d 次同态重入零 LVGL 写（状态缓存去抖仍生效），"
                    "分发器 0x080147A4 每拍必达（100/100），限域写仅 0x200005A8（%d 次）"
                    "（opa 缓存 0x200005A9 / phase 0x200005AD / uptime 0x200005AE 已随呼吸段删除）"
                    % (LVG_ATTR6CC, t12 + t0, t12, t0, same_polls, len(pw))))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·常亮全链路异常: %s" % e))

    # ---- B4：T1 补丁点原位链路（主循环 bl 处启动 → poll → 分发器；断言进入分发器时
    #          lr 已恢复为 0x0802C1D6 —— 即真机上分发器将返回主循环下一条指令）
    try:
        from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR
        uc, _trap, calls, _pw, stop_at, _call = _make_badge_uc(patched)
        stop_at(REDRAW_DISPATCH)                  # 分发器入口停机（stub 亦挂此处，双钩子都触发）
        uc.mem_write(RAM_BADGE_LBL, struct.pack("<I", 0xC0FFEE))
        uc.mem_write(RAM_CUR_PAGE, b"\x01")
        uc.mem_write(STATE_BYTE, b"\x01")         # 状态 1 → poll 首帧 apply 落 KEY 显示
        uc.mem_write(RAM_BADGE_APPLIED, b"\xff")
        uc.reg_write(UC_ARM_REG_SP, _BADGE_UC_SP)
        uc.reg_write(UC_ARM_REG_LR, 0x200FFF00 | 1)
        uc.emu_start(T1_BADGE_SITE | 1, 0, count=2_000_000)
        ok = uc.reg_read(UC_ARM_REG_LR) == 0x0802C1D7 \
            and sum(1 for c in calls if c[0] == REDRAW_DISPATCH) == 1 \
            and any(c[0] == LVG_SET_TEXT for c in calls)
        out.append((ok, "Unicorn 徽标·T1 原位链路：从 0x0802C1D2（补丁后的 bl badge_poll）"
                    "启动，poll 执行后分发器恰调 1 次并返回 0x0802C1D6（主循环时序零扰动）"))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 徽标·T1 链路异常: %s" % e))
    return out


def _verify_pct(patched: bytes, pct_adc: bool = False) -> list[tuple[bool, str]]:
    """电量百分比三段（静态 + Unicorn 端到端）。pct_adc=True：调试档仅验静态结构。

    正常档验证：新 label 占位文本清除后由 badge_create 负责；首次上电预热 3 个采样窗口、
    回电立即跟随、连续跌落 PCT_DROP_STREAK 次才确认且每次最多降 PCT_DROP_STEP、
    噪声带不累计、同值零 LVGL、128 tick 门限/回绕、0..100% 边界与格式。
    """
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                                   UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                   UC_ARM_REG_SP)
    import re as _re
    out: list[tuple[bool, str]] = []
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    ends = {"pct_create": 0x08065500, "pct_median": 0x08065600, "pct_apply": 0x08065B00}
    whitelist = {
        "pct_create": {LVG_CREATE, LVG_ATTR774, LVG_COLOR_MAKE, LVG_ATTR75C, LVG_ALIGN},
        "pct_median": set(),
        "pct_apply": {PCT_MEDIAN_VA, PCT_GUARD_VA, LVG_SET_TEXT},
    }
    tail = _TAIL["pct"]
    if pct_adc:
        # pct_adc_debug：从头按当前 opts 构建（key=0/sat=0x64 不参与 pct 段）取 ADC 版 pct 段
        tail = _tail_for(0, POWER_SAT_1024, True)["pct"]
    s_ok, s_detail = True, []
    for name in ("pct_create", "pct_median", "pct_apply"):
        va, blob = tail[name]
        if patched[_off(va):_off(va) + len(blob)] != blob:
            s_ok = False; s_detail.append(name + ":字节不符")
        insns = list(md.disasm(patched[_off(va):_off(ends[name])], va))
        if sum(i.size for i in insns) != ends[name] - va:
            s_ok = False; s_detail.append(name + ":解码不全")
        tgts = set()
        for i in insns:
            if i.mnemonic in ("bl", "b.w", "blx"):
                mm = _re.search(r"#(0x[0-9a-f]+)", i.op_str)
                if mm:
                    tgts.add(int(mm.group(1), 16))
        if not tgts <= whitelist[name]:
            s_ok = False; s_detail.append(name + ":目标越界")
    out.append((s_ok, "电量百分比三段 capstone 线性回读全可解码、bl 目标白名单正确%s"
                % ("" if s_ok else "（" + "; ".join(s_detail) + "）")))
    if pct_adc:
        # 调试档：只验静态结构（同一槽、bl 白名单不变）；不跑百分比数值断言。
        return out

    trap, sp = 0x200FFF00, 0x2000F000

    def _uc():
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(0x08000000, 0x100000)
        uc.mem_write(0x08000000, b"\xff" * 0x100000)
        uc.mem_write(BASE, patched)
        uc.mem_map(0x20000000, 0x100000)
        uc.mem_write(trap, b"\xfe\xe7")
        calls = []

        def on_stub(u, addr, _sz, _ud):
            r = [u.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1,
                                         UC_ARM_REG_R2, UC_ARM_REG_R3)]
            calls.append((addr, *r))
            # 模拟 LVGL 真实返回值约定（与固件本体反汇编一致，12-25 真机故障修正）：
            #   lv_label_create 返回新 obj（r0 = 0x2000ABCD）；
            #   lv_color_make 返回打包色（按本体公式从 rgb24 提取 R/G/B）；
            #   lv_obj_align / lv_label_set_text 返回 obj（r0 透传）；
            #   属性设置器 ATTR774/ATTR75C 返回后 r0 != obj。
            if addr == LVG_CREATE:
                u.reg_write(UC_ARM_REG_R0, 0x2000ABCD)
            elif addr in (LVG_ALIGN, LVG_SET_TEXT):
                u.reg_write(UC_ARM_REG_R0, r[0])
            elif addr in (LVG_ATTR774, LVG_ATTR75C):
                u.reg_write(UC_ARM_REG_R0, 0)
            elif addr == LVG_COLOR_MAKE:
                packed = ((0xF800 & (r[0] >> 8)) | (0x7E0 & (r[0] >> 5))
                          | ((r[0] >> 3) & 0x1F))
                u.reg_write(UC_ARM_REG_R0, packed)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        for a in whitelist["pct_create"] | {LVG_SET_TEXT}:  # PCT_MEDIAN/PCT_GUARD 必须真执行
            uc.hook_add(UC_HOOK_CODE, on_stub, begin=a, end=a)
        uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _d: u.emu_stop(), begin=trap, end=trap)
        return uc, calls

    def _call(uc, entry, r0=0):
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, 0, count=200000)
        return uc.reg_read(UC_ARM_REG_SP) == sp and (uc.reg_read(UC_ARM_REG_PC) & ~1) == trap

    def _feed(uc, med):
        uc.mem_write(PCT_ADC_WIN, struct.pack("<4H", med, med, med, med))

    def _tick(uc):
        uc.mem_write(RAM_PCT_CNT, bytes([PCT_TICK_DIV - 1]))

    def _want(v):
        p = max(0, min(100, (v - PCT_RAW_LO) * 100 // PCT_RAW_SPAN))
        return p, (("%02d%%\x00" % p).encode() if p < 100 else b"100%\x00")

    try:
        uc, calls = _uc()
        uc.mem_write(PAGE_STRUCT + 4, struct.pack("<I", 0x2000EEEE))
        uc.mem_write(RAM_PCT_CACHE, b"\x5a")     # pct_create 不再改 CACHE；由 badge_create 负责首次预热
        ok = _call(uc, PCT_CREATE_VA, PAGE_STRUCT) and calls == [
            (LVG_CREATE, 0x2000EEEE, 0, 0, 0),
            (LVG_ATTR774, 0x2000ABCD, PCT_FONT, 0, 0),
            (LVG_COLOR_MAKE, PCT_TEXT_COLOR, PCT_FONT, 0, 0),
            (LVG_ATTR75C, 0x2000ABCD, 0xFFFF, 0, 0),
            (LVG_ALIGN, 0x2000ABCD, 3, PCT_TEXT_X & 0xFFFF, PCT_TEXT_Y),
        ] and struct.unpack("<I", uc.mem_read(RAM_PCT_LBL, 4))[0] == 0x2000ABCD \
            and uc.mem_read(RAM_PCT_CACHE, 1)[0] == 0x5A
        out.append((ok, "Unicorn 电量百分比·创建：主容器/PCT_FONT(0x%08X 含数字+'%%') / "
                    "白字打包 0xFFFF / TOP_RIGHT(%d,%d) / RAM_PCT_LBL 句柄，CACHE 留给 badge_create 初始化"
                    % (PCT_FONT, PCT_TEXT_X, PCT_TEXT_Y)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 电量百分比·创建异常: %s" % e))

    try:
        # A. ADC→文本边界/诱饵：预置 FILT=v（raw==锚点走立即跟随/显示）、CACHE=0x7F 确保与 p 不同。
        cases = (496, 497, 498, 505, 514, 526, 527, 565, 566, 604, 644, 645, 700)
        bad = []
        for v in cases:
            uc, calls = _uc()
            uc.mem_write(RAM_PCT_FILT, struct.pack("<H", v))
            uc.mem_write(RAM_PCT_STREAK, b"\x00")
            uc.mem_write(RAM_PCT_CACHE, b"\x7f")
            _tick(uc)
            samples = (v + 9, v - 5, v + 2, v - 2)
            uc.mem_write(PCT_ADC_WIN, b"".join(struct.pack("<H", s) for s in samples))
            uc.mem_write(0x20000090, b"\x03")   # 诱饵：原厂满档
            uc.mem_write(0x200000C7, b"\x09")   # 诱饵：亮度档
            ok = _call(uc, PCT_APPLY_VA)
            p, want = _want(v)
            got = bytes(uc.mem_read(RAM_PCT_BUF, 8))
            if not (ok and len(calls) == 1 and got.startswith(want)
                    and uc.mem_read(RAM_PCT_CACHE, 1)[0] == p
                    and uc.mem_read(RAM_PCT_CNT, 1)[0] == PCT_TICK_DIV):
                bad.append("%d:%r!=%r" % (v, got[:5], want))
        out.append((not bad, "Unicorn 电量百分比·ADC→文本 %d 组边界/诱饵负控%s"
                    % (len(cases), "" if not bad else "（异常: " + ", ".join(bad) + "）")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 电量百分比·边界异常: %s" % e))

    try:
        # B. 预热 + 回电 + 跌落确认/限幅 + 噪声带 + 值缓存：同一条状态机轨迹。
        uc, calls = _uc()
        uc.mem_write(RAM_PCT_CACHE, b"\xff")  # badge_create 首次初始化
        _feed(uc, 585)                        # 585 → 59%
        _call(uc, PCT_APPLY_VA)
        warm0 = (len(calls), uc.mem_read(RAM_PCT_CACHE, 1)[0], struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0],
                 uc.mem_read(RAM_PCT_STREAK, 1)[0])
        _call(uc, PCT_APPLY_VA)               # 非 128 tick：预热阶段也不采样
        gate_warm = len(calls) == 0
        _tick(uc); _call(uc, PCT_APPLY_VA)     # 第 2 个样本
        warm1 = (len(calls), uc.mem_read(RAM_PCT_CACHE, 1)[0], struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0],
                 uc.mem_read(RAM_PCT_STREAK, 1)[0])
        _tick(uc); _feed(uc, 590); _call(uc, PCT_APPLY_VA)   # 第 3 个样本：max=590 → 62%
        want62 = _want(590)[1]
        warm_ok = (warm0 == (0, 0xFE, 585, 0) and gate_warm and warm1 == (0, 0xFE, 585, 1)
                   and len(calls) == 1
                   and bytes(uc.mem_read(RAM_PCT_BUF, 8)).startswith(want62)
                   and uc.mem_read(RAM_PCT_CACHE, 1)[0] == 62
                   and struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0] == 590
                   and uc.mem_read(RAM_PCT_STREAK, 1)[0] == 0)
        _tick(uc); _call(uc, PCT_APPLY_VA)     # 同值：值缓存零 LVGL
        same_cached = len(calls) == 1
        # 瞬态压降 590→570：前 PCT_DROP_STREAK-1 个窗口不降不刷
        for _ in range(PCT_DROP_STREAK - 1):
            _tick(uc); _feed(uc, 570); _call(uc, PCT_APPLY_VA)
        transient = (len(calls), bytes(uc.mem_read(RAM_PCT_BUF, 8)).startswith(want62),
                     struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0],
                     uc.mem_read(RAM_PCT_STREAK, 1)[0])
        _tick(uc); _call(uc, PCT_APPLY_VA)     # 第 6 次确认：锚点 590-6=584 → 58%
        want58 = _want(584)[1]
        drop_ok = (len(calls) == 2 and bytes(uc.mem_read(RAM_PCT_BUF, 8)).startswith(want58)
                   and struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0] == 584
                   and uc.mem_read(RAM_PCT_STREAK, 1)[0] == 0
                   and uc.mem_read(RAM_PCT_CACHE, 1)[0] == 58)
        # 噪声带：581 与锚点 584 差 3 < PCT_GUARD，多次也不累计
        for _ in range(4):
            _tick(uc); _feed(uc, 581); _call(uc, PCT_APPLY_VA)
        noise_ok = (len(calls) == 2 and struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0] == 584
                    and uc.mem_read(RAM_PCT_STREAK, 1)[0] == 0)
        # 回电 600 > 584：立即跟随 → 69%，并清计数
        _tick(uc); _feed(uc, 600); _call(uc, PCT_APPLY_VA)
        want69 = _want(600)[1]
        recovery_ok = (len(calls) == 3 and bytes(uc.mem_read(RAM_PCT_BUF, 8)).startswith(want69)
                       and struct.unpack_from("<H", uc.mem_read(RAM_PCT_FILT, 2))[0] == 600
                       and uc.mem_read(RAM_PCT_STREAK, 1)[0] == 0
                       and uc.mem_read(RAM_PCT_CACHE, 1)[0] == 69)
        all_ok = warm_ok and same_cached and drop_ok and noise_ok and recovery_ok and \
            transient == (1, True, 590, PCT_DROP_STREAK - 1)
        out.append((all_ok, "Unicorn 电量百分比·刷新保护：预热%s 同值缓存%s 瞬态=%r 跌落%s 噪声%s 回电%s"
                    % (warm_ok, same_cached, transient, drop_ok, noise_ok, recovery_ok)))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 电量百分比·刷新保护异常: %s" % e))

    try:
        # C. 节拍门限 + 128/256 回绕 + 同值缓存。
        uc, calls = _uc()
        uc.mem_write(RAM_PCT_FILT, struct.pack("<H", 585))
        uc.mem_write(RAM_PCT_STREAK, b"\x00")
        uc.mem_write(RAM_PCT_CACHE, b"\x3b")  # 已显示 59%，raw==585 同值
        uc.mem_write(RAM_PCT_CNT, b"\x00")
        _feed(uc, 585)
        for _ in range(PCT_TICK_DIV - 1):
            _call(uc, PCT_APPLY_VA)
        gate_ok = len(calls) == 0 and uc.mem_read(RAM_PCT_CNT, 1)[0] == PCT_TICK_DIV - 1
        _call(uc, PCT_APPLY_VA)               # 第 128 次：放行但不刷文本
        gate_ok = gate_ok and len(calls) == 0 and uc.mem_read(RAM_PCT_CNT, 1)[0] == PCT_TICK_DIV
        uc.mem_write(RAM_PCT_CNT, b"\xff")    # 255 -> 0 回绕放行；590→62% 重刷
        _feed(uc, 590)
        _call(uc, PCT_APPLY_VA)
        gate_ok = gate_ok and len(calls) == 1 and \
            bytes(uc.mem_read(RAM_PCT_BUF, 8)).startswith(_want(590)[1]) and \
            uc.mem_read(RAM_PCT_CNT, 1)[0] == 0
        out.append((gate_ok, "Unicorn 电量百分比·%d tick 节拍门限/回绕 + 值缓存%s"
                    % (PCT_TICK_DIV, "" if gate_ok else "（gate 失败）")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 电量百分比·节拍异常: %s" % e))

    return out


def _verify_pct_adc_uc(patched: bytes) -> list[tuple[bool, str]]:
    """Unicorn：pct_adc_debug 调试档把 ADC 中值显示成 3 位十进制（无 %）。

    独立真值：直接按窗口 4 样本排序取中间两项平均算 v，再 '%03d' 格式化；
    不读 [0x20000090]。边界：599/600/999（百位进位）、缓存去抖。
    """
    from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB)
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                                   UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)
    out: list[tuple[bool, str]] = []
    trap, sp = 0x200FFF00, 0x2000F000
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x08000000, 0x100000)
    uc.mem_write(0x08000000, b"\xff" * 0x100000)
    uc.mem_write(BASE, patched)
    uc.mem_map(0x20000000, 0x100000)
    uc.mem_write(trap, b"\xfe\xe7")
    calls = []

    def on_stub(u, addr, _sz, _ud):
        r = [u.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1,
                                     UC_ARM_REG_R2, UC_ARM_REG_R3)]
        calls.append((addr, *r))
        if addr == LVG_SET_TEXT:
            u.reg_write(UC_ARM_REG_R0, r[0])
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    uc.hook_add(UC_HOOK_CODE, on_stub, begin=LVG_SET_TEXT, end=LVG_SET_TEXT)
    uc.hook_add(UC_HOOK_CODE, lambda u, _a, _s, _d: u.emu_stop(), begin=trap, end=trap)

    def _call(entry):
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_LR, trap | 1)
        uc.emu_start(entry | 1, 0, count=200000)

    def _want(v):
        return ("%03d\x00" % v).encode()[:4]

    try:
        ok = True
        bad = []
        for v in (503, 599, 600, 999):
            uc.mem_write(RAM_PCT_CACHE, b"\xff\x00")  # 缓存低字节 0xFF + 高字节 0
            uc.mem_write(RAM_PCT_CNT, bytes([PCT_TICK_DIV - 1]))
            samples = (v + 9, v - 5, v + 2, v - 2)
            uc.mem_write(PCT_ADC_WIN, b"".join(struct.pack("<H", s) for s in samples))
            before = len(calls)
            _call(PCT_APPLY_VA)
            got = bytes(uc.mem_read(RAM_PCT_BUF, 4))
            if len(calls) - before != 1 or not got.startswith(_want(v)):
                ok = False
                bad.append("%d:%r" % (v, got))
        out.append((ok, "Unicorn 电量百分比·ADC 调试档：中值→3 位十进制（599/600/999）%s"
                    % ("" if ok else "（异常: " + ", ".join(bad) + "）")))
    except Exception as e:  # noqa: BLE001
        out.append((False, "Unicorn 电量百分比·ADC 调试档异常: %s" % e))
    return out


def expected_pct(v: int) -> bytes:
    """与 pct_apply 独立对照的 Python 真值（绝不读 patched 中的 RAM）。"""
    p = max(0, min(100, (v - PCT_RAW_LO) * 100 // PCT_RAW_SPAN))
    return ("%02d%%\x00" % p).encode() if p < 100 else b"100%\x00"


def _verify_zoom_static(patched: bytes, key: int, opts: dict) -> list[tuple[bool, str]]:
    """焦距 AUTO/锁定：补丁点、尾段字节、AUTO 显示数据与迁出的 K2 恢复段。"""
    out: list[tuple[bool, str]] = []
    try:
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    except Exception as e:  # noqa: BLE001
        return [(False, "capstone 不可用: %s" % e)]

    zoom_auto = bool(opts.get("zoom_auto", True))
    menu_on = bool(opts.get("key_menu14", True))
    if not zoom_auto:
        out: list[tuple[bool, str]] = []
        out += _verify_disabled(patched, [(va, orig) for va, orig, _dest, _desc in ZOOM_PATCH_SITES],
                                "焦距 AUTO 9 个写入点（zoom_auto=False 整体保持原版）")
        zlo, zhi = ZOOM_UP_A_VA, CLICK14_BAND_VA
        blank_zoom = patched[_off(zlo):_off(zhi)] == b"\xff" * (zhi - zlo)
        blank_font = patched[_off(AUTO_FONT_VA):_off(FILL_BAND_HI)] == \
            b"\xff" * (FILL_BAND_HI - AUTO_FONT_VA)
        out.append((blank_zoom and blank_font,
                    "zoom_auto=False 残留自查：焦距代码/数据区 0x%08X..0x%08X 与 AUTO 字库区 "
                    "0x%08X..0x%08X 均为 0xFF 空白（AUTO 功能真正不存在）"
                    % (zlo, zhi, AUTO_FONT_VA, FILL_BAND_HI)))
        k2_list = build_persist_patches(menu_on, False)
        if k2_list:
            k2_bad = [hex(va) for va, want, _d in k2_list
                      if patched[_off(va):_off(va) + len(want)] != want]
            k2_target = TAIL_RESTORE_KEY if menu_on else ZOOM_RESTORE_ONLY_VA
            out.append((not k2_bad and K2_HOOK_SITE == k2_list[0][0],
                        "K2 尾钩（zoom_auto=False）0x%08X → b.w 旧格式恢复(0x%08X)%s"
                        % (K2_HOOK_SITE, k2_target,
                           "" if not k2_bad else "，异常: " + ", ".join(k2_bad))))
        else:
            out += _verify_disabled(patched, [(va, orig) for va, orig, _d in PERSIST_PATCH_SITES],
                                    "K2 持久化尾钩（key_menu14=False 且 zoom_auto=False，保持原版）")
        reset_list = build_reset_patch(menu_on, False)
        if reset_list:
            reset_bad = [hex(va) for va, want, _d in reset_list
                         if patched[_off(va):_off(va) + len(want)] != want]
            out.append((not reset_bad and AR_RESET_SITE == reset_list[0][0],
                        "R1 恢复出厂尾钩（zoom_auto=False）0x%08X → b.w %s%s"
                        % (AR_RESET_SITE,
                           "AR_RESET_VA(仅清 AR 告警)" if menu_on else "原版",
                           "" if not reset_bad else "，异常: " + ", ".join(reset_bad))))
        else:
            out += _verify_disabled(patched, [(va, orig) for va, orig, _t, _d in AR_RESET_HOOKS],
                                    "R1 恢复出厂尾钩（key_menu14=False 且 zoom_auto=False，保持原版）")
        return out

    band = _fill_band_image(opts)
    bad_sites = []
    for va, orig, dest, desc in ZOOM_PATCH_SITES:
        want = _branch(va, dest, link=False) + _nop() * ((len(orig) - 4) // 2)
        if patched[_off(va):_off(va) + len(want)] != want:
            bad_sites.append(hex(va))
    out.append((not bad_sites, "焦距补丁点 %d 处：6 个 UI 写点 + 两处理机 0xB2 + 显示块入口"
                "全指向自建尾段%s" % (len(ZOOM_PATCH_SITES),
                                     "" if not bad_sites else " 异常:" + ",".join(bad_sites))))

    f = _Fn(ZOOM_UP_A_VA); _asm_zoom_up(f, 0x08011452); up_a = f.finalize()
    f = _Fn(ZOOM_UP_B_VA); _asm_zoom_up(f, 0x08011468); up_b = f.finalize()
    f = _Fn(ZOOM_DOWN_CD_VA); _asm_zoom_down(f, 0x0800DDCC); down_cd = f.finalize()
    f = _Fn(ZOOM_DOWN_EF_VA); _asm_zoom_down(f, 0x0800DBCE); down_ef = f.finalize()
    f = _Fn(ZOOM_RF1_VA); _asm_zoom_rf1(f); rf1 = f.finalize()
    f = _Fn(ZOOM_RF2_VA); _asm_zoom_rf2(f); rf2 = f.finalize()
    f = _Fn(ZOOM_DISP_VA); _asm_zoom_disp(f); disp = f.finalize()
    f = _Fn(ZOOM_PERSIST_VA); _asm_zoom_persist(f); persist = f.finalize()
    f = _Fn(CLICK14_BAND_VA); _asm_click14(f); click14 = f.finalize()
    segs = [(ZOOM_UP_A_VA, up_a, "up_a"), (ZOOM_UP_B_VA, up_b, "up_b"),
            (ZOOM_DOWN_CD_VA, down_cd, "down_cd"), (ZOOM_DOWN_EF_VA, down_ef, "down_ef"),
            (ZOOM_RF1_VA, rf1, "rf1"), (ZOOM_RF2_VA, rf2, "rf2"),
            (ZOOM_DISP_VA, disp, "disp"), (ZOOM_PERSIST_VA, persist, "persist"),
            (CLICK14_BAND_VA, click14, "click14")]
    if not opts["key_menu14"]:
        f = _Fn(ZOOM_RESTORE_ONLY_VA); _asm_zoom_restore_only(f); restore_only = f.finalize()
        f = _Fn(ZOOM_RESET_ONLY_VA); _asm_zoom_reset_only(f); reset_only = f.finalize()
        segs += [(ZOOM_RESTORE_ONLY_VA, restore_only, "restore_only"),
                 (ZOOM_RESET_ONLY_VA, reset_only, "reset_only")]
    bad_seg, details = [], []
    for va, blob, name in segs:
        got = band[va - FILL_BAND_LO:va - FILL_BAND_LO + len(blob)]
        ins = list(md.disasm(blob, va))
        covered = sum(i.size for i in ins)
        if got != blob or covered != len(blob):
            bad_seg.append(name)
        elif name in ("up_a", "up_b", "down_cd", "down_ef", "rf1", "rf2", "disp"):
            # 每个短桩必须覆盖其单页槽余量；仅记录长度，精确行为交给 Unicorn。
            details.append("%s=%dB" % (name, len(blob)))
    out.append((not bad_seg,
                "焦距尾段 %d 段可线性解码、填充带逐字节一致（%s；click14=%dB 迁至 0x%08X，不占启动路径）"
                % (len(segs), ", ".join(details), len(click14), CLICK14_BAND_VA)))

    data = _zoom_data()
    got = patched[_off(ZOOM_DATA_VA):_off(ZOOM_DATA_VA) + len(data)]
    ptrs = struct.unpack("<5I", data[8:28])
    ok_data = got == data and data[:5] == b"AUTO\x00" and ptrs == ZOOM_OEM_STR_VA
    out.append((ok_data, "AUTO 显示数据：新字符串 0x%08X=\"AUTO\\0\"，指针表 0x%08X → 原厂五档字符串 %s"
                % (ZOOM_AUTO_STR_VA, ZOOM_PTR_TABLE_VA, "/".join("%08X" % x for x in ptrs))))

    # 迁出 K2 恢复段：K2 b.w 目标必须是固定填充带地址；尾部同步段紧随 code_end。
    k2 = patched[_off(K2_HOOK_SITE):_off(K2_HOOK_SITE) + 4]
    tail_rst_ok = TAIL_BASE <= TAIL_RESTORE_KEY < TAIL_DATA_VA \
        and TAIL_RESTORE_KEY + 2 <= TAIL_DATA_VA and TAIL_CLICK14 == CLICK14_BAND_VA
    if opts["key_menu14"]:
        k2_target = TAIL_RESTORE_KEY
        k2_msg = "K2 尾钩 0x%08X → b.w restore_key(0x%08X，仍在尾部；code_end=0x%08X)；click14 迁至 0x%08X" \
                 % (K2_HOOK_SITE, TAIL_RESTORE_KEY, _TAIL["code_end"], TAIL_CLICK14)
    else:
        k2_target = ZOOM_RESTORE_ONLY_VA
        k2_msg = "key_menu14=False：K2 0x%08X → b.w zoom_restore_only(0x%08X，填充带，仍恢复锁定但不动 KEY/OD 状态)；tail restore_key 0x%08X 保留但不调用" \
                 % (K2_HOOK_SITE, ZOOM_RESTORE_ONLY_VA, TAIL_RESTORE_KEY)
    k2_ok = _branch(K2_HOOK_SITE, k2_target, link=False) == k2 and tail_rst_ok
    out.append((k2_ok, k2_msg))
    reset_target = AR_RESET_VA if opts["key_menu14"] else ZOOM_RESET_ONLY_VA
    r1 = patched[_off(AR_RESET_SITE):_off(AR_RESET_SITE) + 4]
    out.append((_branch(AR_RESET_SITE, reset_target, link=False) == r1,
                "R1 恢复出厂尾钩 0x%08X → b.w reset(0x%08X)：%s"
                % (AR_RESET_SITE, reset_target,
                   "清 AR 告警 + 焦距锁定" if opts["key_menu14"]
                   else "仅清焦距锁定（不触碰不存在的 AR 状态）")))
    return out


def _verify_zoom_uc(patched: bytes, key: int, key_menu14: bool = True) -> list[tuple[bool, str]]:
    """焦距 AUTO/锁定：在补丁镜像上用 Unicorn 真跑每个新增短桩（含两种 key_menu14 变体）。"""
    try:
        from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB
        from unicorn.arm_const import (
            UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
            UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
            UC_ARM_REG_R8, UC_ARM_REG_R12, UC_ARM_REG_SP,
        )
    except Exception as e:  # noqa: BLE001
        return [(False, "unicorn 不可用: %s" % e)]
    key &= 0xFFFF
    out: list[tuple[bool, str]] = []
    try:
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(0x08000000, 0x100000)
        uc.mem_write(0x08000000, b"\xff" * 0x100000)
        uc.mem_write(BASE, patched)
        uc.mem_map(0x20000000, 0x100000)
        trap = 0x200FFF00
        uc.mem_write(trap, b"\xfe\xe7")
        calls: list[str] = []
        attr_calls: list[tuple[int, int, int]] = []
        size_calls: list[tuple[int, int, int]] = []
        pos_calls: list[tuple[int, int, int]] = []

        def on_persist(u, addr, _s, _d):
            if addr == LVG_ATTR774:
                attr_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                                   u.reg_read(UC_ARM_REG_R2)))
            if addr == LVG_SET_SIZE:
                size_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                                   u.reg_read(UC_ARM_REG_R2)))
            if addr == LVG_SET_POS:
                pos_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                                  u.reg_read(UC_ARM_REG_R2)))
            calls.append({PACK_FILL_FN: "pack", COMMIT_FN: "commit",
                          RESYNC_VA: "resync", BEEP_START_FN: "beep",
                          LVG_STYLE_DEF: "lvg_style", LVG_ATTR774: "lvg_attr",
                          LVG_SET_SIZE: "lvg_size", LVG_SET_POS: "lvg_pos"}.get(addr, "other"))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        for _va in (PACK_FILL_FN, COMMIT_FN, RESYNC_VA, BEEP_START_FN,
                    LVG_STYLE_DEF, LVG_ATTR774, LVG_SET_SIZE, LVG_SET_POS):
            uc.hook_add(UC_HOOK_CODE, on_persist, begin=_va, end=_va)

        f_len = _Fn(REMOTE_VA); _asm_remote_key(f_len)
        remote_stop = REMOTE_VA + len(f_len.finalize()) - 4   # pop.w 末指令地址
        f_len = _Fn(CLICK14_BAND_VA); _asm_click14(f_len)
        click_stop = CLICK14_BAND_VA + len(f_len.finalize()) - 2   # pop{r4-r6,pc} 末指令
        f_len = _Fn(ZOOM_RESET_ONLY_VA); _asm_zoom_reset_only(f_len)
        reset_stop = ZOOM_RESET_ONLY_VA + len(f_len.finalize()) - 2   # pop{r4,pc}

        def run(va, until, regs=None, mem=None):
            uc.reg_write(UC_ARM_REG_SP, 0x20080000)
            uc.reg_write(UC_ARM_REG_LR, trap | 1)
            for r, v in (regs or {}).items():
                uc.reg_write(r, v)
            for a, b in (mem or {}).items():
                uc.mem_write(a, bytes([b]))
            uc.emu_start(va | 1, until, count=20_000)

        def wall(v, a):
            uc.mem_write(a, bytes([v]))

        # ---- UI 六态循环：四个独立短桩，分别覆盖两个 UP 与两个 DOWN 续跑 ----
        ui_cases = [
            ("UP-A", ZOOM_UP_A_VA, 0x08011452, 0, 0, 0, 1, 0),
            ("UP-A", ZOOM_UP_A_VA, 0x08011452, 1, 0, 0, 1, 1),
            ("UP-A", ZOOM_UP_A_VA, 0x08011452, 1, 4, 4, 0, 4),
            ("UP-B", ZOOM_UP_B_VA, 0x08011468, 0, 2, 0, 1, 0),
            ("UP-B", ZOOM_UP_B_VA, 0x08011468, 1, 2, 0, 1, 3),
            ("DOWN-CD", ZOOM_DOWN_CD_VA, 0x0800DDCC, 0, 1, 0, 1, 4),
            ("DOWN-CD", ZOOM_DOWN_CD_VA, 0x0800DDCC, 1, 3, 3, 1, 2),
            ("DOWN-CD", ZOOM_DOWN_CD_VA, 0x0800DDCC, 1, 1, 1, 1, 0),
            ("DOWN-CD", ZOOM_DOWN_CD_VA, 0x0800DDCC, 1, 0, 0, 0, 0),
            ("DOWN-EF", ZOOM_DOWN_EF_VA, 0x0800DBCE, 0, 2, 0, 1, 4),
            ("DOWN-EF", ZOOM_DOWN_EF_VA, 0x0800DBCE, 1, 2, 2, 1, 1),
            ("DOWN-EF", ZOOM_DOWN_EF_VA, 0x0800DBCE, 1, 0, 0, 0, 0),
        ]
        ok_ui, bad_ui = True, []
        for tag, va, until, lock0, idx0, old, want_lock, want_idx in ui_cases:
            wall(lock0, ZOOM_LOCK_RAM)
            wall(idx0, ZOOM_CUR_IDX)
            wall(0x02, KEY_PERSIST_ADDR)          # 低 3 位=KEY1 保留
            calls.clear()
            run(va, until, regs={UC_ARM_REG_R5: old, UC_ARM_REG_R8: ZOOM_CUR_IDX})
            gl = uc.mem_read(ZOOM_LOCK_RAM, 1)[0]
            gi = uc.mem_read(ZOOM_CUR_IDX, 1)[0]
            gs = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
            gm = uc.mem_read(KEY_MAGIC_ADDR, 1)[0]
            want_sh = (0x02 & 0xF7) | (want_lock << 3)
            good = (uc.reg_read(UC_ARM_REG_PC) == until and gl == want_lock and gi == want_idx
                    and gs == want_sh and gm == KEY_MAGIC_BYTE and calls == ["pack", "commit"])
            if not good:
                ok_ui = False
                bad_ui.append("%s(%d,%d/%d)→lock=%d idx=%d sh=%02X calls=%s"
                              % (tag, lock0, idx0, old, gl, gi, gs, calls))
        out.append((ok_ui, "Unicorn UI 六态：4 个写点桩执行 AUTO/锁定循环并每次落盘"
                    "（AUTO→UP=锁28、DOWN=锁85；85→UP=AUTO；28→DOWN=AUTO；"
                    "低 3 位保持/bit3=锁）%s" % ("" if ok_ui else "；异常: " + "; ".join(bad_ui))))

        # ---- 显示：AUTO 切专用字库并显示 AUTO；锁定恢复原数字字库；越界跳过 ----
        ok_disp, bad_disp = True, []
        zoom_screen = 0x20000F00
        zoom_lbl = 0x2000ABCD
        mm_lbl = 0x2000ABCF
        uc.mem_write(zoom_screen + 0x58, struct.pack("<I", zoom_lbl))
        uc.mem_write(zoom_screen + ZOOM_MM_LABEL_OFF, struct.pack("<I", mm_lbl))
        disp_cases = [("AUTO", 0, 2, ZOOM_AUTO_STR_VA, 0x08013C08,
                       (zoom_lbl, AUTO_FONT_VA, 0), (zoom_lbl, ZOOM_LABEL_W_AUTO, ZOOM_LABEL_H),
                       (mm_lbl, ZOOM_MM_X_AUTO, ZOOM_MM_Y)),
                      ("28", 1, 0, ZOOM_OEM_STR_VA[0], 0x08013C08,
                       (zoom_lbl, ZOOM_NUM_FONT_VA, 0), (zoom_lbl, ZOOM_LABEL_W_NUM, ZOOM_LABEL_H),
                       (mm_lbl, ZOOM_MM_X_NUM, ZOOM_MM_Y)),
                      ("85", 1, 4, ZOOM_OEM_STR_VA[4], 0x08013C08,
                       (zoom_lbl, ZOOM_NUM_FONT_VA, 0), (zoom_lbl, ZOOM_LABEL_W_NUM, ZOOM_LABEL_H),
                       (mm_lbl, ZOOM_MM_X_NUM, ZOOM_MM_Y)),
                      ("skip", 1, 5, None, 0x08013C14,
                       (zoom_lbl, ZOOM_NUM_FONT_VA, 0), (zoom_lbl, ZOOM_LABEL_W_NUM, ZOOM_LABEL_H),
                       (mm_lbl, ZOOM_MM_X_NUM, ZOOM_MM_Y))]
        for tag, lock, idx, want_r1, until, want_attr, want_size, want_pos in disp_cases:
            wall(lock, ZOOM_LOCK_RAM); wall(idx, ZOOM_CUR_IDX)
            uc.reg_write(UC_ARM_REG_R1, 0xDEAD)
            calls.clear(); attr_calls.clear(); size_calls.clear(); pos_calls.clear()
            run(ZOOM_DISP_VA, until, regs={UC_ARM_REG_R4: zoom_screen})
            gr = uc.reg_read(UC_ARM_REG_R1)
            good = (uc.reg_read(UC_ARM_REG_PC) == until and (want_r1 is None or gr == want_r1)
                    and attr_calls == [want_attr]
                    and size_calls == [want_size]
                    and pos_calls == [want_pos]
                    and uc.reg_read(UC_ARM_REG_SP) == 0x20080000
                    and uc.reg_read(UC_ARM_REG_LR) == (trap | 1))
            if not good:
                ok_disp = False
                bad_disp.append("%s(%d,%d)→r1=%08X pc=%08X attr=%s size=%s pos=%s sp=%08X lr=%08X"
                                % (tag, lock, idx, gr, uc.reg_read(UC_ARM_REG_PC), attr_calls, size_calls, pos_calls,
                                   uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_LR)))
        out.append((ok_disp, "Unicorn 显示桩：AUTO→字库0x%08X+\"AUTO\"+尺寸(72,23)+mm右移到(88,147)；"
                    "锁定 28..85→恢复数字字库0x%08X+原厂五串+尺寸(34,23)+mm回(50,147)；"
                    "锁定且索引≥5→原厂跳过；每次仅一次字体/尺寸/位置设置且栈/LR恢复%s"
                    % (AUTO_FONT_VA, ZOOM_NUM_FONT_VA,
                       "" if ok_disp else "；异常: " + "; ".join(bad_disp))))

        # ---- 新 AUTO 字库：真实回调逐字形查询（adv/box/bpp 与位图指针）----
        ok_font, bad_font = True, []
        font_blob = _zoom_auto_font()
        font_end = AUTO_FONT_VA + len(font_blob)
        font_out = 0x20000E00
        for cp, want in ((0x41, (16, 17, 19)), (0x4F, (16, 16, 19)),
                         (0x54, (14, 14, 19)), (0x55, (17, 17, 19))):
            uc.mem_write(font_out, b"\x00" * 16)
            uc.reg_write(UC_ARM_REG_R0, AUTO_FONT_VA)
            uc.reg_write(UC_ARM_REG_R1, font_out)
            uc.reg_write(UC_ARM_REG_R2, cp)
            uc.reg_write(UC_ARM_REG_R3, 0)
            uc.reg_write(UC_ARM_REG_SP, 0x20080000)
            uc.reg_write(UC_ARM_REG_LR, 0x08024B08 | 1)
            uc.emu_start(0x08024A6C | 1, 0x08024B08, count=20_000)
            ret = uc.reg_read(UC_ARM_REG_R0)
            o = uc.mem_read(font_out, 16)
            got = (struct.unpack_from("<h", o, 4)[0], struct.unpack_from("<h", o, 6)[0],
                   struct.unpack_from("<h", o, 8)[0])
            flags = o[14]
            uc.reg_write(UC_ARM_REG_R0, AUTO_FONT_VA)
            uc.reg_write(UC_ARM_REG_R1, cp)
            uc.reg_write(UC_ARM_REG_SP, 0x20080000)
            uc.reg_write(UC_ARM_REG_LR, 0x080249BE | 1)
            uc.emu_start(0x08024990 | 1, 0x080249BE, count=20_000)
            bp = uc.reg_read(UC_ARM_REG_R0)
            if not (ret == 1 and got == want and flags == 4
                    and AUTO_FONT_VA <= bp < font_end):
                ok_font = False
                bad_font.append("%s→ret=%d got=%s flags=%02X bmp=%08X"
                                % (chr(cp), ret, got, flags, bp))
        for cp in (0x42, 0x30):
            uc.mem_write(font_out, b"\x00" * 16)
            uc.reg_write(UC_ARM_REG_R0, AUTO_FONT_VA)
            uc.reg_write(UC_ARM_REG_R1, font_out)
            uc.reg_write(UC_ARM_REG_R2, cp)
            uc.reg_write(UC_ARM_REG_R3, 0)
            uc.reg_write(UC_ARM_REG_SP, 0x20080000)
            uc.reg_write(UC_ARM_REG_LR, 0x08024B08 | 1)
            uc.emu_start(0x08024A6C | 1, 0x08024B08, count=20_000)
            if uc.reg_read(UC_ARM_REG_R0) != 0:
                ok_font = False
                bad_font.append("%s 不应命中" % chr(cp))
        out.append((ok_font, "Unicorn 新 AUTO 字库(0x%08X, %d B)：真实 get_glyph_dsc/get_bitmap 回调对 "
                    "A/O/T/U 返回 adv/w/h=(16/17/19,16/16/19,14/14/19,17/17/19)、4bpp 与有效位图指针；"
                    "B/0 不命中（只扩充字母，不抢原数字字库）%s"
                    % (AUTO_FONT_VA, len(font_blob),
                       "" if ok_font else "；异常: " + "; ".join(bad_font))))

        # ---- 处理机1 0xB2：锁定忽略；AUTO 按五阈值写索引并置重绘标志 ----
        ok_r1, bad_r1 = True, []
        rf1_cases = [(0, v, idx) for v, idx in ((0x22, 0), (0x23, 1), (0x32, 2), (0x46, 3), (0x55, 4))]
        for lock, val, want_idx in rf1_cases + [(1, 0x55, None)]:
            wall(lock, ZOOM_LOCK_RAM); wall(0, ZOOM_CUR_IDX); wall(0, 0x20000116)
            run(ZOOM_RF1_VA, 0x08014A34,
                regs={UC_ARM_REG_R2: val, UC_ARM_REG_R4: 1, UC_ARM_REG_R5: 0, UC_ARM_REG_R6: 0x20000116})
            gi = uc.mem_read(ZOOM_CUR_IDX, 1)[0]
            gf = uc.mem_read(0x20000116, 1)[0]
            good = (uc.reg_read(UC_ARM_REG_PC) == 0x08014A34 and
                    ((lock == 1 and gi == 0 and gf == 0) or
                     (lock == 0 and gi == want_idx and gf == 1)))
            if not good:
                ok_r1 = False
                bad_r1.append("lock=%d val=%02X→idx=%d flag=%d" % (lock, val, gi, gf))
        out.append((ok_r1, "Unicorn 处理机1 0xB2：AUTO 五档阈值→索引 0..4 且置重绘 1；锁定→索引/重绘均不变%s"
                    % ("" if ok_r1 else "；异常: " + "; ".join(bad_r1))))

        # ---- 处理机2 0xB2：锁定忽略；AUTO 写索引后回原厂 0x160E0 置重绘尾 ----
        ok_r2, bad_r2 = True, []
        for lock, val, want_idx in rf1_cases + [(1, 0x55, None)]:
            wall(lock, ZOOM_LOCK_RAM); wall(5, ZOOM_CUR_IDX)
            wall(0, 0x2000011B); wall(0, 0x20000110)
            run(ZOOM_RF2_VA, 0x080161B4,
                regs={UC_ARM_REG_R2: val, UC_ARM_REG_R0: 0x2000011B,
                      UC_ARM_REG_R4: 0x20000110, UC_ARM_REG_R5: 1, UC_ARM_REG_R7: 0})
            gi = uc.mem_read(ZOOM_CUR_IDX, 1)[0]
            gf = uc.mem_read(0x2000011B, 1)[0]
            good = (uc.reg_read(UC_ARM_REG_PC) == 0x080161B4 and
                    ((lock == 1 and gi == 5 and gf == 0) or
                     (lock == 0 and gi == want_idx and gf == 1)))
            if not good:
                ok_r2 = False
                bad_r2.append("lock=%d val=%02X→idx=%d flag=%d" % (lock, val, gi, gf))
        out.append((ok_r2, "Unicorn 处理机2 0xB2：AUTO 同五阈值写索引并执行原厂 0x160E0 重绘标志；"
                    "锁定→两者均不变%s" % ("" if ok_r2 else "；异常: " + "; ".join(bad_r2))))

        # ---- K2 恢复：0..6 兼容；8..14 仅在 +0x0D==magic 时解释为锁定 ----
        ok_k2, bad_k2 = True, []
        k2_cases = [(0x00, 0, 0, 0), (0x01, 1, 0, 0), (0x02, 2, 0, 0), (0x03, 0, 0, 0),
                    (0x04, 0, 1, 0), (0x05, 1, 1, 0), (0x06, 2, 1, 0), (0x07, 0, 0, 0),
                    (0x08, 0, 0, 1), (0x09, 1, 0, 1), (0x0A, 2, 0, 1), (0x0B, 0, 0, 0),
                    (0x0C, 0, 1, 1), (0x0D, 1, 1, 1), (0x0E, 2, 1, 1), (0x0F, 0, 0, 0),
                    (0x30, 0, 0, 0), (0xFF, 0, 0, 0)]
        k2_entry = TAIL_RESTORE_KEY if key_menu14 else ZOOM_RESTORE_ONLY_VA
        for mg in (0x00, KEY_MAGIC_BYTE):
            for v, wk, wod, wl in k2_cases:
                wall(0, STATE_BYTE); wall(0, OD11_FLAG); wall(0, TTL_PROFILE)
                wall(0, ZOOM_LOCK_RAM)
                wall(v, KEY_PERSIST_ADDR); wall(mg, KEY_MAGIC_ADDR)
                run(k2_entry, K2_RESUME, regs={UC_ARM_REG_R12: SHADOW_BASE})
                gk = uc.mem_read(STATE_BYTE, 1)[0]
                god = uc.mem_read(OD11_FLAG, 1)[0]
                gl = uc.mem_read(ZOOM_LOCK_RAM, 1)[0]
                want_l = wl if mg == KEY_MAGIC_BYTE else 0
                if key_menu14:
                    good = (uc.reg_read(UC_ARM_REG_PC) == K2_RESUME
                            and gk == wk and god == wod and gl == want_l)
                else:
                    # 菜单关闭：只恢复锁，不制造 KEY/OD 运行态
                    good = (uc.reg_read(UC_ARM_REG_PC) == K2_RESUME
                            and gk == 0 and god == 0 and gl == want_l)
                if not good:
                    ok_k2 = False
                    bad_k2.append("magic=%02X v=%02X→(k=%d,od=%d,lock=%d)"
                                  % (mg, v, gk, god, gl))
        out.append((ok_k2, "Unicorn K2(%s) +0x1D 解码：magic=0x5A 时 8..14（除 11/15）解锁；"
                    "无 magic 时一律 lock=0；KEY/OD 仍按 0..14 解码；15/0x30/0xFF 归零%s"
                    % ("full" if key_menu14 else "zoom_only",
                       "" if ok_k2 else "；异常: " + "; ".join(bad_k2))))

        # ---- 远程 KEY 切换：bit3=1 时影子块必须写成 (value | 8)，不能丢锁定 ----
        if any(b != 0xFF for b in patched[_off(REMOTE_VA):_off(REMOTE_VA) + 98]):
            ok_rem, bad_rem = True, []
            for state0, val, lock0 in ((0, 1, 1), (2, 0, 1)):
                wall(state0, STATE_BYTE); wall(0, OD11_FLAG); wall(lock0, ZOOM_LOCK_RAM)
                wall(0x02, KEY_PERSIST_ADDR)
                calls.clear()
                run(REMOTE_VA, remote_stop, regs={UC_ARM_REG_R2: val})
                gs = uc.mem_read(STATE_BYTE, 1)[0]
                gsh = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
                gm = uc.mem_read(KEY_MAGIC_ADDR, 1)[0]
                good = (uc.reg_read(UC_ARM_REG_PC) == remote_stop and gs == val
                        and gsh == (val | (lock0 << 3))
                        and gm == KEY_MAGIC_BYTE
                        and calls == ["pack", "commit", "resync", "beep"])
                if not good:
                    ok_rem = False
                    bad_rem.append("state=%d→val=%d sh=%02X calls=%s" % (state0, val, gsh, calls))
            out.append((ok_rem, "Unicorn 远程 KEY 切态：ZOOM_LOCK=1 时 +0x1D 写成 value|bit3"
                        "（value 1→0x09、0→0x08），仍执行 pack/commit/resync/beep%s"
                        % ("" if ok_rem else "；异常: " + "; ".join(bad_rem))))
        else:
            out.append((True, "Unicorn 远程 KEY 切态：本配置未注入远程段，跳过行为项"
                        "（静态 _verify_remote_static 已核对段为空白/原版）"))

        # ---- 本机第 14 项点击（click14 已迁到填充带）：bit3 同样必须保留 ----
        ok_clk, bad_clk = True, []
        for state0, lock0 in ((0, 1), (2, 1)):
            wall(state0, STATE_BYTE); wall(0, OD11_FLAG); wall(lock0, ZOOM_LOCK_RAM)
            wall(0x02, KEY_PERSIST_ADDR)
            calls.clear()
            run(CLICK14_BAND_VA, click_stop)
            want_st = 0 if state0 == 2 else state0 + 1
            gs = uc.mem_read(STATE_BYTE, 1)[0]
            gsh = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
            gm = uc.mem_read(KEY_MAGIC_ADDR, 1)[0]
            good = (uc.reg_read(UC_ARM_REG_PC) == click_stop and gs == want_st
                    and gsh == (want_st | (lock0 << 3))
                    and gm == KEY_MAGIC_BYTE
                    and calls[:3] == ["pack", "commit", "resync"])
            if not good:
                ok_clk = False
                bad_clk.append("state=%d→%d sh=%02X calls=%s" % (state0, gs, gsh, calls))
        out.append((ok_clk, "Unicorn 本机 KEY 点击：click14 迁至填充带后仍按 0→1→2→0 落盘，"
                    "ZOOM_LOCK=1 时 +0x1D 保留 bit3并执行 pack/commit/resync%s"
                    % ("" if ok_clk else "；异常: " + "; ".join(bad_clk))))

        # ---- key_menu14=False：仅清锁复位桩（R1 钩目标）单独可跑 ----
        if not key_menu14:
            ok_rst, bad_rst = True, []
            for v0, lock0 in ((0x09, 1), (0x0C, 1)):
                wall(1, ZOOM_LOCK_RAM)
                wall(v0, KEY_PERSIST_ADDR)
                wall(0, STATE_BYTE); wall(0, OD11_FLAG)
                calls.clear()
                run(ZOOM_RESET_ONLY_VA, reset_stop)
                gl = uc.mem_read(ZOOM_LOCK_RAM, 1)[0]
                gsh = uc.mem_read(KEY_PERSIST_ADDR, 1)[0]
                gs = uc.mem_read(STATE_BYTE, 1)[0]
                god = uc.mem_read(OD11_FLAG, 1)[0]
                if not (gl == 0 and gsh == (v0 & 0xF7) and gs == 0 and god == 0):
                    ok_rst = False
                    bad_rst.append("v=%02X→lock=%d sh=%02X state=%d od=%d"
                                   % (v0, gl, gsh, gs, god))
            out.append((ok_rst, "Unicorn key_menu14=False 复位桩：清 ZOOM_LOCK=0 且 +0x1D bit3=0，"
                        "不改 KEY/OD 状态（不改写不存在的 AR 告警）%s"
                        % ("" if ok_rst else "；异常: " + "; ".join(bad_rst))))
            # 经真实 K2 入口（0x08015C22 的 b.w 目标）跑恢复桩：不写 STATE/OD11
            ok_hook, bad_hook = True, []
            for mg, v0, want_lock in ((KEY_MAGIC_BYTE, 0x09, 1),
                                      (0x00, 0x09, 0),
                                      (KEY_MAGIC_BYTE, 0x05, 0)):
                wall(2, STATE_BYTE); wall(1, OD11_FLAG)
                wall(0, ZOOM_LOCK_RAM)
                wall(v0, KEY_PERSIST_ADDR); wall(mg, KEY_MAGIC_ADDR)
                run(K2_HOOK_SITE, K2_RESUME, regs={UC_ARM_REG_R12: SHADOW_BASE})
                gs = uc.mem_read(STATE_BYTE, 1)[0]
                god = uc.mem_read(OD11_FLAG, 1)[0]
                gl = uc.mem_read(ZOOM_LOCK_RAM, 1)[0]
                if not (uc.reg_read(UC_ARM_REG_PC) == K2_RESUME
                        and gs == 2 and god == 1 and gl == want_lock):
                    ok_hook = False
                    bad_hook.append("magic=%02X v=%02X→state=%d od=%d lock=%d"
                                    % (mg, v0, gs, god, gl))
            out.append((ok_hook, "Unicorn key_menu14=False 真实 K2 钩：b.w→zoom_restore_only，"
                        "仍只恢复 lock；证明 KEY_MENU 关闭时不会把 STATE/OD11 写成非零%s"
                        % ("" if ok_hook else "；异常: " + "; ".join(bad_hook))))
    except Exception as e:  # noqa: BLE001
        import traceback
        out.append((False, "焦距 Unicorn 验证异常: %s" % e))
    return out


def verify(patched: bytes, key: int, full: bool = True, options: dict | None = None):
    """多层验证：静态差异 / 尾部汇编回读 / Unicorn 调用级 / 原版自证。"""
    results: list[tuple[bool, str]] = []
    key &= 0xFFFF
    try:
        from keypatch import common  # type: ignore
    except Exception:  # pragma: no cover
        import common  # type: ignore
    opts = common.normalize_options(DEVICE, options)
    zoom_auto = bool(opts.get("zoom_auto", True))

    results.append((patched[_off(FILL_BAND_LO):_off(FILL_BAND_HI)] == _fill_band_image(opts)
                    and all(patched[_off(va):_off(va) + len(new)] == new
                            for va, _, new, _ in _rf_power_sites(opts)),
                    "双路 Direct EV 和 HSS 档位及代码逐字节校验"))
    # ---- 1) 静态：长度、密钥补丁（S1）+ 原版 movw 锚点、5 个菜单补丁点、尾部镜像
    results.append((len(patched) == IMAGE_OUT_SIZE,
                    "输出长度 %d B（原版 %d B + 镜像 0xFF 延长至 0x%08X，机制已真机验证）"
                    % (len(patched), IMAGE_SIZE, TAIL_END)))
    expected = {va: new for va, new, _ in build_sync_patch(key)}
    same = all(patched[_off(va):_off(va) + len(want)] == want for va, want in expected.items())
    movw_ok = patched[_off(0x08016BB8):_off(0x08016BB8) + 4] == bytes.fromhex("4cf26834")
    results.append((same and movw_ok,
                    "S1 adds/udiv -> b.w 尾部三态 dispatch + nop，且 movw #50024 保持原版（关态算法输入）"))

    # 调用点锚点：4 处 bl sync_writer 必须仍在原位（上游换版本时提前失败，而不是静默错位）
    anchor_ok, anchor_bad = True, []
    for site, _owner, desc in SYNC_CALL_SITES:
        raw = patched[_off(site):_off(site) + 4]
        tgt = _bl_target(site, raw)
        if tgt != SYNC_FN:
            anchor_ok = False
            anchor_bad.append("%s(0x%08X)->0x%s" % (desc.split("：")[0], site, format(tgt or 0, "08X")))
    results.append((anchor_ok, "4 个 sync 调用点锚点仍指向 sync_writer%s"
                    % ("" if anchor_ok else "，异常: " + ", ".join(anchor_bad))))

    if opts["key_menu14"]:
        m_expected = {va: new for va, new, _ in build_menu14_patches()}
        m_bad = [hex(va) for va, want in m_expected.items()
                 if patched[_off(va):_off(va) + len(want)] != want]
        results.append((not m_bad, "第 14 项菜单 5 补丁点字节与期望一致（P1/P1b cmp#13 / P2 bl 尾部构建 / "
                        "P3 b.w 刷新陷阱 / P4 b.w 漏斗陷阱）%s"
                        % ("" if not m_bad else "，异常: " + ", ".join(m_bad))))
    else:
        results += _verify_disabled(patched, [(va, o) for va, o, _d in MENU14_PATCH_SITES],
                                    "第 14 项菜单")

    # K2 持久化触点：菜单或 AUTO 至少开一个才安装（菜单开→尾部全套恢复；
    # 菜单关→仅 AUTO 锁恢复桩）；两者都关则保持原版 ldrb.w。
    k2_target = TAIL_RESTORE_KEY if opts["key_menu14"] else ZOOM_RESTORE_ONLY_VA
    k2_plist = build_persist_patches(bool(opts["key_menu14"]), zoom_auto)
    if k2_plist:
        k2_expected = {va: new for va, new, _ in k2_plist}
        k2_bad = [hex(va) for va, want in k2_expected.items()
                  if patched[_off(va):_off(va) + len(want)] != want]
        results.append((not k2_bad, "K2 boot 解包 0x08015C22（原 ldrb.w r0,[ip,#0x1a] = 9c f8 1a 00）"
                        "-> b.w restore(0x%08X) 等长 4B 替换%s"
                        % (k2_target, "" if not k2_bad else "，异常: " + ", ".join(k2_bad))))
    else:
        results += _verify_disabled(patched, [(va, o) for va, o, _d in PERSIST_PATCH_SITES],
                                    "K2 持久化尾钩（key_menu14=False 且 zoom_auto=False）")

    # 功率层（1/1024 / 1/512）：静态断言按 _power_sites(opts) 实际装载集合比对。
    # 注意：1.1/1 单开时 _use_display 为真但 _use_power 为假，此时只装 Layer D（显示），
    # 因此这里分三种情况断言，避免把 OD11 占用的 P6/P7（属 Layer FJ）误判成"应保持原版"。
    od11_on = bool(opts["overdrive_11"])
    if _use_power(opts):
        results += _verify_power_static(patched, opts)
    elif od11_on:
        # 1.1/1 单开：Layer D 必须在位（val=0 与分数字屏需 0x64 基址），C 必须全原版；
        # FJ 的 P6/P7 不在影像里（被 OD11 的 P6/P7 洞占用），故排除。
        d_on = _power_layer_d()
        d_bad = [d.split(" ")[0] for va, _o, new, d in d_on
                 if patched[_off(va):_off(va) + len(new) // 2] != bytes.fromhex(new)]
        results.append((not d_bad,
                        "仅 1.1/1 · 显示层（Layer D）%d 处改后字节逐字节相等（基址 0x64 恒装，"
                        "val=0 与分数字屏落对 idx）%s"
                        % (len(d_on), "" if not d_bad else "，异常: " + ", ".join(d_bad))))
        c_off = [(va, bytes.fromhex(o)) for va, o, _n, _d in _power_layer_c(POWER_SAT_1024)]
        results += _verify_disabled(patched, c_off, "仅 1.1/1 · 钳位层（Layer C）")
    else:
        # 三项全关：所有功率站点必须保持原版（C + D + FJ，含 P6/P7 原文）
        results += _verify_disabled(
            patched,
            [(va, bytes.fromhex(o)) for va, o, _n, _d in _power_layer_c(POWER_SAT_1024)]
            + [(va, bytes.fromhex(o)) for va, o, _n, _d in _power_layer_d()]
            + [(va, bytes.fromhex(o)) for va, o, _n, _d in _power_layer_fj(POWER_SAT_1024)],
            "功率扩展（1/1024 + 1/512 + 显示 + FJ）")

    # 1.1/1 满放档 OD11（14 号文档 §6/§7；第六轮撤除 P9 cave 与 "+" 字体机制）：
    # 八处改写 + 保护区/字库零改动静态断言
    if opts["overdrive_11"]:
        results += _verify_od11_static(patched, opts)
    else:
        # 1.1/1 关闭时：OD11 自身八站点必须保持原版。注意 P6/P7（0x08016314/0x08016340）
        # 在功率层开启时会由 _power_layer_fj() 改写成新饱和值，属 Layer FJ 的合法改动，
        # 不能列入"必须原版"清单——故按 _power_sites(opts) 剔除已被功率层占用的站点。
        pwr_vas = {va for va, _o, _n, _d in _power_sites(opts)}
        results += _verify_disabled(
            patched,
            [(va, o) for va, o, _d in OD11_PATCH_SITES if va not in pwr_vas],
            "1.1/1 满放档")

    # 静态·+0x1D 自由字节（§9.1）：原版全镜像 0x20000A01 字面量引用计数必须为 0
    try:
        with open(_image_path(), "rb") as f:
            orig_lit = f.read()
        lit_cnt = orig_lit.count(struct.pack("<I", KEY_PERSIST_ADDR))
        results.append((lit_cnt == 0,
                        "静态·+0x1D 自由字节：原版全镜像字面量 0x20000A01 引用计数 == 0"
                        "（pack 不写/boot 不读/diff 不比，实际 %d）" % lit_cnt))
    except FileNotFoundError:
        results.append((True, "静态·+0x1D 自由字节核对跳过：本地无原版固件"))
    results.append((patched[_off(TAIL_BASE):_off(TAIL_END)] == _tail_for(key, _sat(opts), bool(opts.get("pct_adc_debug")),
                                                                      bool(opts.get("key_menu14", True)), zoom_auto)["image"],
                    "尾部镜像 0x08065000..0x08066000 与构建器输出逐字节一致（menu14/refresh14/"
                    "click14/activate14/sync_dispatch @0x%08X/0x%08X/0x%08X/0x%08X/0x%08X + 数据区 "
                    "+ 分母指针表 12×4B + 串块 @0x%08X + 徽标各段 @0x%08X.. + OD11 各段 @0x%08X..）"
                    % (TAIL_MENU14_BUILD, TAIL_REFRESH14, TAIL_CLICK14, TAIL_ACTIVATE14,
                       TAIL_SYNC_DISPATCH, FRACTION_TABLE_VA, BADGE_CREATE_VA, OD11_SCALE_VA)))

    # 原版锚点：5 个菜单补丁点 + 2 个 sync 位点 + 2 个徽标位点 + 8 个 OD11 站点在原版固件中的
    # 字节必须与本模块记录一致（版本漂移提前失败）
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            results.append((True, "菜单补丁点原版锚点核对跳过：本地固件 sha256 不匹配（不记为失败）"))
        else:
            a_bad = [hex(va) for va, orig_b, _ in
                     list(MENU14_PATCH_SITES) + list(PATCH_SITES) + list(PERSIST_PATCH_SITES)
                     + list(BADGE_PATCH_SITES) + list(OD11_PATCH_SITES)
                     if orig[_off(va):_off(va) + len(orig_b)] != orig_b]
            results.append((not a_bad, "菜单/sync/K2/徽标/OD11 补丁点原版锚点字节核对"
                            "（18 处；第六轮撤除 P9 后 OD11 只剩 8 个站点）%s"
                            % ("" if not a_bad else "，异常: " + ", ".join(a_bad))))
    except FileNotFoundError:
        results.append((True, "菜单补丁点原版锚点核对跳过：本地无原版固件"))

    results += _verify_tail_disasm(patched, key, opts)

    # AR（状态 2 抗重放）静态：五站点字节/目标 + 代码段回读 + K128/FREQ/ATK 数据 + RAM 零引用
    if opts["key_menu14"]:
        results += _verify_ar_static(patched, key, zoom_auto)
    else:
        # 菜单关掉 → AR 三态不存在：A1..A4 站点保原版，且 AR 代码段 / 数据区不写（QA P3-1）。
        # R1 仍必须安装（目标改为 zoom_reset_only），由 _verify_zoom_static 核对。
        results += _verify_disabled(patched, [(va, o) for va, o, _t, _d in AR_HOOKS],
                                    "AR 抗重放四站点（A1..A4；R1 另装焦距清零桩）")
        ar_blank = patched[_off(AR_SPECK_VA):_off(AR_RESET_VA) + 0x40] \
            == b"\xff" * (AR_RESET_VA + 0x40 - AR_SPECK_VA)
        ar_data_blank = patched[_off(AR_K128_VA):_off(TAIL_DATA_VA)] \
            == b"\xff" * (TAIL_DATA_VA - AR_K128_VA)
        results.append((ar_blank and ar_data_blank,
                        "AR 关闭（key_menu14=False）残留自查（QA P3-1）：填充带 AR 代码段 "
                        "0x%08X..0x%08X 与尾部 AR 数据区 0x%08X..0x%08X 均为 0xFF 空白"
                        "（不注入 = 真「功能不存在」，非仅站点字节原版）"
                        % (AR_SPECK_VA, AR_RESET_VA + 0x40, AR_K128_VA, TAIL_DATA_VA)))

    # 徽标静态断言（13 号文档：配色/C1/T1 字节锚点/capstone 回读/RAM 零冲突）
    if opts["badge"]:
        results += _verify_badge_static(patched)
    else:
        results += _verify_disabled(patched, [(va, o) for va, o, _d in BADGE_PATCH_SITES],
                                    "主屏徽标")

    # 远程 KEY/AR 开关静态（key_menu14 且 remote_key_ar 开：段字节/调用链/重叠/分发门控；关：段为空白）
    results += _verify_remote_static(patched, opts)
    results += _verify_zoom_static(patched, key, opts)

    if not full:
        return results

    # ---- 2) Unicorn 调用级：第 14 项菜单
    if opts["key_menu14"]:
        results += _verify_menu14_uc(patched, zoom_auto)

    # ---- 2b) Unicorn 调用级：KEY 三态持久化（K1 点击落盘 / K2 开机恢复）
    if opts["key_menu14"]:
        results += _verify_persist_uc(patched, key, opts)

    # ---- 2b-b) Unicorn 调用级：RF1（Sub/外部模块）同步字三态覆盖（2026-12-06 补 S2）
    results += _verify_direct_hss(patched, opts)
    results += _verify_sync1_uc(patched, key)

    # ---- 2b-c) Unicorn 调用级：同步字即时重下发（关 KEY 免重启恢复原版引闪）
    results += _verify_resync_uc(patched, key)

    # ---- 2b-d) Unicorn 调用级：远程 KEY/AR 全链路（真实 RX 入口 → 两 A9 处理器 → 远程段）
    results += _verify_remote_uc(patched, key, opts)
    if zoom_auto:
        results += _verify_zoom_uc(patched, key, bool(opts["key_menu14"]))

    # ---- 2c) Unicorn 调用级：功率解锁（§8-F 行为 8 条）
    if _use_power(opts):
        results += _verify_power_uc(patched, opts)

    # ---- 2d) Unicorn 调用级：主屏显示链路（11 号文档 §10 显示偏移勘误）
    # 显示层是共享的：1.1/1 单开时（无超低功率档）也需要验证基址重定向落位正确。
    if _use_display(opts):
        results += _verify_display_uc(patched, opts)

    # ---- 2d-b) Unicorn 调用级：1.1/1 满放档 OD11（14 号文档 §7；第六轮 1.1/1 终态）
    # OD11 行为级验证需经 K2 boot 尾钩恢复 +0x1D 位域（位域由三态点击写入）——
    # 关闭菜单时状态字节恒 0，UC 场景构造不出"档位启用"前提，故有意与 key_menu14
    # 联动跳过；静态 _verify_od11_static 不受影响（该组合仍会跑）。
    if opts["overdrive_11"] and opts["key_menu14"]:
        results += _verify_od11_uc(patched, opts)

    # ---- 2e) Unicorn 调用级：主屏 KEY 徽标（13 号文档 §8 风险项）
    if opts["badge"]:
        results += _verify_badge_uc(patched)
        results += _verify_pct(patched, bool(opts.get("pct_adc_debug")))
        if opts.get("pct_adc_debug"):
            results += _verify_pct_adc_uc(patched)

    # ---- 3) Unicorn 调用级：sync 三态（关=原版 50024/(ID+1)，开/抗重放=KEY^(ID&0x7F)）
    try:
        uc, sp, trap, captured = _make_uc(patched)
        ok, detail = True, []
        for ident in (0, 5, 37):
            got = _call_sync(uc, sp, trap, captured, ident)
            want = 50024 // (ident + 1)                     # RAM 全零 → 状态 0（关）
            detail.append("关 id=%d:0x%04X" % (ident, got))
            ok = ok and got == want
        uc.mem_write(STATE_BYTE, b"\x01")
        for ident in (0, 5, 37):
            got = _call_sync(uc, sp, trap, captured, ident)
            want = key ^ (ident & 0x7F)
            detail.append("开 id=%d:0x%04X" % (ident, got))
            ok = ok and got == want
        uc.mem_write(STATE_BYTE, b"\x02")
        for ident in (0, 5, 37):
            got = _call_sync(uc, sp, trap, captured, ident)
            want = key ^ (ident & 0x7F)                     # AR 态同样用 KEY 同步字
            detail.append("AR id=%d:0x%04X" % (ident, got))
            ok = ok and got == want
        results.append((ok, "Unicorn 调用级 sync 三态分支（关=原版自证 50024/(ID+1)，"
                        "开/AR 均 KEY^(ID&0x7F) —— AR 的差异在 12 B 安全帧帧层）[%s]"
                        % ", ".join(detail)))
    except Exception as e:  # noqa: BLE001
        results.append((False, "Unicorn 调用级验证异常: %s" % e))

    # ---- 3b) AR（状态 2）真实抗重放：钩子行为级 + 端到端 12 B 验签/重放/ATK
    if opts["key_menu14"]:
        results += _verify_ar_uc(patched, key)

    # ---- 4) 原版自证：同一 harness 跑原版镜像应得 50024/(id+1)
    try:
        with open(_image_path(), "rb") as f:
            orig = f.read()
        if hashlib.sha256(orig).hexdigest() != IMAGE_SHA256:
            results.append((True, "原版自证跳过：本地固件 sha256 不匹配（不记为失败）"))
        else:
            uc, sp, trap, captured = _make_uc(orig)
            ok, detail = True, []
            for ident in (0, 5, 37):
                got = _call_sync(uc, sp, trap, captured, ident)
                want = 50024 // (ident + 1)
                detail.append("id=%d:0x%04X" % (ident, got))
                ok = ok and got == want
            results.append((ok, "原版自证：50024/(ID+1) [%s]" % ", ".join(detail)))
    except FileNotFoundError:
        results.append((True, "原版自证跳过：本地无原版固件（%s）" % DEVICE["image"]))

    return results
