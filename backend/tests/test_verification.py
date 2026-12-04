"""年度保护核验包测试：快照一致性、幂等下载、材料去重和专家办结约束。"""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ["WORKBENCH_DB"] = ":memory:"


@pytest.fixture(autouse=True)
def reset_store():
    from app.store import store
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    tmp.close()
    os.environ["WORKBENCH_DB"] = tmp.name
    store.path = type(store.path)(tmp.name)
    store.__init__()
    yield
    if os.path.exists(tmp.name):
        os.unlink(tmp.name)


def _build_year(year: str = "2026"):
    """构造：一份已确认年报，两项完成事项；一项修复有两份已确认调查支持。

    返回关键编号，供后续断言材料清单和导出内容。
    """
    from app.services.annual_report import AnnualReportService
    from app.services.restoration import RestorationService
    from app.services.survey import SurveyService

    ssvc = SurveyService()
    surveys = []
    for idx, finding in enumerate(["病害严重，织物开裂", "虫蛀加固后复检"], start=1):
        entry, _ = ssvc.create_entry({
            "调查地点": "苏州", "调查对象": "古绣品",
            "发现内容": finding, "调查日期": f"{year}-03-0{idx}",
            "登记编号": f"SURV-{idx:04d}", "负责人": "调查员",
        })
        ssvc.run_action(entry["id"], "提交报告")
        surveys.append(entry["id"])

    # 一份仍待核的调查，不参与证明完成
    pending, _ = ssvc.create_entry({
        "调查地点": "南京", "调查对象": "残缺织锦",
        "发现内容": "尚待复核", "调查日期": f"{year}-04-01",
        "登记编号": "SURV-0009", "负责人": "调查员",
    })
    ssvc.run_action(pending["id"], "提交确认")

    rsvc = RestorationService()
    restoration, _ = rsvc.create_entry({
        "修复对象": "古绣品", "病害描述": "虫蛀、开裂",
        "修复方案": "物理加固+防霉处理", "施工日期": f"{year}-05-01",
        "登记编号": "REST-0001", "负责人": "修复师",
    })
    rsvc.run_action(restoration["id"], "启动修复")

    arsvc = AnnualReportService()
    report, _ = arsvc.create_entry({
        "报告年度": year, "完成事项": "修复古绣品、整理档案",
        "资金使用": "120000元", "下年计划": "继续保护",
        "登记编号": "ANNU-0001", "负责人": "经办人",
    })
    arsvc.run_action(report["id"], "提交年报")
    return {
        "report_id": report["id"],
        "surveys": surveys,
        "pending_survey": pending["id"],
        "restoration": restoration["id"],
    }


def test_package_groups_one_item_once_with_all_supporting_numbers():
    from app.services import verification

    ids = _build_year()
    pkg, error = verification.create_package("2026", ids["report_id"])
    assert pkg is not None, error

    payload = pkg["payload"]
    items = payload["completed_items"]
    # 「修复古绣品」只出现一次，尽管有两份调查支持
    keys = [item["item_key"] for item in items]
    assert keys.count("修复古绣品") == 1
    repair = next(item for item in items if item["item_key"] == "修复古绣品")
    assert repair["evidence"] == verification.EVIDENCE_COMPLETE
    assert len(repair["supporting_surveys"]) == 2
    assert repair["supporting_restorations"] == ["REST-0001"]
    # 没有修复记录支撑的事项只能列为待核
    archive = next(item for item in items if item["item_key"] == "整理档案")
    assert archive["evidence"] == verification.EVIDENCE_PENDING
    assert archive["supporting_surveys"] == []
    assert archive["supporting_restorations"] == []


def test_package_materials_distinguish_complete_and_pending():
    from app.services import verification

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    payload = pkg["payload"]
    # 只审查本年度调查：种子数据里 9 月的调查也落在 2026 年，但对象与本包事项无关
    survey_materials = [
        m for m in payload["materials"]
        if m["kind"] == "survey" and m["object"] in ("古绣品", "残缺织锦")
    ]
    pending = next(m for m in survey_materials if m["record_no"] == "SURV-0009")
    assert pending["evidence"] == verification.EVIDENCE_PENDING
    confirmed = [m for m in survey_materials if m["record_no"] != "SURV-0009"]
    assert all(m["evidence"] == verification.EVIDENCE_COMPLETE for m in confirmed)
    assert all(m["supports_item"] == "修复古绣品" for m in confirmed)


