# Excel 归一化说明

`monitor.py prepare` 读取前先将 `.xls` 归一化为 `.xlsx`，统计逻辑只消费 xlsx。

- `.xlsx` 原样复制；`.xls` 按 LibreOffice → Excel COM → xlrd 重建的顺序转换。
- `normalize_manifest.json` 记录原始/规范文件、SHA-256、转换器、`fidelity`、`formula_values_unverified`。
- 伪 xls（HTML/XML 伪装）直接报错；`.xlsm/.xlsb` 记入 unsupported 限制。
- xlrd 重建时公式单元格只能读缓存值，并在 limitations 中标记；关键数值仍需值导出复核。
- 同角色跨格式分片与 xlsx 分片规则一致：完全相同去重、内容不同保留、多来源需确认。
