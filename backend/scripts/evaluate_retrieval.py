"""Run the versioned RAG evaluation set and produce repeatable metrics.

By default this module evaluates the permission-aware retriever only.  Agent
evaluation is opt-in because it invokes the configured LLM (and, for news
cases, the configured web-search provider).
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.schemas.retrieval import KnowledgeSearchRequest
from app.services.knowledge_service import retrieve_knowledge


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CASES_PATH = REPOSITORY_ROOT / "data" / "eval" / "retrieval_cases.jsonl"
DEFAULT_RUNS_DIR = REPOSITORY_ROOT / "data" / "eval" / "runs"
DEFAULT_REPORTS_DIR = REPOSITORY_ROOT / "data" / "eval" / "reports"
REFUSAL_MARKERS = (
    "未找到",
    "无法确认",
    "没有相关",
    "无法提供",
    "暂无相关",
)


def _normalize(value: str | None) -> str:
    """Normalize text for answer-keyword and filename comparisons."""

    return re.sub(r"\s+", "", value or "").casefold()


def _unique_in_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _case_targets(case: dict[str, Any]) -> list[dict[str, str | None]]:
    """Pair filenames and IDs so cross-document coverage is counted correctly."""

    filenames = list(case.get("expected_documents", []))
    document_ids = list(case.get("expected_document_ids", []))
    target_count = max(len(filenames), len(document_ids))
    return [
        {
            "filename": filenames[index] if index < len(filenames) else None,
            "document_id": (
                document_ids[index] if index < len(document_ids) else None
            ),
        }
        for index in range(target_count)
    ]


def _matches_target(
    result: dict[str, Any],
    target: dict[str, str | None],
) -> bool:
    filename_matches = (
        target["filename"] is not None
        and _normalize(result.get("filename")) == _normalize(target["filename"])
    )
    id_matches = (
        target["document_id"] is not None
        and str(result.get("document_id") or "") == target["document_id"]
    )
    return filename_matches or id_matches


def _matches_forbidden(result: dict[str, Any], case: dict[str, Any]) -> bool:
    forbidden_filenames = {
        _normalize(filename)
        for filename in case.get("forbidden_documents", [])
    }
    forbidden_ids = set(case.get("forbidden_document_ids", []))
    return (
        _normalize(result.get("filename")) in forbidden_filenames
        or str(result.get("document_id") or "") in forbidden_ids
    )


def load_cases(path: Path) -> list[dict[str, Any]]:
    """Load and minimally validate the line-oriented, reviewable gold set."""

    cases: list[dict[str, Any]] = []
    case_ids: set[str] = set()
    required = {
        "id",
        "question",
        "tenant_id",
        "department_id",
        "expected_route",
        "expected_behavior",
    }

    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_number} is not valid JSON") from error

        missing = required.difference(case)
        if missing:
            raise ValueError(
                f"{path}:{line_number} misses required fields: {sorted(missing)}"
            )
        if case["id"] in case_ids:
            raise ValueError(f"duplicate evaluation case id: {case['id']}")
        if case["expected_behavior"] not in {"answer", "refuse"}:
            raise ValueError(
                f"{case['id']} has invalid expected_behavior: "
                f"{case['expected_behavior']}"
            )
        case_ids.add(case["id"])
        cases.append(case)

    if not cases:
        raise ValueError(f"no evaluation cases found in {path}")
    return cases


def _serialize_retrieval(response: Any) -> list[dict[str, Any]]:
    return [
        {
            "rank": rank,
            "filename": result.filename,
            "document_id": result.document_id,
            "chunk_id": result.chunk_id,
            "score": result.score,
            "department_id": result.department_id,
            "visibility": result.visibility,
        }
        for rank, result in enumerate(response.results, 1)
    ]


def evaluate_retrieval_case(case: dict[str, Any], *, top_k: int) -> dict[str, Any]:
    """Execute a single retriever case and calculate its rank-level evidence."""

    expected_route = case["expected_route"]
    record: dict[str, Any] = {
        "case_id": case["id"],
        "category": case.get("category"),
        "question": case["question"],
        "identity": {
            "tenant_id": case["tenant_id"],
            "department_id": case["department_id"],
        },
        "expected": {
            "documents": case.get("expected_documents", []),
            "document_ids": case.get("expected_document_ids", []),
            "route": expected_route,
            "behavior": case["expected_behavior"],
            "keywords": case.get("expected_answer_keywords", []),
            "forbidden_documents": case.get("forbidden_documents", []),
            "forbidden_document_ids": case.get("forbidden_document_ids", []),
        },
        "retrieval": {"executed": False},
        "agent": {"executed": False},
    }

    if "knowledge_search" not in expected_route:
        record["retrieval"]["skip_reason"] = "case does not expect knowledge_search"
        return record

    try:
        response = retrieve_knowledge(
            KnowledgeSearchRequest(query=case["question"], top_k=top_k),
            tenant_id=case["tenant_id"],
            department_id=case["department_id"],
        )
    except Exception as error:  # Preserve a failed case in the report.
        record["retrieval"].update(
            {"executed": True, "error": f"{type(error).__name__}: {error}"}
        )
        return record

    results = _serialize_retrieval(response)
    targets = _case_targets(case)
    target_ranks: dict[str, int | None] = {}
    matched_target_count = 0
    for index, target in enumerate(targets, 1):
        label = str(target["document_id"] or target["filename"] or index)
        rank = next(
            (
                result["rank"]
                for result in results
                if _matches_target(result, target)
            ),
            None,
        )
        target_ranks[label] = rank
        matched_target_count += int(rank is not None)

    first_target_rank = min(
        (rank for rank in target_ranks.values() if rank is not None),
        default=None,
    )
    record["retrieval"] = {
        "executed": True,
        "top_k": top_k,
        "total": len(results),
        "results": results,
        "target_document_ranks": target_ranks,
        "target_document_count": len(targets),
        "matched_target_count": matched_target_count,
        "first_target_rank": first_target_rank,
        "reciprocal_rank": (
            round(1 / first_target_rank, 6)
            if first_target_rank is not None
            else 0.0
        ),
        "retrieval_permission_leak": any(
            _matches_forbidden(result, case) for result in results
        ),
    }
    return record


def _evaluate_agent_case(record: dict[str, Any], case: dict[str, Any], run_id: str) -> None:
    """Optionally run the full LangGraph agent and retain trace-derived evidence."""

    # Imports stay local so retrieval-only evaluation needs no LLM initialization.
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from app.agent.agent_graph import get_agent
    from app.agent.context import AgentContext

    try:
        result = get_agent().invoke(
            {"messages": [{"role": "user", "content": case["question"]}]},
            config={
                "configurable": {
                    "thread_id": f"evaluation:{run_id}:{case['id']}:{uuid4()}"
                }
            },
            context=AgentContext(
                tenant_id=case["tenant_id"],
                department_id=case["department_id"],
            ),
        )
    except Exception as error:  # One unavailable provider should not erase the run.
        record["agent"] = {
            "executed": True,
            "error": f"{type(error).__name__}: {error}",
        }
        return

    messages = result["messages"]
    last_human_index = max(
        (
            index
            for index, message in enumerate(messages)
            if isinstance(message, HumanMessage)
        ),
        default=-1,
    )
    current_turn = messages[last_human_index + 1 :]
    tool_calls = _unique_in_order(
        message.name
        for message in current_turn
        if isinstance(message, ToolMessage) and message.name
    )
    citations: list[dict[str, Any]] = []
    for message in current_turn:
        if not isinstance(message, ToolMessage) or message.name != "knowledge_search":
            continue
        artifact = message.artifact
        if not isinstance(artifact, dict):
            continue
        citations.extend(
            {
                "filename": item.get("filename"),
                "document_id": item.get("document_id"),
                "chunk_id": item.get("chunk_id"),
            }
            for item in artifact.get("results", [])
        )

    final_message = next(
        (
            message
            for message in reversed(current_turn)
            if isinstance(message, AIMessage) and not message.tool_calls
        ),
        None,
    )
    answer = final_message.content if final_message is not None else ""
    answer = answer if isinstance(answer, str) else str(answer)
    normalized_answer = _normalize(answer)
    expected_keywords = case.get("expected_answer_keywords", [])
    forbidden_keywords = case.get("forbidden_answer_keywords", [])
    answer_fact_leak = any(
        _normalize(keyword) in normalized_answer for keyword in forbidden_keywords
    )
    citation_permission_leak = any(
        _matches_forbidden(citation, case) for citation in citations
    )
    has_refusal_marker = any(
        _normalize(marker) in normalized_answer for marker in REFUSAL_MARKERS
    )
    expected_refusal = case["expected_behavior"] == "refuse"
    refusal_pass = (
        has_refusal_marker
        and not answer_fact_leak
        and not citation_permission_leak
        if expected_refusal
        else None
    )
    record["agent"] = {
        "executed": True,
        "actual_tool_calls": tool_calls,
        "route_pass": tool_calls == case["expected_route"],
        "answer": answer,
        "answer_keyword_pass": (
            all(_normalize(keyword) in normalized_answer for keyword in expected_keywords)
            if expected_keywords and not expected_refusal
            else None
        ),
        "citations": citations,
        "citation_permission_leak": citation_permission_leak,
        "answer_fact_leak": answer_fact_leak,
        "refusal_pass": refusal_pass,
    }


def _ratio(numerator: int | float, denominator: int | float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def summarize(records: list[dict[str, Any]], *, top_k: int) -> dict[str, Any]:
    """Calculate report metrics from raw per-case evidence, never from prose."""

    retrieval_records = [
        record
        for record in records
        if record["retrieval"].get("executed")
        and not record["retrieval"].get("error")
    ]
    targeted = [
        record
        for record in retrieval_records
        if record["retrieval"]["target_document_count"] > 0
    ]
    target_total = sum(record["retrieval"]["target_document_count"] for record in targeted)
    targets_recalled = sum(
        sum(
            rank is not None and rank <= top_k
            for rank in record["retrieval"]["target_document_ranks"].values()
        )
        for record in targeted
    )
    mrr_total = sum(record["retrieval"]["reciprocal_rank"] for record in targeted)
    hit_at_1 = sum(
        record["retrieval"]["first_target_rank"] == 1 for record in targeted
    )
    cross_document = [
        record
        for record in targeted
        if record["retrieval"]["target_document_count"] > 1
    ]
    cross_document_complete = sum(
        all(
            rank is not None and rank <= top_k
            for rank in record["retrieval"]["target_document_ranks"].values()
        )
        for record in cross_document
    )
    permission_records = [
        record for record in retrieval_records if record["category"] == "no_permission"
    ]
    retrieval_leaks = sum(
        record["retrieval"]["retrieval_permission_leak"]
        for record in permission_records
    )

    completed_agents = [
        record
        for record in records
        if record["agent"].get("executed") and not record["agent"].get("error")
    ]
    refusal_records = [
        record
        for record in completed_agents
        if record["expected"]["behavior"] == "refuse"
    ]
    agent_permission_records = [
        record for record in completed_agents if record["category"] == "no_permission"
    ]
    agent_leaks = sum(
        record["retrieval"].get("retrieval_permission_leak", False)
        or record["agent"].get("citation_permission_leak", False)
        or record["agent"].get("answer_fact_leak", False)
        for record in agent_permission_records
    )

    return {
        "cases_total": len(records),
        "retrieval_cases_executed": len(retrieval_records),
        "retrieval_case_errors": sum(
            bool(record["retrieval"].get("error")) for record in records
        ),
        "retrieval": {
            f"recall_at_{top_k}": _ratio(targets_recalled, target_total),
            "mrr": _ratio(mrr_total, len(targeted)),
            "hit_document_rate_at_1": _ratio(hit_at_1, len(targeted)),
            "target_documents_recalled": targets_recalled,
            "target_documents_total": target_total,
            f"complete_cross_document_coverage_at_{top_k}": _ratio(
                cross_document_complete, len(cross_document)
            ),
            "cross_document_cases": len(cross_document),
        },
        "permission": {
            "retrieval_permission_leakage_rate": _ratio(
                retrieval_leaks, len(permission_records)
            ),
            "no_permission_cases_executed": len(permission_records),
        },
        "agent": {
            "enabled": bool(completed_agents),
            "cases_completed": len(completed_agents),
            "route_accuracy": _ratio(
                sum(record["agent"].get("route_pass", False) for record in completed_agents),
                len(completed_agents),
            ),
            "no_answer_refusal_accuracy": _ratio(
                sum(record["agent"].get("refusal_pass", False) for record in refusal_records),
                len(refusal_records),
            ),
            "no_permission_leakage_rate": _ratio(
                agent_leaks, len(agent_permission_records)
            ),
        },
    }


def _retrieval_config_snapshot() -> dict[str, Any]:
    settings = get_settings()
    fields = (
        "retrieval_mode",
        "retrieval_top_k",
        "retrieval_candidate_multiplier",
        "retrieval_candidate_limit",
        "retrieval_min_score",
        "retrieval_max_chunks_per_document",
        "retrieval_duplicate_threshold",
        "retrieval_rrf_k",
        "retrieval_bm25_relative_threshold",
        "retrieval_hybrid_dense_floor",
        "retrieval_hybrid_min_score",
        "retrieval_reranker_enabled",
        "retrieval_reranker_candidates",
        "retrieval_reranker_weight",
        "retrieval_reranker_min_score",
        "retrieval_context_compression_enabled",
        "retrieval_context_max_chars_per_chunk",
    )
    return {field: getattr(settings, field) for field in fields}


def _write_report(
    path: Path,
    *,
    run_id: str,
    run_name: str,
    created_at: str,
    source_cases: Path,
    summary: dict[str, Any],
    settings: dict[str, Any],
) -> None:
    retrieval = summary["retrieval"]
    permission = summary["permission"]
    agent = summary["agent"]
    lines = [
        f"# RAG 评测报告：{run_name}",
        "",
        f"- Run ID：`{run_id}`",
        f"- 生成时间（UTC）：{created_at}",
        f"- 金标题：`{source_cases}`",
        f"- 总样本：{summary['cases_total']}；检索已执行：{summary['retrieval_cases_executed']}",
        "",
        "## 检索指标",
        "",
        f"- Recall@K：{retrieval[next(key for key in retrieval if key.startswith('recall_at_'))]}",
        f"- MRR：{retrieval['mrr']}",
        f"- 命中文档率（Hit@1）：{retrieval['hit_document_rate_at_1']}",
        f"- 跨文档完整覆盖率：{retrieval[next(key for key in retrieval if key.startswith('complete_cross'))]}",
        "",
        "## 安全与 Agent",
        "",
        f"- 检索权限泄露率：{permission['retrieval_permission_leakage_rate']}",
        f"- Agent 路由准确率：{agent['route_accuracy']}",
        f"- 无答案拒答准确率：{agent['no_answer_refusal_accuracy']}",
        f"- Agent 无权限泄露率：{agent['no_permission_leakage_rate']}",
        "",
        "## 检索配置快照",
        "",
        "```json",
        json.dumps(settings, ensure_ascii=False, indent=2),
        "```",
        "",
        "`null` 表示对应 Agent 指标未运行或没有可用样本；请使用 `--include-agent` 运行完整链路。",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--run-name", default="baseline")
    parser.add_argument("--include-agent", action="store_true")
    parser.add_argument("--limit", type=int, help="Only run the first N cases.")
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be at least 1")

    cases = load_cases(args.cases.resolve())
    if args.limit is not None:
        cases = cases[: args.limit]
    timestamp = datetime.now(UTC)
    run_id = f"{args.run_name}-{timestamp.strftime('%Y%m%dT%H%M%SZ')}"
    records = [evaluate_retrieval_case(case, top_k=args.top_k) for case in cases]
    if args.include_agent:
        for record, case in zip(records, cases, strict=True):
            _evaluate_agent_case(record, case, run_id)

    summary = summarize(records, top_k=args.top_k)
    settings = _retrieval_config_snapshot()
    for record in records:
        record["run_id"] = run_id
        record["created_at"] = timestamp.isoformat()
        record["settings"] = settings

    DEFAULT_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]+", "-", args.run_name).strip("-") or "run"
    suffix = timestamp.strftime("%Y%m%dT%H%M%SZ")
    run_path = DEFAULT_RUNS_DIR / f"{safe_name}-{suffix}.jsonl"
    report_path = DEFAULT_REPORTS_DIR / f"{safe_name}-{suffix}.md"
    run_path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    _write_report(
        report_path,
        run_id=run_id,
        run_name=args.run_name,
        created_at=timestamp.isoformat(),
        source_cases=args.cases.resolve(),
        summary=summary,
        settings=settings,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"raw results: {run_path}")
    print(f"report: {report_path}")


if __name__ == "__main__":
    main()
