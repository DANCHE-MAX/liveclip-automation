# 下载、剪辑与发送并行协议 v2（2026-12-03）

下载任务、Temporal 剪辑与发送任务共享文件和桌面，但各有职责：下载任务只获取原片、核验并交接；Temporal 负责模型剪辑、审核和导出；飞书任务只打包、发送和核对回执。审核、哈希去重、未知不重发、暂停和清理规则不变。

## 资源锁

- `acquisition`：下载工作者整轮持有，覆盖选材、领取整点、生成/下载、原片核验和交接，防止两轮下载重入。不得同时申请 clipping 来表示下载身份。
- `clipping`：仅模型剪辑工作者使用。Temporal 每个实际处理阶段持有，后台模型、本地裁剪/导出与登记受保护；与 acquisition 可以同时持有。此轮不扩大多个剪辑任务之间的并发。
- `delivery`：发送工作者整轮持有，阻止两轮发送重入。与 clipping 可以同时持有。
- `desktop`：下载与发送等界面操作者共用，仅操作 Chrome、飞书等桌面界面时持有。所有 CUA 调用（含观察）均在锁内；下载提交后只有确认界面无活动选择器且后台任务可安全运行才释放。发送时必须等上传结束、弹窗关闭并保存回执或未知状态后释放。
- 批次锁：发送某批前，持有该批现有 `.paired_delivery.lock`，覆盖重新读取状态、命名、发送意图、提交、核对和保存。不同批次独立；不得绕开旧锁。
- `reviewed_delivery` 的准备锁和双包生成全局锁保持不变，负责短暂队列生成，不锁整个剪辑过程。

## 使用方式

使用项目 Python 启动持锁进程，执行工具必须配置 **tty=true**，保持 stdin 打开。只有输出 `status=acquired` 且工具返回仍在运行的 session_id 才算取得锁；普通无 stdin 的命令会因 EOF 立即释放，不能据此操作。

下载整轮（automation-3）：

```sh
.venv/bin/python -m liveclip.workflow_locks --owner ACQUISITION_RUN_ID --resource acquisition
```

schedule_anchor --claim 的 --lock-pid 必须对应同 run-id 的 acquisition 进程；clipping PID 不再能领取下载整点。调度时间和既有检查点不变。

模型剪辑（由 Temporal 执行器自动持有，下载端不运行）：

```sh
.venv/bin/python -m liveclip.workflow_locks --owner CLIP_RUN_ID --resource clipping
```

飞书发送整轮：

```sh
.venv/bin/python -m liveclip.workflow_locks --owner SEND_RUN_ID --resource delivery
```

需要桌面时另启动持锁进程（角色锁仍持有）：

```sh
.venv/bin/python -m liveclip.workflow_locks --owner RUN_ID --resource desktop
```

发送某批时用实际 delivery_state.json 路径取得桌面和批次锁：

```sh
.venv/bin/python -m liveclip.workflow_locks --owner SEND_RUN_ID --resource desktop --state /实际批次路径/delivery_state.json
```

锁忙返回 busy / exit 3，本轮保存续接进度退出，不抢占、不清锁、不反复等待。暂停、hold、有效或不明旧租约返回 held / exit 2。绝不把 held 或 busy 当取得锁。

每个持锁进程的 session_id、owner、资源和 acquired 回执保存到本轮审计。操作前确认持锁进程仍活跃；失联或已退出立即停止 UI/提交并重新核对，不能沿用旧 acquired 回执。每次不可逆提交前重新运行 `--check-control`，并读回本批实际状态；它只检查门禁，不取得锁，不允许绕过锁。

阶段结束，用 write_stdin 向**自己的**持锁进程写换行并确认 released；嵌套锁按桌面/批次、角色顺序释放。进程异常退出时操作系统释放锁；锁文件本身不是占用证据，不删除锁文件。不要持有桌面锁等待模型、千川队列或下一轮时钟。

## 迁移旧租约

新协议工作者**不再写**全局 manual_run_in_progress/manual_run_lease_until 来表示整轮运行，也不为自己清除、延长或改写他人旧租约。通过独立角色锁防重入，桌面锁保护界面。

已有旧任务未退出或租约有效/无法解释时保持阻断，不能根据 active_model_run 字段猜测旧任务已不使用桌面。旧租约正常释放或到期后，新任务使用资源锁；全局 workflow_hold / paused_by_user 始终优先。

本协议是协作式互斥：人工操作和未采用协议的其他程序不会自动受控。若出现外部切页、焦点变化或上传不明，保存状态并停止，不盲目重试。

## 数据保护

拆分角色锁不替代下载登记去重、来源唯一付费身份和每日额度账本。下载与剪辑各自正常使用原 SQLite 原子事务；不把长时间下载、模型等待或视频编码放进同一把全局锁。全局暂停和旧人工租约仍同时约束两端。

迁移时仅在自己旧角色锁释放后重新申请 acquisition，不同时持 acquisition+clipping，也不终止他人进程、删除锁文件或改写原始审计。

## 2026-12-04 补充：桌面只锁实际交互阶段

不能仅按 Chrome / 飞书进程名称拆成互不相干的 UI 锁：两者的原生鼠标、键盘、窗口焦点、系统文件选择器共用同一个桌面。当前仍统一使用 desktop；尚未验证隔离控制通道前，不新增可绕过 desktop 的应用锁。

下载整轮持有 acquisition，但将 desktop 限定在实际交互小段：

1. 取得 desktop，核对现场，选择素材并提交生成或下载，保存任务标识、目标文件路径和提交意图。
2. 确认系统文件选择器和模态弹窗均关闭，传输或生成能独立在后台继续，且不依赖焦点/持续点击后，保存安全检查点，释放自己的 desktop。若无法确认，则保存具体阻塞原因，不能仅因“任务仍在运行”无限占锁。
3. 后台等待、文件稳定性检查、ffprobe/完整解码、SHA 核验、登记与 Temporal 交接只持 acquisition，不持 desktop。
4. 如必须读界面进度或点击下一步，重新短暂申请 desktop；忙则保存 waiting_desktop 和原任务标识，在下次续接时核对，绝不重复提交下载。
5. 再次取得 desktop 后重新读界面，不沿用释放前的焦点、元素索引或弹窗判断。安全结束后再次释放。

飞书在第 3 阶段可取得 delivery＋desktop＋本批锁发送；浏览器后台传输不因此需要停止。飞书自己的活动附件弹窗和上传仍遵守既有安全释放条件。改变当前任务的持锁必须由持有者释放，不能杀其他进程、清锁文件或冒充释放成功。

这是现有协议的占锁范围细化；文档更新不会自动让已经执行中的其他聊天释放锁，也不代表两套原生 UI 已可同时操作。