def test_export_rows_list_scope_and_support_numbers():
    from app.services import verification

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    rows = verification.export_rows(pkg)
    item_rows = [row for row in rows if row[0] == "事项汇总"]
    repair_rows = [row for row in item_rows if row[2] == "修复古绣品"]
    assert len(repair_rows) == 1
    assert "SURV-0001" in repair_rows[0][3]
    assert "SURV-0002" in repair_rows[0][3]
    assert repair_rows[0][4] == "REST-0001"
    assert repair_rows[0][1] == verification.EVIDENCE_COMPLETE


def test_idempotent_retry_returns_same_frozen_snapshot():
    from app.services import verification
    from app.store import store

    ids = _build_year()
    first, _ = verification.create_package("2026", ids["report_id"], idempotency_key="run-1")
    original_digest = first["digest"]

    # 数据变更后再按同一幂等键重试，必须返回同一份冻结材料，而不是新材料的半成品
    with store.edit("survey"):
        row = store.find("survey", ids["surveys"][0])
        row["发现内容"] = "更正后的复查结论"
    retry, _ = verification.create_package("2026", ids["report_id"], idempotency_key="run-1")
    assert retry["package_no"] == first["package_no"]
    assert retry["digest"] == original_digest
    assert retry["payload"]["materials"] == first["payload"]["materials"]


def test_changed_material_invalidates_without_replacing_snapshot():
    from app.services import verification
    from app.store import store

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    frozen_materials = list(pkg["payload"]["materials"])

    # 核验包下载期间，调查员更正了其中一份调查
    with store.edit("survey"):
        row = store.find("survey", ids["surveys"][0])
        row["发现内容"] = "更正后的复查结论"

    refreshed = verification.get_package(pkg["package_no"], refresh=True)
    assert refreshed["status"] == "已失效"
    assert "SURV-0001" in refreshed["invalidation_note"]
    # 材料清单保持原样，重试下载不会拿到被替换了一半的新包
    assert refreshed["payload"]["materials"] == frozen_materials

    rows = verification.export_rows(refreshed)
    assert any(row[0] == "失效说明" for row in rows)
    material_rows = [row for row in rows if row[0] == "材料"]
    assert len(material_rows) == len(frozen_materials)


def test_invalidated_package_cannot_be_verified_or_finalized():
    from app.services import verification
    from app.store import store

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    with store.edit("survey"):
        store.find("survey", ids["surveys"][0])["发现内容"] = "更正"

    result, message = verification.verify_evidence(pkg["package_no"])
    assert result["evidence_verified"] is False
    assert result["status"] == "已失效"
    assert "已失效" in message


def test_download_only_package_cannot_finalize_opinion():
    from app.services import verification
    from app.services.audit import AuditService

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    verification.record_download(pkg["package_no"])

    asvc = AuditService()
    entry, _ = asvc.create_entry({
        "评审项目": "古绣品保护", "评审专家": "王专家",
        "评审结论": "同意", "评审日期": "2026-06-01",
        "核验包编号": pkg["package_no"],
    })
    result, message = asvc.run_action(entry["id"], "提交评审")
    assert result is None
    assert "核验包尚未通过材料核验" in message
    # 未能办结时核验包不得被消费
    assert verification.get_package(pkg["package_no"], refresh=False)["status"] == "已下载"


def test_verified_package_is_consumed_by_finalize():
    from app.services import verification
    from app.services.audit import AuditService

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    verified, message = verification.verify_evidence(pkg["package_no"], "材料员")
    assert verified["evidence_verified"] is True, message

    asvc = AuditService()
    entry, _ = asvc.create_entry({
        "评审项目": "古绣品保护", "评审专家": "王专家",
        "评审结论": "通过", "评审日期": "2026-06-01",
        "核验包编号": pkg["package_no"],
    })
    result, message = asvc.run_action(entry["id"], "提交评审")
    assert result is not None, message
    assert result["status"] == "已确认"

    consumed = verification.get_package(pkg["package_no"], refresh=False)
    assert consumed["status"] == "已消费"
    assert consumed["consumed_by"]
    # 消费的是包内完整材料，而不是下载动作
    assert len(consumed["consumed_material_ids"]) == consumed["material_count"]
    listed = [m["material_id"] for m in consumed["payload"]["materials"]]
    assert set(consumed["consumed_material_ids"]) == set(listed)


