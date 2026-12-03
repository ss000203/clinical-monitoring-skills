# Excel 归一化与分片合并

`qc_report.py prepare` 在读取前先做输入归一化，核心统计逻辑只消费 `.xlsx`。

## 格式支持

- `.xlsx`：原样复制到运行目录 `_normalized_input/`，不重写、不改内容。
- `.xls`：转换为 `.xlsx`，转换分档：
  1. LibreOffice `soffice --headless`（高保真，保留公式）；
  2. Windows Excel COM（高保真，保留公式）；
  3. `xlrd` 读值 + `openpyxl` 重建（值 + 基础格式，公式只读缓存值）。
- 转换结果记录在 `normalize_manifest.json`：原始/规范文件路径、SHA-256、转换器、`fidelity`、`formula_values_unverified`。
- 伪 xls（HTML/XML 伪装）直接报错，不猜测解析；`.xlsm/.xlsb` 记入 `unsupported`，不静默忽略。

## 同角色分片合并

- `prepare` 识别到同一角色多张表且字段映射一致时，调用 `excel_merge.py` 生成 `_merged_input/<role>.xlsx`。
- 完全重复行去重；违背/偏离按 `id` 冲突检测，同 id 不同值报 `shard_conflict`。
- 单来源角色原样复制，多来源角色合并后作为唯一逻辑来源，再执行原有统计与筛选导出。
- `merge_manifest.json` 记录来源文件、各来源行数、去重数、合并结果 SHA。

## 限制

- 重建转换（无 LibreOffice/Excel）时，xls 公式单元格只能使用缓存值，且无法区分公式与常量；相关记录会标注 `formula_values_unverified`。
- 合并后的筛选 Excel 保留全部列与基础格式，跨来源的打印版式/主题样式可能不逐项一致；需要完全一致时请用 Excel 或 LibreOffice 先统一另存为 xlsx。
