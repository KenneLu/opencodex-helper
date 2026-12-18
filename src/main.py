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

from template import autostart, i18n, log_kit, paths, temp_kit, tray_icons, tray_kit, update_helper, update_ui   # noqa: E402
from template.service_link import service_link   # noqa: E402  ：服务编排（boot ensure）
from template.tunnel_kit import tunnel_kit   # noqa: E402  ：参数正本 + 自愈语义
from template.appconfig import APP_ID   # noqa: E402
from template.paths import APP_DIR, CONFIG_PATH, LOG_DIR, UPDATE_DIR, USER_DATA_DIR   # noqa: E402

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
VERSION = "1.2.12"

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
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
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
    if not merged.get("targets"):
        merged["targets"] = [{
            "name": "Ubuntu24.04", "user": "xzy_admin", "host": "192.168.190.128",
            "port": 22, "key": "", "remote_port": merged.get("local_port", 10100), "enabled": True,
        }]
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

_config_lock = threading.RLock()


def save_config():
    """带锁原子写配置：保留磁盘已有键（如 language 及未知键），经临时文件替换落盘。"""
    with _config_lock:
        tmp_name = None
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if CONFIG_PATH.is_file():
                try:
                    existing = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
                    if isinstance(existing, dict):
                        data.update(existing)
                except Exception:
                    pass
            data.update({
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
            })
            if "language" in CFG and CFG["language"]:
                data["language"] = CFG["language"]
            fd, tmp_name = tempfile.mkstemp(
                prefix=CONFIG_PATH.name + ".", suffix=".tmp", dir=str(CONFIG_PATH.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, str(CONFIG_PATH))
            tmp_name = None
        except Exception as e:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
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
    a = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={CFG['ssh_connect_timeout_sec']}",
         "-o", "StrictHostKeyChecking=accept-new", "-p", str(t.get("port", 22))]
    if t.get("key"):
        a += ["-i", str(Path(t["key"]).expanduser())]
    if extra:
        a += extra
    return a


def _key_tunnel_cmd(t):
    """密钥型隧道长连接命令行：认证段（本工具）+ 参数段与 -R 段（tunnel_kit 正本）。

    keepalive 三参 + ExitOnForwardFailure 自模板 DEFAULTS（appconfig 可调的锚点在
    tunnel_kit；本工具暂用默认值，后续需要再进 config）。
    """
    auth = ["-o", "BatchMode=yes", "-o", f"ConnectTimeout={CFG['ssh_connect_timeout_sec']}",
            "-o", "StrictHostKeyChecking=accept-new"]
    if t.get("key"):
        auth += ["-i", str(Path(t["key"]).expanduser())]
    target = {"host": conn_str(t), "port": t.get("port", 22),
              "remote_port": t.get("remote_port", 10100),
              "local_host": "127.0.0.1", "local_port": CFG["local_port"]}
    return ["ssh"] + auth + tunnel_kit.build_reverse_args(target)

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
_lock = threading.Lock()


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
def probe_target(t):
    """探测目标隧道是否健康。**失败方向 = 放行**。

    返回值被用来决定 `kill_target_procs`（**杀用户正在用的那条隧道**），所以
    "探测**自身**出错"（ssh 不存在、超时、属性缺失）**不得**与"确定不健康"折叠成同一个
    `False` —— 那等于"我自己坏了就去拆用户的东西"，与本家族守卫类代码
    （`acquire_single_instance` / `mutex_name_is_valid`，失败一律放行）相反。

    **区分**（这是本函数唯一需要看懂的地方）：
    * `run_hidden` **返回非零**（ssh 连上了但握手/命令失败）⇒ 探测**跑成了** ⇒ 正常判 `False`；
    * `run_hidden` **抛异常**（超时 / 可执行文件缺失）⇒ 探测**没跑成** ⇒ `return True`（放行）
      并记一行日志。调用方据此不会误杀；代价是"真的坏了但探测也坏了"时会以为已连接
      —— 这正是 D3.2 选的失败侧（少一层判断 ≫ 拆用户的东西）。
    """
    key = target_key(t)
    remote = f"curl -sf -m {CFG['probe_timeout_sec']} http://127.0.0.1:{t.get('remote_port',10100)}/healthz"
    tok = _token_status.get(key)
    if tok is not False:
        try:
            r = run_hidden(ssh_args(t, [conn_str(t), remote]), capture_output=True, text=True,
                           timeout=CFG["ssh_connect_timeout_sec"] + CFG["probe_timeout_sec"] + 8)
            if r.returncode == 0 and '"service":"opencodex"' in r.stdout:
                return True
        except Exception as exc:
            _log(f"probe {t['name']}: ssh probe errored ({exc}) -> fail-open (not judged unhealthy)")
            return True
    pw = _pw_cache.get(key)
    if pw and PLINK_PATH.exists():
        try:
            r = run_hidden(plink_args(t, pw, remote), capture_output=True, text=True,
                           timeout=CFG["ssh_connect_timeout_sec"] + CFG["probe_timeout_sec"] + 8)
            if r.returncode == 0 and '"service":"opencodex"' in r.stdout:
                return True
        except Exception as exc:
            _log(f"probe {t['name']}: plink probe errored ({exc}) -> fail-open (not judged unhealthy)")
            return True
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
    targets = CFG["targets"]
    if not targets:
        return
    with ThreadPoolExecutor(max_workers=min(4, len(targets))) as ex:
        futs = {ex.submit(scan_target_token, t): t for t in targets}
        for fut, t in futs.items():
            _token_status[target_key(t)] = fut.result()
    _log("token scan: " + json.dumps({k: v for k, v in _token_status.items()}, ensure_ascii=False))

