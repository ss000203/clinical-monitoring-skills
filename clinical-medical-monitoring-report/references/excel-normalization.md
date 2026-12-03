# Excel 归一化说明

`run_current.py` 读取前先将 `--data` 与 `--sae` 中的 `.xls` 归一化为 `.xlsx`，`analyze.py` / `sae_source.py` 继续只消费 xlsx。

- `.xlsx` 原样复制；`.xls` 按 LibreOffice → Excel COM → xlrd 重建的顺序转换。
- 同一 CTMS 表同时存在 `.xlsx` 与 `.xls` 时直接报冲突，要求保留唯一来源。
- `normalize_manifest.json` 记录原始/规范文件、SHA-256、转换器、`fidelity`、`formula_values_unverified`。
- 伪 xls（HTML/XML 伪装）直接报错；`.xlsm/.xlsb` 记入 unsupported。
- xlrd 重建时公式单元格只能读缓存值并标记限制；SAE 长编号/日期精度检查继续生效。
