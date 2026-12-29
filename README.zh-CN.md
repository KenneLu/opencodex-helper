# opencodex 助手（opencodex-helper）v1.2.15

[English](README.md) | **简体中文**

Windows 托盘工具：把**多台 SSH 目标的 127.0.0.1:10100** 转发到**本机 opencodex（127.0.0.1:10100）**，让远端主机或虚拟机里的客户端无需修改配置即可使用本机 opencodex。支持多目标管理、密钥与密码两种认证、令牌扫描与一键部署、本机 opencodex 服务控制以及原地在线更新。

## 核心能力

- **多目标反向 SSH 隧道**：主干基于系统 OpenSSH，支持多目标周期性探活、密钥目标确认断开后指数退避自愈、从 `~/.ssh/config` 一键发现并导入主机、按需打开隧道目标管理窗口；停止与退出严格遵守有界清理，仅终止本进程启动的自有隧道句柄，不影响外部手动启动的隧道。
- **本机 opencodex 服务控制**：直接通过 `ocx` 启停或重启本机服务，轮询 `/healthz` 与 `/api/startup-health` 展示在线及重启安全状态，并可通过 `start_tunnels_with_service` 控制是否在服务就绪后自动拉起隧道。
- **中英双语托盘界面**：全部菜单、通知、弹窗与状态行均由 `locales/zh.json` 与 `locales/en.json` 驱动，支持即时切换并持久化写入 `config.json`。
- **受限环境韧性与单实例移交**：重复启动静默写入 `show.request` 后退出，由常驻实例弹气泡提醒；日志目录不可写时自动退化继续运行；受限终端下托盘创建失败会弹出可读指引并将详情写入 `%LOCALAPPDATA%\opencodex-helper\logs\crash\`。
- **原地在线更新**：查询 GitHub Releases，下载 `.zip` 并强制校验 SHA-256，退出托盘后原地替换当前运行目录并重启。

## 运行

双击运行目录中的 `opencodex-helper.exe`，任务栏通知区域将出现托盘图标。

### 托盘菜单

| 菜单项 | 说明 |
|---|---|
| （顶部信息区） | 助手版本、隧道连接数 `已连接 (n/m)`、opencodex 服务在线状态、重启安全状态 |
| 检查助手更新 | 查询 GitHub Releases 并通知检查结果 |
| 下载并更新助手 | 弹窗展示下载进度（强制校验 SHA-256），完成后可立即更新或下次退出时应用 |
| 打开 opencodex 面板 | 浏览器打开控制面板（也是双击托盘图标的默认动作） |
| 启动 / 停止 / 重启 opencodex 服务 | 调用 `ocx start / stop / restart` 并通知执行结果 |
| ssh 目标 ▸ | 统一隧道子菜单：顶部状态摘要、单目标连断、立即检测、全部连接 / 断开、启动时自动连接、**发现本机 SSH 主机…**（`~/.ssh/config` 一键导入）、扫描本机密钥、**管理隧道目标…**，以及底部专属「生成 / 部署密钥（密码推公钥）…」 |
| 打开 opencodex 目录 / 打开助手日志目录 | 打开本机 opencodex 数据目录或 `%LOCALAPPDATA%\opencodex-helper\logs\` |
| 开机自启 | 管理当前用户的 `HKCU\...\Run\opencodex-helper`，启动时自动修复失效路径 |
| 状态刷新间隔 | 20 秒 / 1 分钟 / 5 分钟 / 10 分钟 / 30 分钟 / 1 小时，写入 `config.json` |
| English / 中文 | 中英界面即时切换并持久化 |
| 退出 | 弹出确认框，勾选「同时关闭隧道」为持久化选项（默认关闭） |

### 托盘图标状态

托盘图标由**本机服务健康 × 任一启用隧道连通**组合而成，黄色角标表示至少存在一条连通隧道，独立于服务在线状态。

| 图标 | 服务健康 | 隧道连通 | 含义 |
|---|---|---|---|
| 灰 | 否 | 否 | 助手运行中，服务未启动且无隧道连通 |
| 绿 | 是 | 否 | 本机服务在线，尚无隧道连通 |
| 绿 + 黄色角标 | 是 | 是 | 本机服务在线，且至少一条隧道连通 |
| 灰 + 黄色角标 | 否 | 是 | 隧道链路在，但本机服务离线 |

## 认证方式

- **OpenSSH 密钥认证（推荐）**：主干调用系统全路径 OpenSSH（`ssh.exe`），优先使用目标配置的 `key` 路径、本机 `~/.ssh` 默认密钥或 OpenSSH Agent；支持直接解析 `~/.ssh/config` 发现主机、并发测试免密连通性并一键导入。
- **可选 `plink.exe` 扩展（密码兜底与一键推公钥）**：保留内置 `bin/plink.exe` 作为本工具专属扩展，仅用于尚未部署公钥目标的密码认证兜底与一键推送公钥，全部以参数列表直接调用（不经 shell 拼接）。密码仅在本次会话内存中缓存，绝不落盘，连接或部署失败时自动清除缓存。
- **一键部署密钥**：调用 `ssh-keygen` 生成或复用 ed25519 密钥，并将公钥追加至目标主机的 `~/.ssh/authorized_keys`。

## 配置（`config.json`）

用户数据统一存放在 `%LOCALAPPDATA%\opencodex-helper\`（含 `config.json`、`logs\`、`logs\crash\`）。设置 `OPENCODEX_HELPER_DATA_DIR` 可重定向整个数据根；设置 `OPENCODEX_HELPER_CONFIG` 可直接指定配置文件路径。

```json
{
  "targets": [
    {
      "name": "Ubuntu24.04",
      "user": "ubuntu",
      "host": "192.0.2.10",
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

- 每个目标包含：`name`（显示名）、`user`（用户名）、`host`（主机、IP 或 SSH 别名）、`port`（SSH 端口）、`key`（私钥路径，留空使用 `~/.ssh`）、`remote_port`（远端转发端口）、`enabled`（是否启用）。
- `ocx_cmd`：指定 `ocx.cmd` 或 `ocx` 路径；留空时自动从 `NPM_CONFIG_PREFIX`、常见 npm 目录及 `PATH` 查找。
- `opencodex_home`：opencodex 数据目录；留空时依次取 `OPENCODEX_HOME` 与 `~/.opencodex`。
- `language`：取值 `auto`（跟随 Windows 界面语言）、`zh` 或 `en`。

## 打包与开发

- 源码结构：`src/main.py`、`src/tunnel_manager.py`、`src/app_params.py`（工具参数卡）、`src/template/`（指向 `my-diy-tool-template` 的 git submodule）、`locales/`、`bin/plink.exe`、`build.bat` 与 `.github/workflows/`。
- 本机构建：运行 `build.bat nopause`，依次执行编译校验、双语词表校验、`--lang-audit`、全部单元测试（`tests/test_*.py`）、本地更新链验收、PyInstaller 打包与冻结冒烟检查，产物输出至 `release\opencodex-helper-<版本>\`。
- 正式发布：推送 `v<semver>` 标签触发 `.github/workflows/release.yml` 构建并发布 `.zip` 与 `.zip.sha256`。
- 运行日志：`%LOCALAPPDATA%\opencodex-helper\logs\opencodex-helper.log`（滚动 1 MB × 3）。

## 常见问题

- **钥匙显示 🚫**：目标可达但公钥认证失败，可使用「生成 SSH 令牌…」或手动将公钥加入远端 `~/.ssh/authorized_keys`。
- **钥匙显示 ?**：目标不可达或已关机，令牌状态未知。
- **再次双击 exe 没有新图标**：属预期单实例行为，第二个实例静默退出并由常驻实例弹出气泡提醒。
- **提示无法创建托盘图标**：通常由受限终端、沙箱或远程会话启动导致，请从 Windows 文件资源管理器双击启动，或重启资源管理器/电脑。崩溃详情写入 `%LOCALAPPDATA%\opencodex-helper\logs\crash\`（不可写时兜底至 `%TEMP%\opencodex-helper\crash\`）。
- **没有日志文件**：日志目录不可写或被占用时程序仍会继续运行，从控制台启动时 stderr 会输出 `log init failed: …`。