def test_finalized_opinion_cannot_be_overwritten_or_resubmitted():
    from app.services import verification
    from app.services.audit import AuditService

    ids = _build_year()
    pkg, _ = verification.create_package("2026", ids["report_id"])
    verification.verify_evidence(pkg["package_no"])

    asvc = AuditService()
    entry, _ = asvc.create_entry({
        "评审项目": "古绣品保护", "评审专家": "王专家",
        "评审结论": "通过", "核验包编号": pkg["package_no"],
    })
    result, _ = asvc.run_action(entry["id"], "提交评审")
    assert result["status"] == "已确认"

    # 补正/重复提交都不能覆盖已办结的核验意见
    result2, message = asvc.run_action(entry["id"], "提交确认")
    assert result2 is None and "已办结" in message
    result3, message = asvc.run_action(entry["id"], "提交评审")
    assert result3 is None and "已办结" in message


def test_same_report_cannot_have_two_effective_opinions():
    from app.services import verification
    from app.services.audit import AuditService

    ids = _build_year()
    pkg1, _ = verification.create_package("2026", ids["report_id"], idempotency_key="a")
    verification.verify_evidence(pkg1["package_no"])

    asvc = AuditService()
    first, _ = asvc.create_entry({
        "评审项目": "古绣品保护", "评审专家": "王专家",
        "评审结论": "通过", "核验包编号": pkg1["package_no"],
    })
    result, _ = asvc.run_action(first["id"], "提交评审")
    assert result["status"] == "已确认"

    # 同一报告的第二份意见：即使换了新包也必须被拒绝
    pkg2, _ = verification.create_package("2026", ids["report_id"], idempotency_key="b")
    verification.verify_evidence(pkg2["package_no"])
    second, _ = asvc.create_entry({
        "评审项目": "古绣品保护", "评审专家": "李专家",
        "评审结论": "通过", "核验包编号": pkg2["package_no"],
    })
    result2, message = asvc.run_action(second["id"], "提交评审")
    assert result2 is None
    assert "已有生效的核验意见" in message


def test_finalize_without_package_is_rejected():
    from app.services.audit import AuditService

    asvc = AuditService()
    entry, _ = asvc.create_entry({
        "评审项目": "古绣品保护", "评审专家": "王专家", "评审结论": "通过",
    })
    result, message = asvc.run_action(entry["id"], "提交评审")
    assert result is None
    assert "须绑定年度保护核验包" in message


def test_missing_year_report_rejected():
    from app.services import verification

    pkg, error = verification.create_package("2030")
    assert pkg is None
    assert "没有可用的年报档案" in error


def test_same_item_written_twice_merges_to_one_completed_item():
    from app.services import verification
    from app.services.annual_report import AnnualReportService

    ids = _build_year()
    # 用不同措辞把同一件事再写一遍；它指向同一份修复记录
    arsvc = AnnualReportService()
    alias, _ = arsvc.create_entry({
        "报告年度": "2026", "完成事项": "古绣品修缮、整理档案",
        "资金使用": "120000元", "登记编号": "ANNU-0002", "负责人": "经办人",
    })
    arsvc.run_action(alias["id"], "提交年报")

    pkg, error = verification.create_package("2026", ids["report_id"])
    assert pkg is not None, error
    items = pkg["payload"]["completed_items"]
    completed = [item for item in items if item["evidence"] == verification.EVIDENCE_COMPLETE]
    print(completed)
    # 「修复古绣品」和「古绣品修缮」支撑同一批调查/修复，只能算一条完成事项
    assert len(completed) == 1
    assert completed[0]["supporting_surveys"] == ["SURV-0001", "SURV-0002"]
    assert completed[0]["supporting_restorations"] == ["REST-0001"]
