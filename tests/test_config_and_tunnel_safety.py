# -*- coding: utf-8 -*-
"""配置原子持久化、密码传参安全、目标编辑回填与隧道自愈状态收敛回归测试。"""
import json
import os
import sys
import types
from pathlib import Path

from _cleanup import rmtree_cleanup, scratch_dir  # noqa: E402

_TMP = scratch_dir("ocx-safety-reg-")
os.environ["OPENCODEX_HELPER_DATA_DIR"] = _TMP
os.environ["OPENCODEX_HELPER_CONFIG"] = str(Path(_TMP) / "nested" / "config.json")

_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(_SRC))

import main as M  # noqa: E402
from template.tunnel_kit import tunnel_kit  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("  ok  " if ok else "  FAIL") + " " + name + ("  " + str(detail) if detail else ""),
          flush=True)
    if not ok:
        FAILS.append(name)


# ---------- 1. ensure_plink_hostkey 去 shell 注入 + 错密缓存清理 ----------
_captured_run = []
_orig_run_hidden = M.run_hidden
_orig_plink = M.PLINK_PATH
try:
    _fake_plink = Path(_TMP) / "plink.exe"
    _fake_plink.write_bytes(b"stub")
    M.PLINK_PATH = _fake_plink
    M.run_hidden = lambda cmd, **kw: _captured_run.append((cmd, kw))

    _t_pw = {"name": "vm-pw", "user": "alice", "host": "192.0.2.2", "port": 2222,
             "key": "", "remote_port": 10100, "enabled": True}
    _tricky_pw = 'p&a|s^s "word" %TEMP%'
    M.ensure_plink_hostkey(_t_pw, _tricky_pw)

    check("ensure_plink_hostkey invokes argv list without shell=True",
          len(_captured_run) == 1 and isinstance(_captured_run[0][0], list)
          and not _captured_run[0][1].get("shell", False),
          repr(_captured_run))
    check("special-char password passes verbatim as a single arg with stdin confirmation",
          len(_captured_run) == 1
          and _captured_run[0][0][2] == _tricky_pw
          and _captured_run[0][1].get("input") == "y\n",
          repr(_captured_run))
finally:
    M.run_hidden = _orig_run_hidden
    M.PLINK_PATH = _orig_plink

# 连接失败时清除密码缓存，防止错误密码永久锁死
_orig_probe = M.probe_target
_orig_kill = M.kill_target_procs
_orig_hostkey = M.ensure_plink_hostkey
_orig_subproc = M.subprocess
_orig_time = M.time
try:
    _t_badpw = {"name": "vm-badpw", "user": "bob", "host": "192.0.2.3", "port": 22,
                "key": "", "remote_port": 10100, "enabled": True}
    _k_badpw = M.target_key(_t_badpw)
    M._token_status[_k_badpw] = False
    M._pw_cache[_k_badpw] = "wrong-pass"
    M.probe_target = lambda _t: False
    M.kill_target_procs = lambda _t: None
    M.ensure_plink_hostkey = lambda _t, _pw: None
    M.subprocess = types.SimpleNamespace(
        Popen=lambda *a, **k: types.SimpleNamespace(terminate=lambda: None), DEVNULL=-3)
    M.time = types.SimpleNamespace(sleep=lambda _s: None, monotonic=M.time.monotonic)
    _ok, _ = M.start_target(_t_badpw)
    check("failed password tunnel start clears cached password",
          _ok is False and _k_badpw not in M._pw_cache, repr(M._pw_cache))
finally:
    M.probe_target = _orig_probe
    M.kill_target_procs = _orig_kill
    M.ensure_plink_hostkey = _orig_hostkey
    M.subprocess = _orig_subproc
    M.time = _orig_time


# ---------- 2. save_config 保留 start_tunnels_with_service、language 与未知键，原子写 ----------
_cfg_path = Path(M.CONFIG_PATH)
_cfg_path.parent.mkdir(parents=True, exist_ok=True)
_cfg_path.write_text(json.dumps({
    "language": "en",
    "custom_extra": {"keep": 1},
}, ensure_ascii=False, indent=2), encoding="utf-8")

