"""管理路由的安全校验单测（不依赖外部服务）。"""
from __future__ import annotations

import pytest

from app.routers.admin import ALLOWED_ADMIN_ORDER_BY, checked_order_by


# ═══════════════════════════════════════════════════
# /admin/projects 的 ORDER BY 白名单（纵深防御）
# ═══════════════════════════════════════════════════
@pytest.mark.parametrize(
    "order_by",
    ["total_score", "stars", "last_evaluated_at"],
)
def test_checked_order_by_accepts_whitelisted(order_by: str) -> None:
    assert checked_order_by(order_by) == order_by


@pytest.mark.parametrize(
    "order_by",
    [
        "total_score; DROP TABLE projects",
        "stars DESC NULLS LAST, (SELECT pg_sleep(10))",
        "1 OR 1=1",
        "undefined_column",
        "",
    ],
)
def test_checked_order_by_rejects_anything_outside_whitelist(order_by: str) -> None:
    with pytest.raises(ValueError, match="invalid order_by"):
        checked_order_by(order_by)


def test_whitelist_matches_sql_column_names_exactly() -> None:
    """白名单里的每一项都必须是真实存在的列名，且不能是表达式。"""
    for item in ALLOWED_ADMIN_ORDER_BY:
        assert item.isidentifier()
        assert " " not in item and "(" not in item and ";" not in item
