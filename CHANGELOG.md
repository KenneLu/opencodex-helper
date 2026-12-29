# Changelog

All notable changes to opencodex-helper are documented here.
The tagging convention matches the versions in this file.

## Unreleased

- **公共模板升级至 `diy-tool-kit v1.1.1`（更新防限频抗勿扰 + 单源打包 + 本地真包 OTA 预演与预检）**：
  - 托盘与启动更新检查透传 `lang` 与 `log`（享受模板 `ETag` 304 免扣配额、限频冷却短路与公开页面兜底）；`check_update_menu` 接入 `update_ui 1.3.0` 单飞防重入与线程安全 `on_dialog` 兜底提示；
  - 补齐标准 `release.bat` 预检发版脚本；`.github/workflows/release.yml` 切换为模板单源打包 `package_release.py`（`--layout nested`）并纳入第一档本地真包 OTA 预演与 PowerShell 退出码守卫；测试与构建注入 `DIY_TOOL_NO_DIALOG=1`。

## 1.2.14
- **接入 `diy-tool-kit v1.0.1` 统一 OpenSSH 隧道编排与发现导入**：推进 `src/template` 借条至 `8cd6362`（`tunnel_kit 0.4.0` / `tunnel_ui 1.1.0` / `icons 2.2.0`），新增薄壳 `src/tunnel_manager.py` 复用 `TunnelManager`、系统全路径 OpenSSH 命令行与 `~/.ssh/config` 主机发现/免密连通测试/一键导入，同时保留 `bin/plink.exe` 作为受登记的密码兜底与一键推公钥专属扩展，并始终执行 `stop_adopted=False`（仅终止本助手持有的 OWNED 句柄）。
- **常驻 Tk 队列泵与统一托盘/管理窗交互**：将唯一 `ocx-ui` 线程升级为常驻隐藏 `tk.Tk()` + 25ms `after` 队列泵（保留同步 `ui_post` 并新增非阻塞 `ui_post_async` 消除弹窗后台回调死锁）；托盘「ssh 目标」子菜单切换为 `tunnel_ui.build_tunnel_menu_items`（收敛原顶层重复项，保留底部密码推公钥入口），支持直达主机发现弹窗与按需单实例 `TunnelTabFrame` 管理窗，`_menu_signature()` 并入 `menu_signature_part()`，`monitor_loop` 升级为先探后等 + 即时唤醒。
- **高清 16px–64px 角标与公开仓脱敏**：`src/app_params.py` 切换为 2 参尺寸感知绘制器 + `template.icons.tunnel_badge_artist` / `draw_tunnel_badge` 重生成全套状态帧；清理 `config.json`、源码、测试与双语 README 中的演示占位地址为 RFC 5737 文档网段与出厂空列表，同步更新 `build.bat`、CI 工作流与回归单测。

## 1.2.13
- **密码主机密钥确认去 shell 注入与错密缓存清理**：`ensure_plink_hostkey` 改为参数列表直接调用 `plink.exe` 并通过 stdin 发送确认，消除 `cmd.exe` 特殊字符解析风险；连接或公钥部署失败时自动清除对应目标的内存密码缓存。
- **模板共享能力接入与启动清扫**：`src/app_params.py` 声明 `AUTOSTART_TARGET = "runtime"` 并修正 `_state_icon` 箭头右翼顶点坐标；配置原子写接入 `template.config_kit.save_json_config`，重复启动移交接入 `template.tray_kit` 公共函数；启动期接入 `temp_kit.sweep(log=_log)` 与 `update_helper.sweep_stale_update_dirs(extra_dirs=[UPDATE_DIR])`。
- **健康探测、自愈与隧道生命周期加固**：`probe_target` 区分本机命令缺失（保留现态）与网络超时（明确判不健康），远端 `/healthz` 改用 `json.loads()` 校验 `service == "opencodex"`；`ocx_health` 超时放宽至 6 秒并增加连续 3 次失败防抖（单次成功与显式停服均复位计数），全文件用 `_lock` 保护 `_ocx_state`；密钥反向隧道收紧远端绑定为 `127.0.0.1`；按目标加锁串行化启停、启动编排等待令牌扫描完成事件（带超时）、`kill_target_procs` 补充等待与超时强杀兜底；`ensure_target_healed` 自愈成功后同步重置计数与退避窗口，`monitor_loop` 改为可唤醒等待使刷新间隔修改立即生效。
- **UI 线程安全与退出交互优化**：`ask_password` 经 `ui_post` 封送到唯一 Tk 线程；`generate_token_for_target` 复用已存在的助手密钥对避免交互覆盖阻塞，并将密钥生成与公钥部署迁出 Tk 线程；抽取 `_perform_quit` 供确认退出与立即更新共用并移除运行时猴补丁，`on_quit` 迁出托盘回调线程并防重入；统一所有菜单刷新走 `MENU_SIG`；修正退出勾选框文案与 `load_config` 显式空 `targets` 保活逻辑。
- **构建脚本、依赖清单与测试隔离清理**：补齐 `requirements.txt` 与 CI 保持一致，`build.bat` 随包交付 `CHANGELOG.md` 与 `LICENSE`；移除 `.cache/` 遗留日志并在 `.gitignore` 忽略；`build.bat` 清理非 ASCII 注释、使用绝对路径调用 PowerShell 且改由 `PATH` / `PYTHON_EXE` 解析 Python；补齐测试隔离并扩充回归测试。

