"""在替换容器前将旧版资产 SQLite 导入持久卷。"""

import subprocess
import sys

MIGRATE = r"""
import os
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile

old = Path('/app/backend/.module1-data/module1.sqlite3')
state = os.environ.get('HISTORY_RAG_HOME')
if old.is_file() and state and not os.environ.get('MODULE1_DB'):
    target = Path(state) / 'module1' / 'module1.sqlite3'
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            staged = Path(tmp.name)
        try:
            source = sqlite3.connect(old.as_uri() + '?mode=ro', uri=True)
            backup = sqlite3.connect(staged)
            try:
                source.backup(backup)
                if backup.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise RuntimeError('旧资产库完整性检查失败')
            finally:
                backup.close()
                source.close()
            try:
                os.link(staged, target)
            except FileExistsError:
                pass
        finally:
            staged.unlink(missing_ok=True)
"""


def migrate_existing_gateway(compose):
    result = subprocess.run(
        [*compose, "ps", "--all", "--quiet", "gateway"],
        check=True, capture_output=True, text=True,
    )
    for container in result.stdout.splitlines():
        running = subprocess.check_output(
            ["docker", "inspect", "--format", "{{.State.Running}}", container], text=True,
        ).strip()
        if running == "true":
            subprocess.run(["docker", "exec", container, "python", "-c", MIGRATE], check=True)
        else:
            legacy = subprocess.run(
                ["docker", "cp", f"{container}:/app/backend/.module1-data/module1.sqlite3", "-"],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            if legacy.returncode == 0:
                raise RuntimeError("停止的 Gateway 内仍有旧资产库。请先启动该容器，以便把数据库迁移到持久卷。")
            if "Could not find the file" not in legacy.stderr:
                raise RuntimeError("无法确认停止的 Gateway 是否保存有旧资产库")


if __name__ == "__main__":
    migrate_existing_gateway(sys.argv[1:])
