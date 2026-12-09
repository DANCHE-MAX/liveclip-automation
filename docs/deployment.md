# 安装与运行

## 1. 环境

使用macOS登录会话、Python 3.12、Chrome和FFmpeg。包内使用imageio-ffmpeg；可将其FFmpeg目录加入PATH。下载页面操作仍需要具备桌面控制的取材执行器，并按SOP核验；仓库不提供一个会自动猜测销售曲线或页面坐标的下载循环。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[all]'
# 原有服务脚本保留独立环境约定；为各服务分别建立环境。
python3.12 -m venv .temporal-venv
.temporal-venv/bin/python -m pip install -e '.[all]'
python3.12 -m venv .material-venv
.material-venv/bin/python -m pip install -e '.[all]'
```

推荐可编辑安装，现有模块按源码根目录解析本地配置、scripts和运行状态。当前服务不能直接以一个脱离源码目录的wheel安装替代。

## 2. 初始化配置

按[配置说明](configuration.md)从example生成真实配置，先保持enabled=false和workflow_hold=true。创建本地 `outputs/control_state.json`。初始化新机器与迁移旧机器是两件事：旧机器已有登记、任务和回执须单独备份恢复，不能初始化覆盖。

飞书CLI、千川授权桥、Chrome登录、模型配置以及本地模型文件需分别准备。统一状态查看：

```bash
.venv/bin/python -m liveclip status
```

`unconfigured`表示文件不存在，`unknown`表示记录损坏或不可读，均不代表队列为空或任务完成。状态命令不建库、不访问接口、不触发工作。

## 3. 原片下载与交接

依次执行[真实下载SOP](reference/video-acquisition-sop.md)步骤1—6，完成登记和每条独立steps.json。登记工具帮助：

```bash
.venv/bin/python -m liveclip acquire -- --help
.temporal-venv/bin/python -m liveclip handoff -- /绝对路径/保留原片.mp4 /绝对路径/steps.json
```

handoff只交接，不代替下载、审核或成片导出。曲线、选择器、实际直播时段和六分钟完整性都必须有真实证据。

## 4. 本地剪辑服务

安装官方Temporal CLI，将 `temporal` 放在服务脚本约定的 `~/Library/Application Support/CANOTWAIT/TemporalClipPilot/bin/temporal`，核对版本后再显式安装server和worker：

```bash
.temporal-venv/bin/python -m liveclip clip-service -- status --role all
# 下列install操作会启动服务，仅在本机配置验收和业务授权后执行。
.temporal-venv/bin/python -m liveclip clip-service -- install --role server
.temporal-venv/bin/python -m liveclip clip-service -- install --role worker
.temporal-venv/bin/python -m liveclip clip-service -- install --role detector
```

检测器首次默认detect；`detector -- mode paused`禁止新提交，`auto`会提交合格任务并可能收费。全局hold、有效租约及付费未知回执仍优先。不要在同一登录会话为两个checkout安装同名服务。

## 5. 飞书和千川

设置唯一交付群，完成整批剪辑及完成通知独立核验后，显式运行一次发送：

```bash
.temporal-venv/bin/python -m liveclip deliver
.material-venv/bin/python -m liveclip material -- status
# 显式启用素材配置并授权对应任务后，才运行或安装worker。
.material-venv/bin/python -m liveclip material -- run
```

`deliver`可能上传并发送已准备文件；`material run`可能上传、打标、追加计划。它们不是只读命令。保留现有独立worker和批次反馈，统一CLI不启动“所有任务”。

## 暂停、恢复和清理

下载整点开关属于外部调度配置，本仓库的安装不会创建或恢复Codex定时任务。全局hold用于阻止新的业务步骤；已发出的网络请求先保留回执。素材使用enabled=false停止后续处理；剪辑使用detector paused。恢复前核对原任务和意图，不换任务ID重跑。

清理是独立能力，只有已核验交付且精确登记的文件可处理。见[文件生命周期](reference/media-lifecycle.md)。本次用户单独授权的已完成上传缓存删除没有扩展为自动清理spool的规则。
