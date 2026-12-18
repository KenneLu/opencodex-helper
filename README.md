# opencodex-helper (opencodex 助手) v1.2.12

**English** | [简体中文](README.zh-CN.md)

Windows tray tool that forwards **port 10100 on multiple SSH targets** to **local opencodex (`127.0.0.1:10100`)**, so clients inside remote hosts or VMs can access local opencodex without changing their endpoint config. Supports multi-target management, SSH key and password authentication, automatic token scanning, one-click key deployment, local opencodex service control, and in-place online updates.

## Core capabilities

- **Multi-target reverse SSH tunnels**: manages multiple enabled targets with periodic probing, automatic reconnection with exponential backoff for key-authenticated targets, and bounded cleanup (only terminates tunnel processes owned by this helper, leaving externally started tunnels untouched).
- **Local opencodex service control**: starts, stops, and restarts the local opencodex service via `ocx`, probes `/healthz` and `/api/startup-health`, and optionally launches enabled tunnels automatically once the local service becomes ready (`start_tunnels_with_service`).
- **Bilingual tray UI**: all menu labels, dialogs, status lines, and notifications are localized (`locales/zh.json` and `locales/en.json`), with instant switching persisted in `config.json`.
- **Resilient startup and single-instance handoff**: duplicate launches write `show.request` and exit quietly while the running instance raises a tray balloon; unwritable log directories degrade cleanly without crashing startup; tray creation failures in restricted sessions present a readable dialog and write per-incident crash logs under `%LOCALAPPDATA%\opencodex-helper\logs\crash\`.
- **In-place online updates**: checks GitHub Releases, downloads `.zip` with mandatory SHA-256 verification, and replaces the current runtime directory after tray exit.

## Running

Launch `opencodex-helper.exe` from its unpacked directory; a tray icon appears in the Windows notification area.

### Menu

| Menu item | Description |
|---|---|
| (info header) | Helper version, tunnel status `connected (n/m)`, opencodex service status, and restart safety |
| Check for updates | Queries GitHub Releases and notifies the result |
| Download and update | Downloads the new release (SHA-256 verified) with progress dialog; applies after tray exit |
| Open opencodex panel | Opens the dashboard in a browser (also the double-click default action) |
| Start / Stop / Restart opencodex service | Runs `ocx start / stop / restart` and reports the result |
| ssh targets ▸ | Per-target row `☑/☐ name host ●/○ 🔑/🚫/?` (click to toggle), plus add/edit/remove target, generate SSH token, and rescan tokens |
| Start all / Stop all ssh tunnels | Starts or stops all enabled tunnels |
| Start tunnels when service is ready | Persisted toggle (`start_tunnels_with_service`, default on) controlling boot orchestration |
| Open opencodex folder / Open helper log folder | Opens the local opencodex data directory or `%LOCALAPPDATA%\opencodex-helper\logs\` |
| Autostart | Manages `HKCU\...\Run\opencodex-helper` (per-user) and repairs stale paths on startup |
| Status refresh interval | 20 s / 1 min / 5 min / 10 min / 30 min / 1 h, persisted in `config.json` |
| English / 中文 | Switches UI language and rebuilds the menu immediately |
| Quit | Confirmation dialog with persisted checkbox for stopping owned tunnels on exit (default off) |

### Tray icon states

The tray icon combines **opencodex service health × any enabled tunnel connected**. The yellow corner badge indicates at least one active tunnel independently of local service health.

| Icon | Service healthy | Tunnel connected | Meaning |
|---|---|---|---|
| Grey | no | no | Helper is up; service offline and no tunnel connected |
| Green | yes | no | Local service online; no active tunnel |
| Green + yellow badge | yes | yes | Local service online and at least one tunnel connected |
| Grey + yellow badge | no | yes | Tunnel link is up while local service is offline |

## Authentication

- **SSH key (recommended)**: uses the target's `key` path or default keys under `~/.ssh`. Availability is scanned automatically at startup.
- **Password fallback**: uses bundled `plink.exe` (`bin/plink.exe`) invoked with direct argument lists (no shell interpolation). Passwords are kept in memory for the current session only, never written to disk, and cleared from cache on connection failure.
- **One-click token generation**: runs `ssh-keygen` to generate an ed25519 key and appends the public key to the target's `~/.ssh/authorized_keys`.

## Configuration (`config.json`)

User data lives in `%LOCALAPPDATA%\opencodex-helper\` (`config.json`, `logs\`, `logs\crash\`). Setting `OPENCODEX_HELPER_DATA_DIR` redirects the entire data root; `OPENCODEX_HELPER_CONFIG` pins the config file path directly.

```json
{
  "targets": [
    {
      "name": "Ubuntu24.04",
      "user": "xzy_admin",
      "host": "192.168.190.128",
      "port": 22,
      "key": "",
      "remote_port": 10100,
      "enabled": true
    }
  ],
  "local_port": 10100,
  "probe_interval_sec": 600,
  "ssh_connect_timeout_sec": 6,
  "probe_timeout_sec": 4,
  "dashboard_url": "http://127.0.0.1:10100",
  "ocx_cmd": "",
  "opencodex_home": "",
  "start_tunnels_with_service": true,
  "quit_stop_tunnels": false,
  "language": "auto"
}
```

- Per target: `name` display label, `user` SSH username, `host` host/IP or SSH config alias, `port` SSH port, `key` private-key path (empty uses `~/.ssh`), `remote_port` forwarded port on the target, `enabled` toggle.
- `ocx_cmd`: explicit path to `ocx.cmd` / `ocx`; leave empty to auto-detect from `NPM_CONFIG_PREFIX`, common npm prefixes, and `PATH`.
- `opencodex_home`: opencodex data directory; leave empty to use `OPENCODEX_HOME` or `~/.opencodex`.
- `language`: `auto` (follow Windows UI language), `zh`, or `en`.

## Packaging and development

- Source layout: `src/main.py`, `src/app_params.py` (tool parameter card), `src/template/` (git submodule pointing to `my-diy-tool-template`), `locales/`, `bin/plink.exe`, `build.bat`, and `.github/workflows/`.
- Local build: `build.bat nopause` runs compile checks, i18n checks, `--lang-audit`, unit tests (`tests/test_*.py`), local OTA verification, PyInstaller packaging, and frozen `--smoke` into `release\opencodex-helper-<version>\`.
- Releases: pushing a `v<semver>` tag triggers `.github/workflows/release.yml` to build and publish the `.zip` and `.zip.sha256` assets on GitHub Releases.
- Runtime logs: `%LOCALAPPDATA%\opencodex-helper\logs\opencodex-helper.log` (rotating, 1 MB × 3).

## FAQ

- **Token shows 🚫**: target is reachable but public-key authentication failed. Use **Generate SSH token…** or add your public key to `~/.ssh/authorized_keys`.
- **Token shows ?**: target is unreachable or offline; token state is unknown.
- **Double-clicking the exe a second time does not open a second icon**: expected single-instance behavior; the running instance raises an "already running" tray balloon.
- **Tray icon creation failed dialog**: usually caused by launching from a restricted terminal, sandbox, or remote session. Double-click the exe in File Explorer, or restart Explorer/Windows. Crash details are written to `%LOCALAPPDATA%\opencodex-helper\logs\crash\` (falling back to `%TEMP%\opencodex-helper\crash\` if unwritable).
- **No log file written**: the log directory is not writable or locked; the helper continues running and reports `log init failed: …` on stderr when run from a console.
