# 四模块结构

```mermaid
flowchart LR
    A[历史小时与销售高点] --> B[六分钟原片下载及SOP 1—6]
    B --> C[下载登记和不可变handoff]
    C --> D[Temporal转写、筛选、声画复审、导出]
    D --> E[飞书主题ZIP交付与独立读回]
    D --> F[千川上传、标签、计划成员读回]
    E --> G[五条原片批次反馈门禁]
    F --> G
    G --> B
```

| 模块 | 核心代码 | 本地状态 | 运行方式 |
|---|---|---|---|
| 获取下载 | `download_registry.py`、`download_wait.py`、`hourly_peaks.py`、`acquisition_cycle.py`、`scripts/changuanjia_cua.cjs` | 下载登记SQLite、每条原片steps.json、来源证据 | 桌面取材执行器与登记CLI；下载端仍须真实操作页面 |
| 本地剪辑 | `temporal_pilot/`、`speech_transcription.py`、`sentence_pause_pipeline.py`、`final_media.py` | Temporal服务库、任务库、不可变模型回执 | detector / worker / monitor 独立服务 |
| 飞书交付 | `clip_progress.py`、`batch_delivery.py`、`large_cloud_delivery.py`、`media_lifecycle.py` | 批次、云盘分片意图、文件和消息读回、清理审计 | 批次完成通知核验后，显式运行或独立服务 |
| 素材追投 | `material_worker.py`、`material_backend.py`、`material_browser.py`、`auto_tag.py` | 独立队列、spool、标签及计划成员回执 | 素材worker及其专用Chrome profile |

## 业务契约

- 北京时间固定目标小时为整点前3至2小时；积压按现行下载SOP有界续接。小时内单分钟销售额≥800元的点逐项核验。
- 每点完整前后三分钟，不截断；相同来源/区间复用已核验原片。来源未知、下载未知和已清理登记不得重置重下。
- 每条视频携带真实SOP步骤1—6，交接使用下载登记最终返回的路径；不伪造通过记录。
- 候选先具备完整语义；切片≤30秒，优先15—20秒，声画核验通过才导出。每天最多50条新成片。
- 发包与追投并行；已发送/已上传/结果未知都按原身份恢复，不盲目重复。
- 获取使用acquisition角色，页面交互另外持desktop锁；剪辑持clipping。模型费用、额度和跨项目API间隔沿用既有门禁。

旧模块保留是为了兼容既有账本和测试。新统一入口只转发明确指定的动作，不自动运行旧DeepSeek流程、恢复历史定时任务或清空业务记录。详细操作见 `docs/reference/`，其中历史试验快照不作为新机器的运行现状。
