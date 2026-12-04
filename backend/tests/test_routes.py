"""API路由集成测试：验证所有HTTP接口正常工作。"""
from __future__ import annotations

import pytest


@pytest.fixture
def client(reset_store):
    """创建测试客户端（在store初始化之后）。"""
    from app.main import app as fastapi_app
    from fastapi.testclient import TestClient
    return TestClient(fastapi_app)


def test_health_check(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True


def test_overview(client):
    response = client.get("/api/overview")
    assert response.status_code == 200
    data = response.json()
    assert "cards" in data
    assert "modules" in data


def test_create_and_list(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True

    response = client.get("/api/heritage_item")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] > 0


def test_create_missing_fields(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "测试"}
    })
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is False


def test_run_action(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    eid = response.json()["entry"]["id"]

    response = client.post(f"/api/heritage_item/{eid}/actions", json={"action": "提交确认"})
    assert response.status_code == 200
    assert response.json()["ok"] is True

    response = client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_invalid_module(client):
    response = client.get("/api/nonexistent")
    assert response.status_code == 404


def test_export_csv(client):
    response = client.get("/api/heritage_item/export")
    assert response.status_code == 200
    assert "text/csv" in response.headers.get("content-type", "")


def test_get_entry(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    eid = response.json()["entry"]["id"]

    response = client.get(f"/api/heritage_item/{eid}")
    assert response.status_code == 200
    assert response.json()["项目名称"] == "苏绣"


# ---- 跨模块API测试 ----

def test_business_heritage_items(client):
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "剪纸", "所属类别": "传统美术", "申报地区": "河北省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    response = client.get("/api/business/heritage-items")
    assert response.status_code == 200
    items = response.json()
    assert "剪纸" in items


def test_business_training_quota(client):
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    i_resp = client.post("/api/inheritor", json={
        "values": {"姓名": "李秀兰", "代表技艺": "苏绣", "传承谱系": "第四代", "认定级别": "县级"}
    })
    iid = i_resp.json()["entry"]["id"]
    client.post(f"/api/inheritor/{iid}/actions", json={"action": "认定传承人"})

    response = client.get("/api/business/training-quota?master=李秀兰")
    assert response.status_code == 200
    data = response.json()
    assert data["quota"] == 2


def test_business_funding_priority(client):
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "皮影戏", "所属类别": "传统戏剧", "申报地区": "陕西省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    e_resp = client.post("/api/endangerment", json={
        "values": {"评估项目": "皮影戏", "濒危等级": "严重濒危", "评估依据": "仅存2人", "评估日期": "2026-01-01"}
    })
    eid2 = e_resp.json()["entry"]["id"]
    client.post(f"/api/endangerment/{eid2}/actions", json={"action": "评定等级"})

    response = client.get("/api/business/funding-priority?project=皮影戏")
    assert response.status_code == 200
    data = response.json()
    assert data["priority"] == "高"
    assert data["recommended_funding"] == 500000


def test_business_aggregate(client):
    response = client.get("/api/business/aggregate/2026")
    assert response.status_code == 200
    data = response.json()
    assert data["report_year"] == "2026"
    assert "module_summary" in data


def test_funding_with_endangerment_flow(client):
    """完整工作流：非遗项目 -> 濒危评估 -> 专项经费"""
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "皮影戏", "所属类别": "传统戏剧", "申报地区": "陕西省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    e_resp = client.post("/api/endangerment", json={
        "values": {"评估项目": "皮影戏", "濒危等级": "严重濒危", "评估依据": "仅存2人", "评估日期": "2026-01-01"}
    })
    eeid = e_resp.json()["entry"]["id"]
    client.post(f"/api/endangerment/{eeid}/actions", json={"action": "评定等级"})

    resp = client.post("/api/funding", json={
        "values": {"拨款项目": "皮影戏", "拨付金额": 200000, "用途说明": "抢救性保护", "拨付日期": "2026-02-01"}
    })
    assert resp.json()["ok"] is True
    entry = resp.json()["entry"]
    assert "低于建议" in entry.get("备注说明", "")


def test_heritage_skill_training_flow(client):
    """完整工作流：非遗项目 -> 传承人 -> 技艺实录 -> 授徒"""
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    hid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{hid}/actions", json={"action": "录入项目"})

    i_resp = client.post("/api/inheritor", json={
        "values": {"姓名": "李秀兰", "代表技艺": "苏绣", "传承谱系": "第四代", "认定级别": "省级"}
    })
    iid = i_resp.json()["entry"]["id"]
    client.post(f"/api/inheritor/{iid}/actions", json={"action": "认定传承人"})

    s_resp = client.post("/api/skill_record", json={
        "values": {"关联项目": "苏绣", "记录日期": "2026-01-15", "记录形式": "视频录像", "存储位置": "/videos/suxiu.mp4"}
    })
    assert s_resp.json()["ok"] is True

    t_resp = client.post("/api/training", json={
        "values": {"师傅姓名": "李秀兰", "徒弟姓名": "学徒A", "传授技艺": "苏绣", "学习周期": "3年"}
    })
    assert t_resp.json()["ok"] is True

# ---- 年度保护核验包 API ----

