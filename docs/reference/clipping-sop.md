# 直播剪辑自动化SOP

版本：clipping_sop_v2_20261202。2026-12-02用户确认；本文件替代automation-3里旧的选点、数量和职责规则。仅管理剪辑任务，不修改飞书发送任务。

## 执行原则

每小时整点按本SOP执行。每一步严格按“执行动作 → 保存真实成果 → 核查 → 记录通过”推进。核查失败必须先持久保存步骤、错误、预期与实际、证据路径/哈希、已提交意图及下一步处理要求，然后停止本轮、明确报错；不能继续后续步骤、篡改结果或将未知当成无数据。普通内容被明确拒绝、无达标高点、达到日上限等是业务结果，和工具错误/核查失败分开记录。

当前唯一剪辑任务是automation-3；固定北京时间每小时00分00秒。已授权的平台工作仅限本批两个千川账号1799551556946955、1795124141125659素材库上传、追加“切片”标签及追加正在投放的计划，不改预算、ROI、出价或启停。本任务不发送飞书、不执行清理。

## 整点计划校准（2026-12-02）

本会话只保留automation-3。重新校准后的第一个计划整点为2026-12-02北京时间15:00，此后16:00、17:00等逐小时执行。计划证据保存在outputs/clipping_schedule/state.json，不依据实际开始分钟猜目标，也不因延迟把目标移到其他小时。

先读暂停/hold状态。步骤1用本次heartbeat的真实current_time_iso和唯一run-id只读解析计划：

```sh
.venv/bin/python -m liveclip.schedule_anchor --checkin <真实触发ISO时间> --run-id <本轮唯一ID>
```

返回not_due说明尚未到已登记的计划整点（包括旧的提前/积压唤醒），只记回执并安静结束，不下载、不推理，不把它报成“计划未知”。返回due时，保存其planned_slot_bjt、target_start/end作为步骤1证据。步骤2取得同一run-id的acquisition角色锁后，再用相同参数追加--claim --lock-pid <真实持锁PID>原子领取该整点；核对领取时间范围与步骤1一致，保存领取回执后才能继续。

领取动作把下一计划推进一小时并永久保存本轮映射；同一run-id重复调用返回原领取结果，不消费第二个整点。延迟启动仍领取已保存的待执行整点；later_due_slot_count表示后续还有多少到期整点，由日志查漏有界续接，不能把这些小时写成已完成。已领取但后续失败的工作按原运行日志恢复，不能删除领取记录或重置计划来重复收费。计划检查点缺失/冲突才按步骤1失败记录并报错。

## 十步动作及成果核查