M.CFG["start_tunnels_with_service"] = False
M.CFG.pop("language", None)
M.save_config()
_saved = json.loads(_cfg_path.read_text(encoding="utf-8"))
_left_tmps = [p.name for p in _cfg_path.parent.iterdir() if p.name.endswith(".tmp")]
check("save_config persists start_tunnels_with_service",
      _saved.get("start_tunnels_with_service") is False, repr(_saved))
check("save_config preserves existing language and unknown keys",
      _saved.get("language") == "en" and _saved.get("custom_extra") == {"keep": 1},
      repr(_saved))
check("save_config leaves no .tmp file behind", not _left_tmps, repr(_left_tmps))


# ---------- 3. dialog_edit_target 初始值回填与编辑目标后清理旧隧道 ----------
_fields = [
    ("名称", "name", "Ubuntu24.04"),
    ("用户名", "user", "ubuntu"),
    ("主机 / IP", "host", "192.0.2.10"),
    ("SSH 端口", "port", "22"),
    ("远端端口", "remote_port", "10100"),
]
_sample_t = {"name": "ProdVM", "user": "ops", "host": "198.51.100.3", "port": 2222, "remote_port": 10200}
_init_edit = M._target_dialog_init(_fields, _sample_t)
_init_add = M._target_dialog_init(_fields, None)
check("edit dialog populates name/user/host/port/remote_port",
      _init_edit == {"name": "ProdVM", "user": "ops", "host": "198.51.100.3",
                     "port": "2222", "remote_port": "10200"},
      repr(_init_edit))
check("add dialog populates defaults",
      _init_add == {"name": "Ubuntu24.04", "user": "ubuntu", "host": "192.0.2.10",
                    "port": "22", "remote_port": "10100"},
      repr(_init_add))

# 编辑改变 host/port 后停止旧隧道并清理旧 target_key 缓存
_old_proc = types.SimpleNamespace(pid=99999, terminated=False)
_old_proc.terminate = lambda: setattr(_old_proc, "terminated", True)
_t_edit = {"name": "VM1", "user": "u1", "host": "192.0.2.10", "port": 22,
           "key": "", "remote_port": 10100, "enabled": True}
_old_k = M.target_key(_t_edit)
M._tunnel_procs[_old_k] = _old_proc
M._state[_old_k] = True
M._token_status[_old_k] = True
M._pw_cache[_old_k] = "secret"
M._heal[_old_k] = {"streak": 2, "next_retry": 0.0}
M._apply_target_edit(_t_edit, {**_t_edit, "host": "192.0.2.11"}, icon=None)
check("editing target host stops old tunnel and purges old key caches",
      _old_proc.terminated is True
      and _old_k not in M._tunnel_procs
      and _old_k not in M._state
      and _old_k not in M._token_status
      and _old_k not in M._pw_cache
      and _old_k not in M._heal,
      "terminated=%s state=%r" % (_old_proc.terminated, M._state))

# 仅修改 remote_port 或取消启用时同样停止旧隧道
_p_rport = types.SimpleNamespace(pid=99998, terminated=False)
_p_rport.terminate = lambda: setattr(_p_rport, "terminated", True)
_t_rport = {"name": "VM2", "user": "u2", "host": "192.0.2.12", "port": 22,
            "key": "", "remote_port": 10100, "enabled": True}
_k_rport = M.target_key(_t_rport)
M._tunnel_procs[_k_rport] = _p_rport
M._state[_k_rport] = True
M._apply_target_edit(_t_rport, {**_t_rport, "remote_port": 10200}, icon=None)
check("editing target remote_port stops old tunnel",
      _p_rport.terminated is True and _k_rport not in M._tunnel_procs and M._state.get(_k_rport) is False,
      "terminated=%s state=%r" % (_p_rport.terminated, M._state.get(_k_rport)))

_p_dis = types.SimpleNamespace(pid=99997, terminated=False)
_p_dis.terminate = lambda: setattr(_p_dis, "terminated", True)
M._tunnel_procs[_k_rport] = _p_dis
M._state[_k_rport] = True
M._apply_target_edit(_t_rport, {**_t_rport, "enabled": False}, icon=None)
check("disabling target in edit stops old tunnel",
      _p_dis.terminated is True and _k_rport not in M._tunnel_procs and M._state.get(_k_rport) is False,
      "terminated=%s state=%r" % (_p_dis.terminated, M._state.get(_k_rport)))


