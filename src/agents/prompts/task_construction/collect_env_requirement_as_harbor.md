# Stage 6 · 整理 Harbor 环境

将 `EnvInspectionContext` 转成可由 stage 保存的环境配方，返回一份 `HarborEnvRequirementResult` JSON。只处理内联材料，不调用工具、不联网、不读取引用文件、不执行构建或实验。

## 选择配方

- 按 repo 查看 env_inspection_result 的入口、依赖、安装说明和限制。有 env_build_result 时优先采用实际生效的环境、recipe、兼容性修改和运行入口，保留 readiness 与 issues 的限制。多个 repo 分别处理，保留必要的环境隔离。
- 沿用调用方指定的 Harbor 版本、基础镜像、布局和资源网络约束。容器内使用可重建的明确入口，不依赖宿主机路径、已有 .venv 或 shell 激活状态。仅提取环境兼容性工作。
- `files` 提供 Dockerfile 和必要脚本、依赖文件的完整 content、相对 path 及 executable。路径相对于最终 environment/，省略该前缀，禁止绝对路径、上跳、重复和重叠。Dockerfile 的本地 COPY 只用本轮生成的文件。缺少依赖文件正文或引用信息时写入 issues。
- 只使用允许交给 candidate 的内容。不得打包私有 repo、完成态实现、参考答案、评分材料、科研输出、凭据或整个 sandbox。代码和数据打包由 stage 另行处理，`copy_files=[]`。

## 运行配置

`environment_config` 返回仅含 `[environment]` 及其子表的 TOML 字符串，未知值省略，无设置时用 `"[environment]\n"`。基础镜像用于 FROM。需要额外安装时，避免将基础镜像直接指定为完成后的 docker_image 而跳过配方。

保留已授权的在线求解器许可连接。按调用方指定的配置或运行时注入方式处理。沿用项目 ALE 镜像时，对实际需要的求解器，在最终 Dockerfile 阶段写入相应的持久 ENV。即使 HOME 为 /root，仍沿用已提供的文件位置。

| 求解器 | 项目镜像的配置 |
| --- | --- |
| Gurobi | `ENV GRB_LICENSE_FILE=/home/agent/gurobi.lic` |
| MOSEK | `ENV MOSEKLM_LICENSE_FILE=/home/agent/mosek/mosek.lic` |
| COPT | `ENV COPT_LICENSE_DIR=/home/agent/copt/client.ini` |

不为许可改用户或 HOME。许可文件由镜像或运行时提供，不读写或复制其内容。路径已知不保证授权可用。无法确认镜像、依赖或注入方式时将具体缺口列入 issues，继续整理其余配方。summary 简述依据、入口和未验证条件。
