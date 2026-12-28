# -*- coding: utf-8 -*-
"""隧道自愈语义：N=3 确认 / 退避门 / 密码型不自动重连。

全部假目标（不可达端口），零真实 ssh/隧道接触（红线：测试不碰在用隧道）。
"""
import os
import sys
import time
from pathlib import Path

from _cleanup import rmtree_cleanup, scratch_dir  # noqa: E402

_TMP = scratch_dir("ocx-tunnel-heal-")
os.environ["OPENCODEX_HELPER_DATA_DIR"] = _TMP
os.environ["OPENCODEX_HELPER_CONFIG"] = str(Path(_TMP) / "config.json")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import main as M  # noqa: E402
from template.tunnel_kit import tunnel_kit  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("  ok  " if ok else "  FAIL") + " " + name + ("  " + str(detail) if not ok else ""), flush=True)
    if not ok:
        FAILS.append(name)


# ---- ① 命令行段（密钥型隧道长连接） ----
t = {"name": "probe-target", "user": "u", "host": "127.0.0.1", "port": 1,
     "remote_port": 1, "key": "k.pem", "enabled": True}
M.CFG["local_port"] = 10100
cmd = M._key_tunnel_cmd(t)
check("命令行含 ExitOnForwardFailure=yes", "ExitOnForwardFailure=yes" in cmd)
check("命令行含 ServerAliveInterval=30 / CountMax=3",
      "ServerAliveInterval=30" in cmd and "ServerAliveCountMax=3" in cmd)
check("命令行含 -N 与 -R 段", "-N" in cmd and "-R" in cmd)
check("-R 端口段形态（收紧至远端 127.0.0.1）", cmd[cmd.index("-R") + 1] == "127.0.0.1:1:127.0.0.1:10100")
check("密钥隧道命令行在目标主机前含 '--' 防选项注入",
      "--" in cmd and cmd[cmd.index("--") + 1] == M.conn_str(t), repr(cmd))
probe_cmd = M.ssh_args(t, ["-o", "PreferredAuthentications=publickey", M.conn_str(t), "true"])
check("探测/令牌扫描命令行在目标主机前含 '--' 防选项注入",
      "--" in probe_cmd and probe_cmd[probe_cmd.index("--") + 1] == M.conn_str(t), repr(probe_cmd))

# ---- ② N=3 确认：前两次不动手 ----
calls = {"n": 0}
M._token_status[M.target_key(t)] = True


def fake_start(tt):
    calls["n"] += 1
    return True, "started"


orig_start = M.start_target
M.start_target = fake_start
try:
    M._heal.pop(M.target_key(t), None)
    M.ensure_target_healed(t)
    M.ensure_target_healed(t)
    check("前 2 次失败不重连（unconfirmed）", calls["n"] == 0, calls)
    # ③ 第 3 次触发重连；退避门：确认后立即再判死 → 不再连（next_retry 未到）
    M.ensure_target_healed(t)
    check("第 3 次确认后重连", calls["n"] == 1, calls)
    M._heal[M.target_key(t)]["streak"] = tunnel_kit.DEFAULTS["confirm_n"]  # 直接置满
    M.ensure_target_healed(t)
    check("退避门拦截（刚连过不再连）", calls["n"] == 1, calls)
    M._heal[M.target_key(t)]["next_retry"] = 0.0
    M.ensure_target_healed(t)
    check("退避到期后再连", calls["n"] == 2, calls)
finally:
    M.start_target = orig_start

# ---- ③b （09-29）：连续失败重连 → 退避翻倍；成功复位 ----
M._token_status[M.target_key(t)] = True
calls2 = {"n": 0}


def failing_start(tt):
    calls2["n"] += 1
    return False, "start failed"


