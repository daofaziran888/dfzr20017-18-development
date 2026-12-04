"""专家评审领域服务：评审项目申请，审核经费和濒危评估。

送出评审意见时必须消费一份已通过材料核验的年度保护核验包，保证专家看到的是
与年报一起冻结的完整送评材料，而不是事后拼接或被替换的半份材料。
"""
from __future__ import annotations

from typing import Any

from app.services import verification
from app.services.base import BaseModuleService
from app.business import get_heritage_item_names, get_endangerment_level
from app.store import store


class AuditService(BaseModuleService):
    MODULE = "audit"
    ENTITY = "评审意见"
    OPERATION_TERM = "提交评审"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "评审项目", "评审专家", "评审结论", "评审日期", "绑定报告",
        "核验包编号", "核验材料数", "核验摘要", "登记编号", "负责人",
        "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["评审项目", "评审专家", "评审结论"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交评审": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        project = values.get("评审项目", "")
        if project and project not in get_heritage_item_names():
            values["备注说明"] = (values.get("备注说明", "") +
                                   f"[提醒：「{project}」未在已确认非遗项目中找到]").strip()

        # 附带濒危信息辅助评审
        level = get_endangerment_level(project)
        if level:
            values["备注说明"] = (values.get("备注说明", "") +
                                   f"[评审参考：该项目濒危等级为{level}]").strip()

        package_no = str(values.get("核验包编号") or "").strip()
        if package_no:
            pkg = verification.get_package(package_no, refresh=False)
            if pkg is None:
                values["备注说明"] = (values.get("备注说明", "") +
                                       f"[提醒：核验包「{package_no}」不存在]").strip()
            else:
                state, invalidation_note = verification.effective_state(pkg)
                if state == "已失效":
                    values["备注说明"] = (values.get("备注说明", "") +
                                           f"[提醒：核验包「{package_no}」已失效：{invalidation_note}]").strip()
                else:
                    # 登记时只做展示绑定，真正消费要等送出意见时再次核验。
                    # 年报以核验包冻结的为准，避免手填绑错报告。
                    values["绑定报告"] = pkg["annual_report_no"]
                    values["核验材料数"] = pkg["material_count"]
                    values["核验摘要"] = pkg["digest"]

        return super()._create_entry(values)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return super()._run_action(entry_id, action)

        # 已经办结的核验意见不能被补正或重复提交覆盖。
        if entry.get("status") == "已确认" and action != "撤回记录":
            return None, "评审意见已办结，补正不能覆盖已生效的核验意见"

        if action == "提交评审":
            return self._finalize(entry_id, entry)

        return super()._run_action(entry_id, action)

    def _finalize(self, entry_id: int, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        package_no = str(entry.get("核验包编号") or "").strip()
        if not package_no:
            return None, "送出评审意见前须绑定年度保护核验包，缺少核验包编号"

        pkg, error, material_ids = verification.check_package_for_finalize(
            package_no,
            str(entry.get("绑定报告") or "").strip() or None,
            entry_id,
        )
        if error:
            return None, error
        if pkg is None:
            return None, f"核验包 {package_no} 不存在"

        # 绑定报告可能来自登记时的包年报；送出前以冻结包内的年报为准做最终核对。
        result, message = super()._run_action(entry_id, "提交评审")
        if result is None:
            return result, message

        # 与评审意见同一事务消费材料：要么都成功，要么都不落地。
        verification.consume_package(
            pkg, entry_id, str(result.get("评审专家") or ""), material_ids
        )
        result["绑定报告"] = pkg["annual_report_no"]
        result["核验材料数"] = pkg["material_count"]
        result["核验摘要"] = pkg["digest"]
        result["备注说明"] = (
            str(result.get("备注说明") or "")
            + f"[已消费核验包{pkg['package_no']}，{pkg['material_count']}份材料]"
        ).strip()
        return result, f"评审意见已生效，核验包{pkg['package_no']}的{pkg['material_count']}份材料已随意见归档"