## 1.2.12
- **崩溃日志与临时目录治理升级**：模板借条更新至 `786273a`（`temp_kit 1.1.0`），启动失败日志落盘至 `logs/crash/` 并在首选目录不可写时兜底至 `%TEMP%\opencodex-helper\crash\`，补齐临时目录泄漏检查与自检脚本。VERSION 1.2.11 -> 1.2.12。

## 1.2.11
- **模板引用更新到 diy-tool-kit 55f627e**（2026-11-05）：`src/template` 借条 `e779e30` -> `55f627e`，纳入 `update_ui` 模态下载对话框约定（调用方不得加固定业务超时）与 `ota_test` 断言加固。VERSION 1.2.10 -> 1.2.11。

## 1.2.10
- **检查更新统一为消息流程（模板 update_ui 1.1.0）**（2026-10-26）：点「检查更新」先提示「正在检查更新…」，1 秒后真正查询，再按结果发消息；下载仍走统一进度弹窗。

## 1.2.9
- **统一「下载并更新」交互（模板 update_ui 1.0.1 + update_helper 1.5.3）**（2026-10-26）：移除 ocx 私有的「后台静默下载 + 完成气泡」形态：点击下载立即弹窗显示进度条，完成后刷新为「更新已下载完成」并给出「立即更新 / 稍后更新」，明确说明需退出软件才能应用；立即更新=退出并拉起替换脚本（跳过二次确认，弹窗里已明确同意退出），稍后更新=退出托盘时自动执行。另随模板修 OTA 替换链（静置/快速重试/无 Robocopy 黑窗）。

## 1.2.8
- **在线更新修复 + 命名规则（模板 update_helper 1.5.1）**（2026-10-26）：模板修复包根解析（按内容判定，目录名/版本号不作判据），并确立“安装目录、exe、发布 zip 内层都不携带版本号”的规则——版本写进 exe 的 PE 文件属性（FileVersion/ProductVersion），发布 zip 采用稳定 `opencodex-helper/` 目录；发布前新增 OTA 布局门禁与 PE 版本门禁，新增模板自带本地 OTA 验收（已挂进 build.bat 与 CI）。旧版更新器无法自救，本版需手动替换一次。

## 1.2.7
- Template pointer upgraded to diy-tool-kit v1.0.0 (docs split + CLI/tray guidance).

## Unreleased
- **Chinese menu text: missing half-width space between Han characters and Latin words + machine gate** (2026-10-20, i18n-spacing). Two user-visible tray menu items were missing the half-width space between the Han word and the Latin word `ssh` (the "start all tunnels" and "stop all tunnels" entries). They now read `启动全部 ssh 隧道` / `停止全部 ssh 隧道`; the English table already read `Start all ssh tunnels` / `Stop all ssh tunnels` and was verified (no change). A full audit of user-visible text — every `src/main.py` non-docstring string literal plus every `locales/zh.json` value (tray menu, dialogs, tray balloons, notifications) — found no other Han↔Latin adjacency; the only Chinese literal in `main.py` is `APP_NAME = "opencodex 助手"`, which is already spaced. Regression gate added to `tests/test_i18n_keys.py`: it scans every zh table value for a Han character immediately adjacent to a Latin letter (`[\u4e00-\u9fff][A-Za-z]|[A-Za-z][\u4e00-\u9fff]`) and fails on any hit. Format placeholders (`%s` etc.), URLs, commands, code and paths keep their exact spelling — symbols are not Latin letters, so they are naturally out of scope; numeric+unit wording is not enforced. The exemption whitelist is documented but intentionally empty (format placeholders / command fragments only), because adding an entry is a deliberate pass for a whole class of text. The gate ships with discriminant self-checks (non-empty scan surface; a synthetic known-bad value built by deleting the space before `ssh` is caught; the correctly spaced form is not) and an assertion that the English table is English apart from the intentional bilingual `menu_language` toggle. Run against the pre-fix table, the same scan flags exactly `menu_start_all` / `menu_stop_all` — the gate is proven against the real regression rather than asserted. VERSION 1.2.5 -> 1.2.6.
- **Restricted-environment startup hardening: log fail-open + silent duplicate launch + readable tray failure** (2026-10-20, startup-fail-open). User report: double-clicking `release\opencodex-helper-1.2.4\opencodex-helper.exe` produced a raw PyInstaller traceback. (a) **Logging is fail-open**: `template/log_kit` raises when the log file cannot be opened (`PermissionError` on a read-only/sandboxed `%LOCALAPPDATA%`, or the path held by another instance), and the module-level `get_logger` call was unguarded — the process died before the GUI existed. It now uses the template's `make_logger` inside a `try`: on failure the tool degrades to no-op `_log(*parts)` / `open_log_dir()` closures (print contract kept), prints `log init failed: <reason>` to stderr, records the reason in `LOG_INIT_ERROR`, and startup continues. The same fail-open was applied to the second landmine on that path — `load_config()` → `paths.seed_config()` → `LOG_DIR.mkdir()` (also unguarded; data-area seed failure now prints `user dirs seed failed: …` and falls back to defaults). The template borrow (`src/template`) was **not** modified; both guards are tool-side in `src/main.py`. `on_open_log` now calls the template `open_log_dir` closure (the no-op one in degraded mode) instead of re-running the failing mkdir/startfile itself; `--smoke` prints `log dir` / `log init` so the frozen package can prove the state. Regression: `tests/test_log_failopen.py` (subprocess import with the data-area `log` pre-created as a regular file → exit 0, no Traceback, visible failure signal; plus a writable-root negative control). (b) **A duplicate launch is silent**: `main()` no longer calls `tray_kit.warn_duplicate_instance()` (a modal MessageBox users read as an error). It writes `show.request` into the user data root — the same request-file convention as the family `quit.request` — and returns 0. The resident instance's new `show_watch_loop` (1 s poll, started only after the tray exists) consumes the file, deletes it and calls `TRAY_ICON.notify()` with the i18n "already running" text. The tool has no `--quit` entry point, so no priority changes were needed there; the kernel single-instance semantics are untouched. Regression: `tests/test_duplicate_launch.py` (write/consume/no-op/again-notify plus a real `main()` duplicate branch asserting no modal at all), and `tests/test_startup_path.py` now also asserts the watcher thread is started. (c) **A tray-creation failure is readable**: `TRAY_ICON.run()` used to be called unguarded, so a restricted terminal/sandbox/remote session produced the PyInstaller traceback. New `run_tray(icon, setup)` catches it, writes a best-effort crash log (`LOG_DIR/startup-error.log` → program folder → `%TEMP%`, first writable wins), prints the text to stderr, shows a `MessageBoxW` with actionable Chinese/English text (restricted environment, start it by double-clicking in Explorer, restart Explorer/Windows, plus the traceback tail for the maintainer) and returns exit code 2; `main_entry()` applies the same readable form to any other startup exception, and headless entry points (`--smoke`, `--lang-audit`) never show a dialog. Regression: `tests/test_tray_failure.py`. i18n keys added to both tables (`notify_already_running`, `startup_failure_title`, `startup_failed_headline`, `tray_failed_*`, `log_dir_unwritable_note`, `failure_detail_hint`). README (both languages) documents the new duplicate-launch and failure-dialog behaviour. VERSION 1.2.4 -> 1.2.5.
- **Tray icon state semantics moved to four states (service health × tunnel connectivity)** (2026-10-19, icon-state-semantics): the icon was two-state and tunnel-only (`connected` green / `disconnected` grey), so "helper up but the opencodex service not started" and "service healthy but no tunnel" looked the same. It is now driven by the same pure function as reme-helper, `_tray_state_key(ocx_ok, tunnels)` → `ok` / `ok_tunnel` / `down` / `down_tunnel`, mapped in the single write point `rebuild_menu()` through the kit's `tray_icons.set_state` (dedup kept; `_menu_signature()` already carried `_ocx_state`, so service-health changes already triggered a redraw — only the mapping was missing). The initial icon now uses the same function instead of a hard-coded `"disconnected"`, closing the "service healthy but first frame grey" window. Drawing: `src/app_params.py` extends `_state_icon(size, color, tunnel=False)` with reme-helper badge geometry (`#f5c211` fill, white outline, diameter 0.26×canvas, outline 0.03×canvas); `ok`/`ok_tunnel` keep the existing green `(76,175,80)`, `down`/`down_tunnel` use opaque grey `#6c757d` (family-consistent; no alpha variant). Assets: `resources/icons/{connected,disconnected}` removed and regenerated as four states + `default` (5 states × 5 sizes). `tests/test_tray_icons.py` now also asserts the four-state truth table with negative controls, the key-set/asset-dir identity, the single write point, no old state keys and `_menu_signature` still containing `_ocx_state`. Frozen `--smoke` prints the state keys and loads each state at 16 px, so "the four-state assets shipped with the package" is machine-proven. Known limits: a passive yellow-badge flip can lag by one tunnel probe interval (600 s default) while service health is polled every 5 s. VERSION 1.2.3 -> 1.2.4.
- **Template modules migrated from copied files to a git submodule borrow** (2026-10-19, Wave 2): the `src/template/` copies are retired and replaced by `git submodule add https://github.com/KenneLu/my-diy-tool-template.git src/template`, pinned at kit commit `c600cec` (one source for all family modules). Tool-difference parameters — `APP_ID` / `APP_NAME` / `AUTOSTART_KEY` / `REPO_OWNER` / `REPO_NAME` / `EXE_NAME` and the icon draw functions `ICON_DRAW` (was `_draw_icon`) plus `ICON_STATE_ARTISTS` (was `_state_icon`, connected/disconnected) — moved 1:1 into the tool-owned card `src/app_params.py`, which `template.appconfig` imports at runtime (`try: import app_params`). `VERSION` is deliberately **not** in the card: `src/main.py` remains the single source. `build.bat`: retired the `conformance_check.py` temp-leak segment that went away with the copy model, kept the `sync_check.py` borrow gate, and added `src\app_params.py` to the compile gate. CI: both workflows (`tests.yml`, `release.yml`) now check out with `submodules: recursive` (a bare checkout would fail the compile/import gates now that `src/template` is a borrow) and their `py_compile` lists include `src/app_params.py`. No runtime behavior change.

