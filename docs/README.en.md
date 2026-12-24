# Codex Profile Switcher for Windows

[中文说明](../README.md) · [Download Windows x64 ZIP · v0.4.0 Preview](https://github.com/Ye11owE/codex-profile-switcher/releases/download/v0.4.0-preview/Codex-Profile-Switcher-v0.4.0-preview-win-x64.zip)

Use Cockpit Tools for a ChatGPT account and CC Switch for a third-party API on the same Windows PC. The launcher keeps separate configuration and desktop data directories and waits for the previous environment to exit. The UI is in Chinese.

![Two launch options](launcher.png)

> [!WARNING]
> This unofficial preview edits application settings. Optional offline sync writes to private database formats. When resuming a conversation through another provider, earlier messages, code and tool output may be sent to it. Sync is off by default. Do not enable it if any local conversation must remain private to one environment.

## Requirements

Use Windows x64, Windows PowerShell, .NET Framework with WPF. The portable ZIP includes Python. To build from source, install x64 CPython 3.12 or 3.13 and run `install.cmd`. The launcher expects the Store package family `OpenAI.Codex_2p2nqsd0c76g0` with `app\ChatGPT.exe` or `app\Codex.exe`. Both management tools must already be configured. Start with CC Switch using the default directory and a matching `custom` HTTPS direct provider with `experimental_bearer_token` that works without a ChatGPT login. Existing `.codex-relay` installations are intentionally left alone.

## Setup

1. Extract the portable ZIP to a permanent, writable folder and open `CodexLauncher.exe`. Setup detects both managers. Review the paths or use 浏览 to select a local executable.
2. Save your work and fully exit the desktop app, CLI and both managers, including tray icons. Privately back up `.codex`, `.cc-switch` and `.cockpit_tools` in your user directory, including any relocated data.
3. Select 检查配置 for a read-only check, then 确认迁移 to review and confirm migration. Migration moves the active direct configuration into `.codex-relay`, including its API secret, and changes how the managers handle the two profiles. It leaves the existing automatic account switching policy unchanged.
4. Run `CodexLauncher.exe`. Green uses `.codex` and blue uses `.codex-relay`. Check each with a harmless conversation. Never sign into ChatGPT in the blue environment. 工具 → 创建桌面快捷方式 creates a desktop shortcut.
5. For optional sync, initialize both profiles with a test chat, exit all related apps and back up both profiles and `%LOCALAPPDATA%\CodexDualLauncher`. Open 工具 (Tools), refresh the status and choose 开启同步 (Enable sync). Each launch pulls eligible local conversations and project assignments into the selected profile. There is no per-chat filter. Choose 暂停同步 (Pause sync) to pause future copies. Avoid editing a conversation independently on both sides.

Use 工具 → 环境设置 to update manager paths. F5 refreshes the status and Esc returns to the dashboard. Keep the entire folder together.

### Windows and background processes

The dashboard and Tools page refresh every two seconds. An amber notice distinguishes visible or minimized windows from background clients, app servers and standalone CLI processes. Expand 查看进程 to see process IDs. The 任务管理器 button opens Windows Task Manager. Check the Details tab and save work before exiting apps normally, including tray icons and terminal sessions.

返回 Codex rechecks the selected window and returns to it without launching or syncing, even if the other profile is active in the background. 等待启动 waits for two consecutive clear checks before proceeding. Cancel with Esc. If the target window appears during the wait, the launcher stops waiting. Failed scans block a new launch. Profile labels describe local directories only and do not verify the account or billing route.

![Tools and sync settings](tools.png)

Sync expects maximum migration versions 64 and 11 in `state_5.sqlite` and `thread_history_1.sqlite`, plus a compatible `.codex-global-state.sqlite`. Client updates can break compatibility. Preserve both profiles and the entire `HistorySync` directory on conflict or interruption. Do not erase pending markers. History copies and recovery files can contain plain text.

To restore the original routing and affected manager settings, exit all related apps, back up the current state, select 工具 → 恢复原设置 and confirm. This disables the launcher and retains the relay folder, backups and previously copied data. It does not undo sync. Never post credentials, raw configuration, databases or private logs in an issue. See [security guidance](../.github/SECURITY.md).

This community project is independent of OpenAI, Cockpit Tools and CC Switch.
