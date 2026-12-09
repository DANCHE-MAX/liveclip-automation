# 新视频检测与任务提交

检测器为独立 Python 常驻服务，每 60 秒扫描下载完成登记，不依赖 Codex 聊天。首次安装默认 `detect`（仅检测），不调用模型、不提交剪辑，不修改旧自动化任务。数据在 `data/temporal_pilot/discovery.sqlite3`，心跳在同目录 `discovery_heartbeat.json`。重启保持模式。

## 下载端的工作边界

旧聊天负责：按既有业务规则选择目标时段、核验来源、预约下载、等待完成、保留原片、完成登记及 SOP 步骤 1—6。它不再负责步骤 7—9 的模型剪辑。修改旧聊天需用户在该聊天明确安排，当前实现未代改其提示词。

下载完成必须使用下载登记库最终返回的保留原片路径。保留实际来源证据、源 SHA256 及每条视频独立的前六步 steps.json。不要制作假通过记录，不要将同一份后续还会覆盖的 journal 交给多条视频。

在项目目录执行（替换两个占位参数）：

```sh
.temporal-venv/bin/python -m liveclip.temporal_pilot.discovery handoff "/绝对路径/保留原片.mp4" "/绝对路径/该视频的steps.json"
```

此命令校验完整下载登记和前六步证据，复制 journal 到检测交接目录，原子写入 manifest；返回清单路径。它不提交、不调用模型。下载端交接后不再对同一来源启动旧剪辑流程，也不能修改/删除证据文件或原片。后续审核在交接副本上追加，不修改下载端 journal。

## 检测条件与历史基线

- 首次成功扫描将当时已有 complete 登记按 SHA 记为历史基线，永不自动重跑。
- 后续新增 complete 来源要求文件两次扫描至少相隔 60 秒且大小/修改时间/文件身份不变。
- 必须有 handoff 清单，来源 SHA 与登记一致，音视频和六分钟时长合格，真实 SOP 证据通过，未被其他付费工作占用。
- 文件缺失、未登记、缺少交接或证据无效时保留具体状态，其他视频继续检查。
- submitted 表示已交给 Temporal，**不代表已成片**；用 Temporal status 查询业务完成情况。
- 登记库发生丢失或文件替换后，恢复时未曾观察过的记录保守记为历史基线，需人工核对；已有提交意图保留。
- 基线后新的视频即使在仅检测期间到达也会保留；切到 auto 后提交已合格积压。
- 初始 70 条登记中归并为 69 个历史 SHA，包含已缺失的旧文件；这个数字不是可用原片数量。

## 日常开关

在项目目录执行：

```sh
.temporal-venv/bin/python -m liveclip.temporal_pilot.discovery status
.temporal-venv/bin/python -m liveclip.temporal_pilot.discovery mode detect
.temporal-venv/bin/python -m liveclip.temporal_pilot.discovery mode auto
.temporal-venv/bin/python -m liveclip.temporal_pilot.discovery mode paused
```

- detect：只校验、记录，不提交；已提交任务继续。
- auto：提交合格新任务及等待中的合格积压，开始后可能产生模型费用。
- paused：禁止新提交；试点 Worker 在活动边界、付费请求和导出前暂停。已发网络请求允许返回并保存结果，导出中的操作允许完成当前安全步骤。不是强制终止进程。

设置模式与提交串行；已有提交调用可能需要最多约 120 秒返回后模式命令才完成。旧系统全局暂停/手工锁也能阻止任务，切 auto 不解除这些控制。损坏的模式配置不得默认为 auto。此前已初始化的检测库或模式记录丢失时，暂停执行并要求核对，不自动恢复默认配置。

## 服务与状态

```sh
.temporal-venv/bin/python scripts/temporal_pilot_service.py status --role detector
.temporal-venv/bin/python scripts/temporal_pilot_service.py install --role detector
.temporal-venv/bin/python scripts/temporal_pilot_service.py stop --role detector
.temporal-venv/bin/python -m liveclip.temporal_pilot.discovery scan
```

只操作 detector，不停止 server 或 worker。停止 detector 不等于暂停已提交任务；要暂停剪辑先设置 paused。

launchd 标签 `com.canotwait.liveclip.temporal-pilot.detector`。日志在 `~/Library/Application Support/CANOTWAIT/TemporalClipPilot/detector.log` 和 `detector.error.log`。心跳 error 或明显超时意味着检测服务异常；无新视频本身不证明下载端存活。本版本记录健康状态，尚未接入主动消息告警。

提交使用固定 SHA+模型身份；落盘 submitting 意图并冻结已验证清单后启动现有准入 CLI，成功回执必须匹配该任务编号。响应未知时不改任务编号，下轮复查并用同编号重试，由 Temporal 拒绝重复启动。来源占用和模型回执保护继续由原流程执行。仅检测也验证来源，但不创建付费来源所有权。

## 验证与限制

`tests/test_temporal_discovery.py` 覆盖模式、文件稳定观察、缺失/损坏交接、初始历史排除、暂停、同编号提交恢复；全套测试日志和真实服务重启证据位于 `outputs/temporal_detector_build/`。

本次默认 detect，未启动真实自动付费任务。需下载端按上述契约交接一个新的合格视频，再切 auto 做首次自动接入验收。旧定时调度未切换；24 小时、72 小时与一周持续运行、真实模型请求中断、导出中断和云端部署尚未验收。本机 LaunchAgent 在用户登录后运行，不能消除本机关机/休眠约束。

2026-12-03 实测：全套 471 项测试通过；隔离的 360 秒合成视频经过实际媒体读取后从 stabilizing 进入 ready，零提交、零模型请求。检测器真实进程退出后由 launchd 恢复，模式和历史基线保持。正式目录当前无新视频交接任务，因此尚不能将此称为生产自动下载到成片的端到端验收。

## 下载与剪辑并行锁

下载端使用 acquisition，Temporal 剪辑阶段保留 clipping；二者可同时执行。浏览器仍使用共享 desktop。调度领取只接受 acquisition PID。下载登记、来源身份和额度事务保护不变，详见 docs/workflow-locks.md。