## 1.2.3
- **Semantic IDs across docs, comments and bat annotations** (2026-10-08, W9): single-letter reference codes (criterion IDs, spec section anchors, checklist entry IDs, bat step tags) replaced with semantic names throughout; machine-facing checker interface now uses kebab-case slugs. Documentation/comment/naming layer only - no runtime behavior change; gate re-run green (conformance 0 FAIL, sync 0 drift, full-suite compile pass).

## 1.2.2
- **Quit no longer stops tunnels when the checkbox is unticked** (2026-09-20, user report; unticked-no-destructive). `on_quit` split the cleanup into `if stop_tunnels: kill...` / else: terminate every OWNED handle - so an unticked box still tore down the tunnels this tool had started. The root cause was reading G4.2 clause 3 (the scope rule: only attached instances, never a blanket signature sweep) as the trigger condition; clause 5 is what decides whether to clean at all, and it says: unticked = service and tunnels outlive the tray. dsh/reme never had this bug because they fold both into a single if <checkbox>: with a log-only else. Guard: template criterion unticked-no-destructive.
- **probe_target fails open** (2026-09-20). Its return value decides kill_target_procs, so "the probe itself broke" (missing ssh, timeout) must not be folded into "definitely unhealthy" - that is "I am broken, so I tear down the user's tunnel", the opposite of the family rule that a guard must fail open. Now: a non-zero exit from a probe that did run still means unhealthy; an exception (the probe never ran) logs and returns True. Guard: template criterion probe-fail-open.
- **Startup self-identification** (判据·启动自证): the startup line is followed by the resolved data root and config path, and the log-wrapper name was aligned (`_log` is now recognised by the criterion anchor).
- **VERSION 1.2.1 -> 1.2.2.**
- **English mode: the quit dialog and the duplicate-launch popup still showed Chinese** (2026-09-19
  defect, found by extending the 回归·i18n覆盖 scan surface to the call sites). `tray_kit.confirm_quit_dialog`
  and `warn_duplicate_instance` are **pure-mechanism** helpers - their docstring (2.0.2)
  states that an i18n-enabled tool must pass `title`/`body_text`/`confirm_text`/`cancel_text` as
  `t()` entries and that the built-in Chinese wording is only a compatibility default for old call
  sites. Both of our call sites passed **no text argument at all**, so the defaults leaked: in
  English mode the quit dialog body and its buttons - and the duplicate-launch popup body - were
  still Chinese. The rich dialog was the worse half: the **native fallback** used a translated
  `quit_native_text`, i.e. the degraded path was localised while the normal path was not.
  Fix: pass `body_text`/`confirm_text`/`cancel_text`, and `message=` on the popup. The dialog body
  **reuses the existing `quit_native_text`** (it is already control-agnostic and carries the app
  name) instead of adding a same-text `quit_confirm_body` - one sentence must not have two sources.
  Three keys added (`quit_confirm_yes`/`quit_confirm_no`/`dup_running`); `title` is deliberately
  **not** passed, because the template falls back to `app_name`, which is already correct in both
  languages.
  Regression: `tests/test_i18n_keys.py` (new) - a static assertion that every `i18n.t("<literal>")`
  key exists in **both** tables, with three self-checks (non-empty scan surface / a known-bad key is
  caught / a known-good key is not), because `t()` returns the **key name itself** for a missing key
  and the build's i18n gate only covers 9 core keys - so a forgotten key ships as visible key text
  with every gate green. `build.bat` picks the suite up automatically (`for %%t in (tests\test_*.py)`).
