"""定义 Agent 运行时身份"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class AgentContext:
    """由后端注入的当前用户身份，不能由 LLM 自行填写。"""

    tenant_id: str
    department_id: str
    # 来自后端已校验的 ChatRequest，不能由模型作为工具参数自行指定。
    search_scope: Literal["auto", "knowledge_base"] = "auto"
