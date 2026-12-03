# 执行与输出

示例仅展示输入结构。正式运行时，将下方命令中的配置路径指向项目私有副本。

## 正式同批数据

在技能目录执行，输出目录必须不存在：

```sh
python scripts/run_current.py --data /path/to/data --sae /path/to/SAE.xlsx --names references/current-name-map.json --ctms-cutoff YYYY-MM-DD --sae-cutoff YYYY-MM-DD --plans references/current-plans.json --dropout-reviews references/current-dropout-reviews.json --dose-schedule references/current-dose-schedule.json --out /path/to/new-run
```

`--data` 与 `--sae` 均接受 `.xlsx` 或 `.xls`，运行前归一化为 xlsx；`.xls` 无 LibreOffice/Excel 时用 xlrd 重建并标记 `formula_values_unverified`。

正式模式要求两来源截止日均有明确值且一致。测试组合可省略ctms-cutoff并使用--test-batch，始终标记不可正式发布。

读取六个必要CTMS表和独立SAE清单（.xlsx或.xls），不要求目录恰好32个文件。字段及文件名见analyze.py；同项目新文件格式须明确适配，不猜字段。同一CTMS表同时存在xlsx与xls时运行会报冲突，需先保留唯一来源。旧analyze.py直接入口仅作历史回归，不作新版交付入口。

## 输入规则

- 保留目标模板章节，缺乏依据的医学意见留待审核。
- --treatment-map是可选接口，不是必要输入。JSON包含source、review（user-confirmed或monitor-approved）、subjects数组，每项site、subject、treatment。只有实际提供完整且经确认的第二部分清单才应用；重复/遗漏/陌生编号拒绝，原始组别保留。

- 症状附表按示例模板合并2A＋3A、2B＋3B，及示例中的3E＋3月龄（CTRL）；直接从事件及受试者名单重算，不相加已展示的率。CTRL暂不含缺少治疗组对应清单的第二部分；原组名不改为4A。证据保存在symptom-table-evidence.json。

- 可选参数 --expected-ranges 接受经核实的项目范围。格式见 expected-ranges.example.json。无依据时省略参数。

- 名称映射：按 current-name-map.json 的结构建立项目私有映射；新名称核对并保存依据，未知不能静默归类。
- 计划人数仅用于完成率，按现场和组别填写。
- 示例为空数组。使用本次 dropout-review-template.json 逐人复核，保留证据哈希，记录变动后重新审核。
- 接种程序用于核定附表1的适用剂次。正文按本轮已核实进度简述，不抄录方案接种程序。
- SAE：去版本号的一个报告编码计一次独立SAE；同报告多PT保留，输入只保留最新版本。多个版本、疑似重复PT、编码冲突、跨现场身份歧义或超截止日记录需要核对，不能静默删行或重复计数。
- --questions：对象数组，每项提供 `section`（不良事件、合并疫苗或合并用药）和 `description`（最终问题描述）。按需要核对的业务表归类，跨表问题按主要待核对字段归入一个栏目。各栏保留输入相对顺序。归类不明确时向监查人员确认；没有输入不写“无问题”。
- --dose-schedule 的 source 记录方案来源，groups 按原始组名列出适用剂次。
- --metadata：字符串对象，允许project、protocol_version、report_number、report_date、period、reviewer、previous_period。按适用方案首页填写project（项目全称）与protocol_version（编号/V版本）。报告正文不单列SAE清单截止日，两来源截止日仍保留在核验记录中。日期为YYYY-MM-DD。

## 智能体写作与医学意见

初次运行得到narrative-template.json，包含batch_fingerprint。智能体可基于本批核验结果撰写简短描述，--narrative输入结构为：

```json
{
  "batch_fingerprint": "复制本批模板中的值",
  "sections": {
    "dose_ar": {
      "text": "依据本批统计撰写的简短观察。",
      "sources": ["实际指标编号或已读取材料位置"],
      "review": "agent-reviewed"
    }
  }
}
```

可用章节为dose_ar、site_ae、idmc、safety_signal、conclusion。后3项须有正式来源及medical-reviewed标记；标记是对真实审核事实的记录，智能体不得自行假称医学审核。没有依据则保持待填。输入、名称映射、计划、脱落判定、问题或截止日变化时，旧文字绑定失效，需重新撰写审核。哈希只能防止旧文字误用，不能证明医学结论正确；仍需核对来源与内容。

## 输出与验收

按项目模板的位置放图。3.6节现场×组别×剂次AE图只显示发生率，同一组内各剂次柱子紧贴，图内不标例次和人数；两现场同组别同剂次对比图同组两根柱紧贴。3.2.2按现场各组SAE发生率图、两现场同组别对比图呈现，不再生成全组合并SAE图。两个及以上现场且有可比指标时，3.5节加入现场AE比较图。专题图须有当期分析范围和事件日期，不预设重点组别。使用[飞书模板填写](feishu-template.md)在指定模板副本内装配正文、附表和图片。

report.md和report.html是可审阅草稿，charts内为SVG及数值证据。当前包含SOC构成、现场各组SAE发生率及两现场同组别对比、3.6现场各组别×各剂次AE发生率及两现场同组别同剂次对比、≥3级症状；不生成AR图。current-tables.md为部分辅助表，完整正文附表以report为准。

ctms-results.json、sae-results.json、progress-results.json、age-grade-evidence.json保留计数与名单；manifest.json记录来源、脚本及配置哈希；review-status.json记录异常与缺项。不要把内部日志放入正式正文。

每次新目录生成，检查缺项、分子分母、逐人脱落、病例多PT、图形数值与中文、表格行数及上游问题完整性。当前图形可本地读取，飞书嵌入及最终版式需实测。脚本成功不等于完成医学审核或发布。预期频率依据、正式揭盲映射、上期冻结快照未提供时，不生成无依据的范围、组别或增量判断。