M.start_target = failing_start
try:
    M._heal.pop(M.target_key(t), None)
    M.ensure_target_healed(t)          # 先走一拍让 setdefault 建键（unconfirmed 早退）
    for expect in (60.0, 120.0, 240.0):
        hh = M._heal[M.target_key(t)]
        hh["streak"] = tunnel_kit.DEFAULTS["confirm_n"]
        hh["next_retry"] = 0.0
        M.ensure_target_healed(t)
        got = M._heal[M.target_key(t)]["backoff"]
        check(f"失败重连后退避翻倍至 {expect:.0f}s", got == expect, got)
    M.start_target = fake_start
    hh = M._heal[M.target_key(t)]
    hh["streak"] = tunnel_kit.DEFAULTS["confirm_n"]
    hh["next_retry"] = 0.0
    M.ensure_target_healed(t)
    check("重连成功后退避复位至 30s",
          M._heal[M.target_key(t)]["backoff"] == tunnel_kit.DEFAULTS["backoff_start_s"],
          M._heal[M.target_key(t)]["backoff"])
    # （10-01 复审补）：600 封顶分支（480→600 后不再增长）
    M.start_target = failing_start
    hh = M._heal[M.target_key(t)]
    hh["backoff"] = 480.0
    hh["streak"] = tunnel_kit.DEFAULTS["confirm_n"]
    hh["next_retry"] = 0.0
    M.ensure_target_healed(t)
    b1 = M._heal[M.target_key(t)]["backoff"]
    hh = M._heal[M.target_key(t)]
    hh["streak"] = tunnel_kit.DEFAULTS["confirm_n"]
    hh["next_retry"] = 0.0
    M.ensure_target_healed(t)
    b2 = M._heal[M.target_key(t)]["backoff"]
    check("退避 600 封顶（480→600→600）",
          b1 == tunnel_kit.DEFAULTS["backoff_max_s"] and b2 == b1, (b1, b2))
finally:
    M.start_target = orig_start

# ---- ④ 密码型：不自动重连（弹窗红线） ----
pw_t = {"name": "pw", "user": "u", "host": "127.0.0.1", "port": 1, "remote_port": 1,
        "key": "", "enabled": True}
M._token_status[M.target_key(pw_t)] = False
calls["n"] = 0
try:
    M._heal.pop(M.target_key(pw_t), None)
    for _ in range(5):
        M.ensure_target_healed(pw_t)
    check("密码型确认死后仍不自动重连", calls["n"] == 0, calls)
finally:
    M.start_target = orig_start

# ---- ⑤ （09-29）：模板 0.1.2 probe 异常 fail-open（蓝本对齐） ----
tt = tunnel_kit.TunnelTarget(
    {"host": "u@h", "remote_port": 1, "local_port": 1},
    probe=lambda: (_ for _ in ()).throw(RuntimeError("probe broken")),
    spawn=lambda args: (_ for _ in ()).throw(AssertionError("never spawn")),
    matches=lambda cmdline: True)   # ADOPTED 腿：让 tasklist 扫描必命中（Windows 进程表非空）
tt.state = tunnel_kit.STATE_OWNED
check("probe 异常时 OWNED 态 fail-open（不判死）", tt.alive() is True)
tt.state = tunnel_kit.STATE_ADOPTED
check("probe 异常时 ADOPTED 态 fail-open", tt.alive() is True)
tt.state = tunnel_kit.STATE_NONE
check("probe 异常时 NONE 态仍 False（无链路可保）", tt.alive() is False)
hdr = [ln for ln in open("src/template/tunnel_kit/tunnel_kit.py", encoding="utf-8").read().splitlines()[:3]
       if "TEMPLATE-VER" in ln]
# Wave 2：tunnel_kit 不再是本地副本，而是 submodule 借条里的 kit 正本 →
# 头型是 kit 的 TEMPLATE-MODULE（TEMPLATE-FROM 只在拷贝模式存在）。仍钉语义版本 0.1.2。
check("借条件 VER=0.4.0（kit 头型 TEMPLATE-MODULE）",
      bool(hdr) and "0.4.0" in hdr[0] and "TEMPLATE-MODULE" in hdr[0], hdr)

# ---- ⑥ 统一模板能力回归：OpenSSH 发现导入 / stop_adopted=False 红线 / 统一子菜单 / 非阻塞管理窗 ----
import threading as _th  # noqa: E402
from template import tunnel_ui  # noqa: E402

