#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
opencodex 助手（opencodex-helper）
多 ssh 目标反向隧道管理：把各 ssh 目标的 127.0.0.1:10100 转发到本机 opencodex。
认证：优先 SSH 密钥；无令牌时用内置 plink + 密码（弹窗输入，仅内存缓存）。
启动时自动扫描各目标的令牌状态，菜单中用钥匙符号显示。
内置 opencodex 服务控制（启停/重启/健康/安全状态），替代官方托盘。
"""
import functools
import json
import logging
import os
import queue
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import pystray
from PIL import Image, ImageDraw

from template import autostart, config_kit, i18n, log_kit, paths, temp_kit, tray_icons, tray_kit, tunnel_ui, update_helper, update_ui   # noqa: E402
from template.service_link import service_link   # noqa: E402  ：服务编排（boot ensure）
from template.tunnel_kit import tunnel_kit   # noqa: E402  ：参数正本 + 自愈语义
from template.appconfig import APP_ID   # noqa: E402
from template.paths import APP_DIR, CONFIG_PATH, LOG_DIR, UPDATE_DIR, USER_DATA_DIR   # noqa: E402
from tunnel_manager import OcxTunnelManager, build_key_tunnel_cmd, build_ssh_args, healthz_ok   # noqa: E402

# 程序本体目录**不在本文件派生**：唯一出处是模板件 paths 的 APP_DIR（打包后 = exe 所在
# 目录，开发态 = 仓库根）。这里曾另有一份同名派生量（开发态 = src），与 paths 分叉，
# 只在冻结态碰巧重合——于是 dev 下 PLINK_PATH 解析成 src/bin/plink.exe 取不到，
# 而构建与冒烟全绿。
# 用户数据区/配置/日志/更新暂存同样出自模板件 paths（数据区住 LOCALAPPDATA，
# 1.0 及以前的 exe 旁旧配置由播种自动迁入）。
SSH_KEYGEN = r"C:\Windows\System32\OpenSSH\ssh-keygen.exe"


def _resource_path(name):
    """PyInstaller onedir 打包后数据文件在 _internal（sys._MEIPASS）；优先内置，其次 exe 同目录。"""
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", APP_DIR))
        p = meipass / name
        if p.exists():
            return p
    return APP_DIR / name


PLINK_PATH = _resource_path("bin/plink.exe")

APP_NAME = "opencodex 助手"
VERSION = "1.2.14"

DEFAULT_CONFIG = {
    "targets": [],
    "local_port": 10100,
    "probe_interval_sec": 600,
    "ssh_connect_timeout_sec": 6,
    "probe_timeout_sec": 4,
    "dashboard_url": "http://127.0.0.1:10100",
    "ocx_cmd": "",
    "opencodex_home": "",
    "start_tunnels_with_service": True,
    # 退出清理勾选：默认关闭，仅在勾选时终止本进程启动的隧道句柄
    "quit_stop_tunnels": False,
}

# log_kit：1MB×3 滚动（模板 make_logger 内部完成 mkdir + 升级窗口回退 FileHandler）。
# 日志初始化失败绝不能弄死主流程（log_kit 自己承诺「任何日志失败都静默」）：数据区被
# 运行中实例/升级窗口占住，或从受限终端/沙箱启动导致 %LOCALAPPDATA% 不可写时，
# make_logger 会抛（PermissionError / NotADirectoryError / FileExistsError）。模块级
# 调用若把异常抛出去，PyInstaller 启动即崩、用户只看到英文 traceback——1.2.4 用户实测
# 就是这个形态。这里退化为无操作闭包，托盘照常启动，只是这一轮没有日志文件
# （与 reme-helper 1.2.9 同款语义；log_kit 是模板借条，兜底只在工具侧做，不改模板仓）。
LOG_INIT_ERROR = None


def _noop_log(*parts):
    """print 形态的无操作日志：接受任意个位置参数（模板件的日志契约）。"""
    return None


def _noop_open_log_dir():
    return None


try:
    _log, open_log_dir = log_kit.make_logger(LOG_DIR)
    # log_kit 1.0.5 起初始化失败在模板层静默（NullHandler + LAST_INIT_ERROR）；
    # 工具侧仍要保留「可见的失败信号 + LOG_INIT_ERROR」诊断契约，故把它转成异常走同一兜底。
    if getattr(log_kit, "LAST_INIT_ERROR", ""):
        raise RuntimeError(log_kit.LAST_INIT_ERROR)
except Exception as exc:  # noqa: BLE001 - 日志永远不能把主流程弄死
    LOG_INIT_ERROR = exc
    try:
        print("log init failed: %s" % exc, file=sys.stderr, flush=True)
    except Exception:
        pass
    _log, open_log_dir = _noop_log, _noop_open_log_dir

# ---------------- 配置 ----------------
def load_config():
    # 数据区播种要建 USER_DATA_DIR + LOG_DIR；受限环境（沙箱/只读 AppData）或 log 路径
    # 被占成普通文件时它会抛。配置读取本身是纯读，播种只是"首次迁移旧配置"的便利，
    # 不能让它把启动弄死（与上面日志初始化同一条 fail-open 原则）。
    try:
        paths.seed_config()   # exe 旁旧配置一次性迁入用户数据区
    except Exception as exc:  # noqa: BLE001 - 用户数据区不可建时按出厂默认跑
        try:
            print("user dirs seed failed: %s" % exc, file=sys.stderr, flush=True)
        except Exception:
            pass
    cfg = {}
    if CONFIG_PATH.exists():
        try:
            parsed = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict):
                cfg = parsed
        except Exception as e:
            _log(f"config load failed: {e}")
    merged = {**DEFAULT_CONFIG, **cfg}
    # 旧版迁移：ssh_host 单目标 -> targets
    if "ssh_host" in cfg and not cfg.get("targets"):
        rp = cfg.get("remote_port", merged.get("local_port", 10100))
        merged["targets"] = [{
            "name": cfg["ssh_host"], "user": "", "host": cfg["ssh_host"],
            "port": 22, "key": "", "remote_port": rp, "enabled": True,
        }]
    merged.pop("remote_port", None)
    if "targets" not in cfg and not merged.get("targets"):
        merged["targets"] = [{
            "name": "Ubuntu24.04", "user": "ubuntu", "host": "192.0.2.10",
            "port": 22, "key": "", "remote_port": merged.get("local_port", 10100), "enabled": True,
        }]
    elif not isinstance(merged.get("targets"), list):
        merged["targets"] = []
    for t in merged["targets"]:
        t.setdefault("name", t.get("host", "?"))
        t.setdefault("user", "")
        t.setdefault("host", "")
        t.setdefault("port", 22)
        t.setdefault("key", "")
        t.setdefault("remote_port", merged.get("local_port", 10100))
        t.setdefault("enabled", True)
    return merged

CFG = load_config()
# 语言在配置读取之后、任何 t() 之前初始化（auto 跟随 Windows UI 语言）。
i18n.init(i18n.load_language_from_config(CONFIG_PATH))


def save_config():
    """经模板 config_kit 原子写配置，保留磁盘已有键（如 language 及未知键）。"""
    try:
        payload = {
            "targets": CFG["targets"],
            "local_port": CFG.get("local_port", 10100),
            "probe_interval_sec": CFG.get("probe_interval_sec", 600),
            "ssh_connect_timeout_sec": CFG.get("ssh_connect_timeout_sec", 6),
            "probe_timeout_sec": CFG.get("probe_timeout_sec", 4),
            "dashboard_url": CFG.get("dashboard_url", "http://127.0.0.1:10100"),
            "ocx_cmd": CFG.get("ocx_cmd", ""),
            "opencodex_home": CFG.get("opencodex_home", ""),
            "start_tunnels_with_service": bool(CFG.get("start_tunnels_with_service", True)),
            "quit_stop_tunnels": bool(CFG.get("quit_stop_tunnels", False)),
        }
        if "language" in CFG and CFG["language"]:
            payload["language"] = CFG["language"]
        config_kit.save_json_config(CONFIG_PATH, payload, merge_existing=True)
    except Exception as e:
        _log(f"save config failed: {e}")

# ---------------- 工具 ----------------
HOME_DIR = str(Path.home())
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

def run_hidden(cmd, **kwargs):
    kwargs.setdefault("creationflags", CREATE_NO_WINDOW)
    kwargs.setdefault("cwd", HOME_DIR)
    return subprocess.run(cmd, **kwargs)

def target_key(t):
    return f"{t.get('user','')}@{t.get('host','')}:{t.get('port',22)}"

def conn_str(t):
    return f"{t['user']}@{t['host']}" if t.get("user") else t["host"]

def ssh_args(t, extra=None):
    return build_ssh_args(t, extra, connect_timeout=CFG["ssh_connect_timeout_sec"])


def _key_tunnel_cmd(t):
    """密钥型隧道长连接命令行：走全路径系统 OpenSSH + tunnel_kit 参数正本。"""
    return build_key_tunnel_cmd(
        t,
        local_port=CFG["local_port"],
        connect_timeout=CFG["ssh_connect_timeout_sec"],
    )

def plink_args(t, pw, remote_cmd=None):
    a = [str(PLINK_PATH), "-batch", "-pw", pw, "-P", str(t.get("port", 22))]
    if remote_cmd is not None:
        a += [conn_str(t), remote_cmd]
    else:
        a += ["-R", f"{t.get('remote_port',10100)}:127.0.0.1:{CFG['local_port']}", conn_str(t)]
    return a

# ---------------- 状态 ----------------
_state = {}          # target_key -> bool（隧道连接状态）
_token_status = {}   # target_key -> True/False/None
_tunnel_procs = {}   # target_key -> Popen
_pw_cache = {}       # target_key -> 密码（仅内存）
# 自愈：连续失败确认计数 + 退避门（下次允许重连的时刻）
_heal = {}           # target_key -> {"streak": int, "next_retry": float}
_lock = threading.RLock()
_target_locks = {}
_target_locks_guard = threading.Lock()
_token_scan_done = threading.Event()


def _target_lock(key):
    """按目标 key 返回串行化启停的独立可重入锁，避免并发启停留下孤儿隧道。"""
    with _target_locks_guard:
        lk = _target_locks.get(key)
        if lk is None:
            lk = threading.RLock()
            _target_locks[key] = lk
        return lk


def _heal_key_only(t):
    """自愈只对密钥型目标：密码型重连会弹口令框打扰用户（红线裁量，登记不自动）。"""
    return bool(t.get("key")) or _token_status.get(target_key(t)) is True


def ensure_target_healed(t):
    """监控循环里调：probe 失败连续 confirm_n 次后按退避门重连（幂等 start_target）。

    返回 bool：本次触发重连且成功返回 True（同时复位连续失败计数与退避），其余返回 False。
    密码型目标不自动弹窗重连，仅累加计数。
    """
    key = target_key(t)
    h = _heal.setdefault(key, {"streak": 0, "next_retry": 0.0})
    h.setdefault("backoff", tunnel_kit.DEFAULTS["backoff_start_s"])
    h["streak"] += 1
    if h["streak"] < tunnel_kit.DEFAULTS["confirm_n"]:
        _log(f"heal {t['name']}: unconfirmed ({h['streak']}/{tunnel_kit.DEFAULTS['confirm_n']})")
        return False
    if not _heal_key_only(t):
        _log(f"heal {t['name']}: password target, auto-reconnect skipped (would prompt)")
        return False
    if time.monotonic() < h["next_retry"]:
        return False
    h["next_retry"] = time.monotonic() + h["backoff"]
    _log(f"heal {t['name']}: confirmed dead, reconnecting (backoff {h['backoff']:.0f}s)")
    ok, msg = start_target(t)
    if ok:
        h["streak"] = 0
        h["backoff"] = tunnel_kit.DEFAULTS["backoff_start_s"]
        h["next_retry"] = time.monotonic() + h["backoff"]
    else:
        h["backoff"] = min(h["backoff"] * 2, tunnel_kit.DEFAULTS["backoff_max_s"])
    _log(f"heal {t['name']}: reconnect ok={ok} ({msg}, next backoff {h['backoff']:.0f}s)")
    return bool(ok)

def enabled_targets():
    return [t for t in CFG["targets"] if t.get("enabled", True)]

def global_connected_count():
    n = 0
    for t in CFG["targets"]:
        if t.get("enabled", True) and _state.get(target_key(t)):
            n += 1
    return n


def _tray_state_key(ocx_ok, tunnels):
    """(服务健康, 任一启用隧道连通) → 贴图状态键。四态全量图，运行时只查键不画图。

    键名与 reme-helper 同款：ok / ok_tunnel / down / down_tunnel。
    黄点语义 = 隧道链路在，与服务健康正交：服务断了但隧道还在 ⇒ down_tunnel，
    不静默成纯灰（否则用户会误以为隧道也不通）。
    """
    return ("ok" if ocx_ok else "down") + ("_tunnel" if tunnels else "")


def enabled_count():
    return len(enabled_targets())

# ---------------- 探测 / 令牌扫描 ----------------
def _healthz_ok(stdout):
    """解析远端 /healthz JSON 响应，确认服务标识为 opencodex。"""
    return healthz_ok(stdout)


def probe_target(t):
    """探测目标隧道是否健康。

    区分故障类型：
    - 远端命令正常返回：仅当退出码为 0 且 JSON 解析 `service == "opencodex"` 时为 True；
    - 网络或主机超时（`TimeoutExpired`）：明确判为 False，确保触发状态通知与退避自愈；
    - 本机可执行文件缺失（`FileNotFoundError`）或非超时本机异常：保留当前状态，避免误杀既有隧道。
    """
    key = target_key(t)
    with _lock:
        prev_ok = bool(_state.get(key, False))
    remote = f"curl -sf -m {CFG['probe_timeout_sec']} http://127.0.0.1:{t.get('remote_port',10100)}/healthz"
    tok = _token_status.get(key)
    timeout = CFG["ssh_connect_timeout_sec"] + CFG["probe_timeout_sec"] + 8
    if tok is not False:
        try:
            r = run_hidden(ssh_args(t, [conn_str(t), remote]), capture_output=True, text=True,
                           timeout=timeout)
            if r.returncode == 0 and _healthz_ok(r.stdout):
                return True
        except subprocess.TimeoutExpired as exc:
            _log(f"probe {t['name']}: ssh probe timed out ({exc}) -> unhealthy")
            return False
        except FileNotFoundError as exc:
            _log(f"probe {t['name']}: ssh binary missing ({exc}) -> keeping state={prev_ok}")
            return prev_ok
        except Exception as exc:
            _log(f"probe {t['name']}: ssh probe errored ({exc}) -> keeping state={prev_ok}")
            return prev_ok
    pw = _pw_cache.get(key)
    if pw and PLINK_PATH.exists():
        try:
            r = run_hidden(plink_args(t, pw, remote), capture_output=True, text=True,
                           timeout=timeout)
            if r.returncode == 0 and _healthz_ok(r.stdout):
                return True
        except subprocess.TimeoutExpired as exc:
            _log(f"probe {t['name']}: plink probe timed out ({exc}) -> unhealthy")
            return False
        except FileNotFoundError as exc:
            _log(f"probe {t['name']}: plink binary missing ({exc}) -> keeping state={prev_ok}")
            return prev_ok
        except Exception as exc:
            _log(f"probe {t['name']}: plink probe errored ({exc}) -> keeping state={prev_ok}")
            return prev_ok
    return False

def scan_target_token(t):
    cmd = ssh_args(t, ["-o", "PreferredAuthentications=publickey", "-o", "PasswordAuthentication=no",
                       conn_str(t), "true"])
    try:
        r = run_hidden(cmd, capture_output=True, text=True, timeout=12)
        if r.returncode == 0:
            return True
        err = (r.stderr + r.stdout).lower()
        if ("permission denied" in err or "publickey" in err or
                "authentication failed" in err or "no more authentication" in err):
            return False
        return None
    except Exception:
        return None

def scan_all_tokens():
    try:
        targets = CFG["targets"]
        if not targets:
            return
        with ThreadPoolExecutor(max_workers=min(4, len(targets))) as ex:
            futs = {ex.submit(scan_target_token, t): t for t in targets}
            for fut, t in futs.items():
                _token_status[target_key(t)] = fut.result()
        _log("token scan: " + json.dumps({k: v for k, v in _token_status.items()}, ensure_ascii=False))
    finally:
        _token_scan_done.set()

def initial_probe_all():
    for t in enabled_targets():
        ok = probe_target(t)
        _state[target_key(t)] = ok
        _sync_tm_state(t, ok)

# ---------------- 隧道启停 ----------------
def kill_target_procs(t):
    """停止本助手自己启动的该目标隧道（有界清理：仅终止 OWNED 句柄）。

    先 `terminate()` 并等待 3 秒，超时后 `kill()` 强杀并等待收尾；不扫描系统进程表，
    不触碰用户手动启动或外部接管的隧道进程。
    """
    key = target_key(t)
    with _target_lock(key):
        proc = _tunnel_procs.pop(key, None)
        if proc:
            pid = getattr(proc, "pid", "?")
            try:
                proc.terminate()
                wait_fn = getattr(proc, "wait", None)
                if callable(wait_fn):
                    try:
                        wait_fn(timeout=3)
                    except subprocess.TimeoutExpired:
                        kill_fn = getattr(proc, "kill", None)
                        if callable(kill_fn):
                            kill_fn()
                            try:
                                wait_fn(timeout=3)
                            except Exception:
                                pass
                        _log(f"stop target {t['name']}: owned tunnel did not exit after terminate; killed (pid={pid})")
                        return
                _log(f"stop target {t['name']}: terminated owned tunnel (pid={pid})")
            except Exception as exc:
                _log(f"stop target {t['name']}: owned tunnel terminate failed ({exc})")

def ensure_plink_hostkey(t, pw):
    """首次使用 plink 连接目标时自动确认主机密钥，以参数列表传参避免 shell 解释。"""
    if not PLINK_PATH.exists():
        return
    cmd = [
        str(PLINK_PATH), "-pw", pw,
        "-P", str(t.get("port", 22)),
        conn_str(t), "true",
    ]
    try:
        run_hidden(cmd, input="y\n", capture_output=True, text=True, timeout=20)
    except Exception as exc:
        _log(f"ensure_plink_hostkey failed ({t.get('name', '?')}): {exc}")

def start_target(t):
    key = target_key(t)
    with _target_lock(key):
        if probe_target(t):
            with _lock:
                _state[key] = True
            _log(f"start target {t['name']}: already connected")
            return False, i18n.t("tgt_connected_skip", t["name"])
        tok = _token_status.get(key)
        pw = _pw_cache.get(key)
        if tok is False and not pw:
            pw = ask_password(t)
            if not pw:
                with _lock:
                    _state[key] = False
                _log(f"start target {t['name']}: password required, cancelled")
                return False, i18n.t("tgt_need_password", t["name"])
            _pw_cache[key] = pw
        # 清理陈旧隧道排在凭据就绪之后，避免用户取消口令输入时误停既有隧道。
        kill_target_procs(t)
        used_password = tok is False or (pw and tok is not True)
        if used_password:
            ensure_plink_hostkey(t, pw)
            cmd = plink_args(t, pw)
        else:
            cmd = _key_tunnel_cmd(t)
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=CREATE_NO_WINDOW, cwd=HOME_DIR)
        except Exception as e:
            if used_password:
                _pw_cache.pop(key, None)
            with _lock:
                _state[key] = False
            _log(f"start target {t['name']} failed: {e}")
            return False, i18n.t("tgt_start_failed", t["name"], e)
        _tunnel_procs[key] = proc
        time.sleep(2.5)
        ok = probe_target(t)
        if not ok and used_password:
            _pw_cache.pop(key, None)
        with _lock:
            _state[key] = ok
        _sync_tm_state(t, ok)
        _log(f"start target {t['name']}: ok={ok}")
        return ok, i18n.t("tgt_connected", t["name"]) if ok else i18n.t("tgt_not_ready", t["name"])

def stop_target(t):
    key = target_key(t)
    with _target_lock(key):
        if not probe_target(t):
            kill_target_procs(t)
            with _lock:
                _state[key] = False
            _sync_tm_state(t, False)
            _log(f"stop target {t['name']}: not running")
            return False, i18n.t("tgt_not_running_skip", t["name"])
        kill_target_procs(t)
        time.sleep(1)
        ok = probe_target(t)
        with _lock:
            _state[key] = ok
        _sync_tm_state(t, ok)
        _log(f"stop target {t['name']}: stopped={not ok}")
        return not ok, i18n.t("tgt_stopped", t["name"]) if not ok else i18n.t("tgt_stop_failed", t["name"])

# ---------------- Tk 对话框 ----------------
def _apply_window_icon(win):
    try:
        ico = _resource_path(f"{APP_ID}.ico")
        if ico.is_file():
            win.iconbitmap(default=str(ico))
            return
        png = _resource_path("resources/icons/default/48.png")
        if png.is_file():
            photo = tk.PhotoImage(master=win, file=str(png))
            win._ocx_icon_ref = photo
            win.iconphoto(False, photo)
    except Exception:
        pass


def _wait_dialog(win):
    if isinstance(win, tk.Toplevel):
        win.wait_window()
    else:
        win.mainloop()


def _tk_root(title):
    host = _ui_root
    if host is not None:
        try:
            if host.winfo_exists():
                win = tk.Toplevel(host)
                win.title(title)
                win.attributes("-topmost", True)
                _apply_window_icon(win)
                return win
        except tk.TclError:
            pass
    root = tk.Tk()
    root.title(title)
    root.attributes("-topmost", True)
    _apply_window_icon(root)
    return root

def _ask_password_dialog(t):
    root = _tk_root(i18n.t("dlg_password_title"))
    root.geometry("360x140")
    ttk.Label(root, text=i18n.t("dlg_password_target", t["name"], conn_str(t))).pack(padx=12, pady=(14, 4), anchor="w")
    ttk.Label(root, text=i18n.t("dlg_password_prompt")).pack(padx=12, pady=4, anchor="w")
    var = tk.StringVar(master=root)
    e = ttk.Entry(root, textvariable=var, show="*", width=40)
    e.pack(padx=12, pady=4)
    result = {}
    def on_ok():
        result["pw"] = var.get()
        root.destroy()
    def on_cancel():
        root.destroy()
    frm = ttk.Frame(root)
    frm.pack(pady=10)
    ttk.Button(frm, text=i18n.t("dlg_ok"), command=on_ok).pack(side="left", padx=8)
    ttk.Button(frm, text=i18n.t("dlg_cancel"), command=on_cancel).pack(side="left", padx=8)
    root.bind("<Return>", lambda _e: on_ok())
    e.focus_set()
    _wait_dialog(root)
    return result.get("pw")


def ask_password(t):
    """经 ui_post 封送到唯一 Tk 线程运行密码输入框（已在 Tk 线程时直跑）。"""
    try:
        return ui_post(lambda: _ask_password_dialog(t))
    except Exception as e:
        _log(f"ask_password failed: {e}")
        return None

def _target_dialog_init(fields, target=None):
    """构造目标编辑弹窗的初始字段值映射。"""
    if target is None:
        return {k: d for _, k, d in fields}
    return {k: str(target.get(k, d)) for _, k, d in fields}


def dialog_edit_target(t=None):
    """t=None 表示添加；返回 dict 或 None（取消）"""
    is_edit = t is not None
    root = _tk_root(i18n.t("dlg_edit_target") if is_edit else i18n.t("dlg_add_target"))
    root.geometry("420x330")
    fields = [
        (i18n.t("field_name"), "name", "Ubuntu24.04"),
        (i18n.t("field_user"), "user", "ubuntu"),
        (i18n.t("field_host"), "host", "192.0.2.10"),
        (i18n.t("field_ssh_port"), "port", "22"),
        (i18n.t("field_remote_port"), "remote_port", str(CFG.get("local_port", 10100))),
    ]
    init = _target_dialog_init(fields, t)
    vars_ = {}
    frm = ttk.Frame(root, padding=12)
    frm.pack(fill="both", expand=True)
    for i, (label, key, _d) in enumerate(fields):
        ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=3)
        vars_[key] = tk.StringVar(master=root, value=init.get(key, ""))
        ttk.Entry(frm, textvariable=vars_[key], width=34).grid(row=i, column=1, pady=3)
    ttk.Label(frm, text=i18n.t("dlg_key_label")).grid(row=len(fields), column=0, sticky="w", pady=3)
    vars_["key"] = tk.StringVar(master=root, value=str(t.get("key", "")) if is_edit else "")
    key_row = len(fields)
    ttk.Entry(frm, textvariable=vars_["key"], width=26).grid(row=key_row, column=1, sticky="w", pady=3)
    def browse_key():
        p = filedialog.askopenfilename(title=i18n.t("dlg_choose_key_title"), initialdir=str(Path.home() / ".ssh"), parent=root)
        if p:
            vars_["key"].set(p)
    ttk.Button(frm, text=i18n.t("dlg_browse"), command=browse_key).grid(row=key_row, column=1, sticky="e", pady=3)
    # 本机已扫描到的密钥提示
    keys = scan_local_keys()
    if keys:
        ttk.Label(frm, text=i18n.t("dlg_local_keys", " / ".join(Path(k).name for k in keys)),
                  foreground="#666").grid(row=key_row + 1, column=0, columnspan=2, sticky="w", pady=2)
    vars_["enabled"] = tk.BooleanVar(master=root, value=t.get("enabled", True) if is_edit else True)
    ttk.Checkbutton(frm, text=i18n.t("dlg_enable_target"), variable=vars_["enabled"]).grid(
        row=key_row + 2, column=0, columnspan=2, sticky="w", pady=4)
    result = {}
    def on_ok():
        try:
            result["name"] = vars_["name"].get().strip() or "?"
            result["user"] = vars_["user"].get().strip()
            result["host"] = vars_["host"].get().strip()
            result["port"] = int(vars_["port"].get().strip() or 22)
            result["remote_port"] = int(vars_["remote_port"].get().strip() or CFG.get("local_port", 10100))
            result["key"] = vars_["key"].get().strip()
            result["enabled"] = vars_["enabled"].get()
            if not result["host"]:
                messagebox.showwarning(i18n.t("dlg_warn_title"), i18n.t("dlg_host_required"), parent=root)
                return
            root.destroy()
        except Exception:
            messagebox.showerror(i18n.t("dlg_err_title"), i18n.t("dlg_port_number"), parent=root)
    def on_cancel():
        root.destroy()
    btns = ttk.Frame(root)
    btns.pack(pady=8)
    ttk.Button(btns, text=i18n.t("dlg_ok"), command=on_ok).pack(side="left", padx=8)
    ttk.Button(btns, text=i18n.t("dlg_cancel"), command=on_cancel).pack(side="left", padx=8)
    _wait_dialog(root)
    return result or None

def pick_target(title):
    targets = CFG["targets"]
    if not targets:
        return None
    if len(targets) == 1:
        return targets[0]
    root = _tk_root(title)
    root.geometry("360x260")
    lb = tk.Listbox(root)
    lb.pack(fill="both", expand=True, padx=10, pady=10)
    for i, t in enumerate(targets):
        tok = _token_status.get(target_key(t))
        tok_s = "🔑" if tok is True else ("🚫" if tok is False else "?")
        lb.insert(tk.END, f"{t['name']}  {t['host']}  {tok_s}")
    sel = {}
    def on_ok():
        i = lb.curselection()
        if i:
            sel["t"] = targets[i[0]]
        root.destroy()
    def on_cancel():
        root.destroy()
    btns = ttk.Frame(root)
    btns.pack(pady=8)
    ttk.Button(btns, text=i18n.t("dlg_ok"), command=on_ok).pack(side="left", padx=8)
    ttk.Button(btns, text=i18n.t("dlg_cancel"), command=on_cancel).pack(side="left", padx=8)
    _wait_dialog(root)
    return sel.get("t")

def scan_local_keys():
    keys = list(tunnel_kit.scan_local_keys())
    helper_key = Path.home() / ".ssh" / "id_ed25519_opencodex_helper"
    if helper_key.is_file() and str(helper_key) not in keys:
        keys.append(str(helper_key))
    return keys

# ---------------- 生成 / 部署令牌 ----------------
def _confirm_generate_token(t):
    root = _tk_root(i18n.t("dlg_token_title"))
    try:
        return bool(messagebox.askyesno(
            i18n.t("dlg_token_title"),
            i18n.t("dlg_token_confirm", t["name"], conn_str(t)),
            parent=root,
        ))
    finally:
        root.destroy()


def generate_token_for_target(t):
    """在工作线程生成/复用 ed25519 密钥并部署公钥，仅把弹窗交互封送到 Tk 线程。"""
    key = target_key(t)
    try:
        ok = ui_post(lambda: _confirm_generate_token(t))
    except Exception as exc:
        _log(f"token confirm dialog failed: {exc}")
        return False, i18n.t("token_cancelled")
    if not ok:
        return False, i18n.t("token_cancelled")

    ssh_dir = Path.home() / ".ssh"
    default_key = ssh_dir / "id_ed25519"
    helper_key = ssh_dir / "id_ed25519_opencodex_helper"
    helper_pub = helper_key.with_suffix(".pub")

    if helper_key.exists() and helper_pub.exists():
        key_path = helper_key
        need_keygen = False
        _log(f"reusing existing helper key: {key_path}")
    elif default_key.exists():
        key_path = helper_key
        need_keygen = True
    else:
        key_path = default_key
        need_keygen = True

    try:
        key_path.parent.mkdir(parents=True, exist_ok=True)
        if need_keygen:
            if key_path.exists():
                r_pub = run_hidden(
                    [SSH_KEYGEN, "-y", "-f", str(key_path)],
                    capture_output=True, text=True, timeout=15,
                )
                if r_pub.returncode != 0 or not r_pub.stdout.strip():
                    detail = (r_pub.stderr or r_pub.stdout or "").strip()[:200]
                    return False, i18n.t("token_keygen_failed", detail or i18n.t("err_unknown"))
                key_path.with_suffix(".pub").write_text(r_pub.stdout.strip() + "\n", encoding="utf-8")
            else:
                r = run_hidden(
                    [SSH_KEYGEN, "-t", "ed25519", "-f", str(key_path), "-N", "",
                     "-C", "opencodex-helper"],
                    input="n\n", capture_output=True, text=True, timeout=30,
                )
                if r.returncode != 0:
                    return False, i18n.t("token_keygen_failed", (r.stderr or r.stdout or "").strip()[:200])
        pub = key_path.with_suffix(".pub").read_text(encoding="utf-8").strip()
    except Exception as exc:
        _log(f"token keygen error: {exc}")
        return False, i18n.t("token_keygen_failed", str(exc)[:200])

    pw = ask_password(t)
    if not pw:
        return False, i18n.t("token_deploy_cancelled")
    _pw_cache[key] = pw
    ensure_plink_hostkey(t, pw)
    remote = ("mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && "
              "grep -qF -- {q} ~/.ssh/authorized_keys || echo {q} >> ~/.ssh/authorized_keys && "
              "chmod 600 ~/.ssh/authorized_keys").format(q=shlex.quote(pub))
    try:
        rd = run_hidden(plink_args(t, pw, remote), capture_output=True, text=True, timeout=25)
    except Exception as exc:
        _pw_cache.pop(key, None)
        _log(f"deploy pubkey error: {exc}")
        return False, i18n.t("token_deploy_failed", str(exc)[:200])
    if rd.returncode != 0:
        _pw_cache.pop(key, None)
        _log(f"deploy pubkey failed: {rd.stderr}")
        return False, i18n.t("token_deploy_failed", rd.stderr.strip()[:200])
    t["key"] = str(key_path)
    save_config()
    _token_status[key] = True
    return True, i18n.t("token_done", t["name"])

# ---------------- 菜单动作 ----------------
def make_toggle_action(t):
    def action(icon, item):
        key = target_key(t)
        t["enabled"] = not t.get("enabled", True)
        save_config()
        _log(f"toggle target {t['name']}: enabled={t['enabled']}")
        if t["enabled"]:
            threading.Thread(target=lambda: do_action(icon, lambda: start_target(t)), daemon=True).start()
        else:
            threading.Thread(target=lambda: do_action(icon, lambda: stop_target(t)), daemon=True).start()
        refresh_icon(icon)
    return action

def target_line(t):
    key = target_key(t)
    tok = _token_status.get(key)
    tok_sym = "🔑" if tok is True else ("🚫" if tok is False else "?")
    ok = _state.get(key, False)
    state_sym = "●" if ok else "○"
    return f"{'☑' if t.get('enabled', True) else '☐'} {t['name']}  {t['host']}  {state_sym} {tok_sym}"

def on_add_target(icon, item):
    def _run():
        d = ui_post(dialog_edit_target)   # 对话框含 tk.Tk() → 封送到 Tk 线程
        if d:
            CFG["targets"].append(d)
            save_config()
            _sync_tm_targets()
            _log(f"add target: {d['name']} {d['host']}")
            threading.Thread(target=lambda: scan_and_refresh(icon, [d]), daemon=True).start()
            try:
                icon.notify(i18n.t("notify_target_added", d["name"]), i18n.t("app_name"))
            except Exception:
                pass
    threading.Thread(target=_run, daemon=True).start()

def _apply_target_edit(t, updated, icon=None):
    """应用目标修改；连接参数变更或停用目标时停止旧隧道并同步清理状态。"""
    old_snapshot = dict(t)
    old_key = target_key(old_snapshot)
    old_priv_key = old_snapshot.get("key", "")
    t.update(updated)
    new_key = target_key(t)
    key_changed = new_key != old_key
    remote_port_changed = t.get("remote_port") != old_snapshot.get("remote_port")
    disabled_now = old_snapshot.get("enabled", True) and not t.get("enabled", True)
    if key_changed or remote_port_changed or disabled_now:
        kill_target_procs(old_snapshot)
    if key_changed:
        with _lock:
            _state.pop(old_key, None)
            _token_status.pop(old_key, None)
            _pw_cache.pop(old_key, None)
            _heal.pop(old_key, None)
    elif remote_port_changed or disabled_now:
        with _lock:
            _state[new_key] = False
    save_config()
    _sync_tm_targets()
    _log(f"edit target: {t['name']} {t['host']}")
    if icon is not None:
        if key_changed or t.get("key", "") != old_priv_key:
            threading.Thread(target=lambda: scan_and_refresh(icon, [t]), daemon=True).start()
        refresh_icon(icon)


def on_edit_target(icon, item):
    def _run():
        t = ui_post(lambda: pick_target(i18n.t("dlg_pick_edit")))
        if not t:
            return
        d = ui_post(lambda: dialog_edit_target(t))
        if d:
            _apply_target_edit(t, d, icon=icon)
    threading.Thread(target=_run, daemon=True).start()

def on_delete_target(icon, item):
    def _run():
        def _ask():
            t = pick_target(i18n.t("dlg_pick_delete"))
            if not t:
                return None
            root = _tk_root(i18n.t("dlg_delete_title"))
            ok = messagebox.askyesno(i18n.t("dlg_delete_title"), i18n.t("dlg_delete_confirm", t["name"], t["host"]), parent=root)
            root.destroy()
            return t if ok else None

        t = ui_post(_ask)    # 选目标 + 确认框都在 Tk 线程上跑（落地·入口骨架）
        if not t:
            return
        kill_target_procs(t)
        CFG["targets"] = [x for x in CFG["targets"] if x is not t]
        save_config()
        _sync_tm_targets()
        _log(f"delete target: {t['name']}")
        refresh_icon(icon)
    threading.Thread(target=_run, daemon=True).start()

def on_generate_token(icon, item):
    def _run():
        targets = CFG["targets"]
        # 优先无令牌且启用的目标
        cand = [t for t in targets if _token_status.get(target_key(t)) is False]
        pick = ui_post(lambda: cand[0] if len(cand) == 1
                       else pick_target(i18n.t("dlg_pick_token")))
        if not pick:
            return
        ok, msg = generate_token_for_target(pick)
        _log(f"generate token {pick['name']}: ok={ok} msg={msg}")
        try:
            icon.notify(msg, i18n.t("app_name"))
        except Exception:
            pass
        refresh_icon(icon)
    threading.Thread(target=_run, daemon=True).start()

def on_rescan_tokens(icon, item):
    def _run():
        scan_all_tokens()
        refresh_icon(icon)
        try:
            icon.notify(i18n.t("notify_token_scan_done"), i18n.t("app_name"))
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()

def scan_and_refresh(icon, targets):
    for t in targets:
        _token_status[target_key(t)] = scan_target_token(t)
    refresh_icon(icon)

def on_start_all(icon, item):
    def _run():
        for t in enabled_targets():
            if not _state.get(target_key(t)):
                do_action(icon, lambda: start_target(t))
        refresh_icon(icon)
    threading.Thread(target=_run, daemon=True).start()

def on_stop_all(icon, item):
    def _run():
        for t in enabled_targets():
            if _state.get(target_key(t)):
                do_action(icon, lambda: stop_target(t))
        refresh_icon(icon)
    threading.Thread(target=_run, daemon=True).start()

def on_toggle_autostart(icon, item):
    enabled = not autostart.is_autostart_enabled()
    autostart.set_autostart(enabled)
    _log(f"autostart -> {autostart.is_autostart_enabled()}")
    refresh_icon(icon)

def on_toggle_tunnels_on_start(icon, item):
    """☑服务就绪后启动隧道：boot 编排的开关化，默认 True=原行为。"""
    _set_auto_connect_from_ui(not bool(CFG.get("start_tunnels_with_service", True)))
    if icon is not None:
        refresh_icon(icon)

def on_toggle_language(icon, item):
    """中英切换：改语言 → 持久化 → 走统一签名重画。"""
    new_lang = "en" if i18n.current_lang() == "zh" else "zh"
    i18n.init(new_lang)
    CFG["language"] = new_lang
    if "TUNNEL_MANAGER" in globals():
        TUNNEL_MANAGER.set_lang(new_lang)
    save_config()
    _log(f"language switched: {new_lang}")
    try:
        icon.notify(i18n.t("notify_lang_switched"), i18n.t("app_name"))
    except Exception:
        pass
    refresh_icon(icon)

def on_open_dashboard(icon, item):
    _log(f"open dashboard: {CFG['dashboard_url']}")
    webbrowser.open(CFG["dashboard_url"])

def on_open_log(icon, item):
    # 日志目录初始化失败时模板闭包已被替换成无操作版：这里不再自己 mkdir/startfile，
    # 否则「打开日志目录」会在同样的权限问题上再崩一次。
    try:
        open_log_dir()
    except Exception as exc:
        _log(f"open log dir failed: {exc}")

_quit_lock = threading.Lock()
_quit_in_progress = False


def _decide_quit():
    """退出确认裁决，返回 `(proceed, stop_tunnels)`。

    三态严格区分：弹窗链路不可用时放行退出且不清理隧道；用户明确取消时不退出；
    用户确认后按勾选值决定是否终止本助手启动的自有隧道。
    """
    try:
        def _persist_quit_stop(value: bool) -> None:
            CFG["quit_stop_tunnels"] = bool(value)
            save_config()

        def _confirm():
            try:
                return tray_kit.confirm_quit_dialog(
                    i18n.t("app_name"), i18n.t("quit_checkbox"),
                    bool(CFG.get("quit_stop_tunnels", False)),
                    parent=_ui_root,
                    on_change=_persist_quit_stop,
                    body_text=i18n.t("quit_native_text"),
                    confirm_text=i18n.t("quit_confirm_yes"),
                    cancel_text=i18n.t("quit_confirm_no"))
            except Exception as exc:
                _log(f"quit dialog failed ({type(exc).__name__}: {exc}); "
                     f"falling back to native confirm")
            try:
                import tkinter as _tk
                from tkinter import messagebox as _mb
                if _ui_root is not None:
                    _go = bool(_mb.askyesno(i18n.t("app_name"), i18n.t("quit_native_text"), parent=_ui_root))
                else:
                    _root = _tk.Tk()
                    _root.withdraw()
                    _go = bool(_mb.askyesno(i18n.t("app_name"), i18n.t("quit_native_text")))
                    _root.destroy()
                return {"go": _go, "stop_service": bool(CFG.get("quit_stop_tunnels", False))}
            except Exception as exc2:
                _log(f"native confirm failed ({type(exc2).__name__}: {exc2})")
                return None

        choice = ui_post(_confirm)
    except Exception as exc:
        _log(f"quit confirm could not be marshalled ({type(exc).__name__}: {exc})")
        return True, False
    if choice is None:
        _log("quit confirm unavailable; quitting without stopping the service")
        return True, False
    if not choice.get("go"):
        _log("quit cancelled by user")
        return False, False
    return True, bool(choice.get("stop_service"))


def _perform_quit(icon, stop_tunnels):
    """执行退出收尾：按需停止自有隧道句柄、停监控循环与托盘、拉起待执行更新脚本。"""
    _show_stop.set()
    _monitor_stop.set()
    _monitor_wake.set()
    if stop_tunnels:
        for t in CFG["targets"]:
            kill_target_procs(t)
    else:
        _log("quit: tunnels keep running (checkbox not ticked); "
             "owned handles released with this process")
    if icon is not None:
        try:
            icon.stop()
        except Exception as exc:
            _log(f"quit: icon.stop failed: {exc}")
    if PENDING_UPDATE_CMD:
        if not update_helper.launch_pending_cmd(PENDING_UPDATE_CMD, log=_log):
            _log("quit: pending update script was NOT launched")


def _run_quit_flow(icon):
    global _quit_in_progress
    try:
        proceed, stop_tunnels = _decide_quit()
        if not proceed:
            return
        _perform_quit(icon, stop_tunnels)
    finally:
        with _quit_lock:
            _quit_in_progress = False


def on_quit(icon, item):
    """异步运行退出确认并防重入，避免阻塞 pystray 托盘回调线程。"""
    global _quit_in_progress
    with _quit_lock:
        if _quit_in_progress:
            _log("quit confirmation already in progress; ignoring re-entry")
            return None
        _quit_in_progress = True
    worker = threading.Thread(target=_run_quit_flow, args=(icon,), name="ocx-quit", daemon=True)
    worker.start()
    return worker

# ---------------- 托盘 / 菜单 ----------------
#签名重画 + 菜单占用探测。旧形态每处状态变更都无条件 icon.update_menu()，
# 而 pystray 的重建是 DestroyMenu + CreatePopupMenu：菜单正开着时重建 = 把它从用户
# 手底下抽走（鼠标滑着滑着突然失焦）。改成：状态提成签名 → 只有签名变了才重建 →
# 菜单开着时推迟，由 1.5s 补画拍补上。
# menu_is_open 探测器已随 tray_kit 2.3.0 下沉模板，此处不再内联。
_TRAY_ICON = None


def _menu_signature():
    """菜单上会「显示出来」的全部状态：只有它变了才值得重建（§状态唯一写入点）。

    **漏一项 = 那一项变了菜单不刷新**。逐项对照 build_menu()：
      · 隧道信息行 status_line() ← 每个目标的（key / 名字 / 地址 / 启用 / 连通 / 令牌）
      · opencodex 在线行与安全行 ← _ocx_state
      · 「下载并更新」的 enabled ← LATEST_VERSION
      · 自启的 checked ← 注册表
      · ☑随启动隧道的 checked ← CFG
      · 探测间隔子菜单的 checked ← CFG
      · 全部菜单文案 ← i18n.current_lang()
    目标的 name/host 也在签名里——改名或改地址同样要让菜单重画。
    """
    with _lock:
        tunnels = tuple(
            (target_key(t), t.get("name"), t.get("host"), bool(t.get("enabled", True)),
             bool(_state.get(target_key(t))), _token_status.get(target_key(t)))
            for t in CFG["targets"]
        )
        ocx_items = tuple(sorted(_ocx_state.items()))
    tm_part = (
        tunnel_ui.menu_signature_part(
            TUNNEL_MANAGER,
            auto_connect=bool(CFG.get("start_tunnels_with_service", True)),
            probe_interval=int(CFG.get("probe_interval_sec", 600)),
        )
        if "TUNNEL_MANAGER" in globals()
        else ()
    )
    return (
        i18n.current_lang(),
        tunnels,
        tm_part,
        ocx_items,
        LATEST_VERSION is not None,
        autostart.is_autostart_enabled(),
        bool(CFG.get("start_tunnels_with_service", True)),
        CFG.get("probe_interval_sec", 600),
    )


def rebuild_menu():
    """MenuSignature 的落地动作：真正重画图标与菜单句柄（只由签名变化驱动）。"""
    icon = _TRAY_ICON
    if icon is None:
        return
    with _lock:
        tunnels = global_connected_count() > 0
        ocx_ok = bool(_ocx_state.get("ok"))
    # 唯一写入点：服务健康 × 隧道连通 → 四态贴图。_menu_signature 已含 _ocx_state，
    # 服务健康变化本来就会触发本函数重跑——图标与菜单两行文案同源同拍。
    tray_icons.tray_icons.set_state(_tray_state_key(ocx_ok, tunnels))
    icon.menu = build_menu()
    icon.update_menu()


MENU_SIG = tray_kit.MenuSignature(rebuild_menu, menu_is_open=tray_kit.menu_is_open, log=_log)


def refresh_icon(icon):
    """状态变了就重画；菜单开着时自动推迟（由 menu_refresh_loop 的补画拍补上）。"""
    global _TRAY_ICON
    if icon is not None:
        _TRAY_ICON = icon
    MENU_SIG.update(_menu_signature())


def menu_refresh_loop():
    """1.5s 补画拍（tray_kit 三循环之②）：把「菜单开着时被推迟」的那次重画补上。"""
    while True:
        time.sleep(1.5)
        try:
            refresh_icon(_TRAY_ICON)
            MENU_SIG.flush_deferred()
        except Exception as exc:
            _log(f"menu refresh failed: {exc}")


# ---- 落地·入口骨架：常驻隐藏 Tk 根 + 25ms 队列泵 ----------------------------------
# 所有 Tk 窗口与回调统一在唯一 `ocx-ui` 线程运行；常驻隐藏 tk.Tk() 以 25ms `after`
# 排空队列，既保持 `ui_post(fn)` 同步返回值语义，又新增非阻塞 `ui_post_async(fn)` 供
# tunnel_ui 后台探测/连断回调使用，彻底消除弹窗内并发异步更新死锁。
ui_q = queue.Queue()
_UI_THREAD_NAME = "ocx-ui"
_ui_start_lock = threading.Lock()
_ui_thread = None
_ui_root = None
_ui_ready = threading.Event()
_ui_init_error = ""
_tunnel_mgr_win = {"win": None, "tab": None, "lang": None}


def ui_thread_loop():
    """唯一的 Tk 线程：常驻隐藏 tk.Tk() + 25ms after 队列泵（Tcl 不可用时退化为阻塞消费）。"""
    global _ui_root, _ui_init_error
    try:
        root = tk.Tk()
        root.withdraw()
        _ui_root = root
        _ui_init_error = ""
    except Exception as exc:  # noqa: BLE001 - 无桌面/缺 init.tcl 时退化为纯队列消费
        _ui_root = None
        _ui_init_error = f"{type(exc).__name__}: {exc}"
        _ui_ready.set()
        while True:
            ui_q.get()()
        return

    def _pump():
        while True:
            try:
                job = ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                job()
            except Exception as exc:  # noqa: BLE001 - 单次 UI 回调异常不得中断泵循环
                _log(f"ui pump job failed: {type(exc).__name__}: {exc}")
        try:
            root.after(25, _pump)
        except tk.TclError:
            pass

    _ui_ready.set()
    root.after(25, _pump)
    root.mainloop()


def _ensure_ui_thread():
    global _ui_thread
    with _ui_start_lock:
        if _ui_thread is None or not _ui_thread.is_alive():
            _ui_ready.clear()
            _ui_thread = threading.Thread(target=ui_thread_loop, name=_UI_THREAD_NAME,
                                          daemon=True)
            _ui_thread.start()
    _ui_ready.wait(timeout=10.0)


def ui_post_async(fn):
    """非阻塞投递 UI 工作到唯一 Tk 线程（供 tunnel_ui 后台回调使用，杜绝阻塞死锁）。"""
    _ensure_ui_thread()
    ui_q.put(fn)


def ui_post(fn):
    """把 UI 工作封送到唯一的 Tk 线程执行，阻塞取回结果（落地·入口骨架）。

    线程按需懒启动；已在 Tk 线程上时直接跑，避免自己投的活自己等。
    """
    if threading.current_thread().name == _UI_THREAD_NAME:
        return fn()
    _ensure_ui_thread()

    box, done = {}, threading.Event()

    def _job():
        try:
            box["result"] = fn()
        except BaseException as exc:    # 异常要原样回到调用方，不能吞成静默
            box["exc"] = exc
        finally:
            done.set()

    ui_q.put(_job)
    done.wait()
    if "exc" in box:
        raise box["exc"]
    return box.get("result")


def _notify_tray(msg):
    icon = _TRAY_ICON
    if icon is not None:
        try:
            icon.notify(str(msg), i18n.t("app_name"))
        except Exception:
            pass


def _sync_tm_state(t, online, error=""):
    if "TUNNEL_MANAGER" in globals():
        TUNNEL_MANAGER.sync_target_state(t, bool(online), error=error, emit=False)


def _sync_tm_targets():
    if "TUNNEL_MANAGER" in globals():
        TUNNEL_MANAGER.sync_targets(CFG["targets"])
        TUNNEL_MANAGER.seed_wanted(bool(CFG.get("start_tunnels_with_service", True)))


def _refresh_tunnel_mgr_status():
    tab = _tunnel_mgr_win.get("tab")
    win = _tunnel_mgr_win.get("win")
    if tab is None or win is None:
        return
    try:
        if win.winfo_exists():
            tab.refresh_status_only()
    except tk.TclError:
        pass


def _on_tunnel_manager_change(_summary):
    if _tunnel_mgr_win.get("tab") is not None:
        try:
            ui_post_async(_refresh_tunnel_mgr_status)
        except Exception:
            pass
    if _TRAY_ICON is not None:
        refresh_icon(_TRAY_ICON)


def _save_targets_from_ui(new_targets):
    """保存来自 tunnel_ui 的目标列表，停止已删除或停用目标的 OWNED 句柄并同步刷新。"""
    old_by_key = {target_key(t): dict(t) for t in CFG["targets"]}
    normalized = []
    for item in new_targets or []:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        entry.setdefault("name", entry.get("host", "?"))
        entry.setdefault("user", "")
        entry.setdefault("host", "")
        entry.setdefault("port", 22)
        entry.setdefault("key", "")
        entry.setdefault("remote_port", CFG.get("local_port", 10100))
        entry.setdefault("enabled", True)
        normalized.append(entry)
    new_by_key = {target_key(t): t for t in normalized}
    for old_k, old_t in old_by_key.items():
        new_t = new_by_key.get(old_k)
        removed = new_t is None
        rport_changed = (not removed) and new_t.get("remote_port") != old_t.get("remote_port")
        disabled_now = (not removed) and old_t.get("enabled", True) and not new_t.get("enabled", True)
        if removed or rport_changed or disabled_now:
            kill_target_procs(old_t)
        if removed:
            with _lock:
                _state.pop(old_k, None)
                _token_status.pop(old_k, None)
                _pw_cache.pop(old_k, None)
                _heal.pop(old_k, None)
        elif rport_changed or disabled_now:
            with _lock:
                _state[old_k] = False
    CFG["targets"] = normalized
    save_config()
    _sync_tm_targets()
    if "TUNNEL_MANAGER" in globals():
        TUNNEL_MANAGER.wake()
    if _TRAY_ICON is not None:
        refresh_icon(_TRAY_ICON)


def _set_auto_connect_from_ui(enabled):
    CFG["start_tunnels_with_service"] = bool(enabled)
    save_config()
    _log(f"start_tunnels_with_service -> {CFG['start_tunnels_with_service']}")
    if "TUNNEL_MANAGER" in globals():
        TUNNEL_MANAGER.seed_wanted(CFG["start_tunnels_with_service"])
        TUNNEL_MANAGER.wake()
    if _TRAY_ICON is not None:
        refresh_icon(_TRAY_ICON)


def _set_probe_interval_from_ui(seconds):
    CFG["probe_interval_sec"] = max(1, int(seconds))
    save_config()
    _monitor_wake.set()
    if _TRAY_ICON is not None:
        refresh_icon(_TRAY_ICON)


def _open_discover_hosts_dialog():
    """在唯一 Tk 线程弹出 OpenSSH 主机发现与一键导入弹窗。"""
    host = _ui_root
    if host is None:
        return
    default_rp = int(CFG.get("local_port", 10100) or 10100)
    TUNNEL_MANAGER.set_lang(i18n.current_lang())
    outcome = tunnel_ui.run_discover_hosts_dialog(
        host,
        tunnel_manager=TUNNEL_MANAGER,
        existing_targets=CFG["targets"],
        default_remote_port=default_rp,
        on_ui_post=ui_post_async,
        on_apply_icon=_apply_window_icon,
        lang=i18n.current_lang(),
    )
    if not outcome:
        return
    selected = outcome.get("imported") or []
    connect_now = bool(outcome.get("connect_now", True))
    merged, added = tunnel_ui.merge_discovered_targets(
        CFG["targets"],
        selected,
        default_remote_port=default_rp,
    )
    if not added:
        return
    _save_targets_from_ui(merged)
    tab = _tunnel_mgr_win.get("tab")
    win = _tunnel_mgr_win.get("win")
    if tab is not None and win is not None:
        try:
            if win.winfo_exists():
                tab.refresh()
        except tk.TclError:
            pass
    if connect_now:
        _notify_tray(i18n.t("notify_hosts_imported_connecting", len(added)))

        def _connect_added():
            for entry in added:
                _token_status[target_key(entry)] = scan_target_token(entry)
                ok, msg = start_target(entry)
                _log(f"discover connect {entry.get('name')}: ok={ok} ({msg})")
            _refresh_on_ui = lambda: _refresh_tunnel_mgr_status()
            ui_post_async(_refresh_on_ui)
            if _TRAY_ICON is not None:
                refresh_icon(_TRAY_ICON)

        threading.Thread(target=_connect_added, name="ocx-discover-connect", daemon=True).start()
    else:
        _notify_tray(i18n.t("notify_hosts_imported", len(added)))
        TUNNEL_MANAGER.wake()


def _open_tunnel_manager_window():
    """在唯一 Tk 线程打开单实例隧道目标管理窗（嵌入 tunnel_ui.TunnelTabFrame）。"""
    host = _ui_root
    if host is None:
        return
    cur_lang = i18n.current_lang()
    existing = _tunnel_mgr_win.get("win")
    if existing is not None:
        try:
            if existing.winfo_exists():
                if _tunnel_mgr_win.get("lang") == cur_lang:
                    existing.deiconify()
                    existing.lift()
                    existing.focus_force()
                    _refresh_tunnel_mgr_status()
                    return
                existing.destroy()
        except tk.TclError:
            pass
        _tunnel_mgr_win["win"] = None
        _tunnel_mgr_win["tab"] = None

    TUNNEL_MANAGER.set_lang(cur_lang)
    TUNNEL_MANAGER.sync_targets(CFG["targets"])
    win = tk.Toplevel(host)
    win.withdraw()
    win.title(f'{i18n.t("app_name")} · {i18n.t("dlg_manage_tunnels_title")}')
    win.geometry("820x560")
    win.minsize(720, 480)
    _apply_window_icon(win)

    tab = tunnel_ui.TunnelTabFrame(
        win,
        tunnel_manager=TUNNEL_MANAGER,
        get_targets=lambda: CFG["targets"],
        on_save_targets=_save_targets_from_ui,
        get_auto_connect=lambda: bool(CFG.get("start_tunnels_with_service", True)),
        on_set_auto_connect=_set_auto_connect_from_ui,
        get_probe_interval=lambda: int(CFG.get("probe_interval_sec", 600)),
        on_set_probe_interval=_set_probe_interval_from_ui,
        default_remote_port=int(CFG.get("local_port", 10100) or 10100),
        on_ui_post=ui_post_async,
        on_apply_icon=_apply_window_icon,
        lang=cur_lang,
        interval_choices=tuple(sec for sec, _key in PROBE_CHOICES),
        stop_adopted=False,
    )
    tab.pack(fill="both", expand=True)

    _tunnel_mgr_win["win"] = win
    _tunnel_mgr_win["tab"] = tab
    _tunnel_mgr_win["lang"] = cur_lang

    def _cleanup(event):
        if event.widget is not win:
            return
        if _tunnel_mgr_win.get("win") is win:
            _tunnel_mgr_win["win"] = None
            _tunnel_mgr_win["tab"] = None
            _tunnel_mgr_win["lang"] = None
        try:
            win._ocx_icon_ref = None
        except Exception:
            pass
        for attr, val in list(vars(tab).items()):
            if isinstance(val, (tk.Variable, tk.Image)) or callable(val):
                try:
                    setattr(tab, attr, None)
                except Exception:
                    pass

    win.bind("<Destroy>", _cleanup, add="+")
    win.update_idletasks()
    sx = max(0, (win.winfo_screenwidth() - win.winfo_width()) // 2)
    sy = max(0, (win.winfo_screenheight() - win.winfo_height()) // 3)
    win.geometry(f"+{sx}+{sy}")
    win.deiconify()
    win.lift()
    win.focus_force()


def notify_status_change(icon, name, ok):
    msg = i18n.t("tunnel_connected", name) if ok else i18n.t("tunnel_disconnected", name)
    try:
        icon.notify(msg, i18n.t("app_name"))
    except Exception:
        pass

def _monitor_step(icon, first, *, auto_heal=True):
    """执行一轮启用目标健康探测与自愈状态收敛。"""
    for t in enabled_targets():
        key = target_key(t)
        with _lock:
            prev = _state.get(key, False)
        ok = probe_target(t)
        h = _heal.get(key)
        if ok:
            if h:
                h["streak"] = 0
                h["backoff"] = tunnel_kit.DEFAULTS["backoff_start_s"]
        elif auto_heal:
            if ensure_target_healed(t):
                ok = True
        with _lock:
            _state[key] = ok
        _sync_tm_state(t, ok)
        if not first and ok != prev:
            notify_status_change(icon, t["name"], ok)
    refresh_icon(icon)


_monitor_wake = threading.Event()
_monitor_stop = threading.Event()


def monitor_loop(icon):
    """可唤醒监控循环（先探后等）：修改刷新间隔或导入目标后经 _monitor_wake 立即生效。"""
    first = True
    while not _monitor_stop.is_set():
        _monitor_step(icon, first)
        first = False
        interval = max(1, int(CFG.get("probe_interval_sec", 600)))
        woke = _monitor_wake.wait(timeout=interval)
        if _monitor_stop.is_set():
            break
        if woke:
            _monitor_wake.clear()


TUNNEL_MANAGER = OcxTunnelManager(
    local_port_getter=lambda: int(CFG.get("local_port", 10100) or 10100),
    remote_probe_fn=lambda t, _lp: bool(probe_target(t)),
    state_getter=lambda t: bool(_state.get(target_key(t), False)),
    token_status_getter=lambda t: _token_status.get(target_key(t)),
    connect_fn=lambda t: start_target(t),
    disconnect_fn=lambda t: stop_target(t),
    probe_once_fn=lambda auto_heal: _monitor_step(_TRAY_ICON, first=False, auto_heal=auto_heal),
    rescan_tokens_fn=lambda: scan_all_tokens(),
    wake_fn=lambda: _monitor_wake.set(),
    on_change=_on_tunnel_manager_change,
    lang=i18n.current_lang(),
    log=_log,
)
TUNNEL_MANAGER.sync_targets(CFG["targets"])
TUNNEL_MANAGER.seed_wanted(bool(CFG.get("start_tunnels_with_service", True)))

def save_config_set_probe(icon, item, seconds):
    CFG["probe_interval_sec"] = seconds
    save_config()
    _monitor_wake.set()
    refresh_icon(icon)
    try:
        icon.notify(i18n.t("notify_interval_set", seconds), i18n.t("app_name"))
    except Exception:
        pass

PROBE_CHOICES = [(20, "probe_20s"), (60, "probe_1m"), (300, "probe_5m"), (600, "probe_10m"),
                 (1800, "probe_30m"), (3600, "probe_1h")]

def build_probe_menu():
    return pystray.Menu(*[
        pystray.MenuItem(i18n.t(key), functools.partial(save_config_set_probe, seconds=sec),
                         checked=lambda item, s=sec: CFG.get("probe_interval_sec", 600) == s)
        for sec, key in PROBE_CHOICES
    ])

def build_targets_menu():
    lang = i18n.current_lang()
    TUNNEL_MANAGER.set_lang(lang)
    TUNNEL_MANAGER.sync_targets_quiet(CFG["targets"])
    items = tunnel_ui.build_tunnel_menu_items(
        pystray_mod=pystray,
        tunnel_manager=TUNNEL_MANAGER,
        get_targets=lambda: CFG["targets"],
        get_auto_connect=lambda: bool(CFG.get("start_tunnels_with_service", True)),
        on_toggle_auto_connect=_set_auto_connect_from_ui,
        get_probe_interval=None,
        on_set_probe_interval=None,
        on_discover_hosts=lambda: ui_post_async(_open_discover_hosts_dialog),
        on_open_settings=lambda: ui_post_async(_open_tunnel_manager_window),
        on_notify=_notify_tray,
        lang=lang,
        stop_adopted=False,
    )
    items.append(pystray.Menu.SEPARATOR)
    items.append(pystray.MenuItem(i18n.t("menu_gen_token"), on_generate_token))
    return pystray.Menu(*items)

def status_line():
    n = global_connected_count()
    e = enabled_count()
    return i18n.t("status_tunnels_connected", n, e) if n else i18n.t("status_tunnels_down")

# 更新状态由**工具自持**，不读模板模块的可变全局（模板包曾 import * 拷死 PENDING_CMD
# → apply.cmd 永不拉起；UPDATE_READY 曾恒 None → "下载并更新"恒灰）。稳定契约是返回值：
# check_update() -> {"newer", "latest", ...}；download_and_prepare() -> 脚本路径。
LATEST_VERSION = None
PENDING_UPDATE_CMD = None


def _show_update_check_dialog(title, message, kind="info"):
    """将检查更新的可见提示封送到唯一 Tk UI 线程；Tk 不可用或异常时重新抛出以回落原生 MessageBoxW。"""
    def _popup():
        if _ui_root is None:
            raise RuntimeError("tk ui root unavailable")
        from tkinter import messagebox as _mb
        if kind in ("error", "warning"):
            _mb.showwarning(title, message, parent=_ui_root)
        else:
            _mb.showinfo(title, message, parent=_ui_root)

    try:
        ui_post(_popup)
    except Exception as exc:
        _log(f"update check dialog failed: {exc}")
        raise


def check_update_menu(_icon=None, _item=None):
    """统一消息模式（模板 update_ui 1.3.0）：单飞防重入、快速直查、限频/勿扰分级可见兜底。"""
    lang = i18n.current_lang()

    def notify_message(message):
        _log("notify: " + str(message))
        try:
            if _icon is not None:
                _icon.notify(message, i18n.t("app_name"))
                return True
        except Exception as exc:
            _log(f"notify failed: {exc}")
        return False

    def check():
        global LATEST_VERSION
        result = update_helper.check_update(VERSION, force=True, lang=lang, log=_log)
        if result.get("newer"):
            LATEST_VERSION = result["latest"]
        elif not result.get("error"):
            LATEST_VERSION = None
        return result

    def after(_result):
        if _icon is not None:
            refresh_icon(_icon)

    update_ui.run_check_flow(
        check, notify_message, VERSION, lang=lang,
        log=_log, app_name=i18n.t("app_name"),
        on_result=after, on_dialog=_show_update_check_dialog,
    )

def _ask_update_choice(download):
    """统一更新弹窗（模板 update_ui）；单独成函数供测试替换，避免真实窗口。"""
    return ui_post(lambda: update_ui.run_download_dialog(
        download, lang=i18n.current_lang(), app_name=i18n.t("app_name"), parent=_ui_root, log=_log,
        icon=_resource_path("resources/icons/default/48.png")))


def apply_pending_update_and_quit():
    """用户点「立即更新」：已在弹窗里明确同意退出，直接走退出收尾（不再二次确认）。"""
    if not PENDING_UPDATE_CMD:
        return
    _perform_quit(_TRAY_ICON, stop_tunnels=False)


def download_update_menu(_icon=None, _item=None):
    latest = LATEST_VERSION
    if not latest or not getattr(sys, "frozen", False):
        return

    def worker():
        global PENDING_UPDATE_CMD

        def download(progress):
            global PENDING_UPDATE_CMD
            path = update_helper.download_and_prepare(
                latest, APP_DIR, UPDATE_DIR, log=_log, progress=progress)
            PENDING_UPDATE_CMD = path
            return path

        try:
            decision = _ask_update_choice(download)
        except Exception as exc:  # noqa: BLE001
            _log(f"update dialog failed: {exc}")
            try:
                _icon.notify(i18n.t("notify_update_download_failed", exc), i18n.t("app_name"))
            except Exception:
                pass
            return
        if decision == "apply":
            if not PENDING_UPDATE_CMD:
                _log("update: apply requested but no pending script exists")
                return
            _log("update: user chose apply; quitting to replace files")
            apply_pending_update_and_quit()
            return
        if decision == "later":
            _log("update: user chose later; applies on next quit")
        if _icon is not None:
            refresh_icon(_icon)
    threading.Thread(target=worker, daemon=True).start()


def build_menu():
    """家族标准八段式：信息 → 更新 → 默认入口 → 服务控制 → 业务 → 打开 → 偏好 → 退出。

    按用户蓝本（旧版 reme 菜单截图）对齐 ssh 目标组形态：目标子菜单、启动/停止
    全部、☑服务就绪后启动隧道**同组紧贴**（蓝本第 5 段）；ocx 本体启停归位服务控制
    段（蓝本第 4 段启停组位），不再拆成两段。
    """
    return pystray.Menu(
        # ① 信息区（只读；此前 ocx 状态行错位在菜单中部，本次归位到顶上）
        pystray.MenuItem(lambda item: f'{i18n.t("app_name")} v{VERSION}', None, enabled=False),
        pystray.MenuItem(lambda item: status_line(), None, enabled=False),
        pystray.MenuItem(lambda item: ocx_status_line(), None, enabled=False),
        pystray.MenuItem(lambda item: ocx_safety_line(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        # ② 更新区
        pystray.MenuItem(i18n.t("menu_check_update"), check_update_menu),
        pystray.MenuItem(i18n.t("menu_update_now"), download_update_menu,
                         enabled=lambda item: LATEST_VERSION is not None and getattr(sys, "frozen", False)),
        pystray.Menu.SEPARATOR,
        # ③ 默认入口（双击托盘）
        pystray.MenuItem(i18n.t("menu_open_dashboard"), on_open_dashboard, default=True),
        pystray.Menu.SEPARATOR,
        # ④ 服务控制（opencodex 本体；蓝本启停组位）
        pystray.MenuItem(i18n.t("menu_ocx_start"), on_ocx_start),
        pystray.MenuItem(i18n.t("menu_ocx_stop"), on_ocx_stop),
        pystray.MenuItem(i18n.t("menu_ocx_restart"), on_ocx_restart),
        pystray.Menu.SEPARATOR,
        # ⑤ ssh 目标子菜单（统一接入 tunnel_ui：主机发现、管理窗、批连断与密码推公钥扩展）
        pystray.MenuItem(i18n.t("menu_targets"), build_targets_menu()),
        pystray.Menu.SEPARATOR,
        # ⑥ 打开区
        pystray.MenuItem(i18n.t("menu_open_ocx_dir"), on_open_ocx_dir),
        pystray.MenuItem(i18n.t("menu_open_logs"), on_open_log),
        pystray.Menu.SEPARATOR,
        # ⑦ 偏好区
        pystray.MenuItem(i18n.t("menu_autostart"), on_toggle_autostart,
                         checked=lambda item: autostart.is_autostart_enabled()),
        pystray.MenuItem(i18n.t("menu_refresh_interval"), build_probe_menu()),
        pystray.MenuItem(i18n.t("menu_language"), on_toggle_language),
        pystray.Menu.SEPARATOR,
        # ⑧ 退出（恒最后）
        pystray.MenuItem(i18n.t("menu_quit"), on_quit),
    )

# ---------------- 开机自启 / ocx ----------------
# 自启三件套（含稳定位指向与启动自愈）全部来自模板件 template/autostart。
# 注册表键名 = appconfig.APP_NAME（"opencodex-helper"，与历史键一致，换名=断链）。

def opencodex_home_dir():
    override = str(CFG.get("opencodex_home", "") or "").strip()
    if override:
        return str(Path(override).expanduser())
    env = os.environ.get("OPENCODEX_HOME", "").strip()
    if env:
        return str(Path(env).expanduser())
    return str(Path.home() / ".opencodex")

def ocx_cmd_path():
    """按优先级解析 ocx 命令：config 覆盖 -> 当前 npm prefix -> H:/Tools/npm -> 旧 APPDATA npm -> PATH。"""
    override = str(CFG.get("ocx_cmd", "") or "").strip()
    if override:
        p = Path(override).expanduser()
        if p.exists():
            return str(p)
    cands = []
    npm_prefix = os.environ.get("NPM_CONFIG_PREFIX", "").strip()
    if npm_prefix:
        cands.append(Path(npm_prefix) / "ocx.cmd")
    cands.append(Path(r"H:\Tools\npm") / "ocx.cmd")
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        cands.append(Path(appdata) / "npm" / "ocx.cmd")
    for c in cands:
        if c.exists():
            return str(c)
    found = shutil.which("ocx.cmd") or shutil.which("ocx")
    return found or "ocx"

def run_ocx(args, timeout):
    """执行 ocx 子命令；记录命令、返回码与输出尾部，失败/超时返回 None。"""
    cmd = ocx_cmd_path()
    full = [os.environ.get("COMSPEC", "cmd.exe"), "/c", cmd] + list(args)
    joined = " ".join(args)
    _log(f"ocx run: {cmd} {joined}")
    try:
        r = subprocess.run(full, capture_output=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=CREATE_NO_WINDOW, cwd=HOME_DIR)
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        _log(f"ocx timeout: {joined} after {timeout}s out={str(out)[-300:]!r}")
        return None
    except Exception as e:
        _log(f"ocx run error: {joined}: {e}")
        return None
    _log(f"ocx result: {joined} rc={r.returncode} out={r.stdout.strip()[-300:]!r} err={r.stderr.strip()[-300:]!r}")
    return r

OCX_HEALTH_TIMEOUT = 6
OCX_OFFLINE_CONFIRM = 3


def ocx_health(timeout=OCX_HEALTH_TIMEOUT):
    """探测本机 opencodex：/healthz + /api/startup-health（稳态默认超时 6 秒）。"""
    base = str(CFG.get("dashboard_url", "http://127.0.0.1:10100")).rstrip("/")
    try:
        with urllib.request.urlopen(base + "/healthz", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        ok = bool(data and data.get("status") == "ok" and data.get("service") == "opencodex")
        port = data.get("port") if isinstance(data, dict) else None
        safety = None
        if ok:
            try:
                with urllib.request.urlopen(base + "/api/startup-health", timeout=timeout) as resp2:
                    sd = json.loads(resp2.read().decode("utf-8", "replace"))
                safety = sd.get("status") if isinstance(sd, dict) else None
            except Exception:
                safety = None
        return {"ok": ok, "port": port, "safety": safety}
    except Exception:
        return {"ok": False, "port": None, "safety": None}

_ocx_state = {"ok": False, "port": None, "safety": None}
_ocx_fail_streak = 0

def refresh_ocx_state(icon):
    """刷新本机 opencodex 服务状态：原在线态连续失败 3 次才切离线，单次成功即清零计数。"""
    global _ocx_fail_streak
    h = ocx_health()
    with _lock:
        if h["ok"]:
            _ocx_fail_streak = 0
            effective = h
        elif _ocx_state.get("ok"):
            _ocx_fail_streak += 1
            if _ocx_fail_streak < OCX_OFFLINE_CONFIRM:
                _log(f"ocx health transient miss ({_ocx_fail_streak}/{OCX_OFFLINE_CONFIRM}); keeping online")
                return dict(_ocx_state)
            _ocx_fail_streak = 0
            effective = h
        else:
            _ocx_fail_streak = 0
            effective = h
        changed = effective != _ocx_state
        _ocx_state.update(effective)
        snapshot = dict(_ocx_state)
    if changed:
        _log(f"ocx health: ok={snapshot['ok']} port={snapshot['port']} safety={snapshot['safety']}")
        refresh_icon(icon)
    return snapshot

def ocx_status_line():
    with _lock:
        ok = _ocx_state.get("ok")
        port = _ocx_state.get("port")
    if ok:
        return i18n.t("ocx_status_online", port or "?")
    return i18n.t("ocx_status_offline")

def ocx_safety_line():
    with _lock:
        s = _ocx_state.get("safety")
    if s == "at-risk":
        return i18n.t("safety_at_risk")
    if s == "protected":
        return i18n.t("safety_protected")
    if s:
        return i18n.t("safety_native")
    return i18n.t("safety_unavailable")

def ocx_start_service():
    global _ocx_fail_streak
    _log("ocx action: start requested")
    r = run_ocx(["start"], 90)
    h = ocx_health()
    with _lock:
        _ocx_fail_streak = 0
        _ocx_state.update(h)
    if r is not None and r.returncode == 0 and h["ok"]:
        return True, i18n.t("ocx_started", h["port"])
    detail = ""
    if r is not None:
        detail = (r.stderr.strip() or r.stdout.strip())[-200:]
    return False, i18n.t("ocx_start_failed", detail or i18n.t("err_unknown"))

def ocx_stop_service():
    global _ocx_fail_streak
    _log("ocx action: stop requested")
    r = run_ocx(["stop"], 60)
    h = ocx_health()
    with _lock:
        _ocx_fail_streak = 0
        _ocx_state.update(h)
    if r is not None and r.returncode == 0 and not h["ok"]:
        return True, i18n.t("ocx_stopped")
    detail = ""
    if r is not None:
        detail = (r.stderr.strip() or r.stdout.strip())[-200:]
    return False, i18n.t("ocx_stop_failed", detail or i18n.t("err_unknown"))

def ocx_restart_service():
    global _ocx_fail_streak
    _log("ocx action: restart requested")
    r = run_ocx(["restart"], 180)
    h = ocx_health()
    with _lock:
        _ocx_fail_streak = 0
        _ocx_state.update(h)
    if r is not None and r.returncode == 0 and h["ok"]:
        return True, i18n.t("ocx_restarted", h["port"])
    detail = ""
    if r is not None:
        detail = (r.stderr.strip() or r.stdout.strip())[-200:]
    return False, i18n.t("ocx_restart_failed", detail or i18n.t("err_unknown"))

def on_ocx_start(icon, item):
    threading.Thread(target=lambda: do_action(icon, ocx_start_service), daemon=True).start()

def on_ocx_stop(icon, item):
    threading.Thread(target=lambda: do_action(icon, ocx_stop_service), daemon=True).start()

def on_ocx_restart(icon, item):
    threading.Thread(target=lambda: do_action(icon, ocx_restart_service), daemon=True).start()

def on_open_ocx_dir(icon, item):
    d = opencodex_home_dir()
    _log(f"open opencodex dir: {d}")
    if os.path.isdir(d):
        os.startfile(d)  # noqa
    else:
        try:
            icon.notify(i18n.t("notify_ocx_dir_missing", d), i18n.t("app_name"))
        except Exception:
            pass

def do_action(icon, fn):
    ok, msg = fn()
    _log(f"action result: ok={ok} msg={msg}")
    try:
        icon.notify(msg, i18n.t("app_name"))
    except Exception:
        pass
    refresh_icon(icon)

def ocx_monitor_loop(icon):
    while True:
        time.sleep(5)
        try:
            refresh_ocx_state(icon)
        except Exception:
            pass

# ---------------- 启动兜底：重复启动移交（复用模板 tray_kit）/ 托盘失败可读化 ----------------
make_show_request_path = tray_kit.make_show_request_path
SHOW_REQUEST_PATH = tray_kit.make_show_request_path(USER_DATA_DIR)
_show_stop = threading.Event()


def _notify_already_running():
    _log("show requested by a duplicate launch; notifying")
    icon = _TRAY_ICON
    if icon is not None:
        try:
            icon.notify(i18n.t("notify_already_running"), i18n.t("app_name"))
        except Exception as exc:
            _log(f"already-running notify failed: {exc}")


def request_show_notification():
    """重复启动时经 tray_kit 写入 show.request 请常驻实例提示，失败仅记日志。"""
    ok = tray_kit.request_show_existing(
        SHOW_REQUEST_PATH.parent,
        payload=f"{os.getpid()}\n",
        log=_log,
    )
    if ok:
        _log("show.request written; resident instance will notify")
    return ok


def clear_stale_show_request():
    """主实例持有单实例锁后经 tray_kit 清理陈旧 show.request。"""
    return tray_kit.clear_stale_show_request(SHOW_REQUEST_PATH.parent, log=_log)


def consume_show_request():
    """经 tray_kit 消费一次 show.request：删文件并让常驻实例弹托盘提示。"""
    return tray_kit.consume_show_request(SHOW_REQUEST_PATH, _notify_already_running, log=_log)


def show_watch_loop(stop_event=None, beat=1.0):
    """经 tray_kit 按节拍轮询消费重复启动移交请求。"""
    ev = stop_event if stop_event is not None else _show_stop
    tray_kit.show_watch_loop(ev, SHOW_REQUEST_PATH, _notify_already_running, log=_log, beat=beat)


def _message_box(text, title=None):
    """MessageBoxW 兜底；任何失败都静默（没有桌面/没有 user32 时不能反过来崩）。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title or i18n.t("app_name"), 0x10)
        return True
    except Exception:
        return False


