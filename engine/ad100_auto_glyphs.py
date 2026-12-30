# -*- coding: utf-8 -*-
"""AD100 Pro II 焦距 AUTO 专用小字库。

只包含 A/U/T/O 四个字形，供焦距标签在 AUTO 档切换字体时使用；
字形由 macOS ``DIN Alternate Bold.ttf`` 27 px 渲染（与原厂焦距数字同款），
4bpp 四级灰阶，像素按 LVGL 连续半字节（每行不补齐整字节）打包。
每项：(码点, 步进 1/16 px, box_w, box_h, ofs_x, ofs_y, 点阵)。
"""

AUTO_GLYPHS = (
    (0x41, 256, 17, 19, 0, 0, bytes.fromhex(
        "0000003ffa00000000000008ffe1000000000000dfff6000000000004ffffb00000000000a"
        "ffbff20000000001efb4ff70000000006ff60dfd000000000bff108ff300000002ffa003"
        "ff900000007ff5000dfe0000000dfe10008ff5000003ffa00002ffa000009ffeeeeeefff"
        "10000efffffffffff60005ffeeeeeeeeffc000aff50000000dff201ffe100000008ff806f"
        "fa000000003ffd0cff4000000000cff40")),
    (0x55, 272, 17, 19, 0, 0, bytes.fromhex(
        "05ff900000009ff5005ff900000009ff5005ff900000009ff5005ff900000009ff5005ff9"
        "00000009ff5005ff900000009ff5005ff900000009ff5005ff900000009ff5005ff900000"
        "009ff5005ff900000009ff5005ff900000009ff5005ff900000009ff5005ff900000009ff"
        "5003ffc0000000cff3001fff5000004ffe10009ffe61016eff900001dffffeffffd100000"
        "2cfffffffc2000000005befeb6000000")),
    (0x54, 224, 14, 19, 0, 0, bytes.fromhex(
        "fffffffffffff7fffffffffffff7deeeefffeeeee600000bff30000000000bff30000000"
        "000bff30000000000bff30000000000bff30000000000bff30000000000bff3000000000"
        "0bff30000000000bff30000000000bff30000000000bff30000000000bff30000000000b"
        "ff30000000000bff30000000000bff30000000000bff300000")),
    (0x4F, 256, 16, 19, 0, 0, bytes.fromhex(
        "000017ceec9300000003dfffffff8000002effffeffff90000cffd50029fff5003ffe2000"
        "009ffb007ff90000002ffe008ff60000000eff009ff50000000dff109ff50000000cff10"
        "9ff40000000cff109ff50000000cff109ff50000000dff108ff60000000eff007ff90000"
        "002ffe004ffe2000009ffb000cffe50029fff50003effffeffff9000003dfffffff800000"
        "0006bdec930000")),
)

# build_menu_font 的 type-3 稀疏 cmap 会二分查找 unicode_list，必须按码点升序。
AUTO_GLYPHS = tuple(sorted(AUTO_GLYPHS, key=lambda g: g[0]))
