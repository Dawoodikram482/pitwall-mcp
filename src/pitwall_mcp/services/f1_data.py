"""Read-only queries behind the MCP tools.

Every public method opens one read-only transaction (``SET TRANSACTION READ ONLY`` plus a
statement timeout), so even a bug cannot change data, and works through pooled connections
(Neon's pooler does not accept startup options). The database role should be read-only too:
see ``sql/read_only_role.sql``.

Results are capped: ``list_sessions`` returns at most 50 sessions and ``gap_history`` at most
``max_laps`` laps per call; the other tools return at most one row per driver.
"""

import re
from collections import defaultdict
from collections.abc import Callable
from statistics import median
from typing import Any

from sqlalchemy import Connection, Engine, text

from pitwall_mcp.domain.errors import InvalidRequestError, NoDataError, NotFoundError
from pitwall_mcp.domain.models import (
    CalendarEntry,
    CircuitInfo,
    CircuitRace,
    CircuitRef,
    Coverage,
    DriverComparison,
    DriverStints,
    DriverSummary,
    FastestLap,
    GapHistory,
    GapPoint,
    PitStopInfo,
    ResultRow,
    SafetyCarPeriod,
    Season,
    SeasonCount,
    SessionBrief,
    SessionList,
    SessionRef,
    SessionResults,
    SessionSummary,
    StintInfo,
    StintList,
    VersusFirst,
    WeatherSummary,
)
from pitwall_mcp.domain.slugs import slugify
from pitwall_mcp.strategy.data import Finisher, Lap, Neutralisation, RaceData, Stint

MAX_SESSIONS = 50
PIT_LANE_OUTLIER_S = 60
"""Pit lane times above this are penalties or red-flag stops, not strategy stops."""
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

