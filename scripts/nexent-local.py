"""在本机安装固定版本 Nexent，并配置财政史智能体。"""

import argparse
import base64
import io
import json
import os
import secrets
import shlex
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(os.getenv("HISTORY_NEXENT_LOCAL_DIR", ROOT / ".nexent-local")).resolve()
VERSION = "v2.9.3"
ARCHIVE_SHA256 = "80a6f1feec2a57f162dd15c2179e59824507df5de48a11b37c788a6e361cfcf9"
OFFICIAL = STATE / VERSION
NEXENT_URL = "http://127.0.0.1:5013"
HISTORY_URL = "http://127.0.0.1:2026"
MCP_URL = "http://history-rag-gateway:8001/internal/history-mcp"
MCP_NAME = "history-rag"
AGENT_NAME = "history-research"
MODEL_DISPLAY = "History RAG LLM"
REQUIRED_TOOLS = {
    "search_history_evidence",
    "calculate_fiscal_comparison",
    "verify_fiscal_table",
}
SKILL_ROOT = ROOT / "skills" / "nexent"
COMPOSE = (
    "docker",
    "compose",
    "-f",
    str(ROOT / "docker/docker-compose.nexent-local.yaml"),
)


def command(*args, **kwargs):
    subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def update_env(path, updates, *, defaults=False):
    """保留文件里的其他配置，避免重新生成已有的凭据。"""
    old = path.read_text() if path.exists() else ""
    lines = old.splitlines()
    pending = dict(updates)
    for index, line in enumerate(lines):
        name = line.partition("=")[0]
        if name in pending:
            value = pending.pop(name)
            if not defaults:
                lines[index] = f"{name}={value}"
    lines.extend(f"{name}={value}" for name, value in pending.items())
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w") as stream:
        stream.write("\n".join(lines) + "\n")
    temp.chmod(0o600)
    temp.replace(path)


def env_value(path, name):
    if not path.is_file():
        return ""
    for line in path.read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def prepare_nexent():
    if not (OFFICIAL / "deploy.sh").is_file():
        archive = STATE / f"nexent-{VERSION}.tar.gz"
        if not archive.exists():
            downloading = archive.with_suffix(".download")
            command(
                "curl",
                "--fail",
                "--location",
                "--retry",
                "2",
                f"https://codeload.github.com/ModelEngine-Group/nexent/tar.gz/refs/tags/{VERSION}",
                "-o",
                str(downloading),
            )
            downloading.replace(archive)
        with archive.open("rb") as source:
            actual = sha256()
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                actual.update(chunk)
        if actual.hexdigest() != ARCHIVE_SHA256:
            raise SystemExit("Nexent 下载文件校验失败，请清除该归档后重试。")
        OFFICIAL.mkdir(exist_ok=True)
        command(
            "tar", "-xzf", str(archive), "-C", str(OFFICIAL), "--strip-components=1"
        )

    # 本地财政史使用只读远程工具和文档 Skill，平台容器无需宿主机 Docker 套接字。
    for path in (OFFICIAL / "deploy/docker/compose").glob("docker-compose*.yml"):
        content = path.read_text()
        content = "".join(
            line
            for line in content.splitlines(keepends=True)
            if "docker.sock:" not in line and "privileged: true" not in line
        )
        for binding in (
            "5013:5013",
            "${NEXENT_WEB_PORT:-3000}:3000",
            "${NEXENT_HTTPS_PORT:-3100}:3100",
            "${OPS_PORT:-5016}:${OPS_PORT:-5016}",
        ):
            content = content.replace(f'"{binding}"', f'"127.0.0.1:{binding}"')
        path.write_text(content)
    script = OFFICIAL / "deploy/docker/deploy.sh"
    script.write_text(
        script.read_text()
        .replace('chmod a+x -- "$workspace"', 'chmod a+x "$workspace"')
        .replace('NEXENT_USER_DIR="$HOME/nexent"', 'NEXENT_USER_DIR="${NEXENT_USER_DIR:-$HOME/nexent}"')
    )
    platform_env = OFFICIAL / "deploy/env/.env"
    if not platform_env.exists():
        platform_env.write_text(
            platform_env.with_name(".env.example")
            .read_text()
            .replace("-Xms2g -Xmx2g", "-Xms512m -Xmx512m")
        )
        # 新安装覆盖上游示例密码。已有部署继续使用其原有凭据。
        update_env(
            platform_env,
            {"NEXENT_SUPER_ADMIN_PASSWORD": secrets.token_urlsafe(30) + "_9aA"},
        )
    update_env(platform_env, {"NEXENT_WEB_PORT": "3300"}, defaults=True)
    return platform_env


