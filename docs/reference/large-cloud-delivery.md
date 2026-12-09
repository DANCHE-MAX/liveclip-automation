# 含原片的主题 ZIP 云盘交付

2026-12-04 用户确认：按讲解主题分类，每个 ZIP 必须包含完整原片；文件名末尾追加简短主题，切片数量不计原片。当前目标为机器人 `liveclip-delivery` 所在的“直播切片交付”内部群，取代历史外部个人私聊路线。

## 当前完成与限制

- 已实现流式 ZIP 校验、原片与成片 SHA-256 验证，每包一份完整原片。
- 新通道 `liveclip/large_cloud_delivery.py` 使用独立配置；不修改旧小文件发送器，不接入定时器，不占桌面锁。
- 已实现分片事务持久化：prepare、逐块上传、finish 各留意图/回执。重启跳过已确认分片。任意未获回执的写入停止并要求对账，绝不自动新建上传或重发消息。上传会话过期也不能静默创建第二个文件。
- 上传完成后关闭公开/全租户链接分享，禁止组织外访问，只授予目标群阅读，并允许已有阅读权成员下载。独立读回公共设置与群协作者后才能发链接。
- 机器人重新下载文件校验完整 SHA-256，然后发链接并独立读回群、发送人、消息正文。机器人下载成功不等于收件人已读/已下载。
- 初次真实预检返回 `99991672`：当前机器人尚未开通云盘权限。没有进行真实分片上传/ACL 修改/新链接发送。因此不能声称远端端到端、分片协议或7×24运行已经验收。

## 入口

工作目录为项目根目录。

```bash
PYTHONPATH=. .temporal-venv/bin/python scripts/prepare_large_cloud_pilot.py
.temporal-venv/bin/python -m liveclip.large_cloud_delivery \
  --config config/feishu_large_cloud_delivery.json \
  --manifest outputs/large_cloud_delivery_20261204/package_manifest.json
```

配置限定唯一试点 manifest，只有显式调用入口才执行，`scheduler_enabled=false`。新批次必须生成独立不可变 manifest 并明确更新允许范围，不能覆盖旧批次回执。目录中原有 `blocked.json` 是历史预检证据；最终状态以新的 preflight、progress、delivery_result 为准。

## 本次四类

|主题|候选编号|切片数|原片数|
|---|---|---|---|
|温度穿搭|1、2、3|3|1|
|绒面结构与抗风|4、5|2|1|
|尺码适配|6、8、9|3|1|
|裤子面料|10|1|1|

沿用用户接受的四组及简短主题标签，组内保留每条完整主题。通用打包函数不负责LLM分类，接收上游确定的分类清单；本轮不是重新调用豆包划分商品讲解。

命名：`YYYY年MM月DD日-HH:mm-HH:mm-第X包共Y包-切片N-主题.zip`。时段取原片北京时间取材范围，不用发送时刻。云盘新包属于用户批准的大文件交付试点，并非把原小包标记为未发送重发。

## 解锁真实验收

在应用 `cli_ab9895da6479dc1b` 后台，为应用身份开通云盘读写权限 `drive:drive` 并发布生效。若后续具体 API 返回其他缺失 scope，依据真实报错补齐，不切换发送身份绕过限制。

开通后依次验证：预检 → 一个真实大包分片上传 → 重启复用已确认分片 → 设置并读回群权限 → 下载字节比对 → 单次发送与独立读回 → 其余包。最后由群成员实际下载确认可用；此前只能称群ACL已核验，不能称用户已下载。

官方协议参考：[分片预上传](https://open.feishu.cn/document/server-docs/docs/drive-v1/upload/multipart-upload-file-/upload_prepare)、[上传分片](https://open.feishu.cn/document/server-docs/docs/drive-v1/upload/multipart-upload-file-/upload_part)、[完成上传](https://open.feishu.cn/document/server-docs/docs/drive-v1/upload/multipart-upload-file-/upload_finish)。当前 CLI 无 typed 分片入口，使用其 `api` multipart 能力；实际服务器参数兼容性仍待权限开通后验证。

## 2026-12-04 权限开通后真实交付结果

权限重新核验通过。四个主题大包均完成真实分片上传（41、41、40、38片），关闭公开/全租户链接分享，向交付群授予 view，并独立读取群 ACL 和下载设置。四包均由机器人完整下载、比对 SHA-256 一致，四条群链接消息逐条独立读回通过。证据：`outputs/large_cloud_delivery_20261204/delivery_result.json` 与每包 `cloud_NN/`。

此前 `99991672` 是已解除的历史阻塞，保留原始 blocked.json 和 verification_before_permission.json 供审计。当前状态见 verification.json。没有重新发送旧小 ZIP，也没有删除本地或云端文件。尚未以群成员身份实际下载；本次未做真实进程崩溃恢复注入，已确认分片恢复与防重发目前是单元测试验证。定时交付未启用。
