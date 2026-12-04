"""年度保护核验包：把某报告年度的年报、待核调查和已启动修复冻结成一份可送评材料。

设计要点
--------
* 生成时在同一个只读事务里读取所有相关模块，材料来自同一时刻的一致快照，
  不会出现「半份更正前、半份更正后」的拼接包。
* 包一旦生成，材料范围、摘要和每份材料的记录摘要全部冻结；重复下载只读取
  冻结快照。底层记录发生变更时把原包标记为「已失效」并给出失效说明，绝不
  用新数据替换原包里的半份材料。
* 同一报告年度 + 幂等键只会产生一个包；想基于最新数据重做必须显式换键。
* 专家办结意见前必须调用材料核验，且包未被失效、未被他人消费。
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime, timezone
from typing import Any

from app.store import store

KIND_MODULE = {"annual_report": "annual_report", "survey": "survey", "restoration": "restoration"}

EVIDENCE_COMPLETE = "可证明已完成"
EVIDENCE_PENDING = "仅待核"
EVIDENCE_REFERENCE = "核验依据"

PACKAGE_STATUSES = ["已生成", "已下载", "已核验", "已消费", "已失效"]
_CLAIM_SPLIT = re.compile(r"[、，,；;。\n]")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def record_digest(record: dict[str, Any]) -> str:
    """单条业务记录的摘要；只覆盖记录本身，不含包级元数据。"""
    return _digest(record)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _record_no(record: dict[str, Any], prefix: str) -> str:
    number = str(record.get("登记编号") or "").strip()
    if number:
        return number
    return f"{prefix}-{record.get('id')}"


def _claims(report: dict[str, Any]) -> list[str]:
    """把年报「完成事项」拆成互不重复的事项键，避免同一件事登记两次。"""
    raw = str(report.get("完成事项") or "")
    seen: list[str] = []
    for token in _CLAIM_SPLIT.split(raw):
        item = token.strip()
        if item and item not in seen:
            seen.append(item)
    return seen


def _matches(item: str, obj: str) -> bool:
    if not item or not obj:
        return False
    return item == obj or item in obj or obj in item


def _year_matches(date_value: Any, year: str) -> bool:
    text = str(date_value or "").strip()
    return bool(text) and text[:4] == year


def _select_annual_report(
    reports: list[dict[str, Any]], report_year: str, annual_report_id: int | None
) -> dict[str, Any] | None:
    candidates = [
        row for row in reports
        if str(row.get("报告年度") or "").strip() == report_year
        and row.get("status") != "已撤回"
    ]
    if annual_report_id is not None:
        return next((row for row in candidates if row.get("id") == annual_report_id), None)
    if not candidates:
        return None
    confirmed = [row for row in candidates if row.get("status") == "已确认"]
    pool = confirmed or candidates
    return max(pool, key=lambda row: int(row.get("id", 0)))


def build_payload(
    report_year: str,
    annual_report_id: int | None = None,
    note: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """基于当前数据库构建一份核验包快照。返回 (payload, 错误说明)。"""
    year = report_year.strip()
    if not year:
        return None, "报告年度不能为空"

    snapshot = store.snapshot(["annual_report", "survey", "restoration"])
    reports = snapshot["annual_report"]
    surveys = snapshot["survey"]
    restorations = snapshot["restoration"]

    primary = _select_annual_report(reports, year, annual_report_id)
    if primary is None:
        if annual_report_id is not None:
            return None, f"年报档案 {annual_report_id} 不属于报告年度 {year} 或已撤回"
        return None, f"报告年度 {year} 没有可用的年报档案，请先登记年报"

    claims = _claims(primary)

    # 年报材料：该年度所有未撤回的年报档案都随包送评。
    report_materials = [
        row for row in reports
        if str(row.get("报告年度") or "").strip() == year and row.get("status") != "已撤回"
    ]

    def related(row: dict[str, Any], date_field: str, object_field: str) -> bool:
        return _year_matches(row.get(date_field), year) or any(
            _matches(claim, str(row.get(object_field) or "")) for claim in claims
        )

    survey_rows = [
        row for row in surveys
        if row.get("status") != "已撤回" and related(row, "调查日期", "调查对象")
    ]
    restoration_rows = [
        row for row in restorations
        if row.get("status") != "已撤回" and related(row, "施工日期", "修复对象")
    ]

    materials: list[dict[str, Any]] = []
    for row in report_materials:
        materials.append({
            "material_id": f"annual_report:{row.get('id')}",
            "kind": "annual_report",
            "record_no": _record_no(row, "ANNU"),
            "source_id": row.get("id"),
            "status": row.get("status"),
            "object": "",
            "title": str(row.get("完成事项") or ""),
            "evidence": EVIDENCE_REFERENCE,
            "supports_item": None,
            "record_digest": record_digest(row),
        })

    completed_items: list[dict[str, Any]] = []
    claimed_evidence: dict[tuple[tuple[str, ...], tuple[str, ...]], str] = {}
    for claim in claims:
        matching_surveys = [row for row in survey_rows if _matches(claim, str(row.get("调查对象") or ""))]
        matching_restorations = [
            row for row in restoration_rows if _matches(claim, str(row.get("修复对象") or ""))
        ]
        confirmed_surveys = [row for row in matching_surveys if row.get("status") == "已确认"]
        confirmed_restorations = [
            row for row in matching_restorations if row.get("status") == "已确认"
        ]
        evidence_key = (
            tuple(sorted(_record_no(row, "SURV") for row in confirmed_surveys)),
            tuple(sorted(_record_no(row, "REST") for row in confirmed_restorations)),
        )
        # 年报可能用不同措辞把同一件事写了两次；只要支撑的是同一批调查/修复，
        # 就视为同一事项，不能被两份材料重复列为完成事项。并入已有的完成事项，
        # 并把别名并入同一 item_key。
        if evidence_key != ((), ()) and evidence_key in claimed_evidence:
            existing_key = claimed_evidence[evidence_key]
            merged = next(item for item in completed_items if item["item_key"] == existing_key)
            merged["aliases"] = merged.get("aliases", []) + [claim]
            continue
        if evidence_key != ((), ()):
            claimed_evidence[evidence_key] = claim
        complete = bool(confirmed_surveys and confirmed_restorations)
        completed_items.append({
            "item_key": claim,
            "aliases": [],
            "evidence": EVIDENCE_COMPLETE if complete else EVIDENCE_PENDING,
            "supporting_surveys": [_record_no(row, "SURV") for row in confirmed_surveys],
            "supporting_restorations": [
                _record_no(row, "REST") for row in confirmed_restorations
            ],
            # 同一事项即使有两份调查支持也只在这里出现一次；两份编号都列在
            # supporting_surveys 里，不会被拆成两条「已完成」。
            "supporting_material_count": len(confirmed_surveys) + len(confirmed_restorations),
        })

    for row in survey_rows:
        obj = str(row.get("调查对象") or "")
        supports = next((item for item in completed_items if _matches(item["item_key"], obj)), None)
        provable = bool(
            supports and supports["evidence"] == EVIDENCE_COMPLETE and row.get("status") == "已确认"
        )
        materials.append({
            "material_id": f"survey:{row.get('id')}",
            "kind": "survey",
            "record_no": _record_no(row, "SURV"),
            "source_id": row.get("id"),
            "status": row.get("status"),
            "object": obj,
            "title": str(row.get("发现内容") or ""),
            "evidence": EVIDENCE_COMPLETE if provable else EVIDENCE_PENDING,
            "supports_item": supports["item_key"] if supports else None,
            "record_digest": record_digest(row),
        })

    for row in restoration_rows:
        obj = str(row.get("修复对象") or "")
        supports = next((item for item in completed_items if _matches(item["item_key"], obj)), None)
        provable = bool(
            supports and supports["evidence"] == EVIDENCE_COMPLETE and row.get("status") == "已确认"
        )
        materials.append({
            "material_id": f"restoration:{row.get('id')}",
            "kind": "restoration",
            "record_no": _record_no(row, "REST"),
            "source_id": row.get("id"),
            "status": row.get("status"),
            "object": obj,
            "title": str(row.get("修复方案") or ""),
            "evidence": EVIDENCE_COMPLETE if provable else EVIDENCE_PENDING,
            "supports_item": supports["item_key"] if supports else None,
            "record_digest": record_digest(row),
        })

    materials.sort(key=lambda item: (item["kind"], int(item.get("source_id") or 0)))

    completed_count = sum(1 for item in completed_items if item["evidence"] == EVIDENCE_COMPLETE)
    pending_count = sum(1 for item in completed_items if item["evidence"] == EVIDENCE_PENDING)

    payload = {
        "schema_version": 1,
        "report_year": year,
        "note": (note or "").strip(),
        "annual_report": {
            "id": primary.get("id"),
            "record_no": _record_no(primary, "ANNU"),
            "report_year": str(primary.get("报告年度") or ""),
            "status": primary.get("status"),
            "完成事项": str(primary.get("完成事项") or ""),
            "record_digest": record_digest(primary),
        },
        "claims": claims,
        "completed_items": completed_items,
        "materials": materials,
        "pending_surveys": [
            _record_no(row, "SURV") for row in survey_rows if row.get("status") != "已确认"
        ],
        "started_restorations": [
            _record_no(row, "REST") for row in restoration_rows if row.get("status") == "已确认"
        ],
        "counts": {
            "material_count": len(materials),
            "completed_count": completed_count,
            "pending_count": pending_count,
        },
        "generated_at": _now(),
    }
    return payload, ""


def _package_no(year: str) -> str:
    return f"VP-{year}-{secrets.token_hex(3).upper()}"


def create_package(
    report_year: str,
    annual_report_id: int | None = None,
    idempotency_key: str | None = None,
    note: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """生成或复用一份年度保护核验包。"""
    year = report_year.strip()
    key = (idempotency_key or "").strip() or None

    if key:
        existing = store.package_by_idempotency(year, key)
        if existing is not None:
            # 幂等重试直接返回原包冻结的材料，绝不用当前数据替换其中一半。
            return existing, ""

    payload, error = build_payload(year, annual_report_id, note)
    if payload is None:
        return None, error

    digest = _digest(payload)
    values = {
        "package_no": _package_no(year),
        "report_year": year,
        "annual_report_id": payload["annual_report"]["id"],
        "annual_report_no": payload["annual_report"]["record_no"],
        "idempotency_key": key,
        "status": "已生成",
        "payload": _canonical(payload),
        "digest": digest,
        "material_count": payload["counts"]["material_count"],
        "completed_count": payload["counts"]["completed_count"],
        "pending_count": payload["counts"]["pending_count"],
        "evidence_verified": False,
        "note": (note or "").strip() or None,
        "created_at": _now(),
    }
    try:
        return store.save_package(values), ""
    except Exception:
        # 并发同键请求：唯一索引把后到的请求挡下，返回已存在的同一份包。
        if key:
            existing = store.package_by_idempotency(year, key)
            if existing is not None:
                return existing, ""
        raise


def list_packages(report_year: str | None = None) -> list[dict[str, Any]]:
    rows = store.package_rows()
    if report_year:
        rows = [row for row in rows if row["report_year"] == report_year.strip()]
    return [package_summary(row) for row in rows]


def package_summary(pkg: dict[str, Any]) -> dict[str, Any]:
    return {
        "package_no": pkg["package_no"],
        "report_year": pkg["report_year"],
        "annual_report_id": pkg["annual_report_id"],
        "annual_report_no": pkg["annual_report_no"],
        "status": pkg["status"],
        "digest": pkg["digest"],
        "material_count": pkg["material_count"],
        "completed_count": pkg["completed_count"],
        "pending_count": pkg["pending_count"],
        "evidence_verified": pkg["evidence_verified"],
        "created_at": pkg["created_at"],
        "download_count": pkg["download_count"],
        "last_download_at": pkg["last_download_at"],
        "consumed_by": pkg["consumed_by"],
        "consumed_at": pkg["consumed_at"],
        "invalidation_note": pkg["invalidation_note"],
    }


def package_detail(pkg: dict[str, Any]) -> dict[str, Any]:
    detail = package_summary(pkg)
    detail["payload"] = pkg["payload"]
    detail["payload_digest"] = _digest(pkg["payload"])
    detail["digest_matches"] = detail["payload_digest"] == pkg["digest"]
    detail["consumed_material_ids"] = pkg["consumed_material_ids"]
    detail["note"] = pkg["note"]
    return detail


def _changed_materials(pkg: dict[str, Any]) -> list[str]:
    """对比冻结摘要与当前记录，列出生成后发生变更的材料编号。"""
    changed: list[str] = []
    payload = pkg["payload"]
    report = payload.get("annual_report") or {}
    current_report = store.find("annual_report", report.get("id"))
    if current_report is None or record_digest(current_report) != report.get("record_digest"):
        changed.append(report.get("record_no") or "年报")
    for material in payload.get("materials", []):
        if material["kind"] == "annual_report":
            continue
        module = KIND_MODULE.get(material["kind"])
        current = store.find(module, material.get("source_id"))
        if current is None or record_digest(current) != material.get("record_digest"):
            changed.append(material.get("record_no") or material.get("material_id"))
    return changed


def _invalidation_note(changed: list[str]) -> str:
    listed = "、".join(changed)
    return (
        f"核验包生成后以下材料发生变更：{listed}。"
        "原包材料已冻结、不会被替换；如需基于当前材料送评，请重新生成核验包。"
    )


def refresh_package(pkg: dict[str, Any]) -> dict[str, Any]:
    """检查材料是否仍与冻结快照一致；发生变更时把原包标记为已失效。

    注意：只改状态和失效说明，payload 永远保持原样，重试下载仍拿到同一批材料。
    """
    if pkg["status"] in ("已消费", "已失效"):
        return pkg
    changed = _changed_materials(pkg)
    if not changed:
        return pkg
    note = _invalidation_note(changed)
    updated = store.update_package(
        pkg["id"], status="已失效", evidence_verified=0, invalidation_note=note
    )
    return updated or pkg


def effective_state(pkg: dict[str, Any]) -> tuple[str, str | None]:
    """只读地判断包的有效状态，不写库。

    供已经持写事务的调用方（如登记评审意见）使用，避免跨连接写锁冲突。
    """
    if pkg["status"] in ("已消费", "已失效"):
        return pkg["status"], pkg["invalidation_note"]
    changed = _changed_materials(pkg)
    if changed:
        return "已失效", _invalidation_note(changed)
    return pkg["status"], pkg["invalidation_note"]


def get_package(package_no: str, refresh: bool = True) -> dict[str, Any] | None:
    pkg = store.package_by_no(package_no)
    if pkg is None:
        return None
    return refresh_package(pkg) if refresh else pkg


def record_download(package_no: str) -> tuple[dict[str, Any] | None, str]:
    """记录下载行为。下载本身不等于材料核验，绝不在这里把包标成可办结。"""
    pkg = get_package(package_no, refresh=True)
    if pkg is None:
        return None, f"核验包 {package_no} 不存在"
    if pkg["status"] == "已失效":
        return pkg, pkg["invalidation_note"] or "核验包已失效，请重新生成"
    status = pkg["status"]
    if status == "已生成":
        status = "已下载"
    updated = store.update_package(
        pkg["id"],
        status=status,
        download_count=pkg["download_count"] + 1,
        last_download_at=_now(),
    )
    return updated, ""


def _validate_payload(pkg: dict[str, Any]) -> list[str]:
    """核验包自身是否具备可核查的完整依据。"""
    errors: list[str] = []
    payload = pkg["payload"]
    counts = payload.get("counts") or {}
    materials = payload.get("materials") or []
    items = payload.get("completed_items") or []

    if _digest(payload) != pkg["digest"]:
        errors.append("核验包摘要与冻结材料不一致，材料可能被篡改")
    if not payload.get("annual_report") or not payload["annual_report"].get("record_no"):
        errors.append("核验包未绑定年报档案")
    if counts.get("material_count") != len(materials):
        errors.append("材料数量与冻结清单不一致")
    if pkg["material_count"] != len(materials):
        errors.append("包级材料数量与材料清单不一致")
    if counts.get("completed_count") != sum(
        1 for item in items if item.get("evidence") == EVIDENCE_COMPLETE
    ):
        errors.append("已完成事项数量与清单不一致")
    if counts.get("pending_count") != sum(
        1 for item in items if item.get("evidence") == EVIDENCE_PENDING
    ):
        errors.append("待核事项数量与清单不一致")

    material_ids = [material.get("material_id") for material in materials]
    if len(material_ids) != len(set(material_ids)):
        errors.append("材料清单存在重复材料")
    seen_items: list[str] = []
    for item in items:
        key = item.get("item_key")
        if not key:
            errors.append("存在未命名的事项，无法核验")
            continue
        if key in seen_items:
            # 同一事项只能作为一条完成/待核事项出现，不能被两份材料重复列出。
            errors.append(f"事项「{key}」在完成清单中重复出现")
        seen_items.append(key)
        if item.get("evidence") == EVIDENCE_COMPLETE:
            if not item.get("supporting_surveys"):
                errors.append(f"事项「{key}」缺少可核验的调查编号")
            if not item.get("supporting_restorations"):
                errors.append(f"事项「{key}」缺少可核验的修复记录号")

    for material in materials:
        for field in ("material_id", "kind", "record_no", "source_id", "record_digest", "evidence"):
            if not material.get(field) and material.get(field) != 0:
                errors.append(f"材料 {material.get('record_no') or material.get('material_id')} 缺少 {field}")
        if material.get("kind") not in KIND_MODULE:
            errors.append(f"材料 {material.get('record_no')} 类型不受支持")
    return errors


def verify_evidence(package_no: str, reviewer: str | None = None) -> tuple[dict[str, Any] | None, str]:
    """核验材料依据。只有通过核验的包才允许专家办结意见。"""
    pkg = get_package(package_no, refresh=True)
    if pkg is None:
        return None, f"核验包 {package_no} 不存在"
    if pkg["status"] == "已失效":
        return pkg, "核验包已失效：" + (pkg["invalidation_note"] or "请重新生成核验包")
    if pkg["status"] == "已消费":
        return pkg, f"核验包已被 {pkg['consumed_by']} 消费，不能重复办结"
    errors = _validate_payload(pkg)
    if errors:
        return pkg, "材料核验未通过：" + "；".join(errors)
    note = pkg["note"]
    if reviewer:
        note = (note + f"[核验人：{reviewer}]").strip() if note else f"[核验人：{reviewer}]"
    updated = store.update_package(
        pkg["id"],
        status="已核验",
        evidence_verified=1,
        note=note,
    )
    return updated, "材料核验通过，可用于专家评审办结"


def check_package_for_finalize(
    package_no: str, annual_report_no: str | None, audit_entry_id: int
) -> tuple[dict[str, Any] | None, str, list[str]]:
    """专家办结前检查：包存在、未失效、已核验、材料完整且未被他人消费。

    读取核验包使用与评审记录同一个事务连接，保证「消费材料」和「意见生效」
    一起提交，不会留下半完成状态。返回 (包, 错误说明, 待消费材料编号)。
    """
    if not package_no:
        return None, "缺少核验包编号，专家意见无法绑定完整送评材料", []
    pkg = store.package_by_no_txn(package_no)
    if pkg is None:
        return None, f"核验包 {package_no} 不存在", []

    changed = _changed_materials(pkg)
    if changed:
        note = _invalidation_note(changed)
        store.update_package_txn(
            pkg["id"], status="已失效", evidence_verified=0, invalidation_note=note
        )
        pkg = store.package_by_no_txn(package_no)
        return pkg, note, []

    if pkg["status"] == "已失效":
        return pkg, pkg["invalidation_note"] or "核验包已失效，请重新生成", []
    if pkg["status"] == "已消费":
        return pkg, f"核验包已被 {pkg['consumed_by']} 消费，不能重复办结", []
    if not pkg["evidence_verified"]:
        return pkg, "核验包尚未通过材料核验，仅记录下载结果不能办结专家意见", []

    payload = pkg["payload"]
    material_ids = [material["material_id"] for material in payload.get("materials", [])]
    errors = _validate_payload(pkg)
    if errors:
        return pkg, "核验包材料不完整：" + "；".join(errors), []

    if annual_report_no and pkg["annual_report_no"] and annual_report_no != pkg["annual_report_no"]:
        return pkg, (
            f"评审意见绑定的年报「{annual_report_no}」与核验包年报"
            f"「{pkg['annual_report_no']}」不一致"
        ), []

    # 同一报告不能出现两个同时生效的核验意见。
    binding = annual_report_no or pkg["annual_report_no"]
    for row in store.rows("audit"):
        if row.get("id") == audit_entry_id:
            continue
        if row.get("status") != "已确认":
            continue
        other_binding = row.get("绑定报告") or ""
        if other_binding and binding and other_binding == binding:
            return pkg, f"报告「{binding}」已有生效的核验意见，重复提交不能形成第二个生效意见", []
        if row.get("核验包编号") and row.get("核验包编号") == package_no:
            return pkg, f"核验包 {package_no} 已被其他评审意见办结，不能重复生效", []

    return pkg, "", material_ids


def consume_package(
    pkg: dict[str, Any], audit_entry_id: int, reviewer: str, material_ids: list[str]
) -> None:
    """在评审记录事务内消费核验包；调用方必须已在 store.edit() 中。"""
    consumer = f"专家评审#{audit_entry_id}" + (f"（{reviewer}）" if reviewer else "")
    store.update_package_txn(
        pkg["id"],
        status="已消费",
        evidence_verified=1,
        consumed_by=consumer,
        consumed_at=_now(),
        consumed_material_ids=json.dumps(material_ids, ensure_ascii=False),
    )


def export_rows(pkg: dict[str, Any]) -> list[list[str]]:
    """把冻结材料整理成可交付的行：事项汇总 + 材料清单 + 失效说明。"""
    payload = pkg["payload"]
    rows: list[list[str]] = []
    rows.append([
        "包信息", pkg["status"], pkg["package_no"], pkg["report_year"],
        pkg["annual_report_no"] or "", pkg["digest"], "",
        "已核验" if pkg["evidence_verified"] else "未核验",
    ])
    if pkg["invalidation_note"]:
        rows.append([
            "失效说明", "已失效", pkg["package_no"], pkg["report_year"],
            "", "", "", pkg["invalidation_note"],
        ])

    for item in payload.get("completed_items", []):
        rows.append([
            "事项汇总",
            item["evidence"],
            item["item_key"] + (f"（含{'、'.join(item.get('aliases') or [])}）" if item.get("aliases") else ""),
            "；".join(item.get("supporting_surveys") or []),
            "；".join(item.get("supporting_restorations") or []),
            str(item.get("supporting_material_count", 0)),
            "",
            "",
        ])

    for material in payload.get("materials", []):
        rows.append([
            "材料",
            material["evidence"],
            material["record_no"],
            material.get("object") or "",
            material.get("status") or "",
            material["kind"],
            material.get("supports_item") or "",
            material.get("title") or "",
        ])
    return rows
