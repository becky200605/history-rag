"""模块一服务凭据和审核身份。"""

import os
from secrets import compare_digest

from fastapi import HTTPException, Request


def require_token(request: Request, name: str) -> None:
    token = os.getenv(name, "").strip()
    if not token:
        raise HTTPException(503, "资产服务凭据尚未配置")
    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not supplied:
        raise HTTPException(401, "需要资产服务访问凭据", headers={"WWW-Authenticate": "Bearer"})
    if not compare_digest(token.encode(), supplied.encode()):
        raise HTTPException(403, "资产服务凭据无效")


def require_writer(request: Request) -> str:
    require_token(request, "MODULE1_WRITE_TOKEN")
    actor = os.getenv("MODULE1_WRITER_ID", "").strip()
    if not actor:
        raise HTTPException(503, "资产服务审核身份尚未配置")
    return actor


def require_reader(request: Request) -> None:
    require_token(request, "MODULE1_READ_TOKEN")
