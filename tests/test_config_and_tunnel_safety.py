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

    _t_pw = {"name": "vm-pw", "user": "alice", "host": "10.0.0.2", "port": 2222,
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
    _t_badpw = {"name": "vm-badpw", "user": "bob", "host": "10.0.0.3", "port": 22,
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
    ("用户名", "user", "xzy_admin"),
    ("主机 / IP", "host", "192.168.190.128"),
    ("SSH 端口", "port", "22"),
    ("远端端口", "remote_port", "10100"),
]
_sample_t = {"name": "ProdVM", "user": "ops", "host": "10.1.2.3", "port": 2222, "remote_port": 10200}
_init_edit = M._target_dialog_init(_fields, _sample_t)
_init_add = M._target_dialog_init(_fields, None)
check("edit dialog populates name/user/host/port/remote_port",
      _init_edit == {"name": "ProdVM", "user": "ops", "host": "10.1.2.3",
                     "port": "2222", "remote_port": "10200"},
      repr(_init_edit))
check("add dialog populates defaults",
      _init_add == {"name": "Ubuntu24.04", "user": "xzy_admin", "host": "192.168.190.128",
                    "port": "22", "remote_port": "10100"},
      repr(_init_add))

# 编辑改变 host/port 后停止旧隧道并清理旧 target_key 缓存
_old_proc = types.SimpleNamespace(pid=99999, terminated=False)
_old_proc.terminate = lambda: setattr(_old_proc, "terminated", True)
_t_edit = {"name": "VM1", "user": "u1", "host": "10.0.0.10", "port": 22,
           "key": "", "remote_port": 10100, "enabled": True}
_old_k = M.target_key(_t_edit)
M._tunnel_procs[_old_k] = _old_proc
M._state[_old_k] = True
M._token_status[_old_k] = True
M._pw_cache[_old_k] = "secret"
M._heal[_old_k] = {"streak": 2, "next_retry": 0.0}
M._apply_target_edit(_t_edit, {**_t_edit, "host": "10.0.0.11"}, icon=None)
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
_t_rport = {"name": "VM2", "user": "u2", "host": "10.0.0.12", "port": 22,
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


_t_heal = {"name": "HealVM", "user": "u", "host": "10.0.0.20", "port": 22,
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

check("temp dir cleaned up (no %TEMP% leak)", rmtree_cleanup(_TMP), str(_TMP))
print("CONFIG AND TUNNEL SAFETY TEST " + ("FAILED: " + ",".join(FAILS) if FAILS else "OK"), flush=True)
sys.exit(1 if FAILS else 0)
