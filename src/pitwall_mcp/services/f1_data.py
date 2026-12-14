"""Read-only queries behind the MCP tools.

Every public method opens one read-only transaction (``SET TRANSACTION READ ONLY`` plus a
statement timeout), so even a bug cannot change data, and works through pooled connections
(Neon's pooler does not accept startup options). The database role should be read-only too:
see ``sql/read_only_role.sql``.

Results are capped: ``list_sessions`` returns at most 50 sessions and ``gap_history`` at most
``max_laps`` laps per call; the other tools return at most one row per driver.
"""

from collections import defaultdict
from statistics import median
from typing import Any

from sqlalchemy import Connection, Engine, text

from pitwall_mcp.domain.errors import InvalidRequestError, NoDataError, NotFoundError
from pitwall_mcp.domain.models import (
    DriverComparison,
    DriverStints,
    DriverSummary,
    GapHistory,
    GapPoint,
    PitStopInfo,
    ResultRow,
    SafetyCarPeriod,
    SessionList,
    SessionResults,
    SessionSummary,
    StintInfo,
    StintList,
)

MAX_SESSIONS = 50
CLEAN_LAP_DEFINITION = (
    "A timed lap that is not lap 1, not a pit-in or pit-out lap, and not run under a safety car "
    "or virtual safety car."
)
LOADED_STATUSES = ("loaded", "partial")

Row = dict[str, Any]

SESSION_SQL = """
    SELECT s.session_key, m.year, m.meeting_name AS event, m.country_name AS country,
           m.circuit_short_name AS circuit, s.session_name, s.date_start, s.load_status
    FROM sessions s JOIN meetings m USING (meeting_key)
"""