def initial_probe_all():
    for t in enabled_targets():
        _state[target_key(t)] = probe_target(t)

# ---------------- 隧道启停 ----------------
def kill_target_procs(t):
    """停止本 helper **自己启动**的该目标隧道（G4.2 条款 3：有界清理）。

    **只认 OWNED 句柄**（`_tunnel_procs`）——**不做命令行签名扫场**。
    G4.2 条款 3 明令「禁止全量签名击杀」：按 `cmdline` 特征（目标端口对 + conn_str）
    扫全场，会把**用户手动另起的同形隧道**一起杀掉，而那是条款 1 明文保护的业务自由
    （"helper 不阻止、不清理、不告警刷屏"）。**签名匹配无法区分"我们起的"与"别人起的"**
    —— 两者 cmdline 完全同形，没有可靠的自有判据：本进程只持有自己 Popen 的句柄；
    上一会话遗留的、用户手起的都只能算 ADOPTED（条款 4：放行是合法状态）。
    ⇒ 不为无法证明的所有权去拆用户的东西。

    ADOPTED 实例的显式停止属 service_link（B6）的优雅 API 路径；未接入前，"停止菜单"
    对外部实例**如实报停不下来**（probe 仍为真 ⇒ `stop_target` 返回失败），不假装成功。
    """
    key = target_key(t)
    proc = _tunnel_procs.pop(key, None)
    if proc:
        try:
            proc.terminate()
            _log(f"stop target {t['name']}: terminated owned tunnel (pid={proc.pid})")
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
    if probe_target(t):
        _state[key] = True
        _log(f"start target {t['name']}: already connected")
        return False, i18n.t("tgt_connected_skip", t["name"])
    tok = _token_status.get(key)
    pw = _pw_cache.get(key)
    if tok is False and not pw:
        pw = ask_password(t)
        if not pw:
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
        _state[key] = False
        _log(f"start target {t['name']} failed: {e}")
        return False, i18n.t("tgt_start_failed", t["name"], e)
    _tunnel_procs[key] = proc
    time.sleep(2.5)
    ok = probe_target(t)
    if not ok and used_password:
        _pw_cache.pop(key, None)
    _state[key] = ok
    _log(f"start target {t['name']}: ok={ok}")
    return ok, i18n.t("tgt_connected", t["name"]) if ok else i18n.t("tgt_not_ready", t["name"])

def stop_target(t):
    key = target_key(t)
    if not probe_target(t):
        kill_target_procs(t)
        _state[key] = False
        _log(f"stop target {t['name']}: not running")
        return False, i18n.t("tgt_not_running_skip", t["name"])
    kill_target_procs(t)
    time.sleep(1)
    ok = probe_target(t)
    _state[key] = ok
    _log(f"stop target {t['name']}: stopped={not ok}")
    return not ok, i18n.t("tgt_stopped", t["name"]) if not ok else i18n.t("tgt_stop_failed", t["name"])

# ---------------- Tk 对话框 ----------------
def _tk_root(title):
    root = tk.Tk()
    root.title(title)
    root.attributes("-topmost", True)
    return root