def _write_startup_failure_log(text):
    """写崩溃日志：``<LOG_DIR>\\crash\\startup-<时间戳>-<随机>.log``（一件一文件，保留 10 份）。

    走模板标准件 temp_kit：首选 ``<LOG_DIR>\\crash\\``；**首选不可写时**兜底到
    ``%TEMP%\\<APP_ID>\\crash\\``（工具目录下，**不是** ``%TEMP%`` 根），并**打印警告**。
    兜底目录**显式排除在 sweep 之外**（证据不能删）。写失败绝不拦住退出。
    """
    try:
        return temp_kit.write_crash_log("startup", text, directory=LOG_DIR / "crash")
    except Exception:  # noqa: BLE001
        return None


def _tray_failure_text(exc, detail):
    """托盘创建失败 → 用户能照着做的提示（含 traceback 尾部供维护者定位）。"""
    lines = [
        i18n.t("tray_failed_headline"),
        "",
        i18n.t("tray_failed_reason"),
        i18n.t("tray_failed_hint_explorer"),
        i18n.t("tray_failed_hint_restart"),
    ]
    if LOG_INIT_ERROR is not None:
        lines.extend(["", i18n.t("log_dir_unwritable_note")])
    lines.extend(["", i18n.t("failure_detail_hint"), str(detail)[-1500:]])
    return "\n".join(lines)