CIRCUITS_SQL = """
    SELECT DISTINCT ON (circuit_key)
           circuit_key, circuit_short_name AS name, country_name AS country, location
    FROM meetings WHERE circuit_key IS NOT NULL AND circuit_short_name IS NOT NULL
    ORDER BY circuit_key, date_start DESC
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
        first = summaries[0]
        compared = [first, *(s.model_copy(update={"versus_first": versus(s, first)}) for s in summaries[1:])]
        return DriverComparison(
            session=session,
            reference_driver=first.driver,
            drivers=compared,
            clean_lap_definition=CLEAN_LAP_DEFINITION,
        )

    # ------------------------------------------------------------------ resources

    def coverage(self) -> Coverage:
        """Per season: race weekends and sessions by load status; the newest race with data."""
        with self._read_only() as conn:
            rows = self._rows(
                conn,
                """
                SELECT m.year,
                       count(DISTINCT m.meeting_key) FILTER (WHERE s.session_name = 'Race') AS race_weekends,
                       count(s.session_key) AS sessions,
                       count(*) FILTER (WHERE s.load_status = 'loaded') AS loaded,
                       count(*) FILTER (WHERE s.load_status = 'partial') AS partial,
                       count(*) FILTER (WHERE s.load_status = 'pending') AS pending,
                       count(*) FILTER (WHERE s.load_status = 'failed') AS failed
                FROM meetings m LEFT JOIN sessions s USING (meeting_key)
                GROUP BY m.year ORDER BY m.year
                """,
            )
            latest = self._rows(
                conn,
                SESSION_SQL + " WHERE s.session_name = 'Race' AND s.load_status IN ('loaded', 'partial') "
                "ORDER BY s.date_start DESC LIMIT 1",
            )
        return Coverage(
            seasons=[SeasonCount(**row) for row in rows],
            latest_race=SessionSummary(**latest[0]) if latest else None,
        )

    def season(self, year: int) -> Season:
        """A season's calendar: weekends, their sessions and race winners."""
        with self._read_only() as conn:
            rows = self._rows(
                conn,
                """
                SELECT m.meeting_key, m.meeting_name AS event, m.country_name AS country,
                       m.circuit_short_name AS circuit, m.date_start,
                       s.session_key, s.session_name, s.load_status
                FROM meetings m LEFT JOIN sessions s USING (meeting_key)
                WHERE m.year = :year ORDER BY m.date_start, s.date_start
                """,
                year=year,
            )
            if not rows:
                years = [
                    str(r["year"]) for r in self._rows(conn, "SELECT DISTINCT year FROM meetings ORDER BY 1")
                ]
                raise NotFoundError(
                    f"There is no {year} season in the database. Seasons: {', '.join(years) or 'none yet'}."
                )
            winners = {
                row["session_key"]: row
                for row in self._rows(
                    conn,
                    """
                    SELECT r.session_key, d.name_acronym AS driver, d.full_name AS name
                    FROM session_results r
                    JOIN session_drivers d USING (session_key, driver_number)
                    JOIN sessions s USING (session_key) JOIN meetings m USING (meeting_key)
                    WHERE m.year = :year AND s.session_name = 'Race' AND r.position = 1
                    """,
                    year=year,
                )
            }
        weekends: dict[int, list[Row]] = defaultdict(list)
        for row in rows:
            weekends[row["meeting_key"]].append(row)
        events = []
        round_number = 0
        for sessions in weekends.values():
            first = sessions[0]
            refs = [
                SessionRef(
                    session_key=s["session_key"], session_name=s["session_name"], load_status=s["load_status"]
                )
                for s in sessions
                if s["session_key"] is not None
            ]
            race = next((r for r in refs if r.session_name == "Race"), None)
            if race:
                round_number += 1
            winner = winners.get(race.session_key) if race else None
            events.append(
                CalendarEntry(
                    round=round_number if race else None,
                    event=first["event"],
                    country=first["country"],
                    circuit=first["circuit"],
                    circuit_slug=slugify(first["circuit"]) if first["circuit"] else None,
                    date_start=first["date_start"],
                    sessions=refs,
                    race_session_key=race.session_key if race else None,
                    winner=winner["driver"] if winner else None,
                    winner_name=winner["name"] if winner else None,
                )
            )
        return Season(year=year, events=events)

    def circuits(self) -> list[CircuitRef]:
        """Every circuit in the database, by its latest name."""
        with self._read_only() as conn:
            rows = self._rows(conn, CIRCUITS_SQL)
        return sorted((_circuit_ref(row) for row in rows), key=lambda c: c.slug)

    def circuit(self, name: str) -> CircuitInfo:
        """A circuit by slug or name (also location or country), with every race held there."""
        with self._read_only() as conn:
            rows = self._rows(conn, CIRCUITS_SQL)
            refs = {row["circuit_key"]: _circuit_ref(row) for row in rows}
            key = _match_circuit(name, refs)
            races = self._rows(
                conn,
                """
                SELECT s.session_key, m.year, m.meeting_name AS event, s.load_status,
                       (SELECT d.name_acronym FROM session_results r
                        JOIN session_drivers d USING (session_key, driver_number)
                        WHERE r.session_key = s.session_key AND r.position = 1) AS winner,
                       (SELECT max(r.number_of_laps) FROM session_results r
                        WHERE r.session_key = s.session_key) AS laps,
                       (SELECT count(*) FROM safety_car_periods p
                        WHERE p.session_key = s.session_key AND p.kind = 'SC') AS safety_cars,
                       (SELECT count(*) FROM safety_car_periods p
                        WHERE p.session_key = s.session_key AND p.kind = 'VSC') AS virtual_safety_cars,
                       (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p.lane_duration)
                        FROM pit_stops p
                        WHERE p.session_key = s.session_key AND p.lane_duration < :outlier)
                           AS median_pit_lane_s
                FROM sessions s JOIN meetings m USING (meeting_key)
                WHERE m.circuit_key = :key AND s.session_name = 'Race'
                ORDER BY s.date_start
                """,
                key=key,
                outlier=PIT_LANE_OUTLIER_S,
            )
            overall = conn.execute(
                text(
                    """
                    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p.lane_duration)
                    FROM pit_stops p JOIN sessions s USING (session_key) JOIN meetings m USING (meeting_key)
                    WHERE m.circuit_key = :key AND s.session_name = 'Race' AND p.lane_duration < :outlier
                    """
                ),
                {"key": key, "outlier": PIT_LANE_OUTLIER_S},
            ).scalar_one()
        circuit_races = [
            CircuitRace(
                year=row["year"],
                event=row["event"],
                session_key=row["session_key"],
                load_status=row["load_status"],
                winner=row["winner"],
                laps=row["laps"],
                safety_cars=row["safety_cars"],
                virtual_safety_cars=row["virtual_safety_cars"],
                median_pit_lane_s=_round(row["median_pit_lane_s"]),
            )
            for row in races
        ]
        return CircuitInfo(
            circuit=refs[key],
            races=circuit_races,
            median_pit_lane_s=_round(overall),
            races_with_neutralisation=sum(1 for r in circuit_races if r.safety_cars or r.virtual_safety_cars),
        )

    def session_brief(self, session_key: int) -> SessionBrief:
        """Results, strategies, fastest lap and weather of one session."""
        results = self.get_results(session_key)
        stints = self.get_stints(session_key)
        with self._read_only() as conn:
            fastest = self._rows(
                conn,
                """
                SELECT d.name_acronym AS driver, l.lap_number AS lap, l.lap_duration AS lap_time_s
                FROM laps l JOIN session_drivers d USING (session_key, driver_number)
                WHERE l.session_key = :key AND l.lap_duration IS NOT NULL
                ORDER BY l.lap_duration, l.lap_number LIMIT 1
                """,
                key=session_key,
            )
            weather = self._rows(
                conn,
                """
                -- A reading of exactly 0 degrees is a sensor gap, not the weather.
                SELECT count(*) AS readings,
                       min(NULLIF(air_temperature, 0)) AS air_min_c, max(air_temperature) AS air_max_c,
                       min(NULLIF(track_temperature, 0)) AS track_min_c,
                       max(track_temperature) AS track_max_c,
                       bool_or(rainfall) AS rain
                FROM weather WHERE session_key = :key
                """,
                key=session_key,
            )[0]
        return SessionBrief(
            results=results,
            stints=stints,
            fastest_lap=FastestLap(
                driver=fastest[0]["driver"], lap=fastest[0]["lap"], lap_time_s=float(fastest[0]["lap_time_s"])
            )
            if fastest
            else None,
            weather=WeatherSummary(
                air_min_c=_float(weather["air_min_c"]),
                air_max_c=_float(weather["air_max_c"]),
                track_min_c=_float(weather["track_min_c"]),
                track_max_c=_float(weather["track_max_c"]),
                rain=weather["rain"],
            )
            if weather["readings"]
            else None,
        )

    def find_race(self, race: str) -> int:
        """The session key of a race given as a key ("11388") or a name and year ("Singapore 2026")."""
        text_ = race.strip()
        if text_.isdigit():
            return int(text_)
        words = text_.split()
        year = int(words[-1]) if words and re.fullmatch(r"(19|20)\d\d", words[-1]) else None
        event = " ".join(words[:-1] if year else words)
        found = self.list_sessions(year=year, event=event or None, session_name="Race", limit=MAX_SESSIONS)
        candidates = found.sessions
        if not candidates and event:  # "Sao Paulo" for "São Paulo": compare without accents
            wanted = slugify(event)
            candidates = [
                s
                for s in self.races()
                if (year is None or s.year == year)
                and any(wanted in slugify(field or "") for field in (s.event, s.country, s.circuit))
            ]
        loaded = [s for s in candidates if s.load_status in LOADED_STATUSES] or candidates
        # "United States 2026" is a race name and a country: prefer the race whose name matches.
        named = [s for s in loaded if event and event.lower() in s.event.lower()]
        loaded = named or loaded
        if not loaded:
            raise NotFoundError(
                f"No race matches '{race}'. Give a session key or a name and year, e.g. 'Singapore 2026'."
            )
        return loaded[0].session_key

    # ------------------------------------------------------------------ strategy model

    def session(self, session_key: int) -> SessionSummary:
        """One session's summary; NotFoundError when it does not exist."""
        with self._read_only() as conn:
            return self._session(conn, session_key)

    def race_data(self, session_key: int) -> RaceData:
        """Everything the strategy model needs about one race or sprint, in one read."""
        with self._read_only() as conn:
            session = self._session(conn, session_key)
            if session.session_name not in ("Race", "Sprint"):
                raise InvalidRequestError(
                    f"Session {session_key} is {session.session_name}; the strategy model needs a "
                    "Race or Sprint session."
                )
            if session.load_status not in LOADED_STATUSES:
                raise NoDataError(
                    f"Session {session_key} has no data loaded yet (status: {session.load_status})."
                )
            meta = self._rows(
                conn,
                "SELECT m.circuit_key FROM sessions s JOIN meetings m USING (meeting_key) "
                "WHERE s.session_key = :key",
                key=session_key,
            )[0]
            laps = self._rows(
                conn,
                """
                SELECT l.driver_number, l.lap_number, l.lap_duration, l.tyre_age, l.stint_number,
                       l.is_pit_in_lap, l.is_pit_out_lap, s.compound,
                       CASE WHEN coalesce(l.laps_down, 0) = 0 THEN l.gap_to_leader_s END AS gap
                FROM laps l
                LEFT JOIN stints s ON s.session_key = l.session_key
                     AND s.driver_number = l.driver_number
                     AND l.lap_number BETWEEN s.lap_start AND s.lap_end
                WHERE l.session_key = :key
                ORDER BY l.driver_number, l.lap_number
                """,
                key=session_key,
            )
            stints = self._rows(
                conn,
                "SELECT driver_number, stint_number, compound, lap_start, lap_end, tyre_age_at_start "
                "FROM stints WHERE session_key = :key ORDER BY driver_number, stint_number",
                key=session_key,
            )
            results = self._rows(
                conn,
                """
                SELECT r.driver_number, d.name_acronym AS driver, r.position, g.position AS grid,
                       r.number_of_laps AS laps, r.dnf, r.dns, r.dsq, r.gap_to_leader_s, r.laps_down
                FROM session_results r
                JOIN session_drivers d USING (session_key, driver_number)
                LEFT JOIN starting_grid g USING (session_key, driver_number)
                WHERE r.session_key = :key
                """,
                key=session_key,
            )
            periods = self._safety_car(conn, session_key)
        if not laps:
            raise NoDataError(f"Session {session_key} has no laps loaded.")
        total_laps = max(
            (row["laps"] for row in results if row["laps"] and row["position"] == 1),
            default=max(row["lap_number"] for row in laps),
        )
        return RaceData(
            session_key=session_key,
            year=session.year,
            event=session.event,
            circuit=session.circuit,
            circuit_key=meta["circuit_key"],
            total_laps=total_laps,
            laps=tuple(
                Lap(
                    driver=row["driver_number"],
                    lap=row["lap_number"],
                    time_s=_float(row["lap_duration"]),
                    compound=row["compound"],
                    tyre_age=row["tyre_age"],
                    stint=row["stint_number"],
                    pit_in=row["is_pit_in_lap"],
                    pit_out=row["is_pit_out_lap"],
                    gap_to_leader_s=_float(row["gap"]),
                )
                for row in laps
            ),
            stints=tuple(
                Stint(
                    driver=row["driver_number"],
                    number=row["stint_number"],
                    compound=row["compound"],
                    lap_start=row["lap_start"],
                    lap_end=row["lap_end"],
                    tyre_age_at_start=row["tyre_age_at_start"],
                )
                for row in stints
            ),
            neutralisations=tuple(
                Neutralisation(kind=p.kind, start_lap=p.start_lap, end_lap=p.end_lap) for p in periods
            ),
            finishers=tuple(
                Finisher(
                    driver=row["driver_number"],
                    code=row["driver"],
                    position=row["position"],
                    grid=row["grid"],
                    laps=row["laps"],
                    status=_status(row),
                )
                for row in results
            ),
        )

    def races_at_circuit(self, circuit_key: int) -> list[SessionSummary]:
        """Loaded races held at a circuit, oldest first."""
        with self._read_only() as conn:
            rows = self._rows(
                conn,
                SESSION_SQL + " WHERE s.session_name = 'Race' AND s.load_status IN ('loaded', 'partial') "
                "AND m.circuit_key = :key ORDER BY s.date_start",
                key=circuit_key,
            )
        return [SessionSummary(**row) for row in rows]

    # ------------------------------------------------------------------ argument completion

    def years(self) -> list[int]:
        """Seasons in the database, newest first."""
        with self._read_only() as conn:
            return [r["year"] for r in self._rows(conn, "SELECT DISTINCT year FROM meetings ORDER BY 1 DESC")]

    def races(self) -> list[SessionSummary]:
        """Races with data, newest first."""
        with self._read_only() as conn:
            rows = self._rows(
                conn,
                SESSION_SQL + " WHERE s.session_name = 'Race' AND s.load_status IN ('loaded', 'partial') "
                "ORDER BY s.date_start DESC",
            )
        return [SessionSummary(**row) for row in rows]

    def driver_code(self, session_key: int, wanted: str) -> str:
        """The code of a driver given by number or code; the error lists the session's drivers."""
        with self._read_only() as conn:
            self._session(conn, session_key)
            return str(self._resolve(self._drivers(conn, session_key), wanted, session_key)["driver"])

    def driver_codes(self, session_key: int) -> list[str]:
        """Three-letter codes of the drivers in a session."""
        with self._read_only() as conn:
            return [row["driver"] for row in self._drivers(conn, session_key)]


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


