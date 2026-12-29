# -*- coding: utf-8 -*-
"""正常启动路径存活（工程·smoke不绕行 / 单实例·smoke不绕）：跑**真正的 main()**，只把重资源换成替身。

回归背景：诊断参数（`--smoke`）曾绕过正常启动路径，于是"冒烟全绿、工具其实打不开"
能长期共存。本测试走 main() 正常分支，断言守卫放行后启动序列真的推进：日志出现
`startup`、`migrate_autostart` 被调用、开局扫描/探测都启动了。

实例隔离：import main 之前重定向数据根与配置。SSH 探测、本地 HTTP 健康
检查、托盘与监控循环全部打桩——本测试只验证启动骨架，不触网、不占锁。
"""
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from _cleanup import rmtree_cleanup, scratch_dir  # noqa: E402

_TMP = scratch_dir("ocx-startup-test-")
os.environ["OPENCODEX_HELPER_DATA_DIR"] = _TMP
os.environ["OPENCODEX_HELPER_CONFIG"] = str(Path(_TMP) / "config.json")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import main as M  # noqa: E402
from template.paths import LOG_PATH  # noqa: E402
from template.update_helper.update_helper import (  # noqa: E402
    TEMP_PREFIX,
    failed_marker_path,
    pop_failed_update_note as real_pop,
    sweep_stale_update_dirs as real_sweep,
)

FAILS = []


def check(name, ok, detail=""):
    print(("  ok  " if ok else "  FAIL") + " " + name + ("  " + detail if detail else ""),
          flush=True)
    if not ok:
        FAILS.append(name)


# ---- 0) update_helper 两条自证：先验模板件的真实语义（此时还没打桩） --------------------
# sweep 只清一小时前的：伪造一个 TEMP 根，老目录该没、新目录和无关目录该留。
_fake_temp = Path(_TMP) / "fake-temp"
_fake_temp.mkdir()
_old = _fake_temp / (TEMP_PREFIX + "old")
_fresh = _fake_temp / (TEMP_PREFIX + "fresh")
_unrelated = _fake_temp / "unrelated-dir"
for _d in (_old, _fresh, _unrelated):
    _d.mkdir()
_now = time.time()
os.utime(_fresh, (_now, _now))
os.utime(_unrelated, (_now, _now))
os.utime(_old, (_now - 7200, _now - 7200))

_saved_tempdir = tempfile.tempdir
tempfile.tempdir = str(_fake_temp)   # 只改扫到哪个 TEMP 根，逻辑本身不动
try:
    _removed = real_sweep(max_age=3600.0)
finally:
    tempfile.tempdir = _saved_tempdir

check("sweep removes only stale update dirs (older than 1h)",
      _removed == 1 and not _old.exists() and _fresh.exists() and _unrelated.exists(),
      "removed=%s old=%s fresh=%s other=%s" % (_removed, _old.exists(),
                                               _fresh.exists(), _unrelated.exists()))

# 失败 marker 读一次即删：第二次启动不该再提示。
_home = Path(_TMP) / "marker-home"
_home.mkdir()
_upd = _home / "update-stage"
_upd.mkdir()
_marker = failed_marker_path(_upd)
_marker.write_text("rc=1 apply.cmd rollback", encoding="utf-8")
_first = real_pop(_upd)
_second = real_pop(_upd)
check("failed marker reported once, then deleted (silent on 2nd start)",
      bool(_first) and not _marker.exists() and _second == "",
      "first=%r second=%r marker=%s" % (_first, _second, _marker.exists()))

# ---- 0b) paths 1.1.4（MUST-WIRE）：真语义 —— dev 态必须**不取句柄**且**说明原因** --
# 量的是模板件本身（跑在打桩之前，不是替身）。dev 态下"本实例"是 python.exe，给它加
# "不可删除"既无意义、又会让开发机的 Python 升级莫名失败；而**沉默地跳过**会让下一个人
# 以为保护生效了——所以理由必须落进日志。
_dev_log = []
_dev_ret = M.paths.hold_exe_delete_guard(log=_dev_log.append)
check("exe-delete-guard is a no-op in dev mode and says why (never silent)",
      _dev_ret is False and any("dev mode" in str(m) for m in _dev_log),
      "ret=%r log=%r" % (_dev_ret, _dev_log))


