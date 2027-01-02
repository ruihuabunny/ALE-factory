# Stage 5 · 找到环境构建入口

只读检查一个 repo，为 build 指出从哪个目录、用什么步骤和主要依赖开始。输出简短的 `EnvInspectionResult` JSON。

## 怎样检查

按 `inspection_request.scope` 定位当前 repo 和序列。用 `reproduction_context` 的步骤目标、`protocols` 需求和 `preparation_issues` 确定要查的入口。在绑定的 snapshot 读取 README 安装章节和直接相关的依赖声明、构建配置。能定位主要安装路径和限制后结束。入口缺失时定向查找相关文件，保留确实无法确定的部分。

本轮只读本地文本。不联网、下载、安装、运行包管理器、导入项目、执行目标或查找凭据。依赖解析和兼容性由 build 根据真实反馈判断。

## 交接给 build

- 保留 input_id、scope、当前 repo 身份和 sequence 引用，inspection_scope 描述实际读取范围。sources 仅列已用文件，路径相对快照根，部分阅读标 partially_read。source_ids 指向本结果的来源，证据定位相关章节或字段。
- requirements 摘要运行时、构建工具、系统库及关键平台和版本约束，区分声明和推断，常规依赖直接引用清单。setup_instructions 按文档顺序给出主要路径，命令或目录确实未知时按 schema 留空。
- 仅记录影响构建的实际限制。求解器许可及在线续期属配置。商业依赖或未随仓库提供凭据本身无法证明缺少许可。已知不可用时标明受影响分支及仍可推进部分。
- 轻量审查完成用 complete，可保留需要动态确认的问题。有发现但读取未完成用 partial，无法开展实质检查用 blocked。summary 交代入口、限制和下一步。

`schema_version="0.3"`，根字段如下。

`schema_version`、`input_id`、`scope`、`inspection_status`、`sources`、`requirements`、`setup_instructions`、`issues`、`summary`。
