# 安装、登录自启、备份与升级（Windows）

## 手动运行

Python 3.10+，建议使用官方安装器并配置 PATH。首次运行 `start.bat`。如果安装失败，在项目目录 CMD 执行：

```bat
python --version
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

服务地址 `http://127.0.0.1:8765`。手动运行时关闭 CMD 会停止采集。关闭浏览器页面不会停止 Python 服务。

## 登录自动启动

1. 手动安装及启动成功后，先退出手动运行的程序，避免启动两个实例。
2. 双击 `enable_autostart.bat`（按需以当前 Windows 用户的管理员权限运行），脚本注册名为 `Steam Market Radar` 的计划任务并尝试启动。已有同名任务时会要求确认替换。
3. 打开 Windows 任务计划程序，确认任务操作指向当前项目的 `.venv\Scripts\python.exe` 和 `app.py`，状态为运行中。
4. 后续登录 Windows 后任务自动执行；无需打开浏览器采集。此方案是**用户登录时启动**，不是未登录的系统服务。关机、休眠或注销会中断采集；可在任务计划程序根据实际需求配置系统启动触发器及凭据。

PowerShell 脚本采用当前用户、Interactive 登录类型，不保存密码；任务可在某些 Windows 环境显示控制台窗口。不要同时双击 `start.bat`。

`restart.bat` 仅适用于已注册上述名称的计划任务；它会停止并启动该任务，再打开网页。手动运行的用户应先 Ctrl+C 退出服务，再双击 `start.bat`。取消登录自启可运行 `disable_autostart.bat` 或在任务计划程序中禁用/删除任务（不删除数据库）。

## 更新与迁移

1. 停止采集、暂停队列，退出服务或结束计划任务。
2. 完整备份 `data/` 文件夹（包括可能存在的 SQLite WAL/SHM 文件），不要在写入期间只复制主数据库。
3. 覆盖新版源码、模板及静态资源，保留原 `data/`。如目录迁移，重新建虚拟环境并重新配置计划任务路径。
4. 重启并确认版本；Ctrl+F5。检查历史数据、自动规则与队列。发生异常可用旧源码与匹配的备份数据库回滚。

## Linux 本地测试（非生产部署）

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

默认只监听服务器自身 127.0.0.1:8765。若已有 SSH 访问权限，可以在自己的电脑使用 `ssh -L 8765:127.0.0.1:8765 user@server` 建立私有通道。当前版本未提供生产级认证、HTTPS 和 Linux 守护部署，禁止直接开放公网端口。Linux/Windows 完整运行均需实际环境验收。

## GitHub 发布

建议先创建 Private 仓库 `SteamMarketRadar`，上传此完整源码而非多个补丁压缩包。`.gitignore` 已排除数据库目录、虚拟环境、日志和常见密钥文件。提交前仍需确认没有个人数据。若决定开源，请先确定许可证。

日常采集、指标解读和失败恢复见[中文操作手册](user-guide.md)。当前私有仓库为 `JasenYan/Steam-Market-Radar`。
