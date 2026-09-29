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

## 当前下游分析入口

`quality_suitability_triage` 的 [connector](../../../stages/quality_suitability_triage/connect_license_gate.py) 对有效决定执行以下过滤：

| `LicenseGateDecision.decision` | 处理 |
| --- | --- |
| `allow` | 继续准备 triage 分析，保留适用义务与原始范围 |
| `review` | 继续准备 triage 分析，完整保留待查项、未知权限及未履行义务 |
| `reject` | 记录跳过及原始原因，不进入本轮 triage 分析 |

过滤只控制是否继续分析，不将 `review` 改写为 `allow`，也不证明执行、修改或再分发已经获准。下游技术可行性、修复计划或质量检查通过，均不能关闭许可问题。新增/替换材料或扩大用途须重新核验相应范围。

`TriageInput` 保存许可决定的引用和哈希，调用方另行保留并提供完整决定。需要将未关闭许可问题带入复现分析时，应携带具体来源、范围、状态和处理要求，不能只复制一个总决定值。

入口过滤与输入绑定/材料核验是不同职责。独立的 `validate_triage_input_semantics()` 还包含覆盖完整性、`LicenseInfo.pending_checks` 等更严格的准备检查；当前 triage stage 调用 policy/scope 校验，不调用该完整输入校验入口。后续接入时应明确采用的准备条件，不能把过滤通过当作所有检查已通过。

## 导出与验证

在项目根目录运行：

```bash
python -m src.contracts.models.license_gate.run
python -m src.contracts.models.license_gate.run validate license_gate_decision /path/to/decision.json
```

三份 schema 写入 `schemas/license_gate/`。`run.py` 校验字段、类型和基础约束；许可事实的语义一致性及 policy 聚合分别由 validation、evaluator 和调用方处理。模型或 schema 的解析成功不证明许可事实已经核实。