| 步骤 | 执行动作 | 必须核查的成果 |
|---|---|---|
| 1 整点触发 | 固定计划整点T，保存trigger与planned_slot_bjt。常规目标为[T−3小时,T−2小时)。例如15:00对应12:00–13:00。 | 调度记录、北京时间、目标起止均正确；实际启动延迟不移动目标。普通目标与补漏的work_target分别保存。 |
| 2 执行门禁与锁 | 读取control_state；检查暂停、hold及有效/不明旧租约；下载端整轮取得acquisition角色锁，CUA前另取desktop锁；步骤7—9由Temporal使用独立clipping锁执行。 | 必须有acquired回执及仍存活的session/PID；只有角色锁不代表可以使用鼠标。每次提交前重查control和对应实际状态。 |
| 3 日志查漏 | 读取最近小时日志、续接队列、原片登记、模型缓存和交付/平台回执，确认中间缺口。 | 获取端按 docs/video-acquisition-sop.md 的2026-12-07补充，从已登记监测起点连续列出本轮实际当前整点减三小时之前全部漏检自然小时，跨天和无日志缺口也纳入积压；每批两个小时可连续续批。输出完整待办/完成/等待/未知清单及证据引用。已完成不重做，未知先核对；已登记缺失文件不得自动重下，旧付费失败不因扩展范围重新收费。旧固定日期队列保留作证据，不再限制全部积压范围。 |
| 4 完整小时选点 | 获取实际所属场次历史回放的完整60分钟单分钟销售额，运行hourly_peaks.select_hour。 | 所有>=800元的分钟均为可剪辑点，等于800也算；不只取最高点，不丢弃并列或相邻分钟。缺少任何分钟时不能确定完整高点集合，须报数据覆盖错误。保存60分钟原始数据和每个点的金额。 |
| 5 六分钟取材 | 为每个点保存前后三分钟范围；先查来源覆盖和登记，再原子预约、生成和下载。 | 逐点核对直播日期、场次、开始/结束、整六分钟、生成与下载意图及实际进度。后三分钟未就绪则等待，不截断。完全覆盖且哈希一致的原片复用；部分重叠不等于完整覆盖。 |
| 6 原片一致性 | 下载稳定后核对预期和实际文件，完成登记。 | 日期时间文件名、场次/高点映射、完整音视频、实际导出时长（允许原平台358–365秒范围但不得伪造绝对语音时间）、SHA-256和complete登记一致。原片名标直播实际取材时段，不用下载时间。 |
| 7 ASR与完整语义准入 | 复用整段ASR；在高点附近找完整、可独立理解的语义展示。纯商品讲解最优。 | 候选必须先有semantic_complete=true、具体完整性证据和ASR中真实开头/结尾原话，才允许进入候选裁剪/审核。半句、依赖片外内容或展示未结束禁止入选。每条0<时长<=30秒，优先15–20秒，不额外设10秒最低值。30秒内无法完整展示就不硬截。 |
| 8 实际裁剪与声画复审 | 按实际气口裁出候选音频和画面，再直接听实际音频、查看实际画面。 | 无截断、跨商品、声画不一致；商品事实必须有本段连续原话支持。至少两个不同商品事实、信息与完整度>=4/5、空话<=20%、商品可见>=80%、空画面<=15%。过滤重复催单、闲聊、物流、价格优惠、断码及时效促销；直播已讲解信息不另索要商品资料。 |
| 9 导出及成片一致性 | 在每日名额内导出，通过final_media核验实际成片。 | 对照本段实际审核ASR、批准的源起止时间、理论时长与实测时长（误差<=0.3秒，实际必须<=30秒）；完整解码音频，并与审核音频比对、抽查导出和源区间画面。保存final_verification、generated_at和最终SHA。每天最多50条新生成视频，计数不因文件删除而重置，未用名额仅在明确无导出时释放，未知导出保留占位。 |
| 10 平台、归档和日志 | 正式报告写入run_state，审核通过内容交接既有待发送队列；串行处理本批双账号素材上传、标签和在投计划追加；建立本批原片+高光文件夹。 | 两账号精确SHA及videoID确认；保留原标签并追加“切片”；完整分页发现LIVE_PROM_GOODS的OVERALL_PROJECT/UNI_PROJECT，仅ENABLE且DELIVERY_OK，写前重查，仅追加本批缺失素材并保留原集合。独立读回后才能记平台完成。文件夹及manifest逐文件核对SHA，日志逐项记录动作和证据；平台未完成则保存platform_pending并报阻断，不能标步骤10完成。 |

## 核查账本：不允许跳步

每个本轮工作项（小时/六分钟窗口）保存独立的步骤账本，例如`outputs/hourly_runs/计划目录/sop/工作项/steps.json`。多高点逐项续接，公共前四步的核查证据可复用但必须仍正确、存在且哈希一致。未完成的点保留游标，不能因为本轮只完成一条就将整小时标完成。

每步保存不可变的`step_N_evidence.json`，结构为：

```json
{"checks":{"实际执行的核查项":true},"artifacts":["/实际存在的核查截图或JSON绝对路径"]}
```

checks中的每一项必须来自上表真实核验，不能照抄true；上表任何核查项缺失都不能记通过。易变的共享状态应先保存本轮快照作为证据，避免后续合法更新改变过去步骤的文件。

必须使用以下检查项名称（每项真实通过才为true；可以增加检查项，不能删减）：