def _startup_failure_text(exc, detail):
    """其它启动期异常 → 可读提示（同样是可复制给维护者的形态）。"""
    lines = [i18n.t("startup_failed_headline", str(exc))]
    if LOG_INIT_ERROR is not None:
        lines.extend(["", i18n.t("log_dir_unwritable_note")])
    lines.extend(["", i18n.t("failure_detail_hint"), str(detail)[-1500:]])
    return "\n".join(lines)


def _show_startup_failure(text):
    """启动失败的可读提示：尽力写崩溃日志 + stderr + MessageBoxW；本身绝不能抛。"""
    try:
        written = _write_startup_failure_log(text)
        if written is not None:
            _log(f"startup failure log written: {written}")
    except Exception:
        pass
    try:
        print(text, file=sys.stderr, flush=True)
    except Exception:
        pass
    # 无头入口（构建/CI/诊断）不弹窗：那里没有用户可看，弹窗只会把流水线挂住。
    if {"--smoke", "--lang-audit"}.intersection(sys.argv):
        return
    try:
        _message_box(text, i18n.t("startup_failure_title"))
    except Exception:
        pass


def run_tray(icon, setup=None):
    """进托盘消息循环；托盘创建失败时转成可读提示 + 退出码 2。

    典型失败：受限终端/沙箱/远程会话里 `ChangeWindowMessageFilterEx` 拒绝访问
    （PermissionError/OSError WinError 5），或桌面外壳不可用。1.2.4 及以前该异常一路
    冒到 `__main__`，用户看到的是 PyInstaller 的英文 traceback；这里改为 MessageBoxW
    的可读说明 + best-effort 崩溃日志 + 退出码 2（与 reme-helper 1.2.9 同款语义）。
    """
    try:
        icon.run(setup=setup)
    except Exception as exc:  # noqa: BLE001 - 托盘失败必须可读，不能让 traceback 冒到用户面前
        detail = traceback.format_exc()
        try:
            _log("tray startup failed:\n" + detail)
        except Exception:
            pass
        _show_startup_failure(_tray_failure_text(exc, detail))
        return 2
    return 0