def _round(value: Any, digits: int = 3) -> float | None:  # noqa: ANN401 - Decimal, float or None
    return None if value is None else round(float(value), digits)


def _circuit_ref(row: Row) -> CircuitRef:
    return CircuitRef(
        slug=slugify(row["name"]), name=row["name"], country=row["country"], location=row["location"]
    )


def _match_circuit(wanted: str, refs: dict[int, CircuitRef]) -> int:
    """Best match first: exact slug, then a name starting with the text, then any field containing it.

    So "spa" finds Spa-Francorchamps rather than every circuit in Spain.
    """
    slug = slugify(wanted)
    tiers: list[Callable[[CircuitRef], bool]] = [
        lambda ref: ref.slug == slug,
        lambda ref: ref.slug.startswith(slug),
        lambda ref: any(slug in slugify(field or "") for field in (ref.name, ref.location, ref.country)),
    ]
    for matches in tiers:
        found = [key for key, ref in refs.items() if slug and matches(ref)]
        if len(found) == 1:
            return found[0]
        if found:
            options = ", ".join(sorted(f"{refs[k].slug} ({refs[k].location})" for k in found))
            raise InvalidRequestError(f"'{wanted}' matches several circuits: {options}. Pick one.")
    options = ", ".join(sorted(ref.slug for ref in refs.values()))
    raise NotFoundError(f"No circuit '{wanted}' in the database. Circuits: {options}.")


def versus(driver: DriverSummary, reference: DriverSummary) -> VersusFirst:
    """``driver`` minus ``reference`` for each comparable figure; None where either is missing.

    Computed here so a model quoting the comparison never subtracts itself (the strategist's
    grounding check rejects numbers it calculated).
    """

    def gap(a: float | None, b: float | None) -> float | None:
        return round(a - b, 3) if a is not None and b is not None else None

    def places(a: int | None, b: int | None) -> int | None:
        return a - b if a is not None and b is not None else None

    return VersusFirst(
        driver=reference.driver,
        median_clean_lap_delta_s=gap(driver.median_clean_lap_s, reference.median_clean_lap_s),
        best_lap_delta_s=gap(driver.best_lap_s, reference.best_lap_s),
        total_pit_lane_delta_s=gap(driver.total_pit_lane_s, reference.total_pit_lane_s),
        finish_position_delta=places(driver.finish_position, reference.finish_position),
        grid_position_delta=places(driver.grid_position, reference.grid_position),
    )
