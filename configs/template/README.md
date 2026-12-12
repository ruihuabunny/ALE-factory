# 主实验模板

每篇论文一个入口。以 Clarabel 为例，在项目根目录运行 `./configs/clarabel/run_clarabel.sh` 即可从 repo discovery 跑到 Harbor export。加 `--check-only` 可以离线检查配置。

## 新增论文

```bash
paper=my_paper
cp -a configs/template "configs/$paper"
mv "configs/$paper/run_template.sh" "configs/$paper/run_$paper.sh"
sed -i "s|configs/template/|configs/$paper/|g" "configs/$paper/_presets/first_five_stages.yaml"
```

在新目录的 `repo_discovery.yaml` 填写种子仓库、论文标题、期刊或会议和发表年份。七份阶段 YAML 均可独立编辑。模板的 Stage 3 和 Stage 4 共用 `configs/_shared/budgets.yaml`。需要多仓库绑定时，在联调配置的 `manual_check` 中设置 `source_repo_only: false` 和 `baseline_bindings`。

```bash
"configs/$paper/run_$paper.sh" --check-only
"configs/$paper/run_$paper.sh"
```

## 运行结果

入口使用论文的 `_presets/first_five_stages.yaml` 从 Stage 1 新建一轮运行，处理该配置发现的全部 workflow。OSQP 的整篇运行使用该论文总配置的通用预算。

`task_construction.yaml` 的 `inputs` 和 `harbor_export.yaml` 的 `manifests` 可留为空列表。Stage 6 使用本轮选定的全部序列、源码快照和 Stage 5 参考工作区。复现结果、环境检查和构建记录在可用时随任务传入。Stage 7 接收本轮 Stage 6 返回的 manifest，包括草稿，由 Harbor 逐项记录导出结果。

终端会打印每阶段的 `status`、各 workflow 的状态和产物位置。有可用产物的 `incomplete`、`blocked` 等结果会继续传递。某条 workflow 缺少下游必需输入时，终端列出缺项，其他 workflow 继续。运行目录内的 `task_construction.yaml` 和 `harbor_export.yaml` 保存实际交接路径。Stage 6 的原始 workflow ID 会保留，同一轮跨来源重名时用不同的 task ID 区分。

退出码 `0` 表示导出完成，`2` 表示缺少下游必需产物，`1` 表示执行或导出出错，`130` 表示取消。Stage 1–6 默认使用项目的 `.venv`，Harbor 默认使用 `.venv-harbor`。可通过 `ALE_PYTHON` 和 `ALE_HARBOR_PYTHON` 分别指定解释器。
