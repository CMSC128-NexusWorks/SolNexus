"""Build a dbt layer in a staging schema and publish it atomically: shared by silver (SNX-33) and gold (SNX-40).

Why a staging schema: `dbt build` replaces each model and then tests it. Run against the live schema directly, a
failing test would leave the new, bad table live, and dbt would skip the models after it, so the layer would no longer
agree with itself. Instead dbt builds everything into the build schema, and publish() swaps that schema in only after
the whole build passed. The swap and the 'succeeded' run row commit in one transaction. So a failed build or swap
leaves the previous tables, and the previous publication time, exactly as they were (data/API contract: "a failed run
must not claim a fresh publication").

Only this run's passing build is published. The build schema is shared by every run, so a build that passed is
stamped with a schema comment naming its Airflow run and the OIDs of its tables. publish() refuses a build whose stamp
names another run or whose tables changed since (a later failed build, or a manual `dbt build` into the build schema,
replaces the tables and so changes their OIDs). A failed build drops the build schema at once, so its tables never
wait around to be swapped in.

Builds and swaps of one layer also hold one PostgreSQL advisory lock (lock_key), so two of them never touch the build
schema at once, even when an operator runs `airflow dags test` beside the scheduler, which max_active_runs does not
cover. Each layer has its own key, so a gold build never blocks a silver build.

Nothing outside a layer may depend on its tables (no views, no foreign keys), because the swap drops the previous
schema with CASCADE.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor

from solnexus_ingest.core.runs import mark_succeeded, succeeded_counts

log = logging.getLogger(__name__)

# Long enough for in-flight API reads to finish, short enough that a stuck reader fails the task
# (which Airflow retries) instead of hanging it.
SWAP_LOCK_TIMEOUT = "30s"


class DbtBuildError(Exception):
    """dbt build did not pass. Holds node IDs only, never compiled SQL or row values.

    A plain Exception subclass, not a dataclass: the fields are passed to Exception.__init__ so args
    round-trips through pickle and copy (DbtBuildError(*args)), and the exception stays hashable.
    """

    def __init__(self, returncode: int, failed_nodes: Sequence[str] = (), tests_only: bool = False) -> None:
        super().__init__(returncode, list(failed_nodes), tests_only)
        self.returncode = returncode
        self.failed_nodes = list(failed_nodes)
        # True when only data tests failed. Retrying rebuilds the same data, so it cannot help.
        self.tests_only = tests_only

    def __str__(self) -> str:
        if not self.failed_nodes:
            return f"dbt build exited with code {self.returncode} before reporting results"
        shown = ", ".join(self.failed_nodes[:5])
        more = f" (+{len(self.failed_nodes) - 5} more)" if len(self.failed_nodes) > 5 else ""
        return f"dbt build failed on {len(self.failed_nodes)} node(s): {shown}{more}"


class BuildInProgressError(RuntimeError):
    """Another build or swap of the same layer holds its lock. Transient: the task's retry tries again."""


class StaleBuildError(RuntimeError):
    """The build schema is not a build this run produced and passed. Retrying publish cannot change that."""


def summarize_run_results(results: list[dict]) -> Counter[str]:
    """Count dbt node results by status ('success', 'pass', 'fail', 'error', 'skipped', ...)."""
    return Counter(str(r.get("status")) for r in results)


def run_dbt(
    project_dir: str, selector: str, variables: Mapping[str, str], timeout_seconds: int = 1200
) -> dict[str, int]:
    """Run `dbt build --selector <selector>` with --vars; return node counts by status, or raise DbtBuildError.

    The selector (dbt/selectors.yml) keeps each DAG to its own layer: silver never builds gold, gold never rebuilds
    silver. target/ and logs/ go to a temporary directory: the project directory is shared with developers, and two
    writers (a manual run and a scheduled one) must not mix their artifacts.
    """
    with tempfile.TemporaryDirectory(prefix="dbt-") as work:
        command = [
            "dbt",
            "build",
            "--project-dir",
            project_dir,
            "--selector",
            selector,
            "--target-path",
            os.path.join(work, "target"),
            "--log-path",
            os.path.join(work, "logs"),
            "--vars",
            json.dumps(dict(variables)),
            "--no-use-colors",
        ]
        log.info("running %s", " ".join(command))
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout_seconds, check=False, env=os.environ.copy()
        )
        # dbt's console output names nodes and statuses, not row values, so it can go to the task log.
        for line in completed.stdout.splitlines():
            log.info("dbt | %s", line)
        if completed.stderr.strip():
            log.warning("dbt stderr | %s", completed.stderr.strip())

        results_file = Path(work, "target", "run_results.json")
        results = json.loads(results_file.read_text())["results"] if results_file.is_file() else []

    counts = summarize_run_results(results)
    if completed.returncode != 0:
        failed = [r["unique_id"] for r in results if r.get("status") in ("fail", "error")]
        errored_models = [r for r in results if r.get("status") == "error"]
        raise DbtBuildError(
            returncode=completed.returncode,
            failed_nodes=failed,
            tests_only=bool(failed) and not errored_models,
        )
    return dict(counts)


