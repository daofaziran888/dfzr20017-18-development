"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import business, resource, verification

# 固定路径的核验包路由必须排在 /api/{module} 动态路由之前注册，
# 否则 /api/verification-packages 会被当成业务模块名。
ROUTERS = [business, verification, resource]