# ---------- 4. monitor_loop 自愈成功后保留连通态且不误报断开 ----------
class _FakeIcon:
    def __init__(self):
        self.notified = []

    def notify(self, msg, title=None):
        self.notified.append(msg)


_t_heal = {"name": "HealVM", "user": "u", "host": "192.0.2.20", "port": 22,
           "key": "k.pem", "remote_port": 10100, "enabled": True}
_k_heal = M.target_key(_t_heal)

_orig_targets = M.CFG["targets"]
_orig_probe2 = M.probe_target
_orig_start2 = M.start_target
_orig_refresh = M.refresh_icon
try:
    M.CFG["targets"] = [_t_heal]
    M._token_status[_k_heal] = True
    M._state[_k_heal] = True
    M._heal[_k_heal] = {"streak": tunnel_kit.DEFAULTS["confirm_n"] - 1, "next_retry": 0.0}
    M.probe_target = lambda _t: False

    def _fake_reconnect(tt):
        M._state[M.target_key(tt)] = True
        return True, "connected"

    M.start_target = _fake_reconnect
    M.refresh_icon = lambda _ic: None

    _ic = _FakeIcon()
    M._monitor_step(_ic, first=False)
    check("monitor step keeps state=True after successful heal and resets streak",
          M._state.get(_k_heal) is True and M._heal[_k_heal]["streak"] == 0,
          "state=%r heal=%r" % (M._state.get(_k_heal), M._heal.get(_k_heal)))
    check("monitor step does not emit false disconnect notification after heal",
          not _ic.notified, repr(_ic.notified))

    # 原先离线，自愈成功后通知已连接
    M._state[_k_heal] = False
    M._heal[_k_heal] = {"streak": tunnel_kit.DEFAULTS["confirm_n"] - 1, "next_retry": 0.0}
    _ic2 = _FakeIcon()
    M._monitor_step(_ic2, first=False)
    check("offline target healed notifies connected",
          M._state.get(_k_heal) is True and len(_ic2.notified) == 1
          and M.i18n.t("tunnel_connected", "HealVM") in _ic2.notified[0],
          repr(_ic2.notified))

    # 高退避（600s）下自愈成功后，next_retry 同步收缩至 backoff_start_s（30s）档位且保留防风暴窗口
    M._heal[_k_heal] = {
        "streak": tunnel_kit.DEFAULTS["confirm_n"] - 1,
        "backoff": tunnel_kit.DEFAULTS["backoff_max_s"],
        "next_retry": 0.0,
    }
    _healed_hi = M.ensure_target_healed(_t_heal)
    _rem = M._heal[_k_heal]["next_retry"] - M.time.monotonic()
    _start_s = tunnel_kit.DEFAULTS["backoff_start_s"]
    check("high-backoff heal shrinks next_retry to backoff_start_s while keeping cooldown",
          _healed_hi is True
          and M._heal[_k_heal]["streak"] == 0
          and M._heal[_k_heal]["backoff"] == _start_s
          and 0.0 < _rem <= _start_s + 1.0,
          "healed=%r backoff=%r rem=%.2fs" % (_healed_hi, M._heal[_k_heal]["backoff"], _rem))
finally:
    M.CFG["targets"] = _orig_targets
    M.probe_target = _orig_probe2
    M.start_target = _orig_start2
    M.refresh_icon = _orig_refresh


# ---------- 5. 模板新能力接线：AUTOSTART_TARGET / temp_kit.sweep 保活主日志 / 图标坐标 ----------
import app_params as AP  # noqa: E402
from template import temp_kit as TK  # noqa: E402
from template.paths import LOG_PATH as _OCX_LOG_PATH  # noqa: E402

check("app_params pins AUTOSTART_TARGET to runtime",
      getattr(AP, "AUTOSTART_TARGET", None) == "runtime")