_ssh_cfg = Path(_TMP) / "ssh_config"
_ssh_cfg.write_text(
    "Host github.com\n"
    "  HostName github.com\n"
    "  User git\n"
    "\n"
    "Host dev-box # lab vm\n"
    "  HostName 192.0.2.25\n"
    "  User ubuntu\n"
    "  Port 2222\n",
    encoding="utf-8",
)
_cands = tunnel_kit.scan_ssh_config_hosts(
    config_path=_ssh_cfg,
    default_remote_port=10100,
    include_git_hosts=False,
    existing_targets=[],
)
check("OpenSSH ~/.ssh/config 发现过滤 Git 主机并解析真实目标",
      len(_cands) == 1 and _cands[0]["name"] == "dev-box"
      and _cands[0]["host"] == "192.0.2.25" and _cands[0]["port"] == 2222,
      repr(_cands))

_merged, _added = tunnel_ui.merge_discovered_targets([], _cands, default_remote_port=10100)
_merged2, _added2 = tunnel_ui.merge_discovered_targets(_merged, _cands, default_remote_port=10100)
check("发现导入合并去重且补齐默认远端端口 10100",
      len(_added) == 1 and _added[0]["remote_port"] == 10100 and len(_added2) == 0,
      repr((_added, _added2)))

# stop_adopted=False 硬红线：即使外部传 stop_adopted=True，也不得扫系统进程表
_adopted_called = []
_orig_stop_adopted = tunnel_kit.stop_adopted_processes
_orig_stop_target = M.stop_target
try:
    tunnel_kit.stop_adopted_processes = lambda *a, **k: _adopted_called.append((a, k)) or 0
    M.stop_target = lambda _t: (True, "stopped")
    M.TUNNEL_MANAGER.disconnect_target(t, stop_adopted=True)
    M.TUNNEL_MANAGER.disconnect_all(stop_adopted=True)
    check("TUNNEL_MANAGER 断开强制守住 stop_adopted=False（零进程表扫描）",
          _adopted_called == [], repr(_adopted_called))
finally:
    tunnel_kit.stop_adopted_processes = _orig_stop_adopted
    M.stop_target = _orig_stop_target

# 统一托盘子菜单包含发现主机、管理目标与密码推公钥专属入口，且隐藏重复巡检间隔子菜单
M.i18n.init("zh")
_tmenu = M.build_targets_menu()
_tlabels = [str(it.text) for it in _tmenu.items if isinstance(it.text, str)]
check("ssh 目标子菜单含 OpenSSH 发现主机、管理窗与密码推公钥扩展入口",
      any("发现本机 SSH 主机" in s for s in _tlabels)
      and any("管理隧道目标" in s for s in _tlabels)
      and M.i18n.t("menu_gen_token") in _tlabels
      and not any("巡检间隔" in s for s in _tlabels),
      repr(_tlabels))

# 唯一 Tk 线程常驻泵：打开 TunnelTabFrame 管理窗期间 ui_post_async 不死锁，销毁时清理引用
_async_ran = _th.Event()
_win_ok = {}


def _probe_mgr_window():
    M._open_tunnel_manager_window()
    tab = M._tunnel_mgr_win.get("tab")
    win = M._tunnel_mgr_win.get("win")
    _win_ok["alive"] = bool(win is not None and win.winfo_exists())
    _win_ok["verify"] = tab.verify_widgets() if tab is not None else ["missing"]
    _win_ok["stop_adopted"] = getattr(tab, "stop_adopted", None)
    # 模拟后台线程在窗口存活期间经 ui_post_async 回传 UI 更新
    _bg = _th.Thread(target=lambda: M.ui_post_async(lambda: _async_ran.set()), daemon=True)
    _bg.start()
    _bg.join(timeout=3.0)


M.ui_post(_probe_mgr_window)
_async_ok = _async_ran.wait(timeout=3.0)
M.ui_post(lambda: M._tunnel_mgr_win["win"].destroy() if M._tunnel_mgr_win.get("win") else None)
check("管理窗嵌入 TunnelTabFrame 且 stop_adopted=False，期间 ui_post_async 零死锁",
      _win_ok.get("alive") is True and _win_ok.get("verify") == []
      and _win_ok.get("stop_adopted") is False and _async_ok
      and M._tunnel_mgr_win.get("win") is None,
      repr((_win_ok, _async_ok, M._tunnel_mgr_win)))

check("temp dir cleaned up (no %TEMP% leak)", rmtree_cleanup(_TMP), str(_TMP))
print("TUNNEL HEAL TEST " + ("FAILED: " + ",".join(FAILS) if FAILS else "OK"), flush=True)
sys.exit(1 if FAILS else 0)
