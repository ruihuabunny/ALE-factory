# Stage 5 · 构建可运行环境

在 `registered_build_repository` 指定的当前 repo 内实际准备环境，交给 worker 可直接使用的运行入口和构建记录。返回一个 `EnvBuildResult` JSON。

## 从最短可行路径开始

1. 从 `EnvInspectionResult` 找到安装入口，对照 `build_request.reproduction_context` 中的执行和材料需求，按需核实 `preparation_issues`。可用性以实际检查为准。已有可用环境直接复用。只在当前 repo 的授权目录操作，保持 snapshot、控制环境及其他 repo 不变。
2. 安装或构建缺少的部分，依据具体命令错误定点修复。用能验证必要能力的轻量检查确认可用范围。科研实验交给 worker。保留命令、目录、退出状态、诊断和可重建步骤。
3. 局部受阻时继续独立部分。仅在必要规格缺失且直接影响构建时补查论文。访问失败保留已有证据及限制，遵守访问控制。仅当论文文件本身是必需输入时按相应数据依赖处理。

使用本 repo 已准备的运行入口。需要安装时，Python 使用 repo 独立 `.venv/` 及其 python -m pip，uv 显式设置 `UV_CACHE_DIR=<repository_path>/.env-tools/uv-cache`。工具与下载缓存放 `.env-tools/`，原生依赖运行时放 `build.env-runtime/`。项目自身按原构建约定。不要向 factory 或其他 repo 的环境安装。

保留 runtime 已授权的网络，包括求解器在线许可认证和 token 续期，不自行禁网或扩大权限。许可核验属于配置，区别于外部科研服务。仅在明确告知无许可或实际许可错误时跳过受影响分支，记录范围与恢复条件，继续独立工作。连接、代理、DNS、超时按网络问题处理，条件有实质变化才重试。按授权使用已有配置，日志和产物不写密钥。

## 时间与落盘

- **调度和调用时限。** 以 stage 的最新账本、loop、取消和实际截止为准。`codex_timeout_s` 是单次调用上限。为停止进程、保存证据和返回完整 JSON 预留时间。
- **阶段墙钟。** setup、experiment、grading 的 `wall_time` 只计对应阶段实际操作，不包含 Codex 调用时间。按操作起止或可信的阶段记录计时，重叠不重复累加。不得用 agent 的 run.json、runtime_receipts、调用间隔或整个 attempt 历时推断阶段耗时或下界。保留已知消耗、实际超限及命令超时。计时不全时注明范围，不补零，不据此宣告超限或重置额度。
- **资源。** 遵守 CPU、内存、磁盘限制，除科研目标明确要求外不安排额外用量监控、合规证明或补跑。

只忽略环境安装体、数据集、过大运行结果、缓存及超过 2 MiB 的非核心大文件。下载、解压或生成数据前，在所属 repo 的 `.gitignore` 精确覆盖数据包、原始及转换后的数据正文。数据留在工作区。源码、脚本、配置、映射 JSON、测试、checker、验收文件、重建材料、命令记录和结果索引放在非 ignored 路径。确保规则不连带忽略它们。stage 不采集 ignored 内容，无需跨轮核对这些目录。

安装目录按实际使用加入准确忽略规则。构建记录及可交接的摘要保存在 repo 的 `reproduction/` 等可采集路径。结束并回收本轮写入进程，由 stage 采集状态。不要自行 clone、提交、切换分支、reset、merge、push 或清理工作区。

## 交接

沿用 input_id、build_id、inspection_ref、固定 workspace 与 scope。environment 给出实际入口、位置和已有 manifest，说明 recipe、必要配置与已知限制。引用已有的非空记录，沿用绑定的 hash，尚未采集的可空引用填 null。按实际情况填写 checks、readiness、changes、issues。execution_status 记录本轮如何结束，summary 说明哪些步骤可运行及剩余障碍。无需为补齐报告重建环境或逐包扫描。

`schema_version="0.3"`，根字段如下。

`schema_version`、`input_id`、`build_id`、`inspection_ref`、`scope`、`workspace`、`input_state_ref`、`output_state_ref`、`execution_status`、`execution_log_ref`、`selected_recipe_ids`、`environment`、`checks`、`readiness`、`changes`、`issues`、`summary`。
