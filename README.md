# Liveclip 直播切片自动化

把直播取材、商品讲解剪辑、飞书交付和千川素材追投放在一个项目中管理。

- **原片下载**：检查历史小时销售高点，完整获取前后三分钟视频，核验来源、音视频和哈希，登记去重并交接。
- **本地剪辑**：通过 Temporal 管理转写、完整语义筛选、实际声画复审和导出；保留付费请求及失败回执。
- **飞书交付**：按讲解主题打包完整原片与切片，分片上传云盘，核对文件、群权限和消息后确认送达。
- **素材追投**：将合格成片上传指定千川素材库、追加“切片”标签和指定计划，独立读回确认。

两条下游流程分别推进。飞书交付不等待千川；五条原片的下一批放行继续受既有反馈门禁约束。

## 整体流程演示

![直播切片整体流程：高点检查、五条原片下载、智能剪辑、飞书与千川并行处理、反馈放行下一批](docs/images/workflow-overview-v1.png)

> 2026年12月9日的目标流程示意，非真实运行录像。图中已标注待补齐环节；完整自动循环尚未通过端到端验收，定时任务保持暂停。

### 六环节原理拆解

[查看完整原理图册](docs/workflow-principles.md)：高点筛选、原片下载与去重、智能剪辑与审核、飞书ZIP交付、千川素材追投、批次反馈与下一批放行。

## 开始使用

需要 macOS、Python 3.12、Chrome，以及已授权的素材平台和飞书账号。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[all]'
python -m liveclip
python -m liveclip status
```

安装和查看状态不会启动下载、调用模型或发送文件。按照[部署指南](docs/deployment.md)准备独立环境、外部授权桥及示例配置，再显式启用所需服务。

| 工作 | 统一入口示例 |
|---|---|
| 查看本地状态 | `python -m liveclip status` |
| 下载登记帮助 | `python -m liveclip acquire -- --help` |
| 交接已核验原片 | `python -m liveclip handoff -- /绝对路径/原片.mp4 /绝对路径/steps.json` |
| 查询剪辑任务 | `python -m liveclip clip -- status WORKFLOW_ID` |
| 查看素材队列 | `python -m liveclip material -- status` |

## 部署与维护

- [四模块结构与交接](docs/architecture.md)
- [安装、运行和暂停](docs/deployment.md)
- [配置与外部依赖](docs/configuration.md)
- [开发验证与发布范围](docs/development.md)

源码仓库不包含账号密钥、真实业务配置、视频、队列或历史回执。迁移机器时，业务状态须通过单独的受控备份恢复，不能把空仓库当作旧任务重跑的依据。

本项目保留现有运行方式：视频平台的页面取材需要已登录桌面和相应控制能力；本地服务受电脑关机、休眠、登录状态及外部接口限制。仓库整合不代表已完成7×24无人值守验收。
