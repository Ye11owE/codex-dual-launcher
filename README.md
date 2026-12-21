# Codex 双环境启动器

在 Windows 上切换 🟢 **官方账号（Cockpit Tools）** 和 🔵 **第三方 API（CC Switch）**。两边的登录和配置分开保存，聊天记录和项目分组可按需同步。

**[下载 Windows 预览版 ZIP](https://github.com/Ye11owE/codex-dual-launcher/releases/download/v0.3.0-preview/Codex-Dual-Launcher-v0.3.0-preview.zip)** · [使用指南与排错](docs/guide.md) · [English](docs/README.en.md)

![双环境启动器界面示例](docs/launcher.png)

## 首次使用

需要 Windows x64、商店版 Codex、64 位 Python 3.12 或 3.13，并已配置好两款管理器。CC Switch 仅支持无需官方登录的 HTTPS 直连卡。

1. 解压到固定目录，双击 `install.cmd`，等到显示 `Build OK`。
2. 保存工作，完全退出 Codex、ChatGPT、命令行客户端和两款管理器。备份用户目录下的 `.codex`、`.cc-switch` 和 `.cockpit_tools`。
3. 运行 `manage.cmd` 选 **1** 检查。通过后再运行一次选 **2** 迁移，完成后打开 `CodexLauncher.exe`。

切换时若有后台进程，启动器会提示你查看详情或返回已有窗口，不会强制结束任务。

**旧版升级**　已完成迁移的用户只需在新目录安装，保留 `.codex-relay`，无需再次迁移。

> 这是非官方预览版。同步默认关闭。开启后，在第三方环境续聊可能会将历史消息、代码和工具输出发送给服务商。
