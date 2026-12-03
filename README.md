# Steam Market Radar

面向独立游戏发行与运营的 Steam 市场监测工具。当前版本：**V1.7.8**。本仓库为完整本地版源码，不需要依次安装历史补丁。

## 功能

- 今日新品发现、已发售游戏监测、中文市场、当日热门榜、预计发售追踪。
- 评价、好评率、简中评价、在线人数、关注人数、价格及历史采样；各指标保留独立的最近有效值。
- 潜力游戏雷达：最近 7 个发售自然日，高潜力 / 潜力 / 观察三级分类，首发表现与持续性评估，按实际采样进行每周综合复核。
- 开发商、发行商档案、作品扫描、竞品分组、品类与标签统计、Excel 导出。
- 自动采集、6 线程默认设置、全局任务队列（1 个执行中 + 最多 5 个等待）、失败补采。
- 北京时间 / 美国东部时间切换、精确发售时间排序、固定表头及窄屏导航。

## 快速开始（Windows）

1. 安装 [Python](https://www.python.org/downloads/) 3.10 或以上，安装时勾选 Add Python to PATH。
2. 下载并解压完整源码到固定目录（不要直接在压缩包内运行）。
3. 双击 `start.bat` 安装依赖并启动。浏览器打开 <http://127.0.0.1:8765>；如首次打开过早，服务启动后刷新即可。
4. 在「采集与设置」确认时区、执行一次「增量发现 / 核验上线」，再配置自动规则。
5. 需要自动启动时，先退出手动启动的程序，再双击 `enable_autostart.bat`。任务在当前 Windows 用户登录后运行。以后可双击 `restart.bat` 重启。

详细操作见 [使用手册](docs/user-guide.md)、[安装与自动启动](docs/install-autostart.md) 和 [更新记录](docs/changes/)。

## 数据与安全

数据保存在 `data/radar.sqlite3`，首次启动自动创建。仓库不包含用户历史数据库、日志、截图或账号信息。Steam 公开数据可能受限流、区域可见性、发售时间缺失等影响；在线峰值是本地实际采样峰值，不代表官方全天峰值。缺失数据不是 0，评价不等于销量，关注人数不等于愿望单。评分与阈值为经验规则，不是官方市场预测。

当前版本仅监听 `127.0.0.1:8765`，没有完整公网认证及访问控制。**不要直接将 Flask 服务暴露到公网**；不要运行多个实例共享同一数据库或重复启动调度器。云服务器、多用户权限及 HTTPS 不属于本次发布范围。

## 目录

```text
app.py                  Web 服务、数据库与采集
radar16.py              扩展功能、规则与潜力报告
potential20.py          综合评分、周期分析
potential22.py          三级潜力分类
weekly171.py            周度综合分析
taskqueue171.py         持久化任务队列
release_sort178.py      精确发售排序
static/                 前端样式和脚本
templates/              Jinja 页面模板
docs/                   使用与部署文档、历史更新记录
requirements.txt        Python 依赖
start.bat               首次安装 / 手动启动
enable_autostart.bat     配置登录自启
restart.bat             重启已注册的计划任务
disable_autostart.bat    移除计划任务
```

## 发布说明

业务源码来自 V1.7.8 补丁，补齐原始安装包依赖并新增 Windows 自启配置和使用文档。未重新设计评分或采集算法。未进行 Windows 实机、完整服务及 Steam 联网验收。

本项目使用 AI 工具辅助创作，所有调试和优化工作均由人工参与完成。

## 许可协议

Steam Market Radar 的原创源码与文档采用 [Creative Commons 署名—非商业性使用 4.0 国际许可协议（CC BY-NC 4.0）](https://creativecommons.org/licenses/by-nc/4.0/deed.zh-hans)。

- **非商业使用**：可以出于非商业目的使用、复制、分享和修改本项目，也可以发布修改版。本许可不授权任何形式的商业使用。
- **署名与链接**：发布或再分发原版或修改版时，请注明原作者 **JasenYan**，保留原有署名与许可声明，并附上[原项目链接](https://github.com/JasenYan/Steam-Market-Radar)及[许可协议链接](https://creativecommons.org/licenses/by-nc/4.0/)。
- **修改说明**：如有修改，请明确标注并保留已有修改说明。署名不得暗示原作者认可或为再发布版本背书。

署名示例：基于 JasenYan 的 [Steam Market Radar](https://github.com/JasenYan/Steam-Market-Radar)，采用 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)，本版本已修改。

第三方依赖适用其各自的许可证。本项目许可的完整条款见 [Creative Commons 法律文本](https://creativecommons.org/licenses/by-nc/4.0/legalcode.en)。
