"""Read-only access to the challenge's SQLite evidence databases."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class DatabaseError(RuntimeError):
    """Raised when a challenge database cannot be opened, checked, or read."""


class DatabaseSchemaError(DatabaseError):
    """Raised when a database schema differs from the audited contract."""


@dataclass(frozen=True)
class TableSpec:
    filename: str
    table: str
    columns: tuple[tuple[str, str], ...]
    primary_key: tuple[str, ...]

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.columns)


TABLE_SPECS: dict[str, TableSpec] = {
    "ab_tests": TableSpec(
        "ab_tests.sqlite",
        "ab_tests",
        (
            ("comparison_id", "TEXT"),
            ("arm_id", "TEXT"),
            ("delivery_id", "TEXT"),
            ("assignment_method", "TEXT"),
            ("changed_element", "TEXT"),
            ("held_fixed", "TEXT"),
            ("reported_on", "TEXT"),
        ),
        ("comparison_id", "arm_id", "delivery_id"),
    ),
    "ad_limits": TableSpec(
        "ad_limits.sqlite",
        "ad_limits",
        (
            ("limit_id", "TEXT"),
            ("scope_id", "TEXT"),
            ("ad_id", "TEXT"),
            ("max_spend_usd", "REAL"),
            ("remaining_capacity", "INTEGER"),
            ("effective_on", "TEXT"),
            ("reported_on", "TEXT"),
            ("reason", "TEXT"),
        ),
        ("limit_id",),
    ),
    "ads": TableSpec(
        "ads.sqlite",
        "ads",
        (
            ("ad_id", "TEXT"),
            ("campaign_id", "TEXT"),
            ("ad_copy", "TEXT"),
            ("cta", "TEXT"),
            ("media_path", "TEXT"),
            ("ad_source", "TEXT"),
            ("brand", "TEXT"),
        ),
        ("ad_id",),
    ),
    "case_scopes": TableSpec(
        "case_scopes.sqlite",
        "case_scopes",
        (
            ("scope_id", "TEXT"),
            ("case_id", "TEXT"),
            ("country", "TEXT"),
            ("region", "TEXT"),
            ("audience", "TEXT"),
            ("platform", "TEXT"),
            ("channel", "TEXT"),
            ("device", "TEXT"),
            ("os", "TEXT"),
            ("language", "TEXT"),
            ("age_band", "TEXT"),
            ("eligible", "INTEGER"),
            ("max_spend_usd", "REAL"),
        ),
        ("scope_id",),
    ),
    "delivery_report": TableSpec(
        "delivery_report.sqlite",
        "delivery_report",
        (
            ("delivery_id", "TEXT"),
            ("scope_id", "TEXT"),
            ("delivery_date", "TEXT"),
            ("impressions", "INTEGER"),
            ("clicks", "INTEGER"),
            ("interactions", "INTEGER"),
            ("video_starts", "INTEGER"),
            ("spend_usd", "REAL"),
            ("ad_id", "TEXT"),
        ),
        ("delivery_id",),
    ),
    "outcome_reports": TableSpec(
        "outcome_reports.sqlite",
        "outcome_reports",
        (
            ("report_id", "TEXT"),
            ("delivery_id", "TEXT"),
            ("event", "TEXT"),
            ("stage", "TEXT"),
            ("count", "INTEGER"),
            ("reported_on", "TEXT"),
            ("settles_on", "TEXT"),
            ("measurement_definition", "TEXT"),
        ),
        ("report_id",),
    ),
    "secondary_reports": TableSpec(
        "secondary_reports.sqlite",
        "secondary_reports",
        (
            ("report_id", "TEXT"),
            ("delivery_id", "TEXT"),
            ("metric", "TEXT"),
            ("numerator", "INTEGER"),
            ("denominator", "INTEGER"),
            ("window_days", "INTEGER"),
            ("reported_on", "TEXT"),
            ("settles_on", "TEXT"),
        ),
        ("report_id",),
    ),
    "video_segment_metrics": TableSpec(
        "video_segment_metrics.sqlite",
        "video_segment_metrics",
        (
            ("segment_report_id", "TEXT"),
            ("delivery_id", "TEXT"),
            ("segment_start_ms", "INTEGER"),
            ("segment_end_ms", "INTEGER"),
            ("playbacks_at_start", "INTEGER"),
            ("playbacks_at_end", "INTEGER"),
            ("cta_clicks", "INTEGER"),
            ("reported_on", "TEXT"),
        ),
        ("segment_report_id",),
    ),
}

Record = dict[str, object]


class ReadOnlyDatabase:
    """Own read-only connections to all eight supplied SQLite databases."""

    def __init__(self, dataset_dir: str | Path | None = None) -> None:
        self.dataset_dir = Path(dataset_dir) if dataset_dir is not None else _default_dataset_dir()
        self._connections: dict[str, sqlite3.Connection] = {}
        try:
            for key, spec in TABLE_SPECS.items():
                path = self.dataset_dir / spec.filename
                if not path.is_file():
                    raise DatabaseError(f"Missing database file: {path}")
                connection = sqlite3.connect(
                    f"{path.resolve().as_uri()}?mode=ro",
                    uri=True,
                    timeout=5.0,
                )
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA query_only = ON")
                self._connections[key] = connection
                self._verify_schema(connection, spec)
        except DatabaseError:
            self.close()
            raise
        except sqlite3.Error as exc:
            self.close()
            raise DatabaseError(f"Unable to open or verify challenge databases: {exc}") from exc

    def __enter__(self) -> ReadOnlyDatabase:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        for connection in self._connections.values():
            connection.close()
        self._connections.clear()

    def get_scopes_by_case_id(self, case_id: str) -> list[Record]:
        return self._fetch_all("case_scopes", "case_id = ?", (case_id,), "scope_id")

    def get_scopes_by_scope_ids(self, scope_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in("case_scopes", "scope_id", scope_ids, "scope_id")

    def get_deliveries_by_scope_ids(self, scope_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in("delivery_report", "scope_id", scope_ids, "delivery_date, delivery_id")

    def get_deliveries_by_ids(self, delivery_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in("delivery_report", "delivery_id", delivery_ids, "delivery_id")

    def get_deliveries_by_ad_ids(self, ad_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in(
            "delivery_report",
            "ad_id",
            ad_ids,
            "delivery_date, delivery_id",
        )

    def get_ads_by_ids(self, ad_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in("ads", "ad_id", ad_ids, "ad_id")

    def get_ads_by_campaign_id(self, campaign_id: str) -> list[Record]:
        return self._fetch_all("ads", "campaign_id = ?", (campaign_id,), "ad_id")

    def get_outcome_reports_by_delivery_ids(self, delivery_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in("outcome_reports", "delivery_id", delivery_ids, "delivery_id, report_id")

    def get_secondary_reports_by_delivery_ids(self, delivery_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in("secondary_reports", "delivery_id", delivery_ids, "delivery_id, report_id")

    def get_ab_tests_by_delivery_ids(self, delivery_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in(
            "ab_tests",
            "delivery_id",
            delivery_ids,
            "comparison_id, arm_id, delivery_id",
        )

    def get_ab_tests_by_comparison_ids(self, comparison_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in(
            "ab_tests",
            "comparison_id",
            comparison_ids,
            "comparison_id, arm_id, delivery_id",
        )

    def get_video_segment_metrics_by_delivery_ids(self, delivery_ids: Iterable[str]) -> list[Record]:
        return self._fetch_in(
            "video_segment_metrics",
            "delivery_id",
            delivery_ids,
            "delivery_id, segment_start_ms, segment_end_ms, segment_report_id",
        )

    def get_ad_limits_by_scope_ids(
        self,
        scope_ids: Iterable[str],
        ad_ids: Iterable[str] | None = None,
    ) -> list[Record]:
        scopes = _normalize_ids(scope_ids)
        if not scopes:
            return []
        scope_placeholders = ", ".join("?" for _ in scopes)
        where = f"scope_id IN ({scope_placeholders})"
        parameters: tuple[str, ...] = scopes
        if ad_ids is not None:
            ads = _normalize_ids(ad_ids)
            if not ads:
                return []
            ad_placeholders = ", ".join("?" for _ in ads)
            where += f" AND ad_id IN ({ad_placeholders})"
            parameters += ads
        return self._fetch_all("ad_limits", where, parameters, "scope_id, ad_id, effective_on, limit_id")

    def _fetch_in(
        self,
        database_key: str,
        column: str,
        values: Iterable[str],
        order_by: str,
    ) -> list[Record]:
        normalized = _normalize_ids(values)
        if not normalized:
            return []
        placeholders = ", ".join("?" for _ in normalized)
        return self._fetch_all(
            database_key,
            f"{column} IN ({placeholders})",
            normalized,
            order_by,
        )

    def _fetch_all(
        self,
        database_key: str,
        where_clause: str,
        parameters: tuple[str, ...],
        order_by: str,
    ) -> list[Record]:
        connection = self._connections.get(database_key)
        if connection is None:
            raise DatabaseError("Database is closed or unavailable")
        spec = TABLE_SPECS[database_key]
        columns = ", ".join(spec.column_names)
        query = f"SELECT {columns} FROM {spec.table} WHERE {where_clause} ORDER BY {order_by}"
        try:
            return [dict(row) for row in connection.execute(query, parameters).fetchall()]
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed reading {spec.filename}: {exc}") from exc

    @staticmethod
    def _verify_schema(connection: sqlite3.Connection, spec: TableSpec) -> None:
        try:
            actual_columns = connection.execute(f'PRAGMA table_info("{spec.table}")').fetchall()
            actual_shape = tuple((row["name"], (row["type"] or "").upper()) for row in actual_columns)
            actual_primary_key = tuple(
                row["name"]
                for row in sorted(
                    (row for row in actual_columns if row["pk"]),
                    key=lambda row: row["pk"],
                )
            )
            foreign_keys = connection.execute(f'PRAGMA foreign_key_list("{spec.table}")').fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed verifying {spec.filename}: {exc}") from exc

        expected_shape = tuple((name, declared_type) for name, declared_type in spec.columns)
        if actual_shape != expected_shape:
            raise DatabaseSchemaError(
                f"Schema mismatch in {spec.filename}: expected {expected_shape}, got {actual_shape}"
            )
        if actual_primary_key != spec.primary_key:
            raise DatabaseSchemaError(
                f"Primary key mismatch in {spec.filename}: "
                f"expected {spec.primary_key}, got {actual_primary_key}"
            )
        if foreign_keys:
            raise DatabaseSchemaError(f"Unexpected foreign keys declared in {spec.filename}")


def _normalize_ids(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({value.strip() for value in values if value and value.strip()}))


def _default_dataset_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "dataset"