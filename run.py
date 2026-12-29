#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys

sys.dont_write_bytecode = True

from cursor_atlas import __version__
from cursor_atlas.reporting import format_human, report_to_dict
from cursor_atlas.scanner import scan_library


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python run.py",
        description="光标图鉴：只读识别当前 Windows 光标方案，并扫描目录/ZIP 中相似的同系列候选。",
    )
    parser.add_argument("--scan", metavar="DIR", default=None, help="只读扫描目录；默认定位 桌面\\windows鼠标指针")
    parser.add_argument("--headless", action="store_true", help="不打开窗口，在终端输出识别报告")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON（隐含 --headless）")
    parser.add_argument("--theme", choices=("dark", "light"), default="dark", help="界面主题：dark 夜间 / light 日间")
    parser.add_argument("--view", choices=("half", "full"), default="half", help="启动窗口：half 半屏 / full 全屏")
    parser.add_argument("--version", action="version", version=f"Cursor Atlas {__version__}")
    parser.add_argument("--check-update", action="store_true", help="向上游开源仓库查询最新 Release，并输出 JSON")
    args = parser.parse_args(argv)

    if args.check_update:
        from dataclasses import asdict
        from cursor_atlas.updater import check_for_update
        result = check_for_update(__version__)
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        return 0 if result.status in ("up_to_date", "update_available") else 2

    if args.headless or args.json:
        try:
            report = scan_library(args.scan)
        except BaseException as exc:
            if isinstance(exc, KeyboardInterrupt):
                raise
            print(f"扫描失败：{exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(report_to_dict(report), ensure_ascii=False, indent=2))
        else:
            print(format_human(report))
        return 0

    from cursor_atlas.ui import run_gui
    return run_gui(args.scan, theme_name=args.theme, view_mode=args.view)


if __name__ == "__main__":
    raise SystemExit(main())