| 步骤 | checks必填项 |
|---|---|
| 1 | schedule_verified、target_verified |
| 2 | control_allowed、role_lock_alive |
| 3 | logs_reconciled、dedup_checked、quota_checked |
| 4 | coverage_complete、all_800_peaks_verified |
| 5 | window_verified、reservation_verified、download_result_known |
| 6 | source_identity_verified、source_hash_registered |
| 7 | semantic_complete_verified、semantic_quotes_verified |
| 8 | audio_review_verified、visual_review_verified、boundary_verified |
| 9 | export_verified、daily_limit_verified |
| 10 | library_both_confirmed、tags_and_plans_confirmed、archive_verified |

步骤6的JSON快照须含实际source_sha256；步骤7引用semantic_result.json，步骤8引用review_result.json，均含相同原片SHA并保持文件不可变。后续模型阶段会重验对应检查项、证据哈希和来源绑定，不接受其他原片的步骤回执。

逐步执行本地门禁：

```sh
.venv/bin/python -m liveclip.clipping_sop --state /本工作项/steps.json --step 1 --evidence /本工作项/step_1_evidence.json
```

随后依次使用2至10。退出码0才允许下一步。非0必须读取并保留错误；失败状态禁止继续，禁止直接改状态为成功。缺失、空、符号链接证据或历史证据哈希改变均失败。核查在调用门禁前就发现错误时，在evidence中将对应检查项记false并提供实际证据，让同一步落下失败回执；外部工具错误也必须以该步失败记录，不得跳过门禁。

步骤4无达标点、步骤7没有完整语义候选或步骤8候选全部被明确拒绝时，保存真实业务结论，在小时run_state标相应终态和未执行步骤“不适用”，不伪造十步全部通过。不得将响应不完整、程序异常或证据不足写成“无合格切片”。

## 缓存、配额与停止条件

- 模型固定doubao-seed-2-0-mini-260428；密钥只从既有本地配置读取，不输出。生产入口必须分阶段执行，禁止一条命令跨越步骤核查：

```sh
# 步骤6已通过后，仅做ASR及完整语义准入，不裁候选、不做精确付费审核或导出。
.venv/bin/python -m liveclip.doubao_clips 原片 --output 唯一目录 --phase semantic --sop-state /本工作项/steps.json
# 核查semantic_result.json并保存步骤7通过回执后，才裁出候选并做实际声画审核。
.venv/bin/python -m liveclip.doubao_clips 原片 --output 同一目录 --phase review --sop-state /本工作项/steps.json
# 核查review_result.json并保存步骤8通过回执后，才允许导出。
.venv/bin/python -m liveclip.doubao_clips 原片 --output 同一目录 --phase export --sop-state /本工作项/steps.json
```

- 三阶段必须使用同一原片、同一输出目录、同一来源绑定账本。data/source_runs.sqlite3按来源SHA+模型登记唯一付费运行；换目录、换提示词、换日期不能绕过既有完成/未知结果而重新收费。原片登记、策略/版本或既有意图冲突先核对并报错。
- source_asr_policy为sentence_groups_v1：每组约5–15秒，通常30–60组，绝对最多100组；整段输出最多8000 token。完整转写及候选选择各一次缓存，模型时间仅定位。
- 每次新模型请求完成后沿用60秒间隔；保存模型/请求/响应ID、提交时间、音频SHA、token/音频token和延迟。错误、未知或不完整不自动重新收费，不回退模型。
- 步骤3调用`.venv/bin/python -m liveclip.daily_clip_limit`核对剩余名额，读取used/remaining。达到上限不再发起新取材/付费推理，保留未处理高点，仍可只读补齐当期小时证据。
- 导出逐条通过data/daily_clip_exports.sqlite3原子占位。跨北京时间午夜时在每个成片正式发布前重新取得新一天名额，尚未发布的草稿不当成可交付成片。若新一天无名额则保留已核验草稿及pending_export_index，次日仅续接本地export，不重新ASR/审核。发布意图或文件结果未知时保留占位，先核对，不重新渲染/覆盖。
- 部分成片已发布而其余等待日名额时，published_report指向不可变delivery_report_NN.json，内容仅含已经核验发布的前N条。将该正式报告引用写入run_state，再交接既有队列、处理其平台和归档；父review_report保留全部候选及待导出游标，不把剩余候选静默丢弃。
- 新规则不自动重跑历史已完成或被拒绝原片，旧失败且策略/版本不一致的先核对。日上限和批次名额不能通过新建输出目录、删除文件或更改直播日期绕过。
- 本地11窗口/66分钟限制已取消；真实平台限制、共享API冷却、模型错误仍须停止。
- 身份、标签、计划、来源或送达结果未知时保留文件和意图，不重传、不重写。手动15条排除清单始终跳过，不能因新SOP重处理。