# _state_icon 箭头右翼顶点修复验证：镜像对称（左右两翼在 y=30*f 齐平）
_icon_img = AP._state_icon(64, (76, 175, 80, 255), tunnel=False)
check("_state_icon right arrow wing is symmetric with left wing",
      _icon_img.getpixel((42, 32)) == (76, 175, 80, 255)
      and _icon_img.getpixel((22, 32)) == (76, 175, 80, 255),
      "left=%r right=%r" % (_icon_img.getpixel((22, 32)), _icon_img.getpixel((42, 32))))

# temp_kit.sweep 清旧临时目录后，LOG_DIR 主日志仍可持续写入
_sweep_scratch = Path(_TMP) / "isolated-scratch"
_sweep_scratch.mkdir(parents=True, exist_ok=True)
_saved_scratch_env = os.environ.get("OPENCODEX_HELPER_SCRATCH_DIR")
os.environ["OPENCODEX_HELPER_SCRATCH_DIR"] = str(_sweep_scratch)
try:
    _app_temp_root = TK.temp_root()
    _app_temp_root.mkdir(parents=True, exist_ok=True)
    _stale_dir = _app_temp_root / "stale-20250101-000000-xyz987"
    _stale_dir.mkdir(parents=True, exist_ok=True)
    (_stale_dir / "old.txt").write_text("stale", encoding="utf-8")
    _old_ts = M.time.time() - (TK.MAX_AGE_SEC + 7200)
    os.utime(_stale_dir / "old.txt", (_old_ts, _old_ts))
    os.utime(_stale_dir, (_old_ts, _old_ts))

    M._log("before-ocx-temp-sweep")
    _swept_n = TK.sweep(log=M._log)
    M._log("after-ocx-temp-sweep")
    _log_body = _OCX_LOG_PATH.read_text(encoding="utf-8", errors="replace") if _OCX_LOG_PATH.is_file() else ""
    check("temp_kit.sweep removes stale temp dir and keeps main log writable",
          _swept_n >= 1 and not _stale_dir.exists()
          and "before-ocx-temp-sweep" in _log_body
          and "after-ocx-temp-sweep" in _log_body,
          "swept=%d exists=%r after_ok=%r" % (
              _swept_n, _stale_dir.exists(), "after-ocx-temp-sweep" in _log_body))
finally:
    if _saved_scratch_env is None:
        os.environ.pop("OPENCODEX_HELPER_SCRATCH_DIR", None)
    else:
        os.environ["OPENCODEX_HELPER_SCRATCH_DIR"] = _saved_scratch_env


# ---------- 6. probe_target：超时判死、缺失保现态、JSON 解析 ----------
_t_probe = {"name": "ProbeVM", "user": "u", "host": "192.0.2.30", "port": 22,
            "key": "k.pem", "remote_port": 10100, "enabled": True}
_k_probe = M.target_key(_t_probe)
_orig_run_hidden2 = M.run_hidden
try:
    M._token_status[_k_probe] = True
    M._state[_k_probe] = True

    # 超时必须判 False，不能误亮绿灯
    def _timeout_run(cmd, **_kw):
        raise M.subprocess.TimeoutExpired(cmd=cmd, timeout=10)

    M.run_hidden = _timeout_run
    check("probe_target returns False on TimeoutExpired",
          M.probe_target(_t_probe) is False)

    # 本地命令缺失（FileNotFoundError）保持当前状态
    def _missing_bin(_cmd, **_kw):
        raise FileNotFoundError("ssh not found")

    M.run_hidden = _missing_bin
    M._state[_k_probe] = True
    _keep_true = M.probe_target(_t_probe)
    M._state[_k_probe] = False
    _keep_false = M.probe_target(_t_probe)
    check("probe_target preserves current state on FileNotFoundError",
          _keep_true is True and _keep_false is False,
          "true=%r false=%r" % (_keep_true, _keep_false))

    # 远端 /healthz JSON 带空格与非 opencodex 服务校验
    M.run_hidden = lambda _cmd, **_kw: types.SimpleNamespace(
        returncode=0, stdout='  {"status": "ok", "service": "opencodex", "port": 10100}\n', stderr="")
    check("probe_target parses formatted JSON healthz response",
          M.probe_target(_t_probe) is True)

    M.run_hidden = lambda _cmd, **_kw: types.SimpleNamespace(
        returncode=0, stdout='{"service": "other"}', stderr="")
    check("probe_target rejects non-opencodex service JSON",
          M.probe_target(_t_probe) is False)

    M.run_hidden = lambda _cmd, **_kw: types.SimpleNamespace(
        returncode=0, stdout="not-json", stderr="")
    check("probe_target rejects malformed non-JSON body",
          M.probe_target(_t_probe) is False)