def database_now(cur: Cursor) -> datetime:
    """The default snapshot: the database's clock when the build starts reading."""
    cur.execute("SELECT now()")
    return cur.fetchone()[0]


@dataclass(frozen=True)
class SchemaPublication:
    """One dbt layer published by schema swap: where it is built, where it lives, and how it is recorded.

    live_schema is what the API reads; build_schema is where dbt writes; previous_schema briefly holds the old live
    schema during the swap. required_tables are the relations the API reads: a build missing one is never swapped in.
    """

    live_schema: str
    build_schema: str
    previous_schema: str
    required_tables: tuple[str, ...]
    pipeline: str
    lock_key: int

    def reset_build_schema(self, conn: Connection) -> None:
        """Drop leftovers from an earlier failed build, so nothing stale can be published. Commits."""
        with conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.build_schema)))
        conn.commit()

    def _table_oids(self, cur: Cursor, schema: str) -> dict[str, int]:
        """OIDs of the required tables present in schema. dbt replaces a table with a new one (new OID)."""
        cur.execute(
            """
            SELECT c.relname, c.oid::bigint
            FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relname = ANY(%s) AND c.relkind IN ('r', 'p')
            """,
            (schema, list(self.required_tables)),
        )
        return dict(cur.fetchall())

    def _build_stamp(self, cur: Cursor) -> dict | None:
        cur.execute(
            "SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace WHERE nspname = %s", (self.build_schema,)
        )
        row = cur.fetchone()
        if not row or not row[0]:
            return None
        try:
            return json.loads(row[0])
        except ValueError:
            return None

    def stamp_build(self, conn: Connection, airflow_run_id: str, data_as_of: datetime) -> None:
        """Mark the build schema as this run's passing build (see the module docstring). Commits.

        The stamp also carries data_as_of, the snapshot time publish() records as the publication time.
        """
        with conn.cursor() as cur:
            oids = self._table_oids(cur, self.build_schema)
            missing = set(self.required_tables) - oids.keys()
            if missing:
                raise StaleBuildError(f"{self.build_schema} is missing {sorted(missing)} after a passing build")
            stamp = json.dumps(
                {"airflow_run_id": airflow_run_id, "tables": oids, "data_as_of": data_as_of.isoformat()},
                sort_keys=True,
            )
            cur.execute(
                sql.SQL("COMMENT ON SCHEMA {} IS {}").format(sql.Identifier(self.build_schema), sql.Literal(stamp))
            )
        conn.commit()

    def build(
        self,
        conn: Connection,
        airflow_run_id: str,
        run_dbt: Callable[[datetime], dict[str, int]],
        snapshot: Callable[[Cursor], datetime] = database_now,
        verify_snapshot: Callable[[Cursor, datetime], None] | None = None,
    ) -> dict[str, int]:
        """Rebuild the build schema from scratch with run_dbt and stamp it if it passed.

        snapshot gives the time the build describes (silver: the database's now(); gold: silver's publication
        time). It is taken before dbt reads anything, and run_dbt receives it as dbt's "now". verify_snapshot, when
        given, runs after dbt and may raise to reject a build whose inputs moved while it ran (gold: a newer silver
        was swapped in mid-build). On any failure the partial build is dropped before the error propagates, so it can
        never be published.
        """
        with conn.cursor() as cur:
            # Session-level, so it spans the commits below and the whole dbt run. Released at the end, or
            # by PostgreSQL when the connection drops, so a crashed task cannot leave it held.
            cur.execute("SELECT pg_try_advisory_lock(%s)", (self.lock_key,))
            acquired = cur.fetchone()[0]
        conn.commit()
        if not acquired:
            raise BuildInProgressError(f"another {self.live_schema} build or publish is running; retrying later")
        try:
            self.reset_build_schema(conn)
            try:
                # Taken before dbt reads anything: every change committed before this time is in the build.
                # The swap happens minutes later, so the swap time would overstate how fresh the layer is.
                with conn.cursor() as cur:
                    data_as_of = snapshot(cur)
                conn.commit()
                counts = run_dbt(data_as_of)
                if verify_snapshot is not None:
                    with conn.cursor() as cur:
                        verify_snapshot(cur, data_as_of)
                    conn.commit()
                self.stamp_build(conn, airflow_run_id, data_as_of)
            except BaseException:
                try:
                    conn.rollback()
                    self.reset_build_schema(conn)
                except psycopg2.Error:
                    # Database gone: the next build resets the schema first, and the missing stamp stops any
                    # publish of these tables meanwhile. Keep the original error.
                    log.warning("could not drop the failed build; it stays unstamped and unpublishable")
                raise
            return counts
        finally:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (self.lock_key,))
                conn.commit()
            except psycopg2.Error:
                pass  # the connection is gone, and its lock went with it

    def publish(
        self,
        conn: Connection,
        airflow_run_id: str,
        build_counts: dict[str, int],
        attempt: int,
        lock_timeout: str = SWAP_LOCK_TIMEOUT,
    ) -> dict[str, int]:
        """Swap the build schema in as the live schema and mark the run succeeded, in one transaction.

        Returns the counts recorded on the run: dbt node counts plus published row counts per table.
        Raises StaleBuildError (and rolls back, leaving the live schema untouched) unless the build schema
        carries this run's stamp and its tables are still the ones stamped.
        If this run already published (a cleared rerun, or a retry after a commit whose task then died),
        returns the recorded counts and swaps nothing: the build schema is not this run's build any more.
        """
        try:
            already = succeeded_counts(conn, self.pipeline, airflow_run_id)
            if already is not None:
                conn.rollback()
                log.info("this run already published %s; nothing to do", self.live_schema)
                return already
            with conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout = %s", (lock_timeout,))
                # Waits for a running build to finish (then its stamp is checked), up to lock_timeout.
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (self.lock_key,))
                stamp = self._build_stamp(cur)
                if stamp is None or stamp.get("airflow_run_id") != airflow_run_id:
                    raise StaleBuildError(f"{self.build_schema} is not this run's passing build; rerun the build")
                if stamp.get("tables") != self._table_oids(cur, self.build_schema):
                    raise StaleBuildError(f"{self.build_schema} changed after this run's build passed; rerun the build")

                counts = {f"dbt_{status}": n for status, n in build_counts.items()}
                for table in self.required_tables:
                    cur.execute(
                        sql.SQL("SELECT count(*) FROM {}.{}").format(
                            sql.Identifier(self.build_schema), sql.Identifier(table)
                        )
                    )
                    counts[f"{table}_rows"] = cur.fetchone()[0]

                previous, live, build = (
                    sql.Identifier(self.previous_schema),
                    sql.Identifier(self.live_schema),
                    sql.Identifier(self.build_schema),
                )
                cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(previous))
                cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (self.live_schema,))
                if cur.fetchone():
                    cur.execute(sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(live, previous))
                cur.execute(sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(build, live))
                cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(previous))
                # Sets 'succeeded' from whatever state an earlier publish try left ('retrying' included).
                mark_succeeded(
                    conn,
                    self.pipeline,
                    airflow_run_id,
                    counts,
                    attempt,
                    data_as_of=datetime.fromisoformat(stamp["data_as_of"]),
                )
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except psycopg2.Error:
                # The connection is already gone (e.g. the database restarted mid-swap). The server has
                # rolled the transaction back anyway; re-raise the original error, not the rollback's.
                log.warning("rollback after a failed publish also failed; the connection is closed")
            raise
        log.info("published %s: %s", self.live_schema, counts)
        return counts
