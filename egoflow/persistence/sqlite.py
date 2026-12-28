"""SQLite 文件连接、串行初始化与 Alembic 版本检查；业务表由后续迁移提供。"""

import fcntl
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Connection, Engine, create_engine
from sqlalchemy.pool import NullPool

from egoflow.core.storage_config import LocalStorageConfig


def migration_config() -> Config:
    """返回指向包内迁移脚本的配置，不读取 CWD 中的 alembic.ini。

    调用者执行迁移前需通过 attributes['connection'] 传入应用连接，
    使 Alembic 共享既有事务，而不是自行连接另一个数据库。
    """
    configuration = Config()
    # 从安装包自身定位脚本，保证离开源码目录后仍能迁移。
    # ConfigParser 会解释 '%'；路径中的字面百分号必须转义为 '%%'。
    location = str(Path(__file__).parent / "migrations").replace("%", "%%")
    configuration.set_main_option("script_location", location)
    return configuration


def _connect(
    settings: LocalStorageConfig, *, create: bool = False, migration: bool = False
) -> sqlite3.Connection:
    """创建并配置一个底层 sqlite3 连接，交给初始化流程或 SQLAlchemy 使用。

    Args:
        settings: 已校验的绝对路径基准及锁等待配置。
        create: 仅初始化入口传 True，允许建库并保留自动提交模式，以便启用 WAL。
            默认 False 只打开既有文件，验证 WAL 后切换为显式事务模式。

    Returns:
        配置成功的连接；调用者负责关闭，或由 SQLAlchemy 管理其生命周期。

    Raises:
        RuntimeError: SQLite 缺少 WAL 修复、PRAGMA 未生效或数据库不是 WAL 模式。
        sqlite3.Error: 文件无法打开、写锁超时或其他底层数据库错误。
    """
    # 检查当前 Python 实际链接的 SQLite 库，而不是 Python/SQLAlchemy 的版本。
    version = sqlite3.sqlite_version_info
    # 除主线修复外，也接受官方两个旧分支的回补版本。
    patched = (
        version >= (3, 51, 3)
        or ((3, 50, 7) <= version < (3, 51, 0))
        or ((3, 44, 6) <= version < (3, 45, 0))
    )
    if not patched:
        raise RuntimeError(
            "SQLite lacks the WAL-reset fix; use SQLite >=3.51.3 or patched 3.50.7/3.44.6"
        )
    # as_uri 对空格、'?'、'%' 等路径字符编码，避免被误解为 SQLite URI 参数。
    # rw 不会建库；rwc 才允许创建文件，防止普通业务连接悄悄生成空数据库。
    uri = settings.database_file.as_uri() + ("?mode=rwc" if create else "?mode=rw")
    # 先在事务外设置 PRAGMA；sqlite3 timeout 接收秒，而配置使用毫秒。
    connection = sqlite3.connect(
        uri, uri=True, autocommit=True, timeout=settings.busy_timeout_ms / 1000
    )
    try:
        connection.execute(f"PRAGMA busy_timeout={settings.busy_timeout_ms}")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=FULL")
        # 回读实际值，避免只执行设置语句，却误以为约束已经生效。
        for pragma, expected in (
            ("foreign_keys", 1),
            ("synchronous", 2),
            ("busy_timeout", settings.busy_timeout_ms),
        ):
            if connection.execute(f"PRAGMA {pragma}").fetchone() != (expected,):
                raise RuntimeError(f"SQLite did not apply {pragma}={expected}")
        if not create:
            # WAL 的启用只属于初始化流程；普通连接仅验证，不修改日志模式。
            mode = connection.execute("PRAGMA journal_mode").fetchone()
            if mode != ("wal",):
                raise RuntimeError("database is not in WAL mode; run metadata init/upgrade")
            # 使用 PEP 249 事务模式，让 SELECT/DDL 也参与事务，支持迁移失败完整回滚。
            # SQLite's documented parent-table rebuild procedure requires FK checks
            # outside the transaction. Only the migration connection uses this;
            # foreign_key_check below audits the entire result before committing.
            if migration:
                connection.execute("PRAGMA foreign_keys=OFF")
            connection.autocommit = False
        return connection
    except BaseException:
        # 即使配置过程中取消/中断，也不泄漏已经打开的数据库连接。
        connection.close()
        raise


def metadata_engine(settings: LocalStorageConfig) -> Engine:
    """返回延迟连接的 SQLAlchemy 引擎，不创建目录、数据库或表结构。

    settings 决定固定文件位置及每连接参数。引擎不替调用者验证迁移版本，
    应用访问前需调用 require_current_schema 或 database_status。
    每个进程独立创建引擎；调用者使用完毕后负责 dispose。
    """
    return create_engine(
        URL.create("sqlite+pysqlite", database=str(settings.database_file)),
        # 所有连接走相同工厂，不能绕开外键、超时和事务模式配置。
        creator=lambda: _connect(settings),
        # 不保留池内连接；每次借用重新建立连接，归还时关闭。
        poolclass=NullPool,
    )


