# 飞书模板

请提供授权模板并创建副本。核对 scripts/plan_feishu.py 的 SLOTS、表格结构及章节标题，按目标模板调整。先运行该脚本的 --help 查看参数，用 --preview 检查本地编辑计划。

生成正式编辑计划前，将环境变量 MONITOR_TEMPLATE_ID 设置为源模板文档 ID。需要替换分级链接时，同时设置 MONITOR_OLD_GRADE_LINK 和 MONITOR_DOC_BASE，后者为本租户 HTTPS 文档前缀，末尾为 /docx。未配置时手工检查链接。仅在确认副本 ID、版本和修改范围后应用计划，再回读核对。
