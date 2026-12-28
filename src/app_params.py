# -*- coding: utf-8 -*-
"""opencodex-helper 参数卡：kit 出厂默认值由 template.appconfig 提供，本文件覆盖工具差异。

本文件由工具自持（在 src/template 借条之外），template.appconfig 运行时
`try: import app_params` 读取覆盖；未写的键保留 kit 出厂默认值。
VERSION 不入卡：单一事实源在 src/main.py（build.bat / release.yml findstr 读取）。
"""
APP_ID = "opencodex-helper"
APP_NAME = "opencodex-helper"
AUTOSTART_KEY = APP_NAME
AUTOSTART_TARGET = "runtime"
REPO_OWNER = "KenneLu"
REPO_NAME = "opencodex-helper"
EXE_NAME = "opencodex-helper.exe"


def _draw_icon(size):
    """G5 图标：圆 + 白色上箭头（隧道/服务语义），与 main.py 托盘同形状；
    基图 = 服务健康绿（default 兜底帧与 exe ico 来源）；运行态四种着色由
    ICON_STATE_ARTISTS 覆盖。"""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = size / 64.0
    d.ellipse((4 * f, 4 * f, 60 * f, 60 * f), fill=(76, 175, 80, 255))
    d.polygon([(32 * f, 12 * f), (48 * f, 30 * f), (39 * f, 30 * f),
               (39 * f, 52 * f), (25 * f, 52 * f), (25 * f, 30 * f),
               (16 * f, 30 * f)], fill=(255, 255, 255, 255))
    return img


ICON_ASSET = None
ICON_DRAW = _draw_icon


def _state_icon(size, color, tunnel=False):
    """W6 状态贴图：与 _draw_icon 同形状，圆底色参数化；tunnel=True 委派模板叠绘右下黄点。"""
    from PIL import Image, ImageDraw
    from template.icons import draw_tunnel_badge

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = size / 64.0
    d.ellipse((4 * f, 4 * f, 60 * f, 60 * f), fill=color)
    d.polygon([(32 * f, 12 * f), (48 * f, 30 * f), (39 * f, 30 * f),
               (39 * f, 52 * f), (25 * f, 52 * f), (25 * f, 30 * f),
               (16 * f, 30 * f)], fill=(255, 255, 255, 255))
    if tunnel:
        img = draw_tunnel_badge(img)
    return img


from template.icons import tunnel_badge_artist as _tunnel_badge_artist


def _ok_artist(_base, size):
    return _state_icon(size, (76, 175, 80, 255), tunnel=False)


def _down_artist(_base, size):
    return _state_icon(size, (108, 117, 125, 255), tunnel=False)


# W6 状态贴图（构建期按 16–64px 原分辨率产帧，运行时 tray_icons 加载）
# 四态 = 服务健康 × 任一启用隧道连通；键名与 reme-helper 同款（kit 对状态名无硬编码）。
ICON_STATE_ARTISTS = {
    "ok": _ok_artist,                                    # 绿：服务健康
    "ok_tunnel": _tunnel_badge_artist(_ok_artist),       # 绿+黄点：服务健康且隧道在
    "down": _down_artist,                                # 灰 #6c757d：未连接
    "down_tunnel": _tunnel_badge_artist(_down_artist),   # 灰+黄点：隧道在、服务断
}
