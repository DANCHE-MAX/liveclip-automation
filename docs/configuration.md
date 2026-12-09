# 配置与授权

`config/*.example.json` 是模板，真实 `config/*.json` 不入库。复制后逐字段核验；模板默认关闭外部写入。运行数据和凭据留在本机。

| 文件 | 用途 |
|---|---|
| `material_worker.json` | 素材上传、标签、指定计划及精确任务白名单 |
| `clip_progress.json` | 批次通知、唯一交付群、身份及发送配置 |
| `feishu_large_cloud_delivery.json` | 私有云盘分片上传及manifest允许范围 |
| `temporal_processor.json` | 原有剪辑处理器，不更换模型或放宽审核 |
| `acquisition_cycle.json` | 每批五条原片及反馈门禁 |
| `media_lifecycle.json` | 已核验交付文件归档、精确路径清理 |

控制门位于 `outputs/control_state.json`。部署时使用 `config/control_state.example.json` 初始化该路径，而不是复制为普通config文件。模板 `workflow_hold=true`，必须完成配置核验并有业务授权后才解除。

## 模型与音频

豆包读取 `ARK_API_KEY` 或 `.secrets/ark_api_key`，不把密钥写入配置模板。模型身份及任务参数由既有契约冻结，模型调用必须遵守付费请求唯一性和未知结果保护。保留本地Whisper及现有音频依赖；缓存命中不重新调用付费模型。若选用TOS音频路径，单独按原模块配置本地凭据；不要把真实TOS配置提交到GitHub。

当前 `speech_sentence_pause_v2` 使用独立的豆包语音转写凭据：`DOUBAO_SPEECH_API_KEY` 或 `.secrets/doubao_speech_api_key`；也支持现有语音适配器的 `DOUBAO_SPEECH_APP_ID` + `DOUBAO_SPEECH_ACCESS_TOKEN`。这不是ARK密钥，不能相互替代。该路径还需私有TOS音频配置及 `TOS_ACCESS_KEY_ID`、`TOS_SECRET_ACCESS_KEY`，因此示例处理器并非仅填一个ARK密钥即可运行。

## 飞书

安装官方 `lark-cli`，使用单独profile完成正常授权，并核验应用、群身份和所需文件/消息权限。填入模板中的应用及群身份字段；`cli_path` 使用实际可执行文件绝对路径。外部个人私聊的历史回执继续保留，但不是当前群云盘通道的默认收件人。

## 千川

当前素材适配器明确限定账号 `1795124141125659` 和计划 `1797385644951627`；这两个值是授权范围标识，不是访问密钥。修改目标需要连同适配器白名单和权限一起审核，不能只改模板。

授权使用已安装的QianchuanAgent桥：`http://127.0.0.1:8081/health` 和 `LIVECLIP_QIANCHUAN_SERVICE` 指定的兼容Python服务。服务须提供原应用身份、`_probe_account`、`_refresh_token`、`_keychain_read` 与凭据服务名；凭据仍在系统钥匙串。桥程序不是本仓库附带的完整独立广告授权服务，缺失时会阻断。

素材worker的专用Chrome首次需要人工登录。上传意图没有响应、标签不明、计划成员读回不全时保留阻塞。不要删队列或重传来绕过。