- **Module-copy hygiene in the same batch: six `__init__.py` carried the template's own header form**
  (raw byte copies, including the template's `# TEMPLATE-MODULE:` line and its stale-looking
  `TEMPLATE-VER`), so the provenance link back to the template path was missing - and 判据·派发头齐 accepts
  both header forms, so no gate would have reported it. Translated to `# TEMPLATE-FROM: ...`, first
  line only, each copy keeping **its own file's** version (not the sibling module's).
  `update_helper.py` was re-copied from the template byte-exactly as well (the 1.4.4 change was
  docstring prose only, zero code).
- **Quit no longer fails closed when the dialog chain is unavailable** (2026-09-19 defect: the
  tool could not be exited at all, only killed from Task Manager). `tkinter.Tk()` raising
  `TclError` - a hollowed `_internal/`, i.e. no usable `init.tcl` - made both the rich dialog and
  the native `askyesno` fallback fail, and the old code folded "chain unavailable" (`None`) and
  "user cancelled" (`{"go": False}`) into a single `return`: a broken dialog chain therefore
  silently cancelled the quit. The decision is now three-way - user said yes / user cancelled /
  chain unavailable - and the third one logs one line and **quits normally with the tunnels left
  running**. This is not a default-yes: the confirmation dialog is untouched and an explicit
  cancel still does not quit. Regression: `tests/test_quit_fail_open.py`, verified red against the
  pre-fix code, gated by `build.bat`.
  **Absorption obligation (a registration, not an exemption):** this is a local, inline fix; once
  `tray_kit` ships a unified fail-open quit form, switch to calling the shared module (per B4
  principle 3).