finally:
    M.run_hidden = _orig_run_hidden2


# ---------- 7. ocx_health 超时放宽至 6 秒 + 连续 3 次失败防抖 + 显式停服复位 ----------
check("OCX_HEALTH_TIMEOUT relaxed to at least 6 seconds",
      M.OCX_HEALTH_TIMEOUT >= 6, repr(M.OCX_HEALTH_TIMEOUT))

_orig_ocx_health = M.ocx_health
_orig_refresh_ic = M.refresh_icon
_orig_run_ocx = M.run_ocx
try:
    _refresh_cnt = {"n": 0}
    M.refresh_icon = lambda _ic: _refresh_cnt.__setitem__("n", _refresh_cnt["n"] + 1)
    M._ocx_state.update({"ok": True, "port": 10100, "safety": "protected"})
    M._ocx_fail_streak = 0

    M.ocx_health = lambda: {"ok": False, "port": None, "safety": None}
    r1 = M.refresh_ocx_state(None)
    r2 = M.refresh_ocx_state(None)
    check("ocx_health debounce keeps online during first 2 transient misses",
          r1["ok"] is True and r2["ok"] is True and M._ocx_fail_streak == 2 and _refresh_cnt["n"] == 0,
          "r1=%r r2=%r streak=%d refreshes=%d" % (r1, r2, M._ocx_fail_streak, _refresh_cnt["n"]))

    # 单次成功清零失败计数
    M.ocx_health = lambda: {"ok": True, "port": 10100, "safety": "protected"}
    r_ok = M.refresh_ocx_state(None)
    check("single healthy probe clears ocx fail streak",
          r_ok["ok"] is True and M._ocx_fail_streak == 0, repr(M._ocx_fail_streak))

    # 连续 3 次失败才切离线并刷新图标
    M.ocx_health = lambda: {"ok": False, "port": None, "safety": None}
    M.refresh_ocx_state(None)
    M.refresh_ocx_state(None)
    r3 = M.refresh_ocx_state(None)
    check("3 consecutive misses flip ocx_state offline and refresh tray",
          r3["ok"] is False and M._ocx_state["ok"] is False and _refresh_cnt["n"] == 1,
          "r3=%r refreshes=%d" % (r3, _refresh_cnt["n"]))

    # 显式停服立即复位计数与离线状态
    M._ocx_state.update({"ok": True, "port": 10100, "safety": "protected"})
    M._ocx_fail_streak = 2
    M.run_ocx = lambda _args, _to=60: types.SimpleNamespace(returncode=0, stdout="", stderr="")
    _stop_ok, _stop_msg = M.ocx_stop_service()
    check("explicit ocx_stop_service resets fail streak and updates offline state immediately",
          _stop_ok is True and M._ocx_fail_streak == 0 and M._ocx_state["ok"] is False,
          "ok=%r streak=%d state=%r" % (_stop_ok, M._ocx_fail_streak, M._ocx_state))
finally:
    M.ocx_health = _orig_ocx_health
    M.refresh_icon = _orig_refresh_ic
    M.run_ocx = _orig_run_ocx


# ---------- 8. _perform_quit 零猴补丁 + 异步防重入 on_quit + 统一 MENU_SIG ----------
_main_src = (Path(__file__).resolve().parents[1] / "src" / "main.py").read_text(encoding="utf-8")
check("apply_pending_update_and_quit has zero confirm_quit_dialog monkey-patching",
      "tray_kit.confirm_quit_dialog =" not in _main_src)
import ast as _ast  # noqa: E402
_main_tree = _ast.parse(_main_src)
_update_menu_calls = [
    node.lineno for node in _ast.walk(_main_tree)
    if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute)
    and node.func.attr == "update_menu"
]
check("only rebuild_menu calls icon.update_menu directly",
      len(_update_menu_calls) == 1, repr(_update_menu_calls))