def main_entry():
    """`__main__` 的唯一入口：启动期未捕获异常 → 可读提示 + 退出码 2，不甩 traceback。"""
    try:
        return main()
    except Exception as exc:  # noqa: BLE001 - 启动失败必须给用户可读原因
        detail = traceback.format_exc()
        try:
            _log("fatal application error:\n" + detail)
        except Exception:
            pass
        _show_startup_failure(_startup_failure_text(exc, detail))
        return 2

# ---------------- main ----------------
# 单实例：命名互斥体（tray_kit；名字不含版本号，跨版本互拦）


def smoke():
    """冻结冒烟（工程·smoke不绕行 旁路）：**不抢互斥体、不写注册表、不启动托盘**。

    必须在 main() 的 acquire_single_instance 之前调用——用户常驻实例在跑时冒烟拿不到
    互斥体，会走重复启动分支；1.2.5 起那条分支是静默移交（写 show.request，不再弹
    模态框、也不会挂死构建），但冒烟本身仍是**只读检查**，不该去扰动常驻实例。
    """
    # D3.1 / 判据·smoke不绕 守卫覆盖探针：名字合法性（不占锁、不弹窗），须与运行期守卫同名。
    if not tray_kit.mutex_name_is_valid(APP_ID):
        print("FAIL mutex name is illegal for %s" % APP_ID)
        return 1
    print(f"mutex name ok: {APP_ID}")
    print(f"version: {VERSION}")
    print(f"app: {APP_NAME}")
    print(f"config: {CONFIG_PATH}")
    print(f"config exists: {CONFIG_PATH.exists()}")
    # 日志 fail-open 探针：初始化失败时这里必须显示 FAILED 而不是崩掉（本行也是
    # test_log_failopen 之外的第二条机械证据：冻结 smoke 里日志状态可读）。
    print(f"log dir: {LOG_DIR}")
    print("log init: " + ("ok" if LOG_INIT_ERROR is None else f"FAILED: {LOG_INIT_ERROR}"))
    print(f"targets: {len(CFG['targets'])}")
    for t in CFG["targets"]:
        print(f"  - {t['name']}  {conn_str(t)}  port={t.get('port',22)}  remote_port={t.get('remote_port')}  enabled={t.get('enabled',True)}")
    print(f"plink: {PLINK_PATH} exists={PLINK_PATH.exists()}")
    print(f"ssh-keygen: exists={Path(SSH_KEYGEN).exists()}")
    print(f"autostart: {autostart.is_autostart_enabled()}")
    print(f"ocx cmd: {ocx_cmd_path()} exists={Path(ocx_cmd_path()).exists()}")
    print(f"opencodex home: {opencodex_home_dir()}")
    h = ocx_health()
    print(f"ocx health: ok={h['ok']} port={h['port']} safety={h['safety']}")
    # tray 资产自检（决策 6）：打印状态键，并逐态按 16 档真实加载一次——让「四态资产
    # 随冻结包」在 smoke 里可机械证明，不靠人去看 _internal 目录。
    from template.icons.icons import state_keys
    icon_dirs = tray_icons.tray_icons.init()
    keys = state_keys()
    print(f"tray icon dirs: {[str(d) for d in icon_dirs]}")
    print(f"tray states: {keys}")
    bad = [k for k in keys if not any((Path(d) / k / "16.png").is_file() for d in icon_dirs)]
    for k in keys:
        img = tray_icons.tray_icons.get(k, 16)
        if img.size != (16, 16):
            bad.append(k)
    if bad:
        print("FAIL tray states: " + ", ".join(sorted(set(bad))))
        return 1
    print(f"tray frames: {len(keys)} states x 16px OK")
    print("SMOKE OK")
    return 0