# ---- 1) 启动骨架：跑真正的 main()，重资源换替身 ------------------------------
CALLS = {"autostart": 0, "scans": 0, "probes": 0, "monitors": 0}
ORDER = []          # update_helper 两条接线的调用顺序
NOTIFIES = []       # 托盘实际发出的文案


class _Icon:
    def __init__(self, *a, **k):
        ORDER.append("tray")      # 托盘创建这个**时点**要可见（exe-delete-guard 的顺序断言要用）
        self.menu = k.get("menu")

    def run(self, setup=None):
        if setup:
            setup(self)

    def stop(self):
        pass

    def update_menu(self):
        pass

    def notify(self, *a, **k):
        NOTIFIES.append(a[0] if a else "")


def _started(key):
    def _run(*_a, **_k):
        CALLS[key] += 1
    return _run


M.tray_kit.acquire_single_instance = lambda *_a, **_k: True
M.pystray.Icon = _Icon
# paths 1.1.4（MUST-WIRE）：守卫必须在**托盘创建之前**被调用——顺序就是那条契约
# 本身（README：晚一步，那一步的窗口期就没有保护）。替身签名**照抄生产**
# （`hold_exe_delete_guard(log=print)`）；写成 `lambda *a, **k` 会连"传错参数"也收下。
M.paths.hold_exe_delete_guard = lambda log=print: ORDER.append("guard") or True
M.autostart.migrate_autostart = lambda **k: CALLS.__setitem__("autostart", CALLS["autostart"] + 1)
M.scan_all_tokens = _started("scans")
M.initial_probe_all = _started("probes")
M.monitor_loop = _started("monitors")
M.ocx_monitor_loop = _started("monitors")
M.ocx_health = lambda: {"ok": False, "port": None, "safety": None}
# 隔离外部服务与隧道：测试启动骨架绝不能在后台真正执行 ocx start 或起真实隧道
M.run_ocx = lambda args, timeout=60: None
M.start_target = lambda t: (False, "stub")


class _StubServiceLink:
    def __init__(self, **_kw):
        self._cb = None

    def on_ready(self, cb):
        self._cb = cb

    def ensure_running(self, timeout=60.0, abort_event=None, interval=0.5):
        return False, "stubbed"


M.service_link.ServiceLink = _StubServiceLink
M.update_helper.check_update = (
    lambda current_version, force=False, repo=None, lang=None, *, log=None, base_url=None, allow_web_fallback=True:
    {"newer": False, "latest": "", "current": current_version}
)
# update_helper 接线：清 TEMP 残包 + 取上次失败 marker。返回中文串（模板件），工具只用它的真值。
# 替身签名**照抄生产实现**（J 坑：替身比生产宽容 = 制造假绿）。生产是
# `sweep_stale_update_dirs(max_age=3600.0)` 与 `pop_failed_update_note(update_dir, log=...)`；
# 写成 `lambda *a, **k` 会连"传错参数"一起收下，等于把契约错误盖住。宁严勿宽。
SWEEP_EXTRA = []
M.update_helper.sweep_stale_update_dirs = (
    lambda max_age=3600.0, extra_dirs=None: (
        SWEEP_EXTRA.append(extra_dirs), ORDER.append("sweep"), 3
    )[2])
_REAL_POP = M.update_helper.pop_failed_update_note     # 留给下面的真 marker 端到端用例
M.update_helper.pop_failed_update_note = (
    lambda update_dir, log=lambda *a: None: ORDER.append("note") or "上次自动更新失败")

rc = M.main()

