---
name: clinical-remote-monitoring
description: 使用模块化v3.0脚本与豆包 Maker-Checker 双角色架构（prepare 自动固化确定性草稿 + 1路初审生成医学决策 + audit 符号事实反查 + 1路独立红队质检子智能体盲审），核查临床试验Excel中的通用AE、合并用药、知情、入选、偏离、合并疫苗、随访、日记卡、联系卡及SAE跨表记录，并按现场填写飞书监查问题表。
---

> 公开示例版。请先提供本项目的授权模板、适用方案和配置，核对脚本内的分组、阈值与时间窗。示例不得直接用于真实医学判断。


# 临床试验远程监查 v3.0（Maker-Checker 生成-质检分离架构）

本技能采用 **v3.0 生成-质检分离（Maker-Checker）架构**：
1. **声明式临床知识库**（`config/clinical_kb.json`）与**标准问题字典**（`references/finding-catalog.json`）；
2. **L0 零产出任务前置清洗 + Type-A 确定性草稿自动固化**（`prepare` 阶段自动将接种当日 0 天合规 AE、无阳性既往史、已匹配排除项的未入选记录、已匹配跨表事件的备注偏离归入 L0，并将规则 `02/18/19/20` 确定性标准草稿及 L2 默认批次排除自动固化到 `<本轮目录>/auto_decisions.json`，大模型无需重复搬运上百条卡片/随访草稿）；
3. **单一聚焦初审工作包**（`<本轮目录>/workbooks/initial_review_workbook.md`，仅包含约 **35~45 条**真正需要临床医学/药学判断的 L1 高风险任务及按规则聚焦的受试者纵向画像）；
4. **写飞书前强制 `audit` 符号事实反查 + 独立红队质检子智能体（Critic Subagent）盲审**。

仅执行已确认的 20 项检查；留观免后体温与 AE 症状类型比对、由合并疫苗表反推偏离漏记两项不执行。规则修改后运行 `python scripts/test_monitor_rules.py` 并核对[回归样例](references/golden-cases.md)。

---

## 标准五步工作流（严格按序执行，兼顾极速耗时与零假阳性）

### 第一步：运行 `prepare` 完成 L0 清洗、确定性草稿自动固化与聚焦初审包生成

将本轮最新完整 Excel 导出放在独立数据目录，使用全新输出目录执行：

```bash
python scripts/monitor.py prepare --data <数据目录> --cutoff <YYYY-MM-DD> --out <本轮新目录> --protocol <本项目有效方案摘录.txt>
```

`prepare` 会自动完成：
1. `.xls`/`.xlsx` 归一化读取、重复表与随访重复导出行去重、以 `入组信息一览表` 为权威来源的现场归属；
2. 基于 `config/clinical_kb.json` 的临床语义打标（自动豁免标准干扰素效价单位 `万IU / 万单位`、识别纯实验室检验异常、雾化吸入制剂、可稀释口服注射液、`其他+微量泵入`、合理有效成分质量医嘱、常规维生素 AD 持续补充、客观数值直证 1~3 级征集性 AE、同次住院主诊断与伴随症状合并及跨 0—14 天/15—30 天卡片用药同源抑制）；
3. **自动产出两份核心文件**：
   - `<本轮新目录>/auto_decisions.json`：已自动填好规则 `02/18/19/20`（无冲突备注）的确定性标准草稿与全部 L2 常规批次排除（`batch_excludes`），彻底杜绝大模型手写卡片草稿时的跨时间窗篡改；
   - `<本轮新目录>/workbooks/initial_review_workbook.md`：仅包含约 **35~45 条**需临床医学/药学复核的 L1 任务（规则 `04, 05, 09, 10, 11, 15, 17` 等）及对应的受试者纵向医学画像。

---

### 第二步：初审生成 `medical_decisions.json`（问题生成者 / Maker）

由初审智能体（主智能体直接处理，或派出 1 个【初审生成子智能体】）读取：
1. `<本轮新目录>/workbooks/initial_review_workbook.md`（及必要时参考 [rules-ae.md](references/rules-ae.md)、[rules-med.md](references/rules-med.md)、[rules-cross.md](references/rules-cross.md)、[finding-catalog.json](references/finding-catalog.json)）

