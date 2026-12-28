# -*- coding: utf-8 -*-
"""opencodex-helper 隧道编排薄壳：复用 template.tunnel_kit.TunnelManager。

职责边界：
- 主干 OpenSSH 反向隧道命令构造、~/.ssh/config 主机发现导入、免密连通性探测、
  本地私钥与 OpenSSH Agent 扫描全部复用 `template.tunnel_kit 0.4.0`；
- 停止与断开严格执行 `stop_adopted=False`（仅终止本助手持有的 OWNED 句柄，不扫系统进程表）；
- 兼容 opencodex-helper 专属的 `bin/plink.exe` 密码兜底与 `/healthz` JSON (`service == "opencodex"`) 探活契约。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Callable

from template.tunnel_kit import tunnel_kit


def healthz_ok(stdout: str | None) -> bool:
    """解析远端 /healthz JSON 响应，确认服务标识为 opencodex。"""
    if not stdout:
        return False
    try:
        data = json.loads(str(stdout).strip())
    except (ValueError, TypeError):
        return False
    return isinstance(data, dict) and data.get("service") == "opencodex"


def build_ssh_args(
    target: dict[str, Any],
    extra: list[str] | None = None,
    *,
    connect_timeout: int = 6,
) -> list[str]:
    """构造 OpenSSH 探测/令牌扫描命令行（优先使用系统全路径 ssh.exe）。"""
    args = [
        tunnel_kit.resolve_ssh_exe(),
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={int(connect_timeout)}",
        "-o", "StrictHostKeyChecking=accept-new",
        "-p", str(int(target.get("port", 22) or 22)),
    ]
    key_path = str(target.get("key") or "").strip()
    if key_path:
        args += ["-i", str(Path(key_path).expanduser())]
    if extra:
        extra_list = list(extra)
        conn = tunnel_kit.target_connection(target)
        if conn and "--" not in extra_list and conn in extra_list:
            extra_list.insert(extra_list.index(conn), "--")
        args += extra_list
    return args


def build_key_tunnel_cmd(
    target: dict[str, Any],
    *,
    local_port: int = 10100,
    connect_timeout: int = 6,
) -> list[str]:
    """构造密钥型 OpenSSH 反向隧道长连接命令行（远端监听收紧至 127.0.0.1）。"""
    auth = [
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={int(connect_timeout)}",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    key_path = str(target.get("key") or "").strip()
    if key_path:
        auth += ["-i", str(Path(key_path).expanduser())]
    spec = {
        "host": tunnel_kit.target_connection(target),
        "port": int(target.get("port", 22) or 22),
        "remote_port": int(target.get("remote_port", 10100) or 10100),
        "local_host": "127.0.0.1",
        "local_port": int(local_port or 10100),
    }
    rev = tunnel_kit.build_reverse_args(spec, remote_bind="127.0.0.1")
    return [tunnel_kit.resolve_ssh_exe()] + auth + [*rev[:-1], "--", rev[-1]]


class OcxTunnelManager(tunnel_kit.TunnelManager):
    """封装 `template.tunnel_kit.TunnelManager` 的 opencodex-helper 适配器。"""

    def __init__(
        self,
        *,
        local_port_getter: Callable[[], int],
        remote_probe_fn: Callable[[dict[str, Any], int], bool],
        state_getter: Callable[[dict[str, Any]], bool],
        token_status_getter: Callable[[dict[str, Any]], bool | None],
        connect_fn: Callable[[dict[str, Any]], tuple[bool, str]],
        disconnect_fn: Callable[[dict[str, Any]], tuple[bool, str]],
        probe_once_fn: Callable[[bool], None] | None = None,
        rescan_tokens_fn: Callable[[], None] | None = None,
        wake_fn: Callable[[], None] | None = None,
        on_change: Callable[[dict[str, Any]], None] | None = None,
        lang: str = "zh",
        log: Callable[..., None] = lambda *a: None,
    ) -> None:
        self._state_getter = state_getter
        self._token_status_getter = token_status_getter
        self._connect_fn = connect_fn
        self._disconnect_fn = disconnect_fn
        self._probe_once_fn = probe_once_fn
        self._rescan_tokens_fn = rescan_tokens_fn
        self._wake_fn = wake_fn
        super().__init__(
            local_port_getter=local_port_getter,
            default_local_port=10100,
            default_remote_port=10100,
            health_path="/healthz",
            health_expected='"service":"opencodex"',
            health_method="GET",
            remote_bind="127.0.0.1",
            local_health_fn=lambda _lp: True,
            remote_probe_fn=remote_probe_fn,
            on_change=on_change,
            lang=lang,
            log=log,
        )

    def set_lang(self, lang: str) -> None:
        self._lang = "en" if str(lang).lower().startswith("en") else "zh"

    def sync_targets_quiet(self, targets: list[dict[str, Any]]) -> None:
        """静默同步目标快照到基类缓存（供菜单构图读取，不反向触发 on_change 递归）。"""
        saved_cb = self._on_change
        self._on_change = None
        try:
            self.sync_targets(targets)
        finally:
            self._on_change = saved_cb

    def sync_target_state(
        self,
        target: dict[str, Any],
        online: bool,
        *,
        error: str = "",
        emit: bool = True,
    ) -> None:
        """同步单条目标在线状态到基类缓存，供 tunnel_ui 表格与托盘子菜单展示。"""
        key = self.target_key(target)
        st = tunnel_kit.STATE_OWNED if online else tunnel_kit.STATE_NONE
        with self._lock:
            entry = self._states.setdefault(
                key,
                {
                    "name": target.get("name") or target.get("host") or key,
                    "connected": False,
                    "state": tunnel_kit.STATE_NONE,
                    "last_error": "",
                    "enabled": bool(target.get("enabled", True)),
                },
            )
            entry["name"] = target.get("name") or target.get("host") or key
            entry["enabled"] = bool(target.get("enabled", True))
            entry["connected"] = bool(online)
            entry["state"] = st
            entry["last_error"] = str(error or "")
        if emit:
            self._emit_change()

    def summary(self) -> dict[str, Any]:
        """汇总目标状态、在线计数与密钥可用性（与 main._state / _token_status 双向对齐）。"""
        snap = super().summary()
        with self._lock:
            targets_by_key = {self.target_key(t): copy.deepcopy(t) for t in self._targets}
        items = snap.get("items") or []
        online = 0
        for item in items:
            raw = targets_by_key.get(item.get("key", ""), item)
            is_online = bool(self._state_getter(raw))
            item["connected"] = is_online
            if is_online and item.get("state") == tunnel_kit.STATE_NONE:
                item["state"] = tunnel_kit.STATE_OWNED
            elif not is_online:
                item["state"] = tunnel_kit.STATE_NONE
            tok = self._token_status_getter(raw)
            if tok is True:
                item["has_key"] = True
            elif tok is False:
                item["has_key"] = False
            if item.get("enabled", True) and is_online:
                online += 1
        snap["online"] = online
        snap["any_connected"] = online > 0
        return snap

    def wake(self) -> None:
        super().wake()
        if self._wake_fn is not None:
            try:
                self._wake_fn()
            except Exception as exc:  # noqa: BLE001
                self._log("tunnel wake callback failed:", exc)

    def connect_target(
        self,
        target: dict[str, Any],
        *,
        wait_verify_s: float = 5.0,
        announce: bool = True,
    ) -> tuple[bool, str]:
        del wait_verify_s, announce
        key = self.target_key(target)
        with self._lock:
            self._wanted[key] = True
        ok, msg = self._connect_fn(target)
        actual_online = bool(ok) or bool(self._state_getter(target))
        self.sync_target_state(target, actual_online, error="" if actual_online else msg)
        return actual_online, msg

    def disconnect_target(
        self,
        target: dict[str, Any],
        *,
        stop_adopted: bool = False,
        local_port: int | None = None,
        clear_wanted: bool = True,
        announce: bool = True,
    ) -> None:
        """仅停止本助手持有的 OWNED 句柄（忽略外部 stop_adopted=True 请求，守住有界清理红线）。"""
        del stop_adopted, local_port, announce
        key = self.target_key(target)
        with self._lock:
            if clear_wanted:
                self._wanted[key] = False
            runner = self._runners.get(key)
        if runner is not None:
            try:
                runner.stop_owned_only()
                runner.fail_streak = 0
                runner.last_action = 0.0
            except Exception as exc:  # noqa: BLE001
                self._log("runner stop_owned_only failed:", exc)
        self._disconnect_fn(target)
        actual_online = bool(self._state_getter(target))
        self.sync_target_state(target, actual_online)

    def disconnect_all(self, *, stop_adopted: bool = False, local_port: int | None = None) -> None:
        del stop_adopted, local_port
        with self._lock:
            targets = [copy.deepcopy(t) for t in self._targets]
        for target in targets:
            if str(target.get("host") or "").strip():
                self.disconnect_target(target, stop_adopted=False)

    def connect_all_enabled(self) -> tuple[bool, str]:
        with self._lock:
            targets = [
                copy.deepcopy(t)
                for t in self._targets
                if t.get("enabled", True) and str(t.get("host") or "").strip()
            ]
        if not targets:
            return False, (
                "未配置已启用的目标" if self._lang == "zh" else "No enabled tunnel targets"
            )
        errors: list[str] = []
        for target in targets:
            ok, detail = self.connect_target(target)
            if not ok:
                errors.append(f"{target.get('name') or target.get('host')}: {detail}")
        if errors:
            sep = "；" if self._lang == "zh" else "; "
            return False, sep.join(errors)
        return True, (
            f"已连接 {len(targets)} 条隧道"
            if self._lang == "zh"
            else f"Connected {len(targets)} tunnel(s)"
        )

    def probe_and_heal_once(self, *, auto_heal: bool = True, announce: bool = True) -> dict[str, Any]:
        del announce
        if self._probe_once_fn is not None:
            self._probe_once_fn(auto_heal)
        return self.summary()

    def scan_keys(self) -> list[str]:
        keys = super().scan_keys()
        if self._rescan_tokens_fn is not None:
            try:
                self._rescan_tokens_fn()
            except Exception as exc:  # noqa: BLE001
                self._log("rescan_tokens callback failed:", exc)
        self._emit_change()
        return keys