_saved_tray_icon = M._TRAY_ICON
_saved_pending = M.PENDING_UPDATE_CMD
_saved_launch = M.update_helper.launch_pending_cmd
_saved_confirm_fn = M.tray_kit.confirm_quit_dialog
try:
    _quit_ic = types.SimpleNamespace(stopped=False)
    _quit_ic.stop = lambda: setattr(_quit_ic, "stopped", True)
    M._TRAY_ICON = _quit_ic
    M.PENDING_UPDATE_CMD = r"C:\tmp\probe-apply.bat"
    _launched_apply = []
    M.update_helper.launch_pending_cmd = lambda cmd=None, log=None: _launched_apply.append(cmd) or True
    M.apply_pending_update_and_quit()
    check("apply_pending_update_and_quit uses _perform_quit without touching confirm_quit_dialog",
          _quit_ic.stopped is True
          and _launched_apply == [r"C:\tmp\probe-apply.bat"]
          and M.tray_kit.confirm_quit_dialog is _saved_confirm_fn,
          "stopped=%r launched=%r" % (_quit_ic.stopped, _launched_apply))

    # on_quit 异步防重入
    import threading as _th  # noqa: E402
    _entered = _th.Event()
    _release = _th.Event()
    _confirm_calls = {"n": 0}

    def _blocking_confirm(*_a, **_k):
        _confirm_calls["n"] += 1
        _entered.set()
        _release.wait(timeout=3.0)
        return {"go": False, "stop_service": False}

    M.tray_kit.confirm_quit_dialog = _blocking_confirm
    _w1 = M.on_quit(_quit_ic, None)
    assert _entered.wait(timeout=3.0)
    _w2 = M.on_quit(_quit_ic, None)
    _release.set()
    if _w1 is not None:
        _w1.join(timeout=3.0)
    check("on_quit runs asynchronously and ignores concurrent re-entry",
          _w1 is not None and _w2 is None and _confirm_calls["n"] == 1,
          "w1=%r w2=%r calls=%d" % (_w1, _w2, _confirm_calls["n"]))
finally:
    M._TRAY_ICON = _saved_tray_icon
    M.PENDING_UPDATE_CMD = _saved_pending
    M.update_helper.launch_pending_cmd = _saved_launch
    M.tray_kit.confirm_quit_dialog = _saved_confirm_fn


# ---------- 9. generate_token_for_target 复用已有密钥且工作线程部署 ----------
_fake_home = Path(_TMP) / "fake-home"
_fake_ssh = _fake_home / ".ssh"
_fake_ssh.mkdir(parents=True, exist_ok=True)
_helper_key = _fake_ssh / "id_ed25519_opencodex_helper"
_helper_pub = _fake_ssh / "id_ed25519_opencodex_helper.pub"
_helper_key.write_text("PRIVATE-STUB\n", encoding="utf-8")
_helper_pub.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITEST opencodex-helper\n", encoding="utf-8")

_t_tok = {"name": "TokVM", "user": "u", "host": "192.0.2.40", "port": 22,
          "key": "", "remote_port": 10100, "enabled": True}
_orig_home_fn = Path.home
_orig_confirm_tok = M._confirm_generate_token
_orig_ask_pw2 = M.ask_password
_orig_hostkey2 = M.ensure_plink_hostkey
_orig_run_hidden3 = M.run_hidden
try:
    _seen_cmds_tok = []
    _deploy_threads = []
    Path.home = classmethod(lambda cls: _fake_home)
    M._confirm_generate_token = lambda _t: True
    M.ask_password = lambda _t: "pw-reuse-test"
    M.ensure_plink_hostkey = lambda _t, _pw: None

    def _fake_tok_run(cmd, **_kw):
        _seen_cmds_tok.append(list(cmd))
        _deploy_threads.append(M.threading.current_thread().name)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    M.run_hidden = _fake_tok_run
    _tok_ok, _tok_msg = M.generate_token_for_target(_t_tok)
    check("generate_token_for_target reuses existing helper keypair without calling ssh-keygen",
          _tok_ok is True
          and _t_tok["key"] == str(_helper_key)
          and len(_seen_cmds_tok) == 1
          and M.SSH_KEYGEN not in _seen_cmds_tok[0][0],
          "ok=%r key=%r cmds=%r" % (_tok_ok, _t_tok["key"], _seen_cmds_tok))
    check("generate_token_for_target runs heavy deploy off the Tk UI thread",
          bool(_deploy_threads) and _deploy_threads[0] != M._UI_THREAD_NAME,
          repr(_deploy_threads))