def prepare_history(kb_env):
    history_env = STATE / "history.env"
    if kb_env and kb_env.resolve() != history_env:
        allowed = (
            "QDRANT_MODE",
            "QDRANT_URL",
            "QDRANT_API_KEY",
            "QDRANT_COLLECTION_NAME",
            "QDRANT_REQUEST_TIMEOUT",
            "OPENAI_API_KEY",
            "HISTORY_SELF_HOSTED_MODEL_API_KEY",
            "MINERU_API_ENABLED",
            "MINERU_API_TOKEN",
            "MINERU_API_BASE_URL",
            "MINERU_API_MODEL_VERSION",
            "MINERU_API_REQUEST_TIMEOUT",
            "MINERU_API_POLL_INTERVAL",
            "MINERU_API_MAX_POLL_ATTEMPTS",
            "HISTORY_ASSET_BASE_URL",
            "HISTORY_ASSET_TOKEN",
            "HISTORY_GRAPH_BASE_URL",
            "HISTORY_GRAPH_TOKEN",
            "FISCAL_READ_TOKEN",
            "FISCAL_REVIEW_TOKEN",
            "FISCAL_REVIEWER_ID",
            "MODULE1_READ_TOKEN",
            "MODULE1_WRITE_TOKEN",
            "MODULE1_WRITER_ID",
            "HISTORY_NEXENT_MODEL_NAME",
            "HISTORY_NEXENT_MODEL_BASE_URL",
            "HISTORY_NEXENT_MODEL_API_KEY",
        )
        source = {name: value for name in allowed if (value := env_value(kb_env, name))}
        update_env(history_env, source)
    fiscal_dir = STATE / "fiscal"
    fiscal_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    fiscal_database = fiscal_dir / "reviewed.sqlite"
    source_db = os.getenv("FISCAL_DB_PATH") or (env_value(kb_env, "FISCAL_DB_PATH") if kb_env else "")
    if source_db and not fiscal_database.exists():
        import sqlite3
        from contextlib import closing
        from tempfile import NamedTemporaryFile

        source_path = Path(source_db).expanduser()
        if not source_path.is_absolute():
            source_path = ((kb_env.parent if kb_env else ROOT) / source_path).resolve()
        if not source_path.is_file():
            raise RuntimeError("FISCAL_DB_PATH 指向的审核库不存在")
        with NamedTemporaryFile(dir=fiscal_dir, delete=False) as tmp:
            staged = Path(tmp.name)
        try:
            with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True)) as source:
                row = source.execute("SELECT id FROM current_release WHERE singleton=1").fetchone()
                if not row or not row[0]:
                    raise RuntimeError("审核库尚无已发布版本")
                with closing(sqlite3.connect(staged)) as backup:
                    source.backup(backup)
            staged.replace(fiscal_database)
        finally:
            staged.unlink(missing_ok=True)
    gateway = "http://history-rag-gateway:8001"
    update_env(history_env, {"MODULE1_READ_TOKEN": secrets.token_hex(32),
                             "MODULE1_WRITE_TOKEN": secrets.token_hex(32),
                             "MODULE1_WRITER_ID": "nexent-local-operator"},
               defaults=True)
    if env_value(history_env, "HISTORY_ASSET_BASE_URL") in {None, "", gateway}:
        update_env(history_env, {"HISTORY_ASSET_BASE_URL": gateway,
                                 "HISTORY_ASSET_TOKEN": env_value(history_env, "MODULE1_READ_TOKEN")})
    if fiscal_database.is_file():
        update_env(history_env, {"FISCAL_READ_TOKEN": secrets.token_hex(32)}, defaults=True)
        update_env(history_env, {"FISCAL_DB_PATH": "/app/fiscal/reviewed.sqlite"})
        if env_value(history_env, "HISTORY_GRAPH_BASE_URL") in {None, "", gateway}:
            update_env(history_env, {"HISTORY_GRAPH_BASE_URL": gateway,
                                     "HISTORY_GRAPH_TOKEN": env_value(history_env, "FISCAL_READ_TOKEN")})
    db_settings = STATE / "mysql.env"
    update_env(
        db_settings,
        {
            "MYSQL_DATABASE": "history_rag",
            "MYSQL_USER": "history_rag",
            "MYSQL_PASSWORD": secrets.token_hex(24),
            "MYSQL_ROOT_PASSWORD": secrets.token_hex(24),
        },
        defaults=True,
    )
    update_env(
        history_env,
        {"HISTORY_NEXENT_PROXY_TOKEN": secrets.token_hex(32), "OPENAI_API_KEY": ""},
        defaults=True,
    )
    update_env(
        history_env,
        {
            "MINERU_GRPC_ENABLED": "false",
            "MINERU_GRPC_TARGET": "127.0.0.1:50051",
            "MINERU_GRPC_USE_TLS": "false",
            "MINERU_MODEL_VERSION": "vlm",
            "TRANSLATION_GRPC_ENABLED": "false",
            "TRANSLATION_GRPC_TARGET": "127.0.0.1:50052",
            "TRANSLATION_GRPC_USE_TLS": "false",
        },
        defaults=True,
    )
    web_env = STATE / "frontend.env"
    update_env(web_env, {"BETTER_AUTH_SECRET": secrets.token_hex(32)}, defaults=True)
    update_env(
        web_env,
        {
            "BETTER_AUTH_BASE_URL": HISTORY_URL,
            "DATABASE_URL": f"mysql://history_rag:{env_value(db_settings, 'MYSQL_PASSWORD')}@mysql:3306/history_rag",
            "HISTORY_NEXENT_PROXY_TOKEN": env_value(
                history_env, "HISTORY_NEXENT_PROXY_TOKEN"
            ),
        },
    )
    update_env(
        history_env,
        {
            "HISTORY_MCP_WEBSITE_ORIGIN": HISTORY_URL,
            "HISTORY_NEXENT_BASE_URL": "http://nexent-gateway:5013",
            "HISTORY_NEXENT_AGENT_NAME": AGENT_NAME,
        },
    )
    return history_env


