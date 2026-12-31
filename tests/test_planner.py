import pytest

from backend.app.planner import build_plan


def test_build_plan_creates_reviewable_steps():
    plan = build_plan("إعداد بيئة محلية", ["فحص المتطلبات", "تجهيز البيئة", "التحقق"])
    assert plan["status"] == "draft"
    assert plan["requires_approval"] is True
    assert plan["execution_enabled"] is False
    assert [step["position"] for step in plan["steps"]] == [1, 2, 3]
    assert all(step["status"] == "pending" for step in plan["steps"])


def test_build_plan_rejects_empty_goal_or_steps():
    with pytest.raises(ValueError):
        build_plan("   ", ["خطوة"])
    with pytest.raises(ValueError):
        build_plan("هدف", [" ", ""])
