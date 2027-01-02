# License gate：规则 evaluator 与 stage 接入说明

**Evaluator 用 Python rules；许可证分析继续使用现有 LLM agent。** 不需要再增加一个 LLM 来决定最终的 `allow / review / reject`。

这份参考实现依据当前 `LicenseInfo`、`LicenseGatePolicy`、`LicenseGateDecision`、语义校验器和 `analyze_license()` 接口整理。代码没有提交到 GitHub。

## 1. 三层各自做什么

| 组件 | 输入与职责 | 输出 |
| --- | --- | --- |
| `agents/license_gate.py` | 阅读许可证、确定材料范围、分析各场景和动作的权限，记录依据及不确定事项 | `LicenseInfo` |
| `stages/license_gate/evaluator.py` | 校验分析结果，对照 policy，逐项检查覆盖、必需权限和义务处理 | `LicenseGateDecision` |
| `stages/license_gate/license_gate.py` | 读取配置和 manifest，调用 agent、核验接口及 evaluator，保存结果 | 决定和运行文件 |

`codex_runner.py` 仍由现有 `analyze_license()` 调用。Evaluator 不导入 runner，不拼 prompt，不读取许可证原文，也不调用网络。

这样修改准入策略时，能够用已有的结构化分析重跑 evaluator；相同输入和核验记录会得到相同决定。规则可重复不代表上游分析一定正确，事实依据仍由分析与核验环节负责。

## 2. 先把 evaluator 的规则写清楚

按 policy 所要求的「材料类型 × 场景 × 动作」检查，不能只遍历 agent 已经返回的 permission。后者容易漏掉缺失项，甚至把空列表当作全部通过。

| 情况 | 处理 |
| --- | --- |
| manifest、commit、材料身份等绑定错误，或结构/语义矛盾 | 抛异常，由 stage 记录失败 |
| 材料评估、必需权限或必需范围缺失 | 按 `on_incomplete` 得到 `review` 或 `reject` |
| 必需权限是 `prohibited` | `reject` |
| 必需权限是 `unknown` | 按 `on_unknown` 处理 |
| 必需权限是 `allowed` | 该权限项通过，继续检查其他项 |
| 权限是 `conditional`，且 `on_conditional: review` | `review` |
| 权限是 `conditional`，且 `on_conditional: allow_with_plan` | 检查每项义务是否被接受、是否有具体处理记录及相应核验 |
| 所有必需项及核验均满足要求 | `allow` |

最终优先级是 `reject > review > allow`。收集完整原因后再决定，不要遇到第一条 `review` 就返回，后面可能存在明确禁止的用途。与 policy 无关的禁止动作不直接触发拒绝。

`accepted_obligations` 只表示能够接受某类义务，并不表示某个具体义务已经履行。`planned` 也需要具体措施及期限依据。本示例将尚无专门规则的 `other` 义务保留为 `review`。

## 3. 函数入口与必要 imports

主要入口是：

```python
def evaluate_license_gate(
    info: LicenseInfo,
    policy: LicenseGatePolicy,
    *,
    expected_input: LicenseInfo,
    obligation_handling: Sequence[ObligationHandling] = (),
    checks: EvaluationChecks | None = None,
) -> LicenseGateDecision:
    ...
```

其中 `expected_input` 是 collection 从可信 manifest 构造的初始输入，用来防止 agent 改动分析目标。`info` 才是 agent 补充分析后的结果。`policy` 保存准入规则，许可证名称仍在 `info` 内的 assessment 中。

Evaluator 的项目内依赖集中在：

```python
from ...contracts.models.license_gate.common import (
    EvidenceRef,
    LicenseAssessment,
    LicenseGateDecision,
    LicenseGatePolicy,
    LicenseInfo,
    ObligationHandling,
)
from ...contracts.validation.license_gate.license_gate import (
    validate_license_info_semantics,
)
```

其余是标准库的 `hashlib`、`json`、`dataclasses` 和 `Sequence`。先理解 evaluator 的四段即可：校验输入、收集问题、遍历必需权限、汇总决定。完整实现有对应注释。

## 4. 为什么还有 EvaluationChecks

**这是本参考实现新增的内部接口，不是现有 JSON contract 的字段，也不是另一个 LLM agent。**

已有语义校验器能检查字段关系、身份绑定和引用一致性，但不会自动证明材料清单完整、许可证表达式和选定分支适用，或具体义务已经落实。本示例采用一个保守约定：这些检查尚未完成时，保留待处理项。

`EvaluationChecks` 记录三类实际核验的依据：

- `coverage_evidence`：选定 workflows 的材料、版本、范围和实际用途已核对。空材料列表也需要有依据。
- `license_path_evidence`：以 `assessment_id` 为键，记录许可证表达式、选定分支及适用范围的核验依据。
- `handling_evidence`：以 `obligation_id` 为键，记录具体履行措施或计划及相关期限的核验依据。

这些内容应来自有实现的专门检查器或有依据的人工核验。不能把 agent 的 `complete` 声明直接复制成独立核验结果；证据对象非空也不等于证据真实有效。这个接口用于接入真实检查结果，本身不会核实证据原文。