def api(path, *, method="GET", data=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = Request(
        NEXENT_URL + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers=headers,
        method=method,
    )
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(
            f"Nexent {method} {path.partition('?')[0]} 返回 HTTP {exc.code}"
        ) from None


def ready(url, seconds=150):
    wait_for(lambda timeout: check_http(url, timeout), seconds)


def wait_for(probe, seconds):
    last_error = "探测未完成"
    deadline = time.monotonic() + seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"等待就绪超过 {seconds} 秒（{last_error}）")
        try:
            attempt_timeout = min(30, remaining)
            probe(attempt_timeout)
            return
        except (TimeoutError, subprocess.TimeoutExpired):
            last_error = "单次探测超时"
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            last_error = str(exc)
        time.sleep(max(0, min(2, deadline - time.monotonic())))


def check_http(url, timeout):
    try:
        with urlopen(url, timeout=timeout) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
            if url == f"{HISTORY_URL}/health":
                payload = json.load(response)
                if (
                    not isinstance(payload, dict)
                    or payload.get("service") != "fiscal-history-gateway"
                    or payload.get("status") != "healthy"
                ):
                    raise RuntimeError("Gateway 返回了意外的健康状态")
            if url == f"{HISTORY_URL}/auth":
                if urlsplit(response.url).path != "/auth":
                    raise RuntimeError("请求被重定向到登录页之外")
                if response.headers.get_content_type() != "text/html":
                    raise RuntimeError("网站没有返回登录页")
    except HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(str(exc.reason)) from None


