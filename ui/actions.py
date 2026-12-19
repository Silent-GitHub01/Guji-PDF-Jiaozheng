"""可自定义动作清单（供主窗口与快捷键设置共用）。"""

from __future__ import annotations

ACTIONS: list[tuple[str, str, str]] = [
    ("open_files", "导入文件", "文件"),
    ("open_folder", "导入文件夹", "文件"),
    ("export_batch", "批量导出", "文件"),
    ("settings", "设置", "文件"),
    ("estimate_current", "自动测角（当前页）", "测角"),
    ("estimate_all", "全部重测", "测角"),
    ("angle_minus", "角度 −0.01°", "角度"),
    ("angle_plus", "角度 +0.01°", "角度"),
    ("angle_minus_coarse", "角度 −0.1°", "角度"),
    ("angle_plus_coarse", "角度 +0.1°", "角度"),
    ("reset_angle", "角度归零", "角度"),
    ("toggle_reconstruct", "画面重构开关", "角度"),
    ("selection_tool", "框选工具", "交互"),
    ("crop_tool", "裁切工具", "交互"),
    ("square_lock", "正方形常驻锁定", "交互"),
    ("hold_original", "按住看原图", "预览"),
    ("compare_split", "分屏对比", "预览"),
    ("prev_page", "上一页", "预览"),
    ("next_page", "下一页", "预览"),
    ("fit", "适应窗口", "预览"),
    ("zoom_100", "1:1 显示", "预览"),
    ("apply_next", "应用并下一张", "预览"),
    ("undo", "撤销", "编辑"),
    ("redo", "重做", "编辑"),
    ("logs", "日志面板", "视图"),
    ("collapse_left", "折叠左栏", "视图"),
    ("collapse_right", "折叠右栏", "视图"),
    ("help", "快捷键帮助", "帮助"),
]

LABELS = {key: label for key, label, _ in ACTIONS}