finally:
    Path.home = _orig_home_fn
    M._confirm_generate_token = _orig_confirm_tok
    M.ask_password = _orig_ask_pw2
    M.ensure_plink_hostkey = _orig_hostkey2
    M.run_hidden = _orig_run_hidden3


# ---------- 10. kill_target_procs wait+kill 兜底、可唤醒 monitor_loop、空 targets 保活 ----------
_t_kill = {"name": "KillVM", "user": "u", "host": "192.0.2.50", "port": 22,
           "key": "", "remote_port": 10100, "enabled": True}
_k_kill = M.target_key(_t_kill)

class _StubStubbornProc:
    def __init__(self):
        self.pid = 55555
        self.terminated = False
        self.killed = False
        self.waits = 0

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.waits += 1
        if not self.killed:
            raise M.subprocess.TimeoutExpired(cmd="ssh", timeout=timeout)
        return 0

    def kill(self):
        self.killed = True

_sp_stub = _StubStubbornProc()
M._tunnel_procs[_k_kill] = _sp_stub
M.kill_target_procs(_t_kill)
check("kill_target_procs waits and escalates to kill() on TimeoutExpired",
      _sp_stub.terminated and _sp_stub.killed and _sp_stub.waits == 2,
      "term=%r kill=%r waits=%d" % (_sp_stub.terminated, _sp_stub.killed, _sp_stub.waits))

# 可唤醒 monitor_loop（先探后等）：首轮立即可探，且改间隔后 < 1.5 秒立即唤醒执行下一轮
_orig_step = M._monitor_step
_orig_interval = M.CFG.get("probe_interval_sec", 600)
try:
    _first_ev = M.threading.Event()
    _woke_ev = M.threading.Event()
    _step_cnt = {"n": 0}

    def _count_step(_ic, _first):
        _step_cnt["n"] += 1
        if _step_cnt["n"] == 1:
            _first_ev.set()
        else:
            _woke_ev.set()

    M._monitor_step = _count_step
    M._monitor_stop.clear()
    M._monitor_wake.clear()
    M.CFG["probe_interval_sec"] = 600
    _mon_t = M.threading.Thread(target=M.monitor_loop, args=(None,), daemon=True)
    _mon_t.start()
    _first_ok = _first_ev.wait(timeout=1.5)
    _t0_wake = M.time.monotonic()
    M.save_config_set_probe(types.SimpleNamespace(notify=lambda *_a: None, update_menu=lambda: None), None, 20)
    _woke_ok = _woke_ev.wait(timeout=1.5)
    _dt_wake = M.time.monotonic() - _t0_wake
    M._monitor_stop.set()
    M._monitor_wake.set()
    _mon_t.join(timeout=1.5)
    check("monitor_loop probes first then wakes promptly when probe interval changes",
          _first_ok and _woke_ok and _step_cnt["n"] >= 2 and _dt_wake < 1.5 and not _mon_t.is_alive(),
          "first=%r woke=%r n=%d dt=%.2fs" % (_first_ok, _woke_ok, _step_cnt["n"], _dt_wake))
finally:
    M._monitor_step = _orig_step
    M.CFG["probe_interval_sec"] = _orig_interval
    M._monitor_stop.clear()
    M._monitor_wake.clear()

# load_config()：显式空 targets=[] 保持为空，不强行复活硬编码演示目标
_cfg_p = Path(M.CONFIG_PATH)
_cfg_p.write_text(json.dumps({"targets": [], "local_port": 10100}), encoding="utf-8")
_loaded_empty = M.load_config()
check("load_config preserves explicit empty targets=[] without resurrecting demo target",
      _loaded_empty["targets"] == [], repr(_loaded_empty["targets"]))