def main():
    global _TRAY_ICON, _ocx_fail_streak
    if not tray_kit.acquire_single_instance("opencodex-helper", log=_log):
        _log("another instance is already running; requesting it to notify")
        request_show_notification()
        return 0
    clear_stale_show_request()
    _show_stop.clear()
    _monitor_stop.clear()
    _monitor_wake.clear()
    _log(f"startup {APP_NAME} v{VERSION} (pid {os.getpid()})")
    _log("data root: %s" % USER_DATA_DIR)
    _log("config   : %s" % CONFIG_PATH)
    paths.hold_exe_delete_guard(log=_log)

    autostart.migrate_autostart(log=_log)
    temp_swept = temp_kit.sweep(log=_log)
    if temp_swept:
        _log(f"temp housekeeping: swept {temp_swept} stale temp dir(s)")
    swept = update_helper.sweep_stale_update_dirs(extra_dirs=[UPDATE_DIR])
    if swept:
        _log(f"update housekeeping: swept {swept} stale update dir(s)")
    failed_note = update_helper.pop_failed_update_note(UPDATE_DIR, log=_log)

    _token_scan_done.clear()

    def _boot_scan_tokens():
        try:
            scan_all_tokens()
        finally:
            _token_scan_done.set()

    threading.Thread(target=_boot_scan_tokens, daemon=True).start()
    threading.Thread(target=initial_probe_all, daemon=True).start()

    def _boot_orchestrate():
        def _start_tunnels():
            if not _token_scan_done.wait(timeout=15.0):
                _log("boot tunnel: token scan timed out after 15s; continuing with known status")
            for t in enabled_targets():
                try:
                    ok, msg = start_target(t)
                    _log(f"boot tunnel {t['name']}: ok={ok} ({msg})")
                except Exception as exc:  # noqa: BLE001 - 单目标失败不拦其余
                    _log(f"boot tunnel {t['name']} failed: {exc}")
        def _launch_ocx():
            r = run_ocx(["start"], 90)
            return r
        ocx_service = service_link.ServiceLink(
            probe=lambda: ocx_health()["ok"],
            launch=_launch_ocx,
            terminate=lambda h: run_ocx(["stop"], 60),
            log=_log)
        if CFG.get("start_tunnels_with_service", True):
            ocx_service.on_ready(_start_tunnels)
        ok, msg = ocx_service.ensure_running(timeout=90.0)
        _log(f"boot orchestration: service {msg}")
    threading.Thread(target=_boot_orchestrate, name="ocx-boot", daemon=True).start()

    def startup_update_check():
        global LATEST_VERSION
        time.sleep(8)
        result = update_helper.check_update(VERSION, force=False, lang=i18n.current_lang(), log=_log)
        if result.get("newer"):
            LATEST_VERSION = result["latest"]
            try:
                icon.notify(i18n.t("notify_update_available_menu", result["latest"], VERSION), i18n.t("app_name"))
            except Exception:
                pass

    threading.Thread(target=startup_update_check, name="ocx-update-check", daemon=True).start()
    init_h = ocx_health()
    with _lock:
        _ocx_fail_streak = 0
        _ocx_state.update(init_h)
        init_ok = bool(_ocx_state.get("ok"))
        init_port = _ocx_state.get("port")
        init_safety = _ocx_state.get("safety")
        init_tunnels = global_connected_count() > 0
    _log(f"ocx initial health: ok={init_ok} port={init_port} safety={init_safety}")
    tray_icons.tray_icons.init()
    initial_state = _tray_state_key(init_ok, init_tunnels)
    icon = pystray.Icon("opencodex-helper", icon=tray_icons.tray_icons.get(initial_state),
                        title=f'{i18n.t("app_name")} v{VERSION}', menu=build_menu())
    tray_icons.tray_icons.bind(icon, initial_state)
    _TRAY_ICON = icon
    threading.Thread(target=monitor_loop, args=(icon,), daemon=True).start()
    threading.Thread(target=ocx_monitor_loop, args=(icon,), daemon=True).start()
    threading.Thread(target=menu_refresh_loop, name="ocx-menu-refresh", daemon=True).start()
    threading.Thread(target=show_watch_loop, args=(_show_stop,), name="ocx-show-watch", daemon=True).start()

    def _setup_tray(_icon):
        # 传入自定义 setup 后，pystray 不会再自动设置 visible=True。
        # 必须显式显示图标，否则进程会常驻但托盘中看不到入口。
        _icon.visible = True
        # 上次更新失败的通知：早退、无托盘时不提示，只有真起来了才说（见 main() 里的注释）。
        if failed_note:
            try:
                _icon.notify(i18n.t("notify_update_failed_prev"), i18n.t("app_name"))
            except Exception:
                pass

    # 托盘创建失败（受限终端/沙箱/远程会话）由 run_tray 转成可读提示 + 退出码 2，
    # 不再把 PyInstaller 的英文 traceback 甩给用户（1.2.4 用户实测缺陷）。
    return run_tray(icon, _setup_tray)

