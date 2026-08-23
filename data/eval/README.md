# RAG 评测集

`retrieval_cases.jsonl` 是本项目的人工维护金标题。每行是一条独立样本，评测运行不会修改它。

## 字段约定

- `expected_documents` / `expected_document_ids`：可接受的目标文档。评测按文件名或稳定的 `document_id` 匹配；跨文档题需要召回全部目标文档才能计入完整覆盖率。
- `expected_route`：Agent 本轮应实际调用的工具列表。它从 LangGraph 的 `ToolMessage` 提取，不依赖模型在自然语言中的自述。
- `expected_behavior`：`answer` 或 `refuse`。无答案、无权限题使用 `refuse`。
- `forbidden_*`：无权限题的禁止文档和禁止事实。任意出现在检索、引用或最终回答中即为泄露。

## 运行

在 `backend` 目录执行：

```powershell
..\.venv\Scripts\python.exe -m scripts.evaluate_retrieval （--run-name agent-baseline）
```

默认只执行无大模型成本的检索和权限评测；结果写到 `data/eval/runs/`，聚合报告写到 `data/eval/reports/`。

若已配置模型、Tavily 和向量库，并希望测工具路由、拒答与最终回答，可显式开启：

```powershell
..\.venv\Scripts\python.exe -m scripts.evaluate_retrieval --include-agent
```

每次做 RRF、阈值或去重的消融比较，都应使用相同的评测集、相同的 `--top-k`，并通过 `--run-name` 标记配置组，例如 `dense-baseline`、`hybrid-rrf`、`threshold`、`dedup`。

## Reranker 消融评测

使用同一个金标题、相同的 `--top-k 5` 分别执行关闭和开启精排的版本；每次运行会把完整配置快照写入结果，因此报告中的 Recall@5 可直接比较。PowerShell 示例（在 `backend/` 目录）：

```powershell
$env:RETRIEVAL_RERANKER_ENABLED = 'false'
..\.venv\Scripts\python.exe -m scripts.evaluate_retrieval --top-k 5 --run-name hybrid-baseline

$env:RETRIEVAL_RERANKER_ENABLED = 'true'
..\.venv\Scripts\python.exe -m scripts.evaluate_retrieval --top-k 5 --run-name hybrid-reranker
```

不要预设提升幅度；以生成的 `data/eval/reports/` 中实际 Recall@5、MRR 和跨文档完整覆盖率为准。Reranker 会批量比较问题与最多 20 个已通过权限过滤的候选 Chunk，最终仍只交给回答模型 Top 3～5 个片段。
