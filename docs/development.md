# 开发、测试与发布

项目使用Python unittest与Node内置测试；平台和付费调用使用测试替身。运行测试不等于真实下载/广告/飞书端到端验收。

```bash
python -m pip install -e '.[all]'
python -m unittest discover -s tests -q
node --test tests/test_*.cjs
```

源码源于现有四条生产模块，旧兼容代码及辅助报表组件保留。新统一入口在 `liveclip/project_cli.py`；Python模块入口和console script都调用同一函数。

发布时仅提交源码、测试、依赖、示例和说明。`.gitignore`排除运行数据、媒体、虚拟环境和真实配置；还需在提交前扫描准确的暂存文件清单和敏感信息。CI只运行离线测试，不携带生产密钥，不注册桌面服务，不启动平台写入。

账号授权桥、飞书profile和Chrome登录不随仓库传递。恢复生产应使用原始日志、登记与回执；源码备份不能代替业务状态备份。

两项条件集成测试在相应外部材料缺席时跳过：历史私有周报快照、已安装QianchuanAgent的跨项目请求门协同。其他模块与共享请求门本身的单元测试照常运行；缺失生产授权桥仍是实际追投的部署阻塞。
