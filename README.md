# Codex 双环境启动器 · Windows 预览版

在一个窗口选择 **Cockpit Tools 管理的 ChatGPT 账号** 或 **CC Switch 管理的第三方 API**。两边分别保存登录和线路配置。需要跨环境续聊时，可以选择在切换前同步本地对话和项目分组。

[下载源码 ZIP](https://github.com/Ye11owE/codex-dual-launcher/archive/refs/heads/main.zip) · [首次设置](#首次设置) · [恢复与排错](#恢复与排错) · [隐私与安全](SECURITY.md) · [English](docs/README.en.md)

![启动器提供官方订阅和第三方中转两个入口，下方显示同步状态](docs/launcher.png)

> [!CAUTION]
> **先备份，再迁移。** 这是非官方实验工具，会修改本机配置。可选同步会直接写入 Codex 私有格式的数据库。对话、工具输出、代码和文件片段可能包含敏感信息，切换后继续对话时，历史上下文可能发送给第三方。同步默认关闭，截图展示的是开启后的演示状态。

## 先判断是否适用

适用于两款管理器曾共用默认 `.codex` 目录、希望一次只用一种环境的 Windows 用户。首次迁移需要同时满足以下条件。

- Windows x64，具备 Windows PowerShell、.NET Framework 4.x 的 WPF 和 C# 编译器，以及 64 位 Python 3.12 或 3.13。
- 已安装商店版应用，包系列为 `OpenAI.Codex_2p2nqsd0c76g0`，包内有 `app\ChatGPT.exe`。其他发行版、macOS、Linux 和仅装 CLI 的环境不在支持范围内。
- 已初始化 Cockpit Tools 和 CC Switch，可定位 `cockpit-tools.exe` 和 `cc-switch.exe`。Cockpit 已配置本人有权使用的官方账号。
- CC Switch 使用默认 Codex 目录，当前 `custom` 卡与 `.codex\config.toml` 匹配。仅支持使用 `experimental_bearer_token`、无需官方登录的 HTTPS 直连卡。代理接管、强制登录、另设配置目录等情况请勿直接迁移。
- `%USERPROFILE%\.codex-relay` 尚不存在。已有独立环境的用户请保留原安装，切勿为了通过检查删除旧目录。

## 首次设置

1. 将源码 ZIP 完整解压到自己有写入权限的固定目录。双击 `install.cmd`，等待提示 `Build OK`。脚本从 PyPI 安装固定版本的依赖，在本地生成 `.venv`、图标和 `CodexLauncher.exe`，并运行界面自检。此步不会迁移配置。请保留整个目录。
2. 保存任务，完全退出 Codex、ChatGPT、独立 CLI、Cockpit Tools 和 CC Switch。检查系统托盘。把用户目录下的 `.codex`、`.cc-switch`、`.cockpit_tools` 及其实际数据目录备份到安全位置。
3. 双击 `manage.cmd`，选 **1** 做只读预检。通过后再次运行，选 **2**，核对两个程序的完整路径并输入 `YES` 执行迁移。每次运行菜单只执行一项操作。
4. 双击 `CodexLauncher.exe`，先分别试用两边。点「详细检查」确认运行目录和线路，先用不含敏感内容的测试对话验证。需要桌面入口时运行 `manage.cmd` 选 **5**。

| 入口 | 管理软件 | 目录与变化 |
| --- | --- | --- |
| 🟢 官方订阅 | Cockpit Tools | 使用 `%USERPROFILE%\.codex`，移除原有 `custom` 线路覆盖，关闭启动时恢复接管，开启切号后启动，保留自动切号策略 |
| 🔵 第三方中转 | CC Switch | 使用 `%USERPROFILE%\.codex-relay` 和独立 `desktop-data`，复制当前直连配置和密钥，调整管理器目录并关闭保留官方登录和统一会话历史 |

隔离依靠独立配置目录、桌面缓存和启动参数实现。两个环境仍以同一 Windows 用户身份运行，可以接触相同的本地文件。请只选择可信的管理软件和服务商。

## 日常切换

选择目标环境，按提示退出上一个管理器和 Codex。启动器会等待，检测到退出后自动继续，最长等待 10 分钟。可以取消等待，程序不会强关任务。点击当前环境可返回已打开的窗口。尽量从本启动器进入，以便执行检查。

![从第三方中转切回官方订阅时，界面提示退出哪些程序，并可取消等待](docs/switch.png)

### 可选的对话与项目同步

在两边各建一条测试对话并完全退出，备份两个环境和 `%LOCALAPPDATA%\CodexDualLauncher`。运行 `manage.cmd` 选 **3**，确认可以将相关历史交给另一环境后输入 `SYNC`。同步包含所有符合条件的本地会话，**无法逐条选择**。选 **4** 可暂停，已经复制的内容仍留在目标目录。

- 启动时从另一边拉取本地对话、分页数据、归档状态和本地项目归属。项目文件仍在原位置。先后启动两边才能完成两个方向的更新。
- 同步不复制 `auth.json`、管理器账号库、整份配置、插件或应用缓存。对话正文和工具输出不会自动脱敏。已删除的历史不会自动联动删除，避免在两侧分别续写同一条对话。
- 依赖 `state_5.sqlite`、`thread_history_1.sqlite` 和 `.codex-global-state.sqlite`。前两者的 `_sqlx_migrations` 最大版本必须分别为 **64** 和 **11**。版本匹配也不能保证所有内部格式兼容。客户端升级前建议暂停同步并备份。

## 恢复与排错

| 现象 | 处理方法 |
| --- | --- |
| 绿色入口提示登录 | 退出客户端，在 Cockpit 中选择或重新授权官方账号。状态检查只能确认本机登录缓存。 |
| 蓝色出现官方账号、提示登录或线路不符 | 暂停发消息，避免在蓝色窗口登录。退出后核对 CC Switch 直连卡和配置目录，确认无误后再启动。遇到 `auth.json` 警告请先查明来源。 |
| 蓝色反复提示 Windows 设置 | 兼容配置下启动器会优先选择 MXC，并尊重显式设置和策略限制。若系统仍报错，请停止使用该环境并检查系统支持情况，不要关闭保护措施。 |
| 对话没有出现或全在「最近」 | 确认两边都已初始化并开启同步，核对本地项目路径是否一致。完全退出后通过启动器进入目标环境。远程项目和云端历史不在同步范围内。 |
| 同步中断、分叉或数据库版本不符 | 停止切换，保留两个环境和 `HistorySync` 下的记录，尤其是 `sync-pending.json`。先做完整副本，别删除标记或强行覆盖数据库。 |
| 管理器移动了位置 | 退出客户端和管理器，运行 `manage.cmd` 选 **2** 更新路径。 |

**恢复原线路**时，先完全退出相关程序并备份现状，再运行 `manage.cmd` 选 **6**，输入 `RESTORE`。这会恢复迁移涉及的线路和管理器设置，停用双环境入口。中转文件、会话副本与备份会保留。此操作无法撤销已同步的对话，也不会收回已发给服务商的内容。若有同步中断标记，请先处理数据一致性问题。

迁移配置备份由 Windows DPAPI 保护，保存在 `%LOCALAPPDATA%\CodexDualLauncher`。中转配置中的密钥、历史副本和同步恢复记录可能为明文，恢复目录会随同步增长。请限制访问并预留磁盘空间。

## 本地验证

在项目目录中用 PowerShell 运行以下命令。测试使用临时目录和模拟数据，不会启动真实账号或执行实际切换。

```powershell
.\install.cmd --ci
.\.venv\Scripts\python.exe -I -B -X utf8 -m unittest discover -s . -p 'test_*.py' -v
```

`Launcher.cs` 和 `Launcher.xaml` 实现界面。`configure.py` 处理首次设置和恢复，`modes.py` 核对线路及运行状态，`package.py` 启动桌面应用，`history_sync.py` 负责离线同步。提交问题前请阅读[安全说明](SECURITY.md)。

本项目由社区独立开发，与 OpenAI、Cockpit Tools 和 CC Switch 无官方关联。请遵守所用服务和组织的数据处理要求。
