"""Project identity, upstream repository configuration and first-run declaration."""

from __future__ import annotations

import os


APP_NAME = "光标图鉴"
APP_TAGLINE = "鼠标启动器"
DEVELOPER_NAME = "洛雨烟云"
DEVELOPER_BILI_UID = "497536938"
SKIN_AUTHOR_NAME = "闪电蘑菇"
SKIN_AUTHOR_BILI_UID = "24615859"

DEVELOPER_BILI_URL = f"https://space.bilibili.com/{DEVELOPER_BILI_UID}"
SKIN_AUTHOR_BILI_URL = f"https://space.bilibili.com/{SKIN_AUTHOR_BILI_UID}"

# TODO(待补充): 填入真实开源仓库 URL，例如 https://github.com/<owner>/<repo>。
REPOSITORY_URL = "https://github.com/ly15285252659/cursor-atlas"

# 可选：非 GitHub/Gitee 或自建 Git 的更新 API。留空时按 REPOSITORY_URL 自动推导。
UPDATE_API_URL = ""

DEVELOPER_STATEMENT_TITLE = "开发者声明"
DEVELOPER_STATEMENT = (
    "你好，欢迎使用「光标图鉴」鼠标启动器。",
    "本项目由洛雨烟云开发，最初的出发点，是为 B 站 UP 主「闪电蘑菇」制作一款顺手的鼠标启动器。",
    "现阶段可用的皮肤来源均属于闪电蘑菇，相关作品的版权归原作者所有。",
    "同时，本工具也兼顾其他鼠标皮肤的使用：你可以导入自己的皮肤，也可以浏览并应用其他来源的鼠标皮肤。",
    "如果这个项目对你有帮助，欢迎在开源仓库点一个 Star，支持项目继续更新。",
)
DEVELOPER_STATEMENT_SIGNATURE = "—— 洛雨烟云"


def repository_url() -> str:
    value = os.environ.get("CURSOR_ATLAS_REPOSITORY_URL", "").strip() or REPOSITORY_URL.strip()
    return value


def update_api_url() -> str:
    return os.environ.get("CURSOR_ATLAS_UPDATE_API_URL", "").strip() or UPDATE_API_URL.strip()


def repository_configured() -> bool:
    url = repository_url()
    return url.startswith(("https://", "http://")) and "【" not in url and "待补充" not in url