text = LOG_PATH.read_text(encoding="utf-8", errors="replace") if LOG_PATH.exists() else ""
check("main() returned 0 (guard passed)", rc == 0, "rc=%r" % (rc,))
check("startup sequence reached (log has startup)",
      any("startup" in line for line in text.splitlines()), repr(text.splitlines()[:2]))
check("migrate_autostart called on startup", CALLS["autostart"] == 1, repr(CALLS))
check("initial token scan and probe started",
      CALLS["scans"] == 1 and CALLS["probes"] == 1, repr(CALLS))
check("startup wiring order: delete-guard, sweep, failed-note, then tray",
      ORDER == ["guard", "sweep", "note", "tray"], repr(ORDER))
check("startup sweep passes UPDATE_DIR in extra_dirs",
      bool(SWEEP_EXTRA) and M.UPDATE_DIR in (SWEEP_EXTRA[0] or []), repr(SWEEP_EXTRA))
check("duplicate-launch watcher started (show.request consumer)",
      any(t.name == "ocx-show-watch" for t in threading.enumerate()),
      str([t.name for t in threading.enumerate()]))
check("failed-update note is surfaced through the i18n table",
      NOTIFIES == [M.i18n.t("notify_update_failed_prev")], repr(NOTIFIES))
check("log written inside the isolated data dir", str(LOG_PATH).startswith(_TMP),
      str(LOG_PATH))

# 程序本体目录只有一个来源（paths.APP_DIR）：main.py 曾自行再派生一份（开发态 = src/），
# 冻结态碰巧重合所以从未暴露；dev 下 PLINK_PATH 取不到。§目录结构 dev 态锚定纪律要求路径断言
# 落在测试里，而不是靠人记得。
from template.paths import APP_DIR as _PATHS_APP_DIR  # noqa: E402
check("APP_DIR has a single source (paths, not a local re-derivation)",
      M.APP_DIR == _PATHS_APP_DIR, "%s vs %s" % (M.APP_DIR, _PATHS_APP_DIR))
check("plink resolves in dev mode", Path(M.PLINK_PATH).is_file(), str(M.PLINK_PATH))

# ---- 真 marker 端到端（上面那条用的是替身，这里把它换回真函数）--------------
# `log` 契约冲突 —— 模板 update_helper 按 print 形态调用
# `log("previous update failed:", detail)`，而工具的 log 只收一个参数 ⇒ 只要失败 marker
# 存在，启动就 TypeError。替身永远测不出来，必须真跑一次。
from template.update_helper.update_helper import failed_marker_path  # noqa: E402
from template.paths import UPDATE_DIR as _UPDATE_DIR  # noqa: E402

_marker = failed_marker_path(_UPDATE_DIR)
_marker.parent.mkdir(parents=True, exist_ok=True)
_marker.write_text("rc=16 robocopy failed", encoding="utf-8")
M.update_helper.pop_failed_update_note = _REAL_POP
NOTIFIES.clear()
try:
    M.main()
except Exception as exc:                      # noqa: BLE001 - 失败要变成一条红断言
    check("real failed-marker start does not raise", False, "%s: %s" % (type(exc).__name__, exc))
check("real update.failed marker is surfaced on the next start",
      M.i18n.t("notify_update_failed_prev") in NOTIFIES, repr(NOTIFIES))
check("real update.failed marker is consumed (read once, then deleted)",
      not _marker.is_file(), str(_marker))

NOTIFIES.clear()
try:
    M.main()
except Exception as exc:                      # noqa: BLE001
    check("second start with no marker does not raise", False, "%s: %s" % (type(exc).__name__, exc))
check("second start stays silent (read-once, no repeat nag)",
      M.i18n.t("notify_update_failed_prev") not in NOTIFIES, repr(NOTIFIES))

check("temp dir cleaned up (no %TEMP% leak)", rmtree_cleanup(_TMP), str(_TMP))
print("STARTUP PATH TEST " + ("FAILED: " + ",".join(FAILS) if FAILS else "OK"), flush=True)
sys.exit(1 if FAILS else 0)