@contextmanager
def _initialization_lock(settings: LocalStorageConfig) -> Iterator[None]:
    """在配置的等待上限内取得初始化独占锁，并在退出上下文时释放。

    调用前数据库父目录必须存在。锁仅串行化 init/upgrade，不锁住正常业务访问；
    超过 initialization_timeout_seconds 抛出 TimeoutError。
    """
    # 锁文件跟随数据库，而非项目根目录，保证指向同一库的初始化进程竞争同一把锁。
    lock_path = settings.database_file.with_name(settings.database_file.name + ".init.lock")
    # 保留锁文件；删除后重建会让进程锁住不同 inode，破坏互斥。
    with lock_path.open("a+b") as lock:
        # 单调时钟不受系统校时影响，适合计算等待期限。
        deadline = time.monotonic() + settings.initialization_timeout_seconds
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("another process is initializing this database") from None
                # 每次最多等 50ms，且不主动睡过剩余期限。
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def require_current_schema(connection: Connection) -> None:
    """校验既有连接的迁移版本与包内 head 完全一致，不自动升级。

    两端按集合比较，可识别缺失版本和多 head 情况；不一致抛出 RuntimeError。
    连接的关闭与事务提交/回滚仍由调用者负责。
    """
    # current 来自数据库，expected 来自当前安装代码随包携带的迁移脚本。
    current = set(MigrationContext.configure(connection).get_current_heads())
    expected = set(ScriptDirectory.from_config(migration_config()).get_heads())
    if current != expected:
        raise RuntimeError(f"metadata schema is not current: {current}; expected {expected}")


@dataclass(frozen=True)
class DatabaseStatus:
    """一次状态检查的只读结果，保存实际查询值而非仅复述配置。"""

    # 规范化后的数据库文件和资产目录绝对路径。
    database_file: str
    asset_directory: str
    # 当前 Python 链接的 SQLite 版本，以及数据库当前迁移 head（多项以逗号分隔）。
    sqlite_version: str
    schema_revision: str
    # 以下为连接实际 PRAGMA：wal、外键开关 0/1、等待毫秒数、同步级别（FULL=2）。
    journal_mode: str
    foreign_keys: int
    busy_timeout_ms: int
    synchronous: int

    def as_dict(self) -> dict[str, str | int]:
        """转换为可 JSON 序列化的普通字典，供命令行和状态接口展示。"""
        return asdict(self)


def database_status(settings: LocalStorageConfig) -> DatabaseStatus:
    """检查既有数据库及资产目录，返回实际状态，不建库、不迁移。

    路径缺失、连接配置异常或迁移版本不匹配时抛出异常；本函数管理并释放
    自己创建的引擎/连接。这里的检查不包含资产内容哈希或完整业务数据校验。
    """
    if not settings.assets_directory.is_dir() and settings.database_file.exists():
        raise RuntimeError("asset directory is missing; run metadata init/upgrade")
    engine = metadata_engine(settings)
    try:
        with engine.connect() as connection:
            require_current_schema(connection)
            # 读取所有当前 head，避免状态输出掩盖数据库出现多个迁移分支的情况。
            revisions = MigrationContext.configure(connection).get_current_heads()
            return DatabaseStatus(
                database_file=str(settings.database_file),
                asset_directory=str(settings.assets_directory),
                sqlite_version=sqlite3.sqlite_version,
                schema_revision=",".join(revisions),
                journal_mode=str(connection.exec_driver_sql("PRAGMA journal_mode").scalar_one()),
                foreign_keys=int(connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()),
                busy_timeout_ms=int(connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one()),
                synchronous=int(connection.exec_driver_sql("PRAGMA synchronous").scalar_one()),
            )
    finally:
        engine.dispose()


def initialize_storage(settings: LocalStorageConfig) -> DatabaseStatus:
    """串行初始化本地目录和数据库，执行迁移至 head，返回完成后的实际状态。

    在 API/Worker 启动前执行。允许重复调用：首次创建文件，后续执行尚未完成
    的迁移。目录/文件创建不属于迁移事务；迁移失败会回滚事务内 DDL 和版本号，
    但不会删除已创建的目录、数据库文件和锁文件。

    Raises:
        TimeoutError: 等待其他初始化进程超过配置上限。
        RuntimeError: 运行时或日志模式不符合要求，或数据库不受 Alembic 管理。
        OSError: 目录、文件或文件锁访问失败。
        sqlite3.Error: 初始化连接或设置 WAL 失败。

    Alembic/SQLAlchemy 的迁移与事务错误同样向调用者传播，不隐式重试或降级。
    """
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    settings.assets_directory.mkdir(parents=True, exist_ok=True)
    with _initialization_lock(settings):
        # 临时底层连接保持 autocommit=True，在事务外建库并持久化 WAL 模式。
        raw = _connect(settings, create=True)
        try:
            if raw.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise RuntimeError("SQLite did not enable WAL")
        finally:
            raw.close()
        engine = create_engine(
            URL.create("sqlite+pysqlite", database=str(settings.database_file)),
            creator=lambda: _connect(settings, migration=True),
            poolclass=NullPool,
        )
        try:
            # Alembic 与版本检查共用此事务；任一步异常都会回滚。
            with engine.begin() as connection:
                # 排除 SQLite 内部表，避免把用户已有的非空数据库自动纳入管理。
                tables: set[str] = set(
                    connection.exec_driver_sql(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).scalars()
                )
                if tables and "alembic_version" not in tables:
                    raise RuntimeError("refusing to adopt an unmanaged non-empty database")
                configuration = migration_config()
                # env.py 只接受传入的连接，防止迁移另开连接或误连其他数据库。
                configuration.attributes["connection"] = connection
                command.upgrade(configuration, "head")
                require_current_schema(connection)
                if connection.exec_driver_sql("PRAGMA foreign_key_check").first():
                    raise RuntimeError("migration produced invalid foreign keys")
        finally:
            engine.dispose()
    # 释放初始化锁后，使用普通连接再次检查初始化后的可访问状态。
    return database_status(settings)
