"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )
            # 年度保护核验包独立于业务模块存储：核验包一旦生成，材料范围与摘要
            # 就冻结在这里，后续下载与专家评审核查只读取这份快照。
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS verification_packages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    package_no TEXT NOT NULL UNIQUE,
                    report_year TEXT NOT NULL,
                    annual_report_id INTEGER,
                    annual_report_no TEXT,
                    idempotency_key TEXT,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    material_count INTEGER NOT NULL DEFAULT 0,
                    completed_count INTEGER NOT NULL DEFAULT 0,
                    pending_count INTEGER NOT NULL DEFAULT 0,
                    evidence_verified INTEGER NOT NULL DEFAULT 0,
                    note TEXT,
                    invalidation_note TEXT,
                    created_at TEXT NOT NULL,
                    download_count INTEGER NOT NULL DEFAULT 0,
                    last_download_at TEXT,
                    consumed_by TEXT,
                    consumed_at TEXT,
                    consumed_material_ids TEXT
                )
                """
            )
            # 同一报告年度 + 幂等键只允许一个生效包：并发重试落到同一快照，
            # 数据变化时由服务层显式作废旧包并新建，而不是半途替换旧包材料。
            db.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS ux_package_idempotency
                ON verification_packages(report_year, idempotency_key)
                WHERE idempotency_key IS NOT NULL
                """
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def snapshot(self, modules: list[str]) -> dict[str, list[dict]]:
        """在一个只读事务里读取多个模块，保证核验包材料来自同一时刻的一致性视图。

        单条 SQLite 事务内多次 SELECT 得到的是同一快照；这样核验包不会出现
        前半段取到更正前、后半段取到更正后的拼接材料。
        """
        wanted = set(modules)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            try:
                rows = db.execute(
                    "SELECT name, records FROM modules"
                ).fetchall()
            finally:
                db.execute("COMMIT")
        snapshot: dict[str, list[dict]] = {}
        for name, encoded in rows:
            if name in wanted:
                snapshot[name] = json.loads(encoded)
        for name in modules:
            snapshot.setdefault(name, [])
        return snapshot

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    # ---- 年度保护核验包 ----

    def package_conn(self):
        return sqlite3.connect(self.path, timeout=10)

    def save_package(self, values: dict) -> dict:
        """持久化一份核验包快照，返回写入后的行。"""
        with closing(self.package_conn()) as db, db:
            db.execute(
                """
                INSERT INTO verification_packages
                    (package_no, report_year, annual_report_id, annual_report_no,
                     idempotency_key, status, payload, digest, material_count,
                     completed_count, pending_count, evidence_verified, note,
                     invalidation_note, created_at, download_count, last_download_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    values["package_no"],
                    values["report_year"],
                    values.get("annual_report_id"),
                    values.get("annual_report_no"),
                    values.get("idempotency_key"),
                    values["status"],
                    values["payload"],
                    values["digest"],
                    values.get("material_count", 0),
                    values.get("completed_count", 0),
                    values.get("pending_count", 0),
                    1 if values.get("evidence_verified") else 0,
                    values.get("note"),
                    values.get("invalidation_note"),
                    values["created_at"],
                    values.get("download_count", 0),
                    values.get("last_download_at"),
                ),
            )
        return self.package_by_no(values["package_no"])

    def package_by_no(self, package_no: str) -> dict | None:
        with closing(self.package_conn()) as db:
            row = db.execute(
                "SELECT * FROM verification_packages WHERE package_no=?",
                (package_no,),
            ).fetchone()
        return self._package_row(row) if row else None

    def package_by_id(self, package_id: int) -> dict | None:
        with closing(self.package_conn()) as db:
            row = db.execute(
                "SELECT * FROM verification_packages WHERE id=?",
                (package_id,),
            ).fetchone()
        return self._package_row(row) if row else None

    def package_by_idempotency(self, report_year: str, key: str) -> dict | None:
        with closing(self.package_conn()) as db:
            row = db.execute(
                "SELECT * FROM verification_packages WHERE report_year=? AND idempotency_key=? ORDER BY id DESC LIMIT 1",
                (report_year, key),
            ).fetchone()
        return self._package_row(row) if row else None

    def package_rows(self) -> list[dict]:
        with closing(self.package_conn()) as db:
            rows = db.execute(
                "SELECT * FROM verification_packages ORDER BY id DESC"
            ).fetchall()
        return [self._package_row(row) for row in rows]

    # ---- 与业务事务同库提交的核验包读写 ----
    #
    # 专家办结意见时既要冻结评审记录，又要原子消费核验包。两者在同一个
    # SQLite 事务里提交，避免出现「意见已生效但核验包仍可复用」或相反的
    # 半完成状态。store.edit() 已持有 BEGIN IMMEDIATE，这里复用它的连接。

    def txn_conn(self):
        active = self.active.get()
        if active is None:
            raise RuntimeError("核验包事务操作必须在 store.edit() 事务内执行")
        return active[0]

    def package_by_no_txn(self, package_no: str) -> dict | None:
        db = self.txn_conn()
        row = db.execute(
            "SELECT * FROM verification_packages WHERE package_no=?",
            (package_no,),
        ).fetchone()
        return self._package_row(row) if row else None

    def update_package_txn(self, package_id: int, **fields) -> None:
        allowed = {
            "status", "evidence_verified", "note", "invalidation_note",
            "download_count", "last_download_at", "consumed_by", "consumed_at",
            "consumed_material_ids",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"不允许更新核验包字段：{sorted(unknown)}")
        if not fields:
            return
        db = self.txn_conn()
        assignments = ", ".join(f"{name}=?" for name in fields)
        db.execute(
            f"UPDATE verification_packages SET {assignments} WHERE id=?",
            (*fields.values(), package_id),
        )

    def update_package(self, package_id: int, **fields) -> dict | None:
        """更新核验包的运行期字段（状态、下载次数、失效说明等）。"""
        allowed = {
            "status", "evidence_verified", "note", "invalidation_note",
            "download_count", "last_download_at", "consumed_by", "consumed_at",
            "consumed_material_ids",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"不允许更新核验包字段：{sorted(unknown)}")
        if not fields:
            return self.package_by_id(package_id)
        assignments = ", ".join(f"{name}=?" for name in fields)
        with closing(self.package_conn()) as db, db:
            db.execute(
                f"UPDATE verification_packages SET {assignments} WHERE id=?",
                (*fields.values(), package_id),
            )
        return self.package_by_id(package_id)

    @staticmethod
    def _package_row(row) -> dict:
        columns = [
            "id", "package_no", "report_year", "annual_report_id",
            "annual_report_no", "idempotency_key", "status", "payload",
            "digest", "material_count", "completed_count", "pending_count",
            "evidence_verified", "note", "invalidation_note", "created_at",
            "download_count", "last_download_at", "consumed_by", "consumed_at",
            "consumed_material_ids",
        ]
        record = dict(zip(columns, row))
        record["payload"] = json.loads(record["payload"])
        record["evidence_verified"] = bool(record["evidence_verified"])
        record["consumed_material_ids"] = (
            json.loads(record["consumed_material_ids"])
            if record.get("consumed_material_ids") else []
        )
        return record


    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