def ask_password(t):
    try:
        root = _tk_root(i18n.t("dlg_password_title"))
        root.geometry("360x140")
        ttk.Label(root, text=i18n.t("dlg_password_target", t["name"], conn_str(t))).pack(padx=12, pady=(14, 4), anchor="w")
        ttk.Label(root, text=i18n.t("dlg_password_prompt")).pack(padx=12, pady=4, anchor="w")
        var = tk.StringVar()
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
        root.mainloop()
        return result.get("pw")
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
        (i18n.t("field_user"), "user", "xzy_admin"),
        (i18n.t("field_host"), "host", "192.168.190.128"),
        (i18n.t("field_ssh_port"), "port", "22"),
        (i18n.t("field_remote_port"), "remote_port", str(CFG.get("local_port", 10100))),
    ]
    init = _target_dialog_init(fields, t)
    vars_ = {}
    frm = ttk.Frame(root, padding=12)
    frm.pack(fill="both", expand=True)
    for i, (label, key, _d) in enumerate(fields):
        ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=3)
        vars_[key] = tk.StringVar(value=init.get(key, ""))
        ttk.Entry(frm, textvariable=vars_[key], width=34).grid(row=i, column=1, pady=3)
    ttk.Label(frm, text=i18n.t("dlg_key_label")).grid(row=len(fields), column=0, sticky="w", pady=3)
    vars_["key"] = tk.StringVar(value=str(t.get("key", "")) if is_edit else "")
    key_row = len(fields)
    ttk.Entry(frm, textvariable=vars_["key"], width=26).grid(row=key_row, column=1, sticky="w", pady=3)
    def browse_key():
        p = filedialog.askopenfilename(title=i18n.t("dlg_choose_key_title"), initialdir=str(Path.home() / ".ssh"))
        if p:
            vars_["key"].set(p)
    ttk.Button(frm, text=i18n.t("dlg_browse"), command=browse_key).grid(row=key_row, column=1, sticky="e", pady=3)
    # 本机已扫描到的密钥提示
    keys = scan_local_keys()
    if keys:
        ttk.Label(frm, text=i18n.t("dlg_local_keys", " / ".join(Path(k).name for k in keys)),
                  foreground="#666").grid(row=key_row + 1, column=0, columnspan=2, sticky="w", pady=2)
    vars_["enabled"] = tk.BooleanVar(value=t.get("enabled", True) if is_edit else True)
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
    root.mainloop()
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
    root.mainloop()
    return sel.get("t")

def scan_local_keys():
    keys = []
    ssh_dir = Path.home() / ".ssh"
    if ssh_dir.exists():
        for name in ("id_ed25519", "id_rsa", "id_ecdsa", "id_ed25519_opencodex_helper"):
            if (ssh_dir / name).exists():
                keys.append(str(ssh_dir / name))
    return keys