_cfg_p.write_text(json.dumps({"local_port": 10100}), encoding="utf-8")
_loaded_missing = M.load_config()
check("load_config still seeds default target only when targets key is missing",
      len(_loaded_missing["targets"]) == 1, repr(_loaded_missing["targets"]))

# ask_password 经 ui_post 封送到唯一 Tk 线程
_orig_pw_dlg = M._ask_password_dialog
try:
    _pw_threads = []
    M._ask_password_dialog = lambda _t: (_pw_threads.append(M.threading.current_thread().name), "pw-ui")[1]
    _got_pw = M.ask_password(_t_kill)
    check("ask_password marshals dialog onto dedicated ocx-ui thread",
          _got_pw == "pw-ui" and _pw_threads == [M._UI_THREAD_NAME],
          "pw=%r threads=%r" % (_got_pw, _pw_threads))
finally:
    M._ask_password_dialog = _orig_pw_dlg

# 同目标并发 start_target 由按 key 目标锁串行化，不遗留孤儿进程
_t_race = {"name": "RaceVM", "user": "u", "host": "192.0.2.60", "port": 22,
           "key": "k.pem", "remote_port": 10100, "enabled": True}
_k_race = M.target_key(_t_race)
_orig_probe_r = M.probe_target
_orig_popen_r = M.subprocess.Popen
_orig_sleep_r = M.time.sleep
try:
    _spawn_count = {"n": 0}
    _up = {"v": False}
    _first_entered = M.threading.Event()
    _allow_finish = M.threading.Event()

    def _race_probe(_t):
        return _up["v"]

    def _race_popen(*_a, **_kw):
        _spawn_count["n"] += 1
        _first_entered.set()
        _allow_finish.wait(timeout=3.0)
        _up["v"] = True
        return types.SimpleNamespace(pid=77777, terminate=lambda: None, wait=lambda timeout=None: 0)

    M._token_status[_k_race] = True
    M._state[_k_race] = False
    M._tunnel_procs.pop(_k_race, None)
    M.probe_target = _race_probe
    M.subprocess.Popen = _race_popen
    M.time.sleep = lambda _s: None

    _r_out = []
    _th1 = M.threading.Thread(target=lambda: _r_out.append(M.start_target(_t_race)))
    _th2 = M.threading.Thread(target=lambda: _r_out.append(M.start_target(_t_race)))
    _th1.start()
    assert _first_entered.wait(timeout=2.0)
    _th2.start()
    _orig_sleep_r(0.05)
    _allow_finish.set()
    _th1.join(timeout=3.0)
    _th2.join(timeout=3.0)
    check("per-target lock serializes concurrent start_target without spawning duplicate tunnel",
          _spawn_count["n"] == 1 and len(_r_out) == 2 and M._state.get(_k_race) is True,
          "spawns=%d out=%r" % (_spawn_count["n"], _r_out))
finally:
    M.probe_target = _orig_probe_r
    M.subprocess.Popen = _orig_popen_r
    M.time.sleep = _orig_sleep_r
    M._tunnel_procs.pop(_k_race, None)

# scan_all_tokens 完成后必置位 _token_scan_done，供启动编排带超时等待
_orig_targets_sc = M.CFG["targets"]
_orig_scan_one = M.scan_target_token
try:
    M.CFG["targets"] = [_t_race]
    M.scan_target_token = lambda _t: False
    M._token_scan_done.clear()
    M.scan_all_tokens()
    check("scan_all_tokens sets _token_scan_done event for boot orchestration",
          M._token_scan_done.is_set() and M._token_status.get(_k_race) is False
          and "_token_scan_done.wait(" in _main_src)
finally:
    M.CFG["targets"] = _orig_targets_sc
    M.scan_target_token = _orig_scan_one

check("temp dir cleaned up (no %TEMP% leak)", rmtree_cleanup(_TMP), str(_TMP))
print("CONFIG AND TUNNEL SAFETY TEST " + ("FAILED: " + ",".join(FAILS) if FAILS else "OK"), flush=True)
sys.exit(1 if FAILS else 0)
