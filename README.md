# Codex 环境切换器

在 Windows 上切换 🟢 **官方账号（Cockpit Tools）** 和 🔵 **第三方 API（CC Switch）**。两边的登录和配置分开保存，聊天记录和项目分组可按需同步。

**[下载 Windows 便携版 · v0.4.0 预览版](https://github.com/Ye11owE/codex-profile-switcher/releases/download/v0.4.0-preview/Codex-Profile-Switcher-v0.4.0-preview-win-x64.zip)** · [使用指南与排错](docs/guide.md) · [English](docs/README.en.md)

![双环境启动器界面示例](docs/launcher.png)

## 首次使用

需要 Windows x64、商店版 Codex 和已配置的两款管理器。CC Switch 仅支持无需官方登录的 HTTPS 直连卡。

1. 将便携包完整解压到固定目录，双击 `CodexLauncher.exe`。首次设置会自动查找 Cockpit Tools 和 CC Switch。
2. 核对路径，保存工作并退出 Codex、ChatGPT、命令行客户端和两款管理器。备份 `.codex`、`.cc-switch` 和 `.cockpit_tools`。
3. 点击「检查配置」，通过后再点「确认迁移」。日后可在「工具」中更新路径、创建快捷方式或管理同步。

**已经迁移过？** 在新目录打开新版即可，保留 `.codex-relay`，无需再次迁移。只有源码包需要先[构建程序](docs/guide.md#从源码构建)。

> 非官方预览版。同步默认关闭。开启后，在第三方环境续聊可能会将历史消息、代码和工具输出发送给服务商。