class F1Data:
    """Query service over the Pit Wall database."""

    def __init__(self, engine: Engine, *, max_laps: int = 100, statement_timeout_ms: int = 5000) -> None:
        """Query through ``engine``; ``max_laps`` caps ``gap_history``."""
        self._engine = engine
        self._max_laps = max_laps
        self._timeout_ms = statement_timeout_ms

    # ------------------------------------------------------------------ helpers

    def _read_only(self) -> Any:  # noqa: ANN401 - a context manager yielding a Connection
        return _ReadOnly(self._engine, self._timeout_ms)

    @staticmethod
    def _rows(conn: Connection, sql: str, **params: Any) -> list[Row]:  # noqa: ANN401
        return [dict(row) for row in conn.execute(text(sql), params).mappings()]

    def _session(self, conn: Connection, session_key: int) -> SessionSummary:
        rows = self._rows(conn, SESSION_SQL + " WHERE s.session_key = :key", key=session_key)
        if not rows:
            raise NotFoundError(
                f"There is no session {session_key} in the database. Use list_sessions to find session keys."
            )
        session = SessionSummary(**rows[0])
        if session.load_status not in LOADED_STATUSES:
            raise NoDataError(
                f"Session {session_key} ({session.year} {session.event}, {session.session_name}) "
                f"has no data loaded yet (status: {session.load_status})."
            )
        return session

    def _drivers(self, conn: Connection, session_key: int) -> list[Row]:
        return self._rows(
            conn,
            "SELECT driver_number, name_acronym AS driver, full_name AS name, team_name AS team "
            "FROM session_drivers WHERE session_key = :key ORDER BY driver_number",
            key=session_key,
        )

    @staticmethod
    def _resolve(drivers: list[Row], wanted: str, session_key: int) -> Row:
        """Find a driver by number ("4") or three-letter code ("NOR"), case-insensitive."""
        needle = wanted.strip().upper()
        for driver in drivers:
            if needle == str(driver["driver_number"]) or needle == driver["driver"].upper():
                return driver
        options = ", ".join(f"{d['driver']} ({d['driver_number']})" for d in drivers)
        raise NotFoundError(
            f"No driver '{wanted}' in session {session_key}. Drivers in this session: {options}."
        )

    def _safety_car(self, conn: Connection, session_key: int) -> list[SafetyCarPeriod]:
        rows = self._rows(
            conn,
            "SELECT kind, start_lap, end_lap FROM safety_car_periods WHERE session_key = :key "
            "ORDER BY start_lap",
            key=session_key,
        )
        return [SafetyCarPeriod(**row) for row in rows]

    # ------------------------------------------------------------------ tools

    def list_sessions(
        self,
        year: int | None = None,
        event: str | None = None,
        session_name: str | None = None,
        limit: int = 20,
    ) -> SessionList:
        """Sessions matching the filters, newest first."""
        limit = max(1, min(limit, MAX_SESSIONS))
        where = []
        params: dict[str, Any] = {}
        if year is not None:
            where.append("m.year = :year")
            params["year"] = year
        if event:
            where.append(
                "(m.meeting_name ILIKE :event OR m.country_name ILIKE :event "
                "OR m.location ILIKE :event OR m.circuit_short_name ILIKE :event)"
            )
            params["event"] = f"%{event.strip()}%"
        if session_name:
            where.append("s.session_name ILIKE :session_name")
            params["session_name"] = session_name.strip()
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self._read_only() as conn:
            # The clause is built from fixed strings only; every value is a bound parameter.
            total = conn.execute(
                text("SELECT count(*) FROM sessions s JOIN meetings m USING (meeting_key)" + clause),  # noqa: S608
                params,
            ).scalar_one()
            rows = self._rows(
                conn, SESSION_SQL + clause + " ORDER BY s.date_start DESC LIMIT :limit", limit=limit, **params
            )
        return SessionList(
            sessions=[SessionSummary(**row) for row in rows],
            total_matching=int(total),
            truncated=int(total) > len(rows),
        )

    def get_results(self, session_key: int) -> SessionResults:
        """Classification with grid positions and safety car periods."""
        with self._read_only() as conn:
            session = self._session(conn, session_key)
            rows = self._rows(
                conn,
                """
                SELECT r.position, r.driver_number, d.name_acronym AS driver, d.full_name AS name,
                       d.team_name AS team, g.position AS grid_position, r.number_of_laps AS laps,
                       r.dnf, r.dns, r.dsq, r.gap_to_leader_s, r.laps_down, r.points
                FROM session_results r
                JOIN session_drivers d USING (session_key, driver_number)
                LEFT JOIN starting_grid g USING (session_key, driver_number)
                WHERE r.session_key = :key
                ORDER BY r.position NULLS LAST, r.number_of_laps DESC NULLS LAST, r.driver_number
                """,
                key=session_key,
            )
            safety_car = self._safety_car(conn, session_key)
        return SessionResults(
            session=session,
            results=[
                ResultRow(
                    position=row["position"],
                    driver_number=row["driver_number"],
                    driver=row["driver"],
                    name=row["name"],
                    team=row["team"],
                    grid_position=row["grid_position"],
                    laps=row["laps"],
                    status=_status(row),
                    gap_to_winner_s=_float(row["gap_to_leader_s"]) if _status(row) == "finished" else None,
                    points=_float(row["points"]),
                )
                for row in rows
            ],
            safety_car_periods=safety_car,
        )

    def get_stints(self, session_key: int, driver: str | None = None) -> StintList:
        """Tyre stints and pit stops, for one driver or all of them."""
        with self._read_only() as conn:
            session = self._session(conn, session_key)
            drivers = self._drivers(conn, session_key)
            if driver is not None:
                drivers = [self._resolve(drivers, driver, session_key)]
            numbers = [d["driver_number"] for d in drivers]
            stints = self._rows(
                conn,
                "SELECT * FROM stints WHERE session_key = :key AND driver_number = ANY(:numbers) "
                "ORDER BY driver_number, stint_number",
                key=session_key,
                numbers=numbers,
            )
            stops = self._rows(
                conn,
                "SELECT * FROM pit_stops WHERE session_key = :key AND driver_number = ANY(:numbers) "
                "ORDER BY driver_number, lap_number",
                key=session_key,
                numbers=numbers,
            )
        stints_by = _group(stints)
        stops_by = _group(stops)
        return StintList(
            session=session,
            drivers=[
                DriverStints(
                    **d,
                    stints=[_stint(s) for s in stints_by[d["driver_number"]]],
                    pit_stops=[
                        PitStopInfo(
                            lap=p["lap_number"],
                            stop_duration_s=_float(p["stop_duration"]),
                            lane_duration_s=_float(p["lane_duration"]),
                        )
                        for p in stops_by[d["driver_number"]]
                    ],
                )
                for d in drivers
            ],
        )

    def gap_history(
        self,
        session_key: int,
        driver: str,
        reference_driver: str | None = None,
        from_lap: int = 1,
        to_lap: int | None = None,
    ) -> GapHistory:
        """Lap-by-lap position and gaps, optionally relative to another driver."""
        if to_lap is not None and to_lap < from_lap:
            raise InvalidRequestError(f"to_lap ({to_lap}) is before from_lap ({from_lap}).")
        last_allowed = from_lap + self._max_laps - 1
        upper = min(to_lap, last_allowed) if to_lap is not None else last_allowed
        with self._read_only() as conn:
            session = self._session(conn, session_key)
            drivers = self._drivers(conn, session_key)
            target = self._resolve(drivers, driver, session_key)
            reference = self._resolve(drivers, reference_driver, session_key) if reference_driver else None
            laps = self._rows(
                conn,
                """
                SELECT l.driver_number, l.lap_number, l.position, l.gap_to_leader_s, l.laps_down,
                       l.interval_s, l.lap_duration, l.tyre_age, l.is_pit_in_lap, l.is_pit_out_lap,
                       st.compound
                FROM laps l
                LEFT JOIN stints st ON st.session_key = l.session_key
                     AND st.driver_number = l.driver_number AND st.stint_number = l.stint_number
                WHERE l.session_key = :key AND l.driver_number = ANY(:numbers)
                  AND l.lap_number BETWEEN :low AND :high + 1
                ORDER BY l.lap_number
                """,
                key=session_key,
                numbers=[target["driver_number"]] + ([reference["driver_number"]] if reference else []),
                low=from_lap,
                high=upper,
            )
            safety_car = self._safety_car(conn, session_key)
        mine = {lap["lap_number"]: lap for lap in laps if lap["driver_number"] == target["driver_number"]}
        theirs = (
            {lap["lap_number"]: lap for lap in laps if lap["driver_number"] == reference["driver_number"]}
            if reference
            else {}
        )
        # Cut only when the cap shortened the request and there really are more laps.
        truncated = (to_lap is None or to_lap > upper) and (upper + 1) in mine
        points = []
        for number in sorted(n for n in mine if n <= upper):
            lap = mine[number]
            ref = theirs.get(number)
            gap_to_reference = None
            if ref and lap["gap_to_leader_s"] is not None and ref["gap_to_leader_s"] is not None:
                gap_to_reference = round(float(lap["gap_to_leader_s"]) - float(ref["gap_to_leader_s"]), 3)
            points.append(
                GapPoint(
                    lap=number,
                    position=lap["position"],
                    gap_to_leader_s=_float(lap["gap_to_leader_s"]),
                    laps_down=lap["laps_down"],
                    interval_s=_float(lap["interval_s"]),
                    gap_to_reference_s=gap_to_reference,
                    lap_time_s=_float(lap["lap_duration"]),
                    compound=lap["compound"],
                    tyre_age=lap["tyre_age"],
                    pit_in=lap["is_pit_in_lap"],
                    pit_out=lap["is_pit_out_lap"],
                    safety_car=_safety_car_on(number, safety_car),
                )
            )
        if not points:
            raise NoDataError(
                f"No laps for {target['driver']} in session {session_key} between lap {from_lap} "
                f"and lap {upper}."
            )
        return GapHistory(
            session=session,
            driver=target["driver"],
            reference_driver=reference["driver"] if reference else None,
            laps=points,
            truncated=truncated,
        )

    def compare_drivers(self, session_key: int, drivers: list[str]) -> DriverComparison:
        """Pace, strategy and result of two to four drivers side by side."""
        if not 2 <= len(drivers) <= 4:
            raise InvalidRequestError(f"Give two to four drivers to compare (got {len(drivers)}).")
        with self._read_only() as conn:
            session = self._session(conn, session_key)
            available = self._drivers(conn, session_key)
            chosen = [self._resolve(available, wanted, session_key) for wanted in drivers]
            numbers = [d["driver_number"] for d in chosen]
            if len(set(numbers)) != len(numbers):
                raise InvalidRequestError("The same driver was given twice; give different drivers.")
            laps = self._rows(
                conn,
                "SELECT driver_number, lap_number, lap_duration, is_pit_in_lap, is_pit_out_lap "
                "FROM laps WHERE session_key = :key AND driver_number = ANY(:numbers)",
                key=session_key,
                numbers=numbers,
            )
            stints = self._rows(
                conn,
                "SELECT * FROM stints WHERE session_key = :key AND driver_number = ANY(:numbers) "
                "ORDER BY driver_number, stint_number",
                key=session_key,
                numbers=numbers,
            )
            stops = self._rows(
                conn,
                "SELECT driver_number, lane_duration FROM pit_stops "
                "WHERE session_key = :key AND driver_number = ANY(:numbers)",
                key=session_key,
                numbers=numbers,
            )
            results = {
                row["driver_number"]: row
                for row in self._rows(
                    conn,
                    "SELECT r.*, g.position AS grid_position FROM session_results r "
                    "LEFT JOIN starting_grid g USING (session_key, driver_number) "
                    "WHERE r.session_key = :key AND r.driver_number = ANY(:numbers)",
                    key=session_key,
                    numbers=numbers,
                )
            }
            safety_car = self._safety_car(conn, session_key)
        laps_by, stints_by, stops_by = _group(laps), _group(stints), _group(stops)
        summaries = []
        for driver in chosen:
            number = driver["driver_number"]
            timed = [lap for lap in laps_by[number] if lap["lap_duration"] is not None]
            best = min(timed, key=lambda lap: lap["lap_duration"], default=None)
            clean = [
                float(lap["lap_duration"])
                for lap in timed
                if lap["lap_number"] > 1
                and not lap["is_pit_in_lap"]
                and not lap["is_pit_out_lap"]
                and _safety_car_on(lap["lap_number"], safety_car) is None
            ]
            lanes = [float(s["lane_duration"]) for s in stops_by[number] if s["lane_duration"] is not None]
            result = results.get(number, {})
            summaries.append(
                DriverSummary(
                    **driver,
                    grid_position=result.get("grid_position"),
                    finish_position=result.get("position"),
                    status=_status(result) if result else "unknown",
                    laps=len(laps_by[number]),
                    best_lap_s=_float(best["lap_duration"]) if best else None,
                    best_lap_number=best["lap_number"] if best else None,
                    median_clean_lap_s=round(median(clean), 3) if clean else None,
                    clean_laps=len(clean),
                    pit_stops=len(stops_by[number]),
                    total_pit_lane_s=round(sum(lanes), 3) if lanes else None,
                    strategy=", ".join(
                        f"{s['compound'] or 'UNKNOWN'} {s['lap_start']}-{s['lap_end']}"
                        for s in stints_by[number]
                    )
                    or "no stint data",
                )
            )
        return DriverComparison(session=session, drivers=summaries, clean_lap_definition=CLEAN_LAP_DEFINITION)