- **Registered: `modules/service_link` is an evaluated, inline-equivalent difference - a form gap, not a capability gap**
  (lead ruling: keep the inline form now, evaluate adoption next round). The ownership handling is
  inline here: `_tunnel_procs` holds the OWNED tunnel handles, the quit path stops exactly those and
  leaves externally started tunnels alone, and the signature-based sweep runs only when the persisted
  `quit_stop_tunnels` checkbox is ticked (default off). That is why the template README's "ocx kills
  by signature on exit" is now a **historical** counter-example, not the current behaviour. What is
  missing is the template module's *shape* (`refresh` / `can_start` / `state` / `spectators` in one
  object), not the behaviour. Adopting it means editing the start/stop/quit paths, which the user can
  see, so it is deliberately kept out of the current GUI-verification window. **Follow-up obligation
  (a registration, not an exemption):** next round, either adopt `service_link` (copy the file, inject
  the `probe` / `launch` / `terminate` / `graceful` / `adopt_pid` callbacks) or record a verifiable
  reason why the inline form is better - per B4 principle 3 and the two allowed-difference premises.
- **The tray menu is now rebuilt only when something it displays actually changed**.
  Every state change used to call `icon.update_menu()` unconditionally, and
  pystray rebuilds by `DestroyMenu` + `CreatePopupMenu` - so a rebuild while the menu
  was open yanked it out from under the cursor (the "loses focus while you slide down
  it" symptom). The tool now feeds a tuple of everything the menu shows into
  `tray_kit.MenuSignature`; the rebuild only happens on a signature change, and when
  the menu is open it is **deferred** to a 1.5 s catch-up thread (`menu_refresh_loop`).
  A `menu_is_open()` probe (the `GUI_INMENUMODE` flag scanned across this process's
  threads, with the `#32768` system-menu window class as a fallback) answers "is it
  open". The signature is written against `build_menu()` item by item - language,
  status/URL text, every `enabled`/`checked` driver - because **a field missing from
  the signature means that field changing never refreshes the menu**.
- Template resync: `modules/log_kit` -> 1.0.3 (`log` is now print-shaped, `def
  log(*parts)`, which is the contract `update_helper`/`tray_kit` have always called it
  with) and `modules/paths/README.md` copied byte-for-byte (the `process_pending_update`
  deprecation notice).
- **All Tk work now goes through one dedicated thread** (/落地·入口骨架). The dialogs were
  opened from `threading.Thread` workers (so the tray stays responsive while the user
  types), which meant building and destroying a Tk interpreter **on a worker thread** -
  that works only by accident on some `_tkinter` builds and breaks on others. `ui_post()`
  marshals a callable onto a single long-lived Tk thread and blocks for its result, so
  the only thing crossing a thread boundary is a plain Python object. `tk.Tk()` is now
  reached from exactly one thread in the whole process: the dsh.cmd picker, the quit
  confirm (both the rich dialog and the native fallback), and clipboard access.
  The thread is **started on demand**, not from `main()` - the first version started it
  only in `main()`, and `test_update_chain` (which calls `quit_menu()` without ever
  running `main()`) then **hung forever** on `done.wait()`. `ui_post` also runs inline
  when it is already on the Tk thread, so a re-entrant post cannot self-deadlock.
- Tests: new `tests/test_ui_marshal.py` pins all of that - the result comes back, an
  exception reaches the caller, every call lands on the **same** dedicated thread, a
  re-entrant post resolves, and the thread exists without `main()` ever running. Each
  case runs under a watchdog so a deadlock is reported as a red assertion instead of
  hanging the gate.
- **Test scratch roots moved out of `%TEMP%`; cleanup is now asserted, not assumed**
  (lead rulings R1/R2, after 15 modal Windows Script Host dialogs landed on the
  user's desktop). Two separate things were wrong here:
  * **R2**: all five suites used `tempfile.mkdtemp(prefix="dsh-...")`, so every gate run
    left a directory behind - 36 had accumulated. The cause is the same one l-s2t
    measured: `log_kit`'s `RotatingFileHandler` holds the log file open and Windows
    will not delete a file opened without `FILE_SHARE_DELETE`, while
    `shutil.rmtree(..., ignore_errors=True)` reports that failure as success. Suites now
    use `tests/_cleanup.py` (ported from l-s2t): `scratch_dir()` puts the root under
    `H:\Tools\_verify-scratch\` (env override `DSH_HELPER_SCRATCH_DIR`), and
    `rmtree_cleanup()` drops the log handlers, retries, and **returns False unless the
    directory is really gone** - each suite asserts it, so a future leak turns the gate
    red instead of accumulating silently. Existing leftovers were removed.
  * **R1**: the one place a test really launches an external script now says so
    explicitly - the stand-in `probe.cmd` is created **before** the launch and always
    exists ("was it started" is judged by the **side effect**, a marker file, never by
    the target being absent: `start` on a missing target pops a *modal* box), and the
    wait is bounded with the elapsed time reported. A timeout gets its own red
    assertion naming the first suspect - **a modal box**, not a slow script.
- **Test stand-ins now copy the production signature exactly** (lead ruling J-坑: a
  stand-in more permissive than the real thing manufactures a false green). Two stubs in
  `test_startup_path.py` were written `lambda *a, **k: ...` while the templates declare
  `sweep_stale_update_dirs(max_age=3600.0)` and `pop_failed_update_note(update_dir,
  log=...)` - so a call with the *wrong* arguments would have been silently accepted, the
  exact shape that hid the whole `log` contract conflict. They now spell the real
  parameters out; strictness may cost a false red, which is safe.

Version number is intentionally NOT bumped: as of 2026-09-19 the owner ruled
that dev work lands as local commits only and the version changes only when a
release is cut (STANDARDS "发版节奏" clause 7). The 1.2.2 bump made earlier in
this batch was rolled back to 1.2.1.

- **The `log` contract mismatch that made the whole update path unusable.** Found by
  the real failed-marker end-to-end run below, not by reading: the template modules call
  `log` in **print form** - `update_helper` does it in six places, up to five arguments
  (`log("update staged:", staged, "->", target, ...)`) - while this tool's `_log()` took
  exactly one. Passing it in as `log=_log` therefore raised `TypeError` on the first log
  line of every real path: "downloading" (every download), "pending update launched"
  (every successful stage-and-quit), and "previous update failed" (whenever a failure
  marker exists). Stubs hid it completely - `test_update_chain.py` stubs
  `download_and_prepare`, and the one place that called `launch_pending_cmd` for real
  passed its own `lambda *a: None`. `_log()` now takes `*parts` and joins them, matching
  the contract the modules are written against.
  The same mismatch exists in the template's own `log_kit.make_logger` (it returns
  `log(message)`), which is why l-s2t/reme have the same latent shape - reported for
  the template to settle, since that file is not ours.
- Tests: `test_update_chain.py` pins the arity contract directly
  (`_log("contract", "check", "with", "five", "args")` must not raise), and
  `test_startup_path.py` now finishes with a **real** `update.failed` marker and the
  **real** `pop_failed_update_note`: it asserts the user is notified, the marker is
  consumed, and a second start stays silent. That run is what caught the defect.

- **Quitting with an update staged no longer flashes a console window.** The exit path
  used `os.system('start "" /min "<script>"')`, which goes through `cmd` and creates a
  console for a GUI process that has none - a black box blinks on the desktop as the
  tray exits - and interpolated the path into a shell string. It now calls
  `update_helper.launch_pending_cmd()`, which launches `cmd /c <script>` with
  `CREATE_NO_WINDOW | DETACHED_PROCESS` so the script outlives the parent and completes
  the swap invisibly (the reme form). This was also the last `MUST-WIRE` symbol the
  module README declared, so conformance **module-wiring-referenced** ("adoption = copy + wire", new
  template check) now reports 3/3 instead of failing on this repo.
- Tests: `test_update_chain.py` pins the new form and would go red if the old one came
  back - it asserts `launch_pending_cmd` receives the stored path, asserts `os.system`
  is **not** called, reads the `creationflags` actually handed to the kernel
  (`134217736` = `CREATE_NO_WINDOW | DETACHED_PROCESS`), and finally runs a real
  throwaway `.cmd` to prove the child survives the parent and writes its marker.
- Template resync: `modules/i18n` -> 2.2.0 (`LANG` is no longer a rebindable module
  global; it is derived from an internal `_STATE`, so `from .i18n import *` cannot copy
  it - the shape behind the stale-menu bug is now structurally impossible). The call
  sites already used `current_lang()`, so nothing changed.

- **`APP_DIR` now has exactly one source** (`paths.APP_DIR`). `main.py` used to derive
  its own copy - right when frozen (the exe dir) but `src/` in dev, where `paths` says
  the repo root. The two only had to agree in the packaged build, so the split stayed
  invisible: in dev `PLINK_PATH` resolved to `src/bin/plink.exe`, which does not exist,
  while every gate stayed green. The local definition is gone and `APP_DIR` is imported
  from `modules.paths` with the rest of the paths; `bin/` lives at the repo root, which
  is also what `--add-data` bundles.
- Tests: `test_startup_path.py` pins both halves of the `APP_DIR` fix - it is the same
  object as `modules.paths.APP_DIR`, and `plink.exe` really is a file in dev mode.
- Template resync: `modules/update_helper` -> 1.4.2 (1.4.1 made `:stage_invalid` preserve
  the scene like `:install_failed`; 1.4.2 guards the third `start` - the one after a
  restore - because "the restore did not error" is not "the exe is back"). `.py` and
  `README.md` copied; the `.py` header re-stamped with the new TEMPLATE-VER.

- Update housekeeping is now actually wired in (T4 收尾): `sweep_stale_update_dirs()`
  runs at startup and removes `<APP_ID>-update-*` staging dirs that an interrupted
  updater left in %TEMP% (only those older than 1 h, so an in-flight update is never
  touched - ~50 MB per run otherwise accumulates forever); `pop_failed_update_note(
  UPDATE_DIR)` then consumes the failed-update marker **once** and, when it was set,
  the tray raises `notify_update_failed_prev` from its `setup` callback once the icon
  is visible. Both were dead template code before (0 call sites in `src/*.py`). The
  string the module returns is Chinese, so only its truthiness is used and the
  user-visible sentence comes from the locale table (T1); the detail is already in
  `update.log`. `--smoke` returns before `main()`, so the probe stays read-only (D3-03).
- `icon.run()` now passes a `setup` callback (sets `visible = True` explicitly, which
  pystray skips when a custom setup is given) - that is the hook the housekeeping
  notification rides on.
- Tests: `test_startup_path.py` now covers all three acceptance points - the **real**
  sweep deletes an aged dir while keeping a fresh one and an unrelated one (with
  `tempfile.tempdir` redirected to a throwaway root), the **real** marker is reported
  once and is silently gone on a second start, and `main()` calls sweep-then-note and
  surfaces the i18n message.
- Template resync: `modules/tray_kit` -> 2.2.0 - `mutex_name_ok()` is now the single
  shape predicate shared by the guard, the probe and `single_instance_free()`; the
  guard passes an illegal name **through** with a log line instead of failing closed
  (D3.2), leaving the "go red" job to the build-time probe (D3.3). Call sites unchanged;
  the module `README.md` was resynced byte-for-byte as well.

- Updates (T4): the update path no longer reads `update_helper`'s mutable
  globals. The discovered version is cached in `LATEST_VERSION` (from
  `check_update()`'s return value), `download_and_prepare()`'s returned script
  path is stored in `PENDING_UPDATE_CMD`, the "Download and update" item is
  enabled from that cache, and the quit path launches the stored script. The
  template package's `import *` had copied `PENDING_CMD` (so `apply.cmd` was
  never launched) and `UPDATE_READY` was never assigned (item grey forever);
  keying off return values instead makes this tool independent of that state
  (verified: `grep update_helper.(PENDING_CMD|UPDATE_READY)` is empty).
  Also resynced `modules/update_helper` to template 1.3.0.
- **A real bug the new tests caught on their first run** (not a fix prepared in
  advance): `check_update_menu` declared `global LATEST_VERSION`, but the
  assignment lives in the nested `worker()` - a `global` in the enclosing
  function does not reach into a nested one, so the write bound a local and the
  module cache stayed `None`. The "Download and update" item would have stayed
  grey forever even when a newer version was found. The declaration was moved
  into `worker()`. This is the concrete payoff of the "run a real execution"
  rule: the defect is invisible to reading, and neither the update-path review
  nor the frozen smoke would have caught it - `test_update_chain.py` caught it
  on its first run.
- Tests (D1 1.4/1.5): added `tests/` with four suites, all isolated (each pins
  its own `OPENCODEX_HELPER_DATA_DIR` before importing main; no mutex, no
  registry, no network) and wired into build.bat as a gate:
  - `test_single_instance.py` - mutex name matches the family derivation, the
    kernel accepts it, the old illegal name still fails, acquire/refuse uses a
    test-only name (单实例·内核对象隔离), and the guard fails open.
  - `test_startup_path.py` - runs the real `main()` with heavy stubs and asserts
    the startup sequence is reached (log `starting`, `migrate_autostart`, the
    initial token scan and probe).
  - `test_i18n_menu.py` - switching language reads via the package namespace and
    really rebuilds the menu into English (the 2.1.1 regression).
  - `test_update_chain.py` - stubbed update chain: the discovered version is
    cached, the returned apply-script path is stored, and quit launches it.
- Frozen smoke now **dual-pins** `OPENCODEX_HELPER_DATA_DIR` +
  `OPENCODEX_HELPER_CONFIG` (the config is a throwaway copy inside smoke-data,
  so the shipped config is never rewritten) - D1 unified convention.
- Single-instance guard probe (D3.1/判据·smoke不绕): `--smoke` now calls
  `tray_kit.mutex_name_is_valid(APP_ID)`, so an illegal mutex name fails the
  build loudly - that silent failure once kept a sibling tool dead for months
  while every gate stayed green. `tests/test_single_instance.py` asserts the
  probe both ways. Resynced `modules/tray_kit` to 2.1.0, and `build.bat`'s
  VERSION parse switched to the D1 two-step form (a trailing comment can no
  longer leak into the release path).
- i18n / T1 (bilingual UI): adopted the template `modules/i18n` 2.1.1
  (light form) - `locales/zh.json` (base) + `locales/en.json`, flat KV,
  en falls back to zh. Every tray menu label, notification, dialog (add/edit/
  remove target, password, token generation), status line and service/error
  message goes through `i18n.t()`. A "Language / 语言" item sits in the
  preferences section; switching re-inits the language, persists it to
  `config.json` (`language`), and **rebuilds the menu explicitly** - the
  current language is read via `i18n.current_lang()`, not `i18n.LANG`
  (2.1.1 fixed the stale package re-export copy). Data - target names/hosts,
  ports, the opencodex service name - is not translated.
- Build gate: `py_compile` list includes `modules/i18n/i18n.py`; a new gate
  asserts the zh/en tables both answer the core keys (D1-04); a new
  `--lang-audit` gate statically scans `src/main.py` for Chinese literals
  outside the zh table (AST-based, docstrings excluded) - currently
  **0 untranslated**. PyInstaller bundles `locales` via `--add-data`.
- Autostart (G4.1): the inline Run-key code was replaced by the family
  template module `modules/autostart` (T3, 1.1.1, byte-identical copy;
  build.bat's py_compile list covers it). Packaged builds now prefer the
  stable install location (`%LOCALAPPDATA%\opencodex-helper\app\
  opencodex-helper.exe`) when it exists and fall back to the current exe
  otherwise.
- Autostart self-heal (G4.1-3/5), **verified live on this machine**: the Run
  key pointed at the deleted
  `out\opencodex-helper-pkg-20260822-164631246\opencodex-helper-1.0.exe`.
  Starting the frozen 1.2.2 build once (isolated `OPENCODEX_HELPER_DATA_DIR`)
  rewrote it to the existing
  `release\opencodex-helper-1.2.2\opencodex-helper.exe` and logged
  `autostart migrated: <old> -> <new>`. The owner approved keeping the
  repaired value (the dead link was not restored). The smoke path returns
  before the migration, so `--smoke` stays read-only (D3-03); starting with
  no Run value at all is a strict no-op (never creates an entry).
- Template resync: `paths.py` -> 1.1.3, `tray_kit.py` -> 2.0.2 (mechanical;
  call sites unchanged).
- Build gate: `build.bat nopause norun` green -> `SMOKE OK`,
  `release\opencodex-helper-1.2.2\opencodex-helper.exe`.
- Honest limitation: **the full stable-install mechanism (G4.1-1) is still
  not implemented**. With no `...\app\` folder, autostart now points at the
  versioned `release\opencodex-helper-1.2.2\` path (that is exactly what the
  live key holds now), so renaming/deleting that folder strands the key until
  the next start self-heals it. Tracked in the README "known gaps" section.

## 1.2.1

- Internal structure only: family template modules moved under `modules/`
  (imports via `from modules import ...`); sync_check and CI compile lists
  updated. No behavior change.
- Bilingual README (baseline 8): `README.md` is now the English canonical
  version with `README.zh-CN.md` as the Chinese one, language switch lines on
  top of both; stale 1.0-era packaging notes refreshed. Both files now ship
  inside the release zip.

## 1.2.0

- Internal refactor (no behavior change): user-data paths via `paths.py`
  (family template T2), rotating logging via `log_kit.py` (T12), and the
  single-instance guard via `tray_kit.py` (T7) - byte-identical copies of the
  family template modules, verified by the build's sync_check gate.

## 1.1.0

- Online update: "检查助手更新 / 下载并更新助手" tray items backed by GitHub
  Releases (startup auto-check + 24h throttle, zip + sha256 verified, applied
  after tray quit via a one-shot robocopy script that restarts the exe).
- Version consolidated to a single source of truth (`VERSION = "1.1.0"` in
  main.py; the old code/docstring disagreed between 1.0 and 1.2) and switched
  to semver.
- User data moved to `%LOCALAPPDATA%\opencodex-helper\` (config.json + log\);
  the old exe-side config.json is migrated once on first run. The exe
  directory can now be replaced wholesale by the updater.
- Rotating log (1 MB × 3 backups, ~4 MB ceiling) instead of an unbounded file.
- Single-instance mutex: launching a second copy now shows a notice and exits.
- Tray menu restructured to the house standard: all read-only status lines
  (helper version, tunnel status, opencodex health/safety) grouped at the top,
  updates next, "打开 opencodex 面板" as the double-click default action, then
  tunnel/opencodex service controls, targets, open items, preferences, quit.
- Repository baseline: git/CI (tests + tag-triggered release), LICENSE,
  CHANGELOG, .gitignore.

## 1.0

- Initial state: multi-target SSH reverse tunnels, plink fallback auth,
  opencodex service control, token status scanning.
