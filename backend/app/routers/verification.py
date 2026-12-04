"""年度保护核验包接口：生成、查询、核验、下载和失效说明。"""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services import verification

router = APIRouter(prefix="/api/verification-packages", tags=["年度保护核验包"])


class PackagePayload(BaseModel):
    report_year: str
    annual_report_id: int | None = None
    idempotency_key: str | None = None
    note: str | None = None


class VerifyPayload(BaseModel):
    reviewer: str | None = None


class DownloadPayload(BaseModel):
    material_scope: list[str] = Field(default_factory=list)


@router.get("", response_model=list[dict])
def list_packages(report_year: str | None = Query(default=None)) -> list[dict]:
    return verification.list_packages(report_year)


@router.post("", response_model=dict)
def create_package(payload: PackagePayload) -> dict:
    pkg, error = verification.create_package(
        payload.report_year, payload.annual_report_id, payload.idempotency_key, payload.note
    )
    if pkg is None:
        raise HTTPException(status_code=400, detail=error)
    return {
        "ok": True,
        "message": "核验包已生成" if not payload.idempotency_key else "核验包已按幂等键返回",
        "package": verification.package_detail(pkg),
    }


@router.get("/{package_no}", response_model=dict)
def get_package(package_no: str) -> dict:
    pkg = verification.get_package(package_no, refresh=True)
    if pkg is None:
        raise HTTPException(status_code=404, detail=f"核验包 {package_no} 不存在")
    return verification.package_detail(pkg)


@router.post("/{package_no}/verify", response_model=dict)
def verify_package(package_no: str, payload: VerifyPayload) -> dict:
    pkg, message = verification.verify_evidence(package_no, payload.reviewer)
    if pkg is None:
        raise HTTPException(status_code=404, detail=message)
    return {
        "ok": pkg["evidence_verified"],
        "message": message,
        "package": verification.package_detail(pkg),
    }


@router.post("/{package_no}/downloads", response_model=dict)
def record_download(package_no: str, payload: DownloadPayload) -> dict:
    """记录一次下载结果；不会把包标记为可办结，下载不等于材料核验。"""
    pkg, message = verification.record_download(package_no)
    if pkg is None:
        raise HTTPException(status_code=404, detail=message)
    detail = verification.package_detail(pkg)
    detail["requested_scope"] = payload.material_scope
    return {
        "ok": True,
        "message": message or "下载结果已记录；材料核验通过前不能办结专家意见",
        "package": detail,
    }


@router.get("/{package_no}/export")
def export_package(package_no: str) -> StreamingResponse:
    pkg = verification.get_package(package_no, refresh=True)
    if pkg is None:
        raise HTTPException(status_code=404, detail=f"核验包 {package_no} 不存在")

    # 先记录下载结果（幂等计数），再输出冻结材料。下载被中断后重试会再次
    # 读取同一份 payload；若材料变更，这里返回的是失效说明而非替换后的半份包。
    pkg, _ = verification.record_download(package_no)
    rows = verification.export_rows(pkg)

    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "类别", "证明材料", "编号/事项", "对象或调查/修复编号", "记录状态",
        "材料类型", "支撑事项", "说明",
    ])
    writer.writerow(["核验包", pkg["status"], pkg["package_no"], pkg["report_year"],
                     pkg["annual_report_no"] or "", pkg["digest"], "",
                     pkg["invalidation_note"] or "材料已冻结，重试下载读取同一快照"])
    for row in rows:
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in row
        ])
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{package_no}.csv"'},
    )