class _ReadOnly:
    """One read-only transaction with a statement timeout."""

    def __init__(self, engine: Engine, timeout_ms: int) -> None:
        self._engine = engine
        self._timeout_ms = timeout_ms

    def __enter__(self) -> Connection:
        self._connection = self._engine.connect()
        self._transaction = self._connection.begin()
        self._connection.execute(text("SET TRANSACTION READ ONLY"))
        self._connection.execute(text(f"SET LOCAL statement_timeout = {int(self._timeout_ms)}"))
        return self._connection

    def __exit__(self, *exc: object) -> None:
        try:
            self._transaction.rollback()  # read-only: nothing to commit
        finally:
            self._connection.close()


def _group(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = defaultdict(list)
    for row in rows:
        grouped[row["driver_number"]].append(row)
    return grouped


def _float(value: Any) -> float | None:  # noqa: ANN401 - Decimal, float or None from the database
    return None if value is None else float(value)


def _status(row: Row) -> str:
    if row.get("dsq"):
        return "DSQ"
    if row.get("dns"):
        return "DNS"
    if row.get("dnf"):
        return "DNF"
    laps_down = row.get("laps_down") or 0
    if laps_down:
        return f"+{laps_down} lap" + ("s" if laps_down > 1 else "")
    return "finished"


def _stint(row: Row) -> StintInfo:
    laps = row["lap_end"] - row["lap_start"] + 1
    age = row["tyre_age_at_start"]
    return StintInfo(
        stint_number=row["stint_number"],
        compound=row["compound"],
        lap_start=row["lap_start"],
        lap_end=row["lap_end"],
        laps=laps,
        tyre_age_at_start=age,
        tyre_age_at_end=age + laps - 1 if age is not None else None,
    )


def _safety_car_on(lap: int, periods: list[SafetyCarPeriod]) -> str | None:
    for period in periods:
        end = period.end_lap if period.end_lap is not None else 10_000
        if period.start_lap <= lap <= end:
            return period.kind
    return None
