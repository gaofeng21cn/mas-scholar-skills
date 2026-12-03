# MAS Scholar Skills

医学科研技能、文献检索适配器、引文核验与出版级图表生成工具包（`opl.package.v2`）。遵循 **Progress First** 与 **本地文件归用户主权** 原则：

- **默认开放兼容**：跨模块 JSON 与 Schema 默认允许扩展字段（采用必填键子集校验，不滥用 `additionalProperties: false` 或 `set !=` 全键封死）。
- **零本地文件哈希阻断**：用户在本地微调图表、PDF 或技能说明时，校验脚本记录实时摘要而不抛硬错误中断工作流。
- 保持 `opl-package.json` 导出的全部 35 个 `skills` 与 10 个 `module_ids` 路径稳定；改动后运行 `bash scripts/verify.sh fast` 验证。