`input_digest` 将记录绑定到本次 `LicenseInfo`、policy 和义务处理记录；内容变化后必须重新检查。它解决过期记录混用的问题，不是对事实真实性的证明。

**当前参考实现尚未实现上述事实核验器。** 未提供 `checks` 时，evaluator 可以正常生成 `review / reject`，但不会自动 `allow`。命令行入口目前也采用这个默认行为。通过核验后的 `allow` 路径已用离线测试验证，实际使用需要接入真正的核验实现。

Stage 提供可选的 `verification_provider` 回调：

```python
# 回调接收已通过语义校验的分析副本和 policy 副本。
# 返回实际的义务处理记录与核验依据。
Callable[
    [LicenseInfo, LicenseGatePolicy],
    tuple[Sequence[ObligationHandling], EvaluationChecks],
]
```

回调需要的 workspace 或外部证据读取能力，可通过闭包或对象依赖传入。没有实现检查器时，先保持默认待审行为；测试里的虚构证据仅供测试规则使用。

## 5. 放进项目的位置

压缩包已按下表的目标路径组织文件。配置示例是新文件，不覆盖现有 policy。

| 交付文件 | 项目目标位置 |
| --- | --- |
| `evaluator.py` | `src/stages/license_gate/evaluator.py` |
| `license_gate_stage.py` | `src/stages/license_gate/license_gate.py` |
| `collection.py` | `src/stages/license_gate/collection.py` |
| `config_loader.py` | `src/config/config_loader.py` |
| `license_gate.yaml` | `configs/_shared/license_gate.yaml` |
| `test_license_gate_integration.py` | `tests/test_license_gate_integration.py` |

Agent、prompt、runner、connector、contracts 和 schemas 复用现有项目文件。

`collect_prepared()` 返回 `(policy, runtime_config, prepared)`。其中 `prepared` 保存原始 manifest、初始 LicenseInfo 和从同一组选定材料生成的 `manifest_context`。独立调用仍可用 `collect()` 获取 `(policy, runtime_config, expected_input, repo_manifest)`。

## 6. Stage 怎么把它们接起来

Stage 按顺序执行：

1. `collect_prepared()` 读取 policy、runtime 和目标 manifest。connector 核对 ID 唯一性，仅解析选中 workflows 直接引用的论文与数据集。
2. 从 `manifest.snapshot_ref` 取得已经物化的本地快照，建立独立输出目录。
3. `analyze_license()` 复用 `prepared.manifest_context` 组装 `LicenseAgentContext`，核对所选 ID 和引用后发送给模型。完整 manifest 和 policy 留在 stage。
4. 仅在接入核验回调时，先校验返回的 `LicenseInfo`，再把副本交给回调。
5. evaluator 统一校验输出与初始材料的绑定和许可语义，使用完整 policy 作出决定。stage 保存分析、核验记录和决定。

Runtime 继续只用 `output_root`、`timeout_s`、`model`、`reasoning_effort`。覆盖顺序是调用参数或 CLI 参数优先，其次 YAML，最后默认值。相对路径统一相对于项目根目录，输出目录应在被分析的快照之外。

在项目根目录运行以下命令；将 manifest 路径和 workflow ID 替换成真实值：

```bash
python -m src.stages.license_gate.license_gate \
  --config configs/_shared/license_gate.yaml \
  --manifest /path/to/repo_manifest.json \
  --workflow-id workflow_1
```

`--workflow-id` 可以重复。示例 YAML 只展示格式，`required_uses` 应根据实际用途选择；当前动作枚举没有单独表达的用途，需要先明确其建模方式。

Python 调用方式：

```python
from src.stages.license_gate.license_gate import run_license_gate

decision = run_license_gate(
    "configs/_shared/license_gate.yaml",
    "/path/to/repo_manifest.json",
    workflow_ids=["workflow_1"],
)

if decision.decision in {"allow", "review"}:
    # 调用后续 stage 的位置。
    pass
```

函数本身不会启动后续 stage。程序错误会抛异常，不能把异常伪装成业务上的 `reject`。

## 7. 运行结果与验证范围

每次运行在 `output_root` 下建立唯一目录，保存：

- `run.json`：运行状态、目标绑定、runtime、结果路径或错误。
- `policy.json`、`expected_input.json`：本次使用的规则和初始输入。
- `analysis/`：现有 agent/runner 的产物。
- `license_info.raw.json`：agent 返回、尚未由 stage 语义校验的结果。
- `obligation_handling.json`、`evaluation_checks.json`：本次 evaluator 的核验输入。
- `license_info.json`、`license_gate_decision.json`：成功完成规则评估后的产物。

CLI 退出码：`allow/review = 0`、程序错误 `= 1`、`reject = 3`。工厂准入对 allow/review 同等放行，输出 JSON 仍保留原始 review 和待查项；reject 是完成评估后的拒绝，不是运行异常。

31 项标准库 `unittest` 测试已通过：覆盖拒绝优先级、空评估、缺失权限、条件义务、过期核验记录、输入绑定、配置优先级和 stage 落盘。测试使用实际 contracts 与 connector，mock 分析 agent；没有调用 Codex 或验证真实许可证条款。

将测试文件放入项目后，可运行：

```bash
python -m unittest discover -s tests -p test_license_gate_integration.py -v
```