## 本批千川动作与归档

上传使用`scripts/upload_reviewed_library.py 本批review_report.json`；队列限定本批accepted的精确SHA和两个既定账号。先账号探针，40102最多按原授权刷新一次并重查全部账号；其他非0停止。所有请求包括GET仍走既有共享队列及30秒间隔，不绕过预检。

标签使用此前授权的千川官方界面方式并由API独立读回。须先运行post_upload读取实际视频与标签；缺标签时先保存精确意图，保留旧标签。tags=null必须先有官方界面真实旧标签证据。已有标签不重复写；sending/uncertain只读回。不得调用不覆盖千川素材库的EBP标签接口。

2026-12-02标签衔接修复：post_upload及上传器返回exit 3且status=needs_official_ui_tagging时，是步骤10内的已授权官方页面待办，不是上传失败，也不是步骤10通过。读取返回的精确account、sha256、video_id，获取desktop锁，在官方视频库核对本批唯一名称/materialID及真实旧标签；null仍不得当[]。按原流程保存截图、--tag-intent、正常追加“切片”、刷新页面读回，再释放desktop并运行同一报告的post_upload独立确认。只恢复该精确待办，不重新上传、ASR或重打包。status=tag_reconciliation_required或已有sending/uncertain仅查询核对，不再次提交标签。真正的API错误、身份冲突、未知写入或页面核验失败仍立即保存失败并停止。UI待办没有处理完不得提前运行第10步失败门禁来封死已授权恢复；若无法完成UI核对则按真实原因记失败，不能假装完成。

只向真实在投计划追加，不启用暂停计划。无在投计划保留待办。计划写入失败、未知、限流立即停止，不自动再次提交；先查成员，已有则确认，曾提交但缺失则保留uncertain待核对。

归档命令：

```sh
.venv/bin/python -m liveclip.clip_folder /本批/review_report.json
```

归档默认在`data/剪辑归档/YYYY年MM月DD日HH:mm-HH:mm切片X号/`，包含完整原片副本、高光切片及manifest。跨日写全结束日期。X为同日同取材时段的批次号，内容相同复用同目录，不覆盖冲突文件。所有副本复制后重新核对哈希，不移动原登记路径。

本地副本可先暂存，但平台证据未全部通过时只能标platform_pending，CLI退出2，步骤10不得标完成。正式审核报告及审核合格内容照旧通过reviewed_delivery交接，千川排队不阻止外部任务按原授权发送；本SOP不修改发送任务。

所有日志、原片/成片哈希、模型回执、平台写前意图/请求与独立读回永久保留。既有清理门槛不变；本任务不执行删除。

## 用户指定的单轮验收

若control_state.sop_acceptance_test.status为pending_scheduled_run且planned_slot_bjt与本轮领取整点一致，则本轮同时执行用户要求的真实SOP验收；不另建定时任务、不强行选素材、不重复历史收费请求。先读取其receipt_path对应的验收请求。

结束时在该验收目录原子保存result.json：本轮计划/实际时间、普通目标及补漏目标、十步各自状态和核查证据、原片与成片数量/SHA、模型及平台回执、归档路径、失败步骤和原因。十步真实通过才记complete；无高点、无完整候选或全部拒绝时注明实际测试到的步骤与未测试步骤，不能称全流程验收通过；任何核查失败记failed并停止。

在control_state锁内仅更新对应的sop_acceptance_test（核对请求路径和计划整点仍一致），保留请求及结果引用。用户明确要求这一次测试，因此该轮需要在当前对话报告真实结果或具体失败步骤；不改变其他日常运行的通知偏好。