def lang_audit():
    """--lang-audit／中英双语 i18n 自检：静态扫描本文件里未进 zh 词表的中文串。

    只查字面量（docstring 除外），命中即列出行号；退出码非 0 = 有遗漏。
    数据/标识符本就不该进词表，故只在 src/main.py 上跑。
    """
    import ast
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    source_path = Path(__file__)
    if not source_path.is_file():
        print(f"lang-audit: source not available in frozen build ({source_path.name})")
        print(f"lang-audit: loaded tables zh={len(i18n.TABLES['zh'])} en={len(i18n.TABLES['en'])}")
        return 0
    source = source_path.read_text(encoding="utf-8")
    known = set(i18n.TABLES["zh"].values())
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        print(f"FAIL lang-audit: {exc}")
        return 1
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                docstrings.add(id(body[0].value))
    missing = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if id(node) in docstrings:
            continue
        if any(0x4E00 <= ord(ch) <= 0x9FFF for ch in node.value) and node.value not in known:
            missing.append((node.lineno, node.value))
    for lineno, text in sorted(missing):
        print(f"MISSING L{lineno}: {text}")
    print(f"lang-audit: {len(missing)} untranslated Chinese literal(s); zh table={len(known)} values")
    return 1 if missing else 0


if __name__ == "__main__":
    if "--lang-audit" in sys.argv:
        sys.exit(lang_audit())
    if "--smoke" in sys.argv:
        sys.exit(smoke())
    # 启动期任何未捕获异常都转成可读提示 + 退出码 2：冻结的 noconsole exe 里 traceback
    # 只会变成 PyInstaller 的英文崩溃窗口，用户既读不懂也拿不到（1.2.4 实测）。
    sys.exit(main_entry())