对工作包中的约 **35~45 条**医学/药学 L1 任务逐条对照受试者纵向画像做出判定，输出 `<本轮新目录>/medical_decisions.json`（格式：`{"run_id": "<run_id>", "decisions": [...]}`）：
- **规则 17（SAE一览表 → 通用AE表）铁律**：若通用不良事件一览表**无对应事件记录**（`ae_same_event` 为空），**必须**按 `facts.recommended_catalog_key` 使用 `17_ae_not_recorded`（标签：`AE未记录`，条款：`AE/SAE记录完整性待核实`），**严禁使用 `SAE未标记`**！仅当通用AE表已有该事件但“是否为SAE”填“否”时才用 `17_sae_unmarked_in_ae`（`SAE未标记`）。
- **规则 09（合并用药）铁律**：干扰素剂量单位写 `300万IU` / `60万IU` / `300万iu` 属中国药典与临床标准规范单位，**严禁报错**；仅拼音缩写 `150wiu`才报 `09_med_unit_error`。
- **规则 11（治疗与用药）铁律**：同受试者同次住院的伴随症状已由脚本在 L0 自动归并到主诊断（按实际严重程度复核）。

---

### 第三步：运行 `audit` 执行符号事实反查并生成《红队质检挑刺包》

初审完成后，**在写入飞书前必须先运行 `audit` 命令**（同时传入 `auto_decisions.json` 与 `medical_decisions.json`）：

```bash
python scripts/monitor.py audit \
  --run <本轮目录/run.json> \
  --decisions <本轮目录/auto_decisions.json> <本轮目录/medical_decisions.json> \
  --out <本轮目录/audit>
```

`audit` 会自动执行两道硬校验：
1. **确定性符号事实否决（Symbolic Fact Veto）+ 文案分级门禁**：
   - 自动阻断任何与源表事实矛盾或违反规则边界的描述（包括：原表 `发生频率=8` 却写“未记次数”、原表有治疗药却写“无针对该症状用药”、原表填了“微量泵入”却写“未见静脉给药”、把标准单位 `万IU` 误报为单位错误、在通用 AE 表无记录时误用 `SAE未标记`、规则 19 日记卡跨窗口引用第 15~30 天记录、同药不同日期与剂量张冠李戴写反、把纯血检指标当成日记卡漏填等）。一旦命中，脚本直接报错阻断，必须先修正对应决策。
2. **自动逆向拼表生成 `<本轮目录/audit/challenge_pack.md>`**：
   - 将所有拟保留的 Type-B 医学/药学问题（约 20~30 条），自动与**原始 Excel 行全量非空字段 + 该受试者纵向医学画像 + 3 项反方挑刺质询**逆向拼接成一份高密度《红队质检挑刺包》。

---

### 第四步：派出 1 个独立【红队质检子智能体（Critic Subagent / Checker）】盲审

主智能体**派生 1 个全新独立上下文的【红队质检子智能体】**（角色：临床监查红队质检专家），**只**给它读取：
1. `<本轮目录/audit/challenge_pack.md>`
2. `config/clinical_kb.json` 与 `references/finding-description.md`

**红队质检子智能体的唯一任务**：以独立“挑刺者”视角逐条审查 `challenge_pack.md` 中的约 20~30 条医学/药学候选问题，核对原始 Excel 全字段里是否有被初审漏看的解释（如频率、体温、微量泵入、伴发同级 AE、关联用药）或违背儿科临床常识的假阳性（如 10% 氯化钾注射液稀释口服、按有效成分质量开具的合理剂量、雾化混悬液单位、干扰素 `万IU` 规范单位、维生素 AD 长期持续补充、单字剂型笔误），输出 `<本轮目录/audit/audit_review.json>`（对每条给出 `approve` / `reject` / `revise` 裁决）。

---

### 第五步：运行 `finalize` 终审并交付飞书多维表格

主智能体将 `auto_decisions.json`、`medical_decisions.json` 与红队裁决 `audit_review.json` 一并传入 `finalize`：

```bash
python scripts/monitor.py finalize \
  --run <本轮目录/run.json> \
  --decisions <本轮目录/auto_decisions.json> <本轮目录/medical_decisions.json> \
  --audit-review <本轮目录/audit/audit_review.json> \
  --discovered-at <本次发现时间ISO格式> \
  --out <本轮目录/final.json>
```

- `finalize` 会自动剔除被红队判定为 `reject` 的假阳性条目、应用 `revise` 修正并重跑符号反查与去重门禁，输出按现场（以 `入组信息一览表` 为权威归属）分组的飞书五字段数据及 20 规则覆盖率矩阵 `rule_audit`。
- 复制用户提供的飞书问题模板，按 `final.json` 中 `sites` 写入五项字段：**问题发现时间、研究号/筛选号、问题描述、问题程度、不符合核查要点条例**（模板中若存在绑定了飞书自带 AI 字段捷径 `builtin_llm_completion` 的其他列如“问题类别”，属飞书侧自动生成，不覆盖核心五字段）。
- 逐现场读回核对记录数、研究号、描述、程度、条款与视图配置，确认无误后向用户交付结果链接与汇总摘要。