# ---------------- 生成 / 部署令牌 ----------------
def generate_token_for_target(t):
    key = target_key(t)
    root = _tk_root(i18n.t("dlg_token_title"))
    ok = messagebox.askyesno(
        i18n.t("dlg_token_title"),
        i18n.t("dlg_token_confirm", t["name"], conn_str(t)),
        parent=root,
    )
    root.destroy()
    if not ok:
        return False, i18n.t("token_cancelled")
    key_path = Path.home() / ".ssh" / "id_ed25519"
    if key_path.exists():
        key_path = Path.home() / ".ssh" / "id_ed25519_opencodex_helper"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    r = run_hidden([SSH_KEYGEN, "-t", "ed25519", "-f", str(key_path), "-N", "",
                    "-C", "opencodex-helper"],
                   capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return False, i18n.t("token_keygen_failed", r.stderr.strip()[:200])
    pub = key_path.with_suffix(".pub").read_text(encoding="utf-8").strip()
    pw = ask_password(t)
    if not pw:
        return False, i18n.t("token_deploy_cancelled")
    _pw_cache[key] = pw
    ensure_plink_hostkey(t, pw)
    remote = ("mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && "
              "grep -qF -- {q} ~/.ssh/authorized_keys || echo {q} >> ~/.ssh/authorized_keys && "
              "chmod 600 ~/.ssh/authorized_keys").format(q=shlex.quote(pub))
    rd = run_hidden(plink_args(t, pw, remote), capture_output=True, text=True, timeout=25)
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
        ok, msg = ui_post(lambda: generate_token_for_target(pick))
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
    """☑服务就绪后启动隧道（蓝本第 5 段）：boot 编排的开关化，默认 True=原行为。"""
    CFG["start_tunnels_with_service"] = not bool(CFG.get("start_tunnels_with_service", True))
    save_config()
    _log(f"start_tunnels_with_service -> {CFG['start_tunnels_with_service']}")
    refresh_icon(icon)

def on_toggle_language(icon, item):
    """中英切换：改语言 → 持久化 → 显式重建菜单。"""
    new_lang = "en" if i18n.current_lang() == "zh" else "zh"
    i18n.init(new_lang)
    CFG["language"] = new_lang
    save_config()
    _log(f"language switched: {new_lang}")
    try:
        icon.notify(i18n.t("notify_lang_switched"), i18n.t("app_name"))
    except Exception:
        pass
    try:
        icon.menu = build_menu()
        icon.update_menu()
    except Exception as exc:
        _log(f"menu rebuild after language switch failed: {exc}")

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

def on_quit(icon, item):
    # G4.1 条款 4：退出必须过确认框；取消/关窗不退出。
    # 降级链：富对话框 → 原生 askyesno → 链路不可用时放行退出（服务不动）。
    def _decide_quit():
        """退出确认裁决 → (proceed, stop_service)。**三态必须分开**。

        缺陷形态：链路不可用（None）与用户明确取消（{"go": False}）共用一个
        `return`，于是弹窗一坏用户就被锁死在工具里——ocx 1.2.2 实证：_internal 目录
        被掏空、Tk 读不到 init.tcl，点「退出」静默无反应，只能用任务管理器。
        「不可用 ⇒ 放行」不等于「默认 True」：确认框本身没被拆掉，问到就一定听用户的。
        """
        try:
            def _persist_quit_stop(value: bool) -> None:
                # G4.2 条款 5：勾选一变即持久化，不等「退出」点击
                CFG["quit_stop_tunnels"] = bool(value)
                save_config()

            # 确认框要建 Tk 根 → 封送到唯一的 Tk 线程（落地·入口骨架）。
            # 降级链两级都在里面跑：富对话框失败就走原生 askyesno（同样在那一个线程上）。
            def _confirm():
                try:
                    return tray_kit.confirm_quit_dialog(
                        i18n.t("app_name"), i18n.t("quit_checkbox"),
                        bool(CFG.get("quit_stop_tunnels", False)),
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
                    _root = _tk.Tk()
                    _root.withdraw()
                    _go = bool(_mb.askyesno(i18n.t("app_name"), i18n.t("quit_native_text")))
                    _root.destroy()
                    return {"go": _go, "stop_service": bool(CFG.get("quit_stop_tunnels", False))}
                except Exception as exc2:
                    # Tk 运行时缺失 / 会话不可交互：这**不是**用户作答，交给调用方放行。
                    _log(f"native confirm failed ({type(exc2).__name__}: {exc2})")
                    return None

            choice = ui_post(_confirm)
        except Exception as exc:
            _log(f"quit confirm could not be marshalled ({type(exc).__name__}: {exc})")
            return True, False         # 链路不可用 ⇒ 放行退出，服务不动
        if choice is None:
            _log("quit confirm unavailable; quitting without stopping the service")
            return True, False         # 同上：弹窗链路整个不可用
        if not choice.get("go"):
            _log("quit cancelled by user")
            return False, False        # 用户明确取消 ⇒ 不退出（确认框照旧有效）
        return True, bool(choice.get("stop_service"))

    _proceed, stop_tunnels = _decide_quit()   # 持久化已随勾选动作完成
    if not _proceed:
        return
    if stop_tunnels:
        # 用户勾选「顺便关闭隧道」⇒ 对各目标走有界清理。**作用域 = 接入实例（G4.2 条款 5）**：
        # `kill_target_procs` 只终止 OWNED 句柄，**不再做命令行签名扫场**（条款 3 禁全量击杀）
        # ⇒ 用户手动另起的同形隧道**不被碰**（条款 1 业务自由）。
        for t in CFG["targets"]:
            kill_target_procs(t)
    else:
        # G4.2 **条款 5**：不勾选 = 服务与隧道**越过托盘生命周期继续运行**（明文）。
        # ⚠ 旧实现（至 1.2.1）在这里 terminate 了**所有 OWNED 句柄** ⇒ 用户报告：
        #   "没选关闭隧道，结果也关了"。
        # 根因是**把条款 3 的"作用域规则"当成了"触发条件"**：
        #   · 条款 5 管「**要不要**清理」——由本勾选框决定（默认不勾 ⇒ 不清）；
        #   · 条款 3 管「**清理谁**」——作用域 = 接入实例、禁全量签名击杀（不勾时根本用不上）。
        # 两者分工，不可互推。OWNED 隧道同样是"服务越过托盘继续运行"的一种（条款 4：
        # 放行是合法状态，不是泄漏），下次启动由探测自动重新接入。
        _log("quit: tunnels keep running (checkbox not ticked); "
             "owned handles released with this process")
    icon.stop()
    if PENDING_UPDATE_CMD:
        # 本进程退出后由脚本接管：等待 → robocopy 铺新版 → 重启新 exe → 自删。
        # 走 update_helper 的收尾件，不用 os.system('start …')：后者经 cmd 新建控制台，
        # 本进程是没有控制台的 GUI，退出时桌面会闪一下黑框；它还是 shell 字符串插值。
        # 该件用 CREATE_NO_WINDOW|DETACHED_PROCESS 让脚本脱离父进程继续跑完替换。
        if not update_helper.launch_pending_cmd(PENDING_UPDATE_CMD, log=_log):
            _log("quit: pending update script was NOT launched")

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
    return (
        i18n.current_lang(),
        tunnels,
        tuple(sorted(_ocx_state.items())),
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
    # 唯一写入点：服务健康 × 隧道连通 → 四态贴图。_menu_signature 已含 _ocx_state，
    # 服务健康变化本来就会触发本函数重跑——图标与菜单两行文案同源同拍。
    tray_icons.tray_icons.set_state(_tray_state_key(bool(_ocx_state.get("ok")), tunnels))
    icon.menu = build_menu()
    icon.update_menu()


MENU_SIG = tray_kit.MenuSignature(rebuild_menu, menu_is_open=tray_kit.menu_is_open, log=_log)


def refresh_icon(icon):
    """状态变了就重画；菜单开着时自动推迟（由 menu_refresh_loop 的补画拍补上）。

    调用点遍布状态变更处，保持原签名不变——只是从「每次都重建」变成「签名变了才重建」。
    """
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


# ---- / 落地·入口骨架：UI 队列封送 -------------------------------------------------
# tkinter 不是线程安全的，而本工具的对话框是在 threading.Thread 里弹的（为了不让托盘
# 在等用户操作时失去响应）。此前那等于**在工作线程里建/毁一个 Tk 解释器**——换一个
# CPython/_tkinter 构建就可能崩，任何跨线程共享都会踩解释器状态。
# 改成：**所有 Tk 工作都投给同一个常驻线程**，工作线程投完等结果回来。
# 跨线程传递的只有「队列里的一个可调用对象」，Tk 对象从不离开它自己的线程。
ui_q = queue.Queue()
_UI_THREAD_NAME = "ocx-ui"
_ui_start_lock = threading.Lock()
_ui_thread = None


def ui_thread_loop():
    """唯一的 Tk 线程：顺序执行投进来的 UI 工作（daemon，进程退出即结束）。"""
    while True:
        ui_q.get()()


def ui_post(fn):
    """把 UI 工作封送到唯一的 Tk 线程执行，阻塞取回结果（落地·入口骨架）。

    线程**按需启动**：不经过 main() 的路径（测试、诊断）若只 put 不执行会永久卡在
    done.wait()。已在 Tk 线程上时直接跑，避免自己投的活自己等。
    """
    global _ui_thread
    if threading.current_thread().name == _UI_THREAD_NAME:
        return fn()
    with _ui_start_lock:
        if _ui_thread is None or not _ui_thread.is_alive():
            _ui_thread = threading.Thread(target=ui_thread_loop, name=_UI_THREAD_NAME,
                                          daemon=True)
            _ui_thread.start()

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


def notify_status_change(icon, name, ok):
    msg = i18n.t("tunnel_connected", name) if ok else i18n.t("tunnel_disconnected", name)
    try:
        icon.notify(msg, i18n.t("app_name"))
    except Exception:
        pass

def _monitor_step(icon, first):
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
        else:
            if ensure_target_healed(t):
                ok = True
        with _lock:
            _state[key] = ok
        if not first and ok != prev:
            notify_status_change(icon, t["name"], ok)
    refresh_icon(icon)


def monitor_loop(icon):
    first = True
    while True:
        time.sleep(CFG.get("probe_interval_sec", 600))
        _monitor_step(icon, first)
        first = False

def save_config_set_probe(icon, item, seconds):
    CFG["probe_interval_sec"] = seconds
    save_config()
    try:
        icon.update_menu()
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
    items = []
    for t in CFG["targets"]:
        items.append(pystray.MenuItem(
            lambda item, tt=t: target_line(tt),
            make_toggle_action(t),
            checked=lambda item, tt=t: tt.get("enabled", True),
        ))
    items.append(pystray.Menu.SEPARATOR)
    items.append(pystray.MenuItem(i18n.t("menu_add_target"), on_add_target))
    items.append(pystray.MenuItem(i18n.t("menu_edit_target"), on_edit_target))
    items.append(pystray.MenuItem(i18n.t("menu_delete_target"), on_delete_target))
    items.append(pystray.MenuItem(i18n.t("menu_gen_token"), on_generate_token))
    items.append(pystray.MenuItem(i18n.t("menu_rescan_tokens"), on_rescan_tokens))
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


def check_update_menu(_icon=None, _item=None):
    """统一消息模式（模板 update_ui 1.1.0）：先「正在检查更新…」，1 秒后真查再发结果。"""
    def notify_message(message):
        try:
            if _icon is not None:
                _icon.notify(message, i18n.t("app_name"))
        except Exception:
            pass

    def check():
        global LATEST_VERSION
        result = update_helper.check_update(VERSION, force=True)
        if result.get("newer"):
            LATEST_VERSION = result["latest"]
        elif not result.get("error"):
            LATEST_VERSION = None
        return result

    def after(_result):
        try:
            if _icon is not None:
                _icon.update_menu()
        except Exception:
            pass

    update_ui.run_check_flow(check, notify_message, VERSION, lang=i18n.current_lang(),
                             on_result=after)

def _ask_update_choice(download):
    """统一更新弹窗（模板 update_ui）；单独成函数供测试替换，避免真实窗口。"""
    return ui_post(lambda: update_ui.run_download_dialog(
        download, lang=i18n.current_lang(), app_name=i18n.t("app_name"), log=_log,
        icon=_resource_path("resources/icons/default/48.png")))


def apply_pending_update_and_quit():
    """用户点「立即更新」：已在弹窗里明确同意退出，直接走 on_quit 的收尾（不再二次确认）。"""
    if not PENDING_UPDATE_CMD:
        return
    real_confirm = tray_kit.confirm_quit_dialog
    tray_kit.confirm_quit_dialog = lambda *a, **k: {"go": True, "stop_service": False}
    try:
        on_quit(_TRAY_ICON, None)
    finally:
        tray_kit.confirm_quit_dialog = real_confirm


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
        try:
            _icon.update_menu()
        except Exception:
            pass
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
        # ⑤ ssh 目标组（蓝本第 5 段：子菜单 + 启停全部 + ☑随启动，同组紧贴不拆段）
        pystray.MenuItem(i18n.t("menu_targets"), build_targets_menu()),
        pystray.MenuItem(i18n.t("menu_start_all"), on_start_all),
        pystray.MenuItem(i18n.t("menu_stop_all"), on_stop_all),
        pystray.MenuItem(i18n.t("menu_tunnels_on_start"), on_toggle_tunnels_on_start,
                         checked=lambda item: bool(CFG.get("start_tunnels_with_service", True))),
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

def ocx_health():
    """探测本机 opencodex：/healthz + /api/startup-health。"""
    base = str(CFG.get("dashboard_url", "http://127.0.0.1:10100")).rstrip("/")
    try:
        with urllib.request.urlopen(base + "/healthz", timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        ok = bool(data and data.get("status") == "ok" and data.get("service") == "opencodex")
        port = data.get("port") if isinstance(data, dict) else None
        safety = None
        if ok:
            try:
                with urllib.request.urlopen(base + "/api/startup-health", timeout=2) as resp2:
                    sd = json.loads(resp2.read().decode("utf-8", "replace"))
                safety = sd.get("status") if isinstance(sd, dict) else None
            except Exception:
                safety = None
        return {"ok": ok, "port": port, "safety": safety}
    except Exception:
        return {"ok": False, "port": None, "safety": None}

_ocx_state = {"ok": False, "port": None, "safety": None}

def refresh_ocx_state(icon):
    h = ocx_health()
    changed = h != _ocx_state
    _ocx_state.update(h)
    if changed:
        _log(f"ocx health: ok={h['ok']} port={h['port']} safety={h['safety']}")
        refresh_icon(icon)
    return h

def ocx_status_line():
    if _ocx_state.get("ok"):
        return i18n.t("ocx_status_online", _ocx_state.get("port") or "?")
    return i18n.t("ocx_status_offline")

def ocx_safety_line():
    s = _ocx_state.get("safety")
    if s == "at-risk":
        return i18n.t("safety_at_risk")
    if s == "protected":
        return i18n.t("safety_protected")
    if s:
        return i18n.t("safety_native")
    return i18n.t("safety_unavailable")

def ocx_start_service():
    _log("ocx action: start requested")
    r = run_ocx(["start"], 90)
    h = ocx_health()
    _ocx_state.update(h)
    if r is not None and r.returncode == 0 and h["ok"]:
        return True, i18n.t("ocx_started", h["port"])
    detail = ""
    if r is not None:
        detail = (r.stderr.strip() or r.stdout.strip())[-200:]
    return False, i18n.t("ocx_start_failed", detail or i18n.t("err_unknown"))

def ocx_stop_service():
    _log("ocx action: stop requested")
    r = run_ocx(["stop"], 60)
    h = ocx_health()
    _ocx_state.update(h)
    if r is not None and r.returncode == 0 and not h["ok"]:
        return True, i18n.t("ocx_stopped")
    detail = ""
    if r is not None:
        detail = (r.stderr.strip() or r.stdout.strip())[-200:]
    return False, i18n.t("ocx_stop_failed", detail or i18n.t("err_unknown"))

def ocx_restart_service():
    _log("ocx action: restart requested")
    r = run_ocx(["restart"], 180)
    h = ocx_health()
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

# ---------------- 启动兜底：重复启动移交 / 托盘失败可读化 ----------------
# 重复启动：第二个实例**不再弹模态框**（用户把它当报错），改为在用户数据根写一个
# show.request 请求文件后静默退出；常驻实例的 show_watch_loop 消费它 → 删文件并弹
# 托盘气泡「已在运行」。落点与模板 quit.request 同约定（用户数据根），但本工具没有
# `--quit` 入口，所以这里自持路径与消费者，不改模板借条。
def make_show_request_path(user_data_dir):
    """`show.request` 的路径：对齐模板 `quit.request` 的落点约定（用户数据根）。"""
    return Path(user_data_dir) / "show.request"


SHOW_REQUEST_PATH = make_show_request_path(USER_DATA_DIR)


def request_show_notification():
    """重复启动时请常驻实例报个到：写 show.request，然后由调用方静默 exit 0。

    写失败只落日志——一个提示不该再制造第二个错误（失败方向：少一次气泡，不拦住退出）。
    """
    try:
        SHOW_REQUEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        SHOW_REQUEST_PATH.write_text(f"{os.getpid()}\n", encoding="utf-8")
        _log("show.request written; resident instance will notify")
        return True
    except Exception as exc:
        _log(f"show.request write failed: {exc}")
        return False


def consume_show_request():
    """消费一次 show.request：删文件并让常驻实例弹气泡。返回是否真的消费了。"""
    try:
        if not SHOW_REQUEST_PATH.exists():
            return False
        SHOW_REQUEST_PATH.unlink()
    except OSError as exc:
        # 另一个实例正在写/删同一文件：下一拍再看，不刷屏、不抛
        _log(f"show request unreadable: {exc}")
        return False
    _log("show requested by a duplicate launch; notifying")
    icon = _TRAY_ICON
    if icon is not None:
        try:
            icon.notify(i18n.t("notify_already_running"), i18n.t("app_name"))
        except Exception as exc:
            _log(f"already-running notify failed: {exc}")
    return True


def show_watch_loop(beat=1.0):
    """1 秒拍消费重复启动请求（模板 quit_watch_loop 同款轮询；本工具没有 --quit）。"""
    while True:
        time.sleep(beat)
        try:
            consume_show_request()
        except Exception as exc:
            _log(f"show watch failed: {exc}")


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
    global _TRAY_ICON
    if not tray_kit.acquire_single_instance("opencodex-helper", log=_log):
        # 重复启动不再弹模态框（用户把它当报错）：写 show.request 请常驻实例弹气泡，
        # 本进程静默退出 0。常见来源就是从 release 目录再双击一次 exe。
        _log("another instance is already running; requesting it to notify")
        request_show_notification()
        return 0
    # 判据·启动自证：锚是「第一个字符串实参以 `startup` 开头的 log 行」—— 原来这里是 `starting`，
    # 所以判据报「锚 0 处」（**缺启动标记本身就是缺口**：第一次/第二次启动都无法归属）。
    # 统一用 §4.1.38 的正本措辞，并紧跟两行解析后的数据根与配置路径。
    _log(f"startup {APP_NAME} v{VERSION} (pid {os.getpid()})")
    _log("data root: %s" % USER_DATA_DIR)
    _log("config   : %s" % CONFIG_PATH)
    # paths 1.1.4（MUST-WIRE）：让"本实例的 exe 不可被删除/改名"由**内核**保证，
    # 而不是由纪律保证。持有的是一个**不含 FILE_SHARE_DELETE** 的句柄 ⇒ 删除方（构建脚本 /
    # 手工 `rm -r` / 未来的 --clean）会**大声失败**，而不是把正在运行的实例目录静默掏空
    # （实例仍在其中运行时 release\<工具>-<版本>\ 被掏空）。
    # 必须在**托盘创建之前**调用——晚一步，那一步的窗口期就没有保护；句柄持有到进程结束
    # （故意不 close，寿命就是进程寿命）；拿不到只记一行日志，绝不拦住启动（D3.2）；
    # dev 态由模板自己跳过（保护 python.exe 无意义）。
    paths.hold_exe_delete_guard(log=_log)

    # G4.1 条款 3/5：启动自愈——存量 Run 键指向的 exe 已消失（换版本目录被删）时，
    # 静默重写到当前正确位置（优先稳定安装位 INSTALL_EXE，见 template/autostart）。
    # 放在 --smoke 早退之后：冒烟是只读检查，不得改写用户真实注册表（工程·测试只读）。
    autostart.migrate_autostart(log=_log)
    # 更新脚本在托盘退出后才跑，要是被打断（重启/被杀/半路消失），那份解压好的
    # 整包（实测 ~50MB/次）就烂在 %TEMP% 里没人知道——启动扫一次。只清一小时前的：
    # 正在进行的更新，其暂存目录是刚建的。清扫失败不抛，拦不住启动。
    swept = update_helper.sweep_stale_update_dirs()
    if swept:
        _log(f"update housekeeping: swept {swept} stale update dir(s) from TEMP")
    # 上次更新失败的通知也只能等下次启动说（更新脚本自删了）。marker 读一次即删，
    # 所以先取出来；图标还没 run、通知发不出去，先留在闭包里，到 setup 回调再发。
    # 模板返回的是中文人话串（详情它已自己写进 update.log），这里只取"失败过"这个事实，
    # 文案走 i18n，否则英文界面会弹出一句中文（中英双语 i18n 回归）。
    failed_note = update_helper.pop_failed_update_note(UPDATE_DIR, log=_log)

    threading.Thread(target=scan_all_tokens, daemon=True).start()
    threading.Thread(target=initial_probe_all, daemon=True).start()
    # boot 编排（用户需求：工具启动→拉服务→就绪后起隧道）：
    # service_link.ensure_running 一次性收敛（已在跑→收养；没跑→启动+等就绪），
    # on_ready 后逐 enabled 目标起隧道（幂等 start_target，密码型缺令牌会引导输入）。
    def _boot_orchestrate():
        def _start_tunnels():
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
        #☑「服务就绪后启动隧道」的 gate（蓝本第 5 段）。默认 True=boot 编排原行为。
        if CFG.get("start_tunnels_with_service", True):
            ocx_service.on_ready(_start_tunnels)
        ok, msg = ocx_service.ensure_running(timeout=90.0)
        _log(f"boot orchestration: service {msg}")
    threading.Thread(target=_boot_orchestrate, name="ocx-boot", daemon=True).start()

    def startup_update_check():
        global LATEST_VERSION
        time.sleep(8)
        result = update_helper.check_update(VERSION, force=False)
        if result.get("newer"):
            LATEST_VERSION = result["latest"]
            try:
                icon.notify(i18n.t("notify_update_available_menu", result["latest"], VERSION), i18n.t("app_name"))
            except Exception:
                pass

    threading.Thread(target=startup_update_check, name="ocx-update-check", daemon=True).start()
    _ocx_state.update(ocx_health())
    _log(f"ocx initial health: ok={_ocx_state['ok']} port={_ocx_state['port']} safety={_ocx_state['safety']}")
    tray_icons.tray_icons.init()
    # 初态与运行期同源（同一个 _tray_state_key）：服务健康此刻已探测，隧道取当前 _state。
    # 首探可能还没回 ⇒ 初态只反映服务维度，首个监控拍后纠正（与 reme 初始化一致，
    # 不阻塞启动同步等探测）。
    initial_state = _tray_state_key(bool(_ocx_state.get("ok")), global_connected_count() > 0)
    icon = pystray.Icon("opencodex-helper", icon=tray_icons.tray_icons.get(initial_state),
                        title=f'{i18n.t("app_name")} v{VERSION}', menu=build_menu())
    tray_icons.tray_icons.bind(icon, initial_state)
    _TRAY_ICON = icon   # MenuSignature 的重建动作要用（状态变更处只调 refresh_icon）
    threading.Thread(target=monitor_loop, args=(icon,), daemon=True).start()
    threading.Thread(target=ocx_monitor_loop, args=(icon,), daemon=True).start()
    # 第②拍：菜单开着时被推迟的重画在这里补上（探针间隔最长 30 分钟，不能靠它）。
    threading.Thread(target=menu_refresh_loop, name="ocx-menu-refresh", daemon=True).start()
    # 重复启动移交：第二个实例写 show.request，这里消费它 → 托盘气泡「已在运行」。
    threading.Thread(target=show_watch_loop, name="ocx-show-watch", daemon=True).start()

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