def _seed_year_2026(client):
    def post(module, values):
        return client.post(f"/api/{module}", json={"values": values}).json()["entry"]

    def act(module, eid, action):
        return client.post(f"/api/{module}/{eid}/actions", json={"action": action}).json()

    s1 = post("survey", {"调查地点": "苏州", "调查对象": "古绣品", "发现内容": "病害开裂",
                         "调查日期": "2026-03-01", "登记编号": "SURV-0001"})
    act("survey", s1["id"], "提交报告")
    s2 = post("survey", {"调查地点": "苏州", "调查对象": "古绣品", "发现内容": "虫蛀复检",
                         "调查日期": "2026-03-02", "登记编号": "SURV-0002"})
    act("survey", s2["id"], "提交报告")
    r = post("restoration", {"修复对象": "古绣品", "病害描述": "虫蛀", "修复方案": "加固",
                             "施工日期": "2026-05-01", "登记编号": "REST-0001"})
    act("restoration", r["id"], "启动修复")
    ar = post("annual_report", {"报告年度": "2026", "完成事项": "修复古绣品、整理档案",
                                "资金使用": "12万", "登记编号": "ANNU-0001"})
    act("annual_report", ar["id"], "提交年报")


def test_verification_package_crud_and_export(client):
    _seed_year_2026(client)
    created = client.post("/api/verification-packages", json={
        "report_year": "2026", "idempotency_key": "k1"
    })
    assert created.status_code == 200
    pkg = created.json()["package"]
    assert pkg["material_count"] > 0
    assert pkg["completed_count"] == 1
    assert pkg["payload"]["completed_items"][0]["supporting_surveys"] == ["SURV-0001", "SURV-0002"]

    listed = client.get("/api/verification-packages?report_year=2026")
    assert listed.status_code == 200
    assert listed.json()[0]["package_no"] == pkg["package_no"]

    exported = client.get(f"/api/verification-packages/{pkg['package_no']}/export")
    assert exported.status_code == 200
    assert "text/csv" in exported.headers.get("content-type", "")
    assert pkg["package_no"] in exported.text

    detail = client.get(f"/api/verification-packages/{pkg['package_no']}")
    assert detail.status_code == 200
    assert detail.json()["status"] in ("已生成", "已下载")


def test_download_only_cannot_finalize_via_api(client):
    _seed_year_2026(client)
    no = client.post("/api/verification-packages", json={"report_year": "2026"}).json()["package"]["package_no"]
    client.get(f"/api/verification-packages/{no}/export")

    entry = client.post("/api/audit", json={"values": {
        "评审项目": "古绣品", "评审专家": "王专家", "评审结论": "通过", "核验包编号": no,
    }}).json()["entry"]
    result = client.post(f"/api/audit/{entry['id']}/actions", json={"action": "提交评审"}).json()
    assert result["ok"] is False
    assert "尚未通过材料核验" in result["message"]


def test_verify_then_finalize_consumes_package(client):
    _seed_year_2026(client)
    no = client.post("/api/verification-packages", json={"report_year": "2026"}).json()["package"]["package_no"]
    verified = client.post(f"/api/verification-packages/{no}/verify", json={"reviewer": "材料员"})
    assert verified.status_code == 200
    assert verified.json()["ok"] is True

    entry = client.post("/api/audit", json={"values": {
        "评审项目": "古绣品", "评审专家": "王专家", "评审结论": "通过", "核验包编号": no,
    }}).json()["entry"]
    result = client.post(f"/api/audit/{entry['id']}/actions", json={"action": "提交评审"}).json()
    assert result["ok"] is True
    detail = client.get(f"/api/verification-packages/{no}").json()
    assert detail["status"] == "已消费"
    assert detail["consumed_material_ids"]


def test_changed_material_invalidates_package_via_api(client, monkeypatch):
    _seed_year_2026(client)
    no = client.post("/api/verification-packages", json={"report_year": "2026"}).json()["package"]["package_no"]

    # 核验包已生成，调查员在下载期间更正了其中一份调查记录的发现内容。
    # 走业务写事务，和真实更正一样只在 store 内改记录。
    from app.store import store
    with store.edit("survey"):
        record = next(row for row in store.rows("survey") if row.get("登记编号") == "SURV-0001")
        record["发现内容"] = "更正后的复查结论"

    detail = client.get(f"/api/verification-packages/{no}").json()
    assert detail["status"] == "已失效"
    assert "SURV-0001" in detail["invalidation_note"]
    # 失效说明可查，但材料清单保持冻结、不会被替换
    assert len(detail["payload"]["materials"]) == detail["material_count"]


def test_retry_download_after_invalidation_returns_same_scope(client):
    _seed_year_2026(client)
    created = client.post("/api/verification-packages", json={
        "report_year": "2026", "idempotency_key": "retry-1"
    }).json()["package"]
    first_export = client.get(f"/api/verification-packages/{created['package_no']}/export").text

    from app.store import store
    with store.edit("survey"):
        record = next(row for row in store.rows("survey") if row.get("登记编号") == "SURV-0001")
        record["发现内容"] = "更正后的复查结论"

    retry_export = client.get(f"/api/verification-packages/{created['package_no']}/export").text
    assert created["package_no"] in retry_export
    assert "失效说明" in retry_export
    # 重试拿到的是同一批冻结材料编号，不会混入替换后的半份材料
    for record in ("SURV-0001", "SURV-0002", "REST-0001"):
        assert record in first_export and record in retry_export