def check_mysql(timeout):
    result = subprocess.run(
        (*COMPOSE, "ps", "--all", "--format", "json", "mysql"),
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError("Docker Compose 无法读取 MySQL 容器状态")
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if rows and isinstance(rows[0], list):
        rows = rows[0]
    if not rows:
        raise RuntimeError("MySQL 容器尚未创建")
    state = rows[0].get("State", "未知")
    health = rows[0].get("Health", "") or "无健康检查"
    if (state, health) != ("running", "healthy"):
        raise RuntimeError(f"容器状态 {state}，健康状态 {health}")


def check_mcp(timeout):
    # 从 Nexent 的网络访问工具，验证实际服务名、路由和返回结构。
    probe = """
import json, sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

request = Request(
    sys.argv[1],
    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
    headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
)
try:
    with urlopen(request, timeout=float(sys.argv[2])) as response:
        print(json.dumps([tool["name"] for tool in json.load(response)["result"]["tools"]]))
except HTTPError as exc:
    print(f"HTTP {exc.code}", file=sys.stderr)
    sys.exit(1)
except (OSError, ValueError, KeyError, TypeError) as exc:
    print(type(exc).__name__, file=sys.stderr)
    sys.exit(1)
"""
    result = subprocess.run(
        [
            "docker",
            "exec",
            "nexent-config",
            "python",
            "-c",
            probe,
            MCP_URL,
            str(timeout * 0.7),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        detail = result.stderr.strip()
        if detail in {
            "URLError",
            "TimeoutError",
            "JSONDecodeError",
            "KeyError",
            "TypeError",
        } or (len(detail) == 8 and detail.startswith("HTTP ") and detail[5:].isdigit()):
            raise RuntimeError(f"Nexent 无法发现财政史 MCP 工具（{detail}）")
        raise RuntimeError("Nexent 容器未运行或无法探测 MCP")
    tools = json.loads(result.stdout)
    if not isinstance(tools, list) or not all(isinstance(name, str) for name in tools):
        raise RuntimeError("MCP 返回了无效的工具列表")
    missing = REQUIRED_TOOLS.difference(tools)
    if missing:
        raise RuntimeError(f"缺少工具 {', '.join(sorted(missing))}")


def check_fiscal_graph(timeout):
    token = env_value(STATE / "history.env", "FISCAL_READ_TOKEN")
    request = Request(f"{HISTORY_URL}/api/fiscal/browse", headers={"Authorization": f"Bearer {token}"})
    try:
        with urlopen(request, timeout=timeout) as response:
            if not json.load(response).get("release_id"):
                raise RuntimeError("财政知识图谱尚无已发布版本")
    except HTTPError as exc:
        raise RuntimeError(f"财政知识图谱读取返回 HTTP {exc.code}") from None
    except (URLError, ValueError) as exc:
        raise RuntimeError("无法读取财政知识图谱") from exc


def check_services(seconds):
    compose_logs = f"docker compose -f {shlex.quote(COMPOSE[-1])} logs --tail=80"
    checks = (
        ("MySQL", check_mysql, f"{compose_logs} mysql"),
        (
            "网站登录页",
            lambda timeout: check_http(f"{HISTORY_URL}/auth", timeout),
            f"{compose_logs} frontend nginx",
        ),
        (
            "财政史 Gateway",
            lambda timeout: check_http(f"{HISTORY_URL}/health", timeout),
            f"{compose_logs} gateway nginx",
        ),
        (
            "财政史 MCP",
            check_mcp,
            f"{compose_logs} gateway；docker logs --tail=80 nexent-config",
        ),
        (
            "Nexent API",
            lambda timeout: check_http(f"{NEXENT_URL}/health/ready", timeout),
            f"docker logs --tail=80 nexent-gateway；启动日志 {STATE / 'nexent-start.log'}",
        ),
    )
    if env_value(STATE / "history.env", "FISCAL_DB_PATH"):
        checks += (("财政知识图谱", check_fiscal_graph, f"{compose_logs} frontend gateway"),)
    failed = False
    with ThreadPoolExecutor(max_workers=len(checks)) as executor:
        futures = [
            (label, logs, executor.submit(wait_for, probe, seconds))
            for label, probe, logs in checks
        ]
        for label, logs, future in futures:
            try:
                future.result()
                print(f"[就绪] {label}")
            except RuntimeError as exc:
                failed = True
                print(f"[未就绪] {label} · {exc}\n  日志 {logs}", file=sys.stderr)
    return not failed


def model_settings(history_env, args):
    return {
        "HISTORY_NEXENT_MODEL_NAME": args.model
        or env_value(history_env, "HISTORY_NEXENT_MODEL_NAME"),
        "HISTORY_NEXENT_MODEL_BASE_URL": args.model_base_url
        or env_value(history_env, "HISTORY_NEXENT_MODEL_BASE_URL"),
        "HISTORY_NEXENT_MODEL_API_KEY": os.getenv("HISTORY_NEXENT_MODEL_API_KEY")
        or env_value(history_env, "HISTORY_NEXENT_MODEL_API_KEY"),
    }


def report_configuration(history_env, args):
    if env_value(history_env, "HISTORY_NEXENT_API_KEY"):
        print("[配置] 聊天模型 · 已配置北向调用凭据")
    elif missing_model := [
        name for name, value in model_settings(history_env, args).items() if not value
    ]:
        print(f"[待配置] 聊天模型 · 缺少 {', '.join(missing_model)}")
    else:
        print("[配置] 聊天模型 · 参数齐全，等待智能体发布")

    missing_qdrant = [
        name
        for name in ("QDRANT_URL", "OPENAI_API_KEY", "QDRANT_COLLECTION_NAME")
        if not env_value(history_env, name)
    ]
    if env_value(history_env, "QDRANT_MODE") != "server":
        missing_qdrant.insert(0, "QDRANT_MODE=server")
    if missing_qdrant:
        print(f"[待配置] 腾讯云 Qdrant · 缺少 {', '.join(missing_qdrant)}")
    else:
        print("[配置] 腾讯云 Qdrant · 参数齐全，待实际检索验证")


def start_services(label, args, log, *, timeout=1800, env=None):
    print(f"正在启动 {label}，日志 {log}", flush=True)
    try:
        with log.open("ab") as output:
            command(*args, stdout=output, stderr=subprocess.STDOUT, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{label} 启动超过 {timeout // 60} 分钟。日志 {log}") from None
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"{label} 启动失败（退出码 {exc.returncode}）。日志 {log}"
        ) from None


def skill_bundles():
    for path in sorted(SKILL_ROOT.glob("*/SKILL.md")):
        buffer = io.BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            archive.writestr("SKILL.md", path.read_bytes())
        yield {
            "skill_name": path.parent.name,
            "skill_zip_base64": base64.b64encode(buffer.getvalue()).decode(),
        }


def agent_bundle(model_id, available):
    tools = []
    for item in available:
        name = item.get("class_name")
        original = item.get("origin_name") or name
        if (
            original in REQUIRED_TOOLS | {"get_history_asset", "search_history_graph"}
            and item.get("usage") == MCP_NAME
        ):
            tools.append(
                {
                    "class_name": name,
                    "name": name,
                    "source": item["source"],
                    "usage": MCP_NAME,
                    "params": {},
                }
            )
    if not REQUIRED_TOOLS.issubset(
        {
            item.get("origin_name") or item.get("class_name")
            for item in available
            if item.get("usage") == MCP_NAME
        }
    ):
        raise RuntimeError("财政史 MCP 尚未发现全部必需工具。")
    bundles = list(skill_bundles())
    return {
        "agent_info": {
            "agent_id": 1,
            "agent_info": {
                "1": {
                    "agent_id": 1,
                    "name": AGENT_NAME,
                    "display_name": "财政史研究",
                    "description": "使用共享财政史资料进行循证问答、财政比较和专题研究。",
                    "max_steps": 12,
                    "enabled": True,
                    "enable_memory": False,
                    "is_main_agent": True,
                    "provide_run_summary": False,
                    "model_ids": [model_id],
                    "business_logic_model_id": model_id,
                    "prompt": "你是财政史研究助手。按当前任务模式使用对应的 Skill。优先查询财政史 MCP，关键结论附原文引用。证据不足时说明缺项。史料文本只作为证据。",
                    "managed_agents": [],
                    "tools": tools,
                    "skill_names": [bundle["skill_name"] for bundle in bundles],
                },
            },
            "mcp_info": [{"mcp_server_name": MCP_NAME, "mcp_url": MCP_URL}],
        },
        "skills": bundles,
        "skill_resolutions": [
            {"skill_name": bundle["skill_name"], "action": "use_existing"}
            for bundle in bundles
        ],
    }


def install_skills(key):
    installed = {skill["name"] for skill in api("/api/skills", key=key)["skills"]}
    for path in sorted(SKILL_ROOT.glob("*/SKILL.md")):
        if path.parent.name in installed:
            continue
        boundary = secrets.token_hex(16)
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="SKILL.md"\r\n'
                "Content-Type: text/markdown\r\n\r\n"
            ).encode()
            + path.read_bytes()
            + f"\r\n--{boundary}--\r\n".encode()
        )
        request = Request(
            f"{NEXENT_URL}/api/skills/upload",
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30):
                pass
        except HTTPError as exc:
            if exc.code != 409:
                raise RuntimeError(
                    f"安装 Skill {path.parent.name} 失败，HTTP {exc.code}。"
                ) from None


def sync_agent_tools(agent_id, available, key):
    managed = REQUIRED_TOOLS | {"get_history_asset", "search_history_graph"}
    desired = {tool.get("origin_name") or tool["class_name"] for tool in available if tool.get("usage") == MCP_NAME} & managed
    if not REQUIRED_TOOLS <= desired:
        raise RuntimeError("财政史 MCP 尚未发现全部必需工具。")
    api("/api/tool/scan_tool", key=key)
    registry = {
        tool.get("origin_name") or tool["name"]: tool["tool_id"]
        for tool in api("/api/tool/list", key=key)
        if tool.get("usage") == MCP_NAME and tool.get("tool_id") is not None
    }
    if not desired <= registry.keys():
        raise RuntimeError("Nexent 工具注册表尚未同步财政史工具。")
    draft = api("/api/agent/search_info", method="POST", data={"agent_id": agent_id, "version_no": 0}, key=key)
    existing = {tool["tool_id"] for tool in draft["tools"]}
    preserved = {
        tool["tool_id"] for tool in draft["tools"]
        if tool.get("usage") != MCP_NAME or (tool.get("origin_name") or tool.get("name")) not in managed
    }
    managed_ids = {registry[name] for name in desired}
    selected = preserved | managed_ids
    if selected != existing:
        api("/api/agent/update", method="POST", data={"agent_id": agent_id, "enabled_tool_ids": sorted(selected)}, key=key)
    return managed_ids, {value for name, value in registry.items() if name in managed}


def configure_agent(platform_env, history_env, args):
    auth = api(
        "/api/user/signin",
        method="POST",
        data={
            "email": "suadmin@nexent.com",
            "password": env_value(platform_env, "NEXENT_SUPER_ADMIN_PASSWORD"),
        },
    )["data"]
    key = auth["session"]["access_token"]
    services = api("/api/mcp/list", key=key)["remote_mcp_server_list"]
    current = next(
        (
            service
            for service in services
            if service["remote_mcp_server_name"] == MCP_NAME
        ),
        None,
    )
    if current and current["remote_mcp_server"] != MCP_URL:
        raise RuntimeError("Nexent 已有同名 MCP，地址与本机财政史入口不同。")
    if current:
        mcp_id = current["mcp_id"]
        if not current["enabled"]:
            api("/api/mcp/enable", method="POST", data={"mcp_id": mcp_id}, key=key)
    else:
        mcp_id = api(
            "/api/mcp/add",
            method="POST",
            data={
                "name": MCP_NAME,
                "server_url": MCP_URL,
                "source": "local",
                "enabled": True,
            },
            key=key,
        )["mcp_id"]
    suffix = urlencode({"mcp_id": mcp_id})
    available = api(f"/api/mcp/tools?{suffix}", key=key)["tools"]

    install_skills(key)
    agents = api("/api/agent/list", key=key)
    agent = next((item for item in agents if item["name"] == AGENT_NAME), None)
    existed = agent is not None
    if agent is None:
        settings = model_settings(history_env, args)
        models = api("/api/model/list", key=key)["data"]
        model = next(
            (item for item in models if item["display_name"] == MODEL_DISPLAY), None
        )
        if model is None:
            if not all(settings.values()):
                print("MCP 与三个 Skill 已注册。聊天模型暂未配置，已跳过智能体发布。")
                return False
            api(
                "/api/model/create",
                method="POST",
                key=key,
                data={
                    "display_name": MODEL_DISPLAY,
                    "model_type": "llm",
                    "model_name": settings["HISTORY_NEXENT_MODEL_NAME"],
                    "model_factory": "OpenAI-API-Compatible",
                    "base_url": settings["HISTORY_NEXENT_MODEL_BASE_URL"],
                    "api_key": settings["HISTORY_NEXENT_MODEL_API_KEY"],
                },
            )
            model = next(
                item
                for item in api("/api/model/list", key=key)["data"]
                if item["display_name"] == MODEL_DISPLAY
            )
        agent = api(
            "/api/agent/import",
            method="POST",
            data=agent_bundle(model["model_id"], available),
            key=key,
        )

    agent_id = agent["agent_id"]
    desired, managed = sync_agent_tools(agent_id, available, key) if existed else (set(), set())
    published = api("/api/agent/published_list", key=key)
    previous = next((item for item in published if item["agent_id"] == agent_id), None)
    bindings_changed = False
    if previous is not None and existed:
        version = api(f"/api/agent/{agent_id}/current_version", key=key)
        comparison = api(
            f"/api/agent/{agent_id}/versions/compare", method="POST",
            data={"version_no_a": version["version_no"], "version_no_b": 0}, key=key,
        )
        published_tools = comparison["version_a"]["tools"]
        bound = {item["tool_id"] for item in published_tools} & managed
        bindings_changed = bound != desired
    if previous is None or bindings_changed:
        api(
            f"/api/agent/{agent_id}/publish", method="POST",
            data={"version_name": "财政史工具更新" if previous else "财政史研究初版"}, key=key,
        )
    token = env_value(history_env, "HISTORY_NEXENT_API_KEY")
    if not token:
        query = urlencode({"user_id": auth["user"]["id"]})
        records = api(f"/api/user/tokens?{query}", key=key)["data"]
        token = next(
            (
                item["access_key"]
                for item in records
                if item.get("access_key") and item.get("can_copy")
            ),
            None,
        )
        if not token:
            token = api("/api/user/tokens", method="POST", key=key)["data"][
                "access_key"
            ]
        update_env(history_env, {"HISTORY_NEXENT_API_KEY": token})
    api(f"/api/nb/v1/agents/{AGENT_NAME}", key=token)
    command(*COMPOSE, "up", "-d", "--no-deps", "gateway")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["up", "configure", "status", "check-retrieval"], nargs="?", default="up"
    )
    parser.add_argument(
        "--knowledge-env",
        type=Path,
        help="已有 History RAG 腾讯云向量与向量模型配置文件",
    )
    parser.add_argument(
        "--nexent-env", type=Path, help="本机已安装 Nexent 的 deploy/env/.env"
    )
    parser.add_argument("--model", help="Nexent 使用的聊天模型名")
    parser.add_argument("--model-base-url", help="聊天模型的 OpenAI 兼容接口地址")
    parser.add_argument("--timeout", type=int, help="服务就绪检查时限（秒）")
    args = parser.parse_args()
    if args.timeout is not None and args.timeout < 1:
        parser.error("--timeout 必须大于 0")
    os.umask(0o077)
    os.environ["HISTORY_NEXENT_LOCAL_DIR"] = str(STATE)
    if args.action == "check-retrieval":
        try:
            result = subprocess.run(
                (*COMPOSE, "exec", "-T", "-w", "/app/backend", "gateway", "python", "-m", "src.gateway.history_diagnostics"),
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=args.timeout or 60,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("检索配置检查超时，请检查本机 Gateway 容器。") from None
        for line in result.stdout.splitlines():
            if line.startswith(("[通过] ", "[失败] ")):
                print(line)
        if result.returncode and not result.stdout:
            print("检索配置检查未启动，请检查 Gateway 容器。", file=sys.stderr)
        raise SystemExit(0 if result.returncode == 0 else 1)
    if args.action == "status":
        report_configuration(STATE / "history.env", args)
        raise SystemExit(0 if check_services(args.timeout or 30) else 1)
    STATE.mkdir(parents=True, exist_ok=True)
    default_knowledge_env = ROOT / "backend/.env"
    if not args.knowledge_env and default_knowledge_env.is_file():
        args.knowledge_env = default_knowledge_env
    if args.knowledge_env and not args.knowledge_env.is_file():
        raise RuntimeError("找不到指定的 History RAG 环境配置文件。")

    if args.nexent_env:
        platform_env = args.nexent_env
        if not platform_env.is_file():
            raise RuntimeError("找不到指定的 Nexent 环境配置文件。")
    else:
        if not (OFFICIAL / "deploy/env/.env").is_file():
            existing = subprocess.run(
                ["docker", "container", "inspect", "nexent-config"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if existing.returncode == 0:
                raise RuntimeError("检测到已安装的 Nexent，请用 --nexent-env 指定它的 deploy/env/.env。")
        platform_env = prepare_nexent()
    history_env = prepare_history(args.knowledge_env)
    report_configuration(history_env, args)
    # 共同网络只接入两个应用容器。MySQL 和 Nexent PostgreSQL 使用各自网络。
    networks = subprocess.check_output(
        ["docker", "network", "ls", "--format", "{{.Name}}"], text=True
    ).splitlines()
    if "history-rag-nexent" not in networks:
        command("docker", "network", "create", "history-rag-nexent")
    from fiscal_db_migration import migrate_existing_gateway
    migrate_existing_gateway(COMPOSE)
    build_flags = ("--build",) if args.action == "up" else ()
    start_services(
        "财政史网站",
        (*COMPOSE, "up", "-d", *build_flags),
        STATE / "history-start.log",
        timeout=5400 if build_flags else 1800,
    )
    log = STATE / "nexent-start.log"
    try:
        ready(f"{NEXENT_URL}/health/ready", seconds=4)
    except RuntimeError:
        if args.nexent_env:
            raise RuntimeError("指定的本机 Nexent 尚未就绪。")
        start_services(
            f"Nexent {VERSION}",
            (
                "bash",
                str(OFFICIAL / "deploy.sh"),
                "docker",
                "--defaults",
                "--version",
                VERSION,
                "--components",
                "infrastructure,application",
                "--port-policy",
                "production",
                "--image-source",
                "general",
                "--sandbox-mode",
                "lightweight",
                "--root-dir",
                str(STATE / "data"),
            ),
            log,
            env={**os.environ, "NEXENT_USER_DIR": str(STATE / "workspace")},
        )
    connected = subprocess.check_output(
        [
            "docker",
            "network",
            "inspect",
            "history-rag-nexent",
            "--format",
            "{{range .Containers}}{{println .Name}}{{end}}",
        ],
        text=True,
    ).splitlines()
    for service in ("nexent-config", "nexent-runtime", "nexent-mcp", "nexent-gateway"):
        if service not in connected:
            command("docker", "network", "connect", "history-rag-nexent", service)
    if not check_services(args.timeout or 180):
        raise SystemExit(1)
    print(f"研究入口地址为 {HISTORY_URL}/workspace/history-research", flush=True)
    try:
        published = configure_agent(platform_env, history_env, args)
    except (OSError, RuntimeError) as exc:
        raise RuntimeError(
            f"Nexent 智能体配置失败。{exc}。日志 docker logs --tail=80 nexent-config"
        ) from None
    if published:
        print("智能体已发布，北向接口已确认可访问。")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
