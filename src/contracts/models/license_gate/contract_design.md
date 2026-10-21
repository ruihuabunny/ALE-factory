# License gate contracts 与交接

本目录定义固定仓库版本和选定 workflows 的许可事实、策略及 evaluator 决定。字段及基础约束以 [common.py](common.py) 为准；模型均使用 `schema_version="0.2"`。

| 模型 | 生产方与用途 | Schema |
| --- | --- | --- |
| `LicenseInfo` | 调用方固定 manifest、commit、workflow 与材料身份；agent 补充许可事实及证据 | `license_info.schema.json` |
| `LicenseGatePolicy` | 调用方指定材料类型、实际用途、动作及义务处理要求 | `license_gate_policy.schema.json` |
| `LicenseGateDecision` | evaluator 保存决定、实际 policy、完整许可事实、义务与待查项 | `license_gate_decision.schema.json` |

## 来源与判断边界

`LicenseInfo.manifest_ref` 和 `manifest_sha256` 绑定原始 `RepoManifest` 文件，`repo_identity`、`commit_sha`、`workflow_ids` 及论文/数据集 ID 沿用该来源。覆盖状态与权限状态分别表达：`coverage_status="complete"` 只说明声明的检查范围完整，不代表所有用途获准。

`PermissionAssessment` 逐材料范围、用途与动作记录 `allowed/conditional/prohibited/unknown`。`LicenseGateDecision` 则由 evaluator 按实际 policy 形成 `allow/review/reject`，二者不相互替代。`conditional` 的义务即使已经履行也保留；处理计划不冒充履行证据。

## 当前工厂许可准入

`quality_suitability_triage` 的 [connector](../../../stages/quality_suitability_triage/connect_license_gate.py) 对有效决定执行以下过滤：

| `LicenseGateDecision.decision` | 处理 |
| --- | --- |
| `allow` | 放行后续分析、环境准备和复现实验，保留原始范围及记录 |
| `review` | 与 allow 同等直接放行；待查项、未知权限、覆盖缺口和义务原样保留，不再次拦截 |
| `reject` | 记录跳过及原始原因，不进入本轮 triage 分析 |

这是工厂对许可 review 的明确准入策略，不把原始 `review` 改写为 `allow`，也不把许可事实记录伪造为已核实。其他阶段的 review、真实技术约束和科学验收仍按各自规则处理。新增/替换材料或扩大用途按相应范围处理，不能悄悄扩大当前绑定。

Stage 3–5 的所有 agent 调用（包括自定义角色 prompt）统一追加 [license_admission.md](../../../agents/prompts/shared/license_admission.md)。旧计划仅因许可 review 设置的 `c_license`、hard/precondition 或 blocked issue 按该策略解释为准入满足，并在结果中说明原 decision 及策略依据；历史报告、ID 和哈希保持原样，实际实验仍需运行和验证。

`TriageInput` 保存许可决定的引用和哈希，调用方另行保留并提供完整决定。需要将未关闭许可问题带入复现分析时，应携带具体来源、范围、状态和处理要求，不能只复制一个总决定值。

入口过滤与输入绑定核验是不同职责。`validate_triage_input_semantics()` 保留来源、commit、workflow、重复 ID 和已提供材料身份的核对；覆盖不完整、许可 pending_checks、尚无许可评估记录不再成为第二道准入门槛。来源错配仍是输入错误，不能以 review 放行掩盖。

## 导出与验证

在项目根目录运行：

```bash
python -m src.contracts.models.license_gate.run
python -m src.contracts.models.license_gate.run validate license_gate_decision /path/to/decision.json
```

三份 schema 写入 `schemas/license_gate/`。`run.py` 校验字段、类型和基础约束；许可事实的语义一致性及 policy 聚合分别由 validation、evaluator 和调用方处理。模型或 schema 的解析成功不证明许可事实已经核实。
