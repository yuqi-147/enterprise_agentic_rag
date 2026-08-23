"""确定性数值计算工具。"""

from decimal import Decimal
from typing import Literal

from langchain_core.tools import tool


@tool
def calculator(
    left: float,
    operation: Literal["add", "subtract", "multiply", "divide"],
    right: float,
) -> str:
    """
    执行加、减、乘、除运算。

    当用户询问费用合计、比例、折扣、平均值或数值换算时使用。
    不要依靠大模型直接进行算术计算。
    """

    # 使用 Decimal，减少普通浮点数计算带来的精度问题
    left_number = Decimal(str(left))
    right_number = Decimal(str(right))

    if operation == "add":
        result = left_number + right_number
        symbol = "+"
    elif operation == "subtract":
        result = left_number - right_number
        symbol = "-"
    elif operation == "multiply":
        result = left_number * right_number
        symbol = "*"
    else:
        if right_number == 0:
            return "计算失败：除数不能为 0。"

        result = left_number / right_number
        symbol = "/"

    # 使用普通十进制格式，避免返回不必要的科学计数法
    formatted_result = format(result.normalize(), "f")

    return (
        f"{left_number} {symbol} {right_number} "
        f"= {formatted_result}"
    )