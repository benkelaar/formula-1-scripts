"""Jolpica HTTP acquisition with pagination, pacing, and retries."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, TypeVar

import httpx

from . import __version__
from .config import AcquisitionSettings
from .source_models import SourceValidationError, assemble_pages, mrdata_object, pagination, parse_page


class AcquisitionError(RuntimeError):
    """Raised when Jolpica data cannot be acquired."""


@dataclass(frozen=True)
class FetchedSeason:
    season: int
    payload: dict[str, Any]


@dataclass(frozen=True)
class FetchedDrivers:
    season: int
    drivers: list[dict[str, Any]]


Page = TypeVar("Page")


def _response_table(payload: Any, key: str) -> dict[str, Any]:
    table = mrdata_object(payload).get(key)
    if not isinstance(table, dict):
        raise SourceValidationError(f"response must contain a {key} object")
    return table


def _records(container: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = container.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise SourceValidationError(f"{key} must be a list of objects")
    return rows


class JolpicaClient:
    """Synchronous client for Jolpica standings and driver-record sources."""

    def __init__(
        self,
        settings: AcquisitionSettings,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        random_value: Callable[[], float] = random.random,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.settings = settings
        self._sleep = sleep
        self._monotonic = monotonic
        self._random_value = random_value
        self._now = now
        self._last_request_at: float | None = None
        self._owns_client = client is None
        timeout = httpx.Timeout(settings.timeout_seconds)
        self._client = client or httpx.Client(
            timeout=timeout,
        )
        self._client.headers["User-Agent"] = (
            f"f1-alltime/{__version__} httpx/{httpx.__version__}"
        )

    def __enter__(self) -> JolpicaClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch_season(self, season: int) -> FetchedSeason:
        """Fetch and assemble every standings page for one season."""

        self._validate_season(season)
        pages = self._fetch_pages(
            f"{season}/driverstandings",
            lambda payload: parse_page(payload, season),
            lambda page: len(page.standings),
        )
        return FetchedSeason(season=season, payload=assemble_pages(pages, season))

    def fetch_race_results(self, season: int) -> list[dict[str, Any]]:
        """Fetch Grand Prix results, keeping status, grid, and classification as reported."""

        return self._fetch_races(season, "results", "Results")

    def fetch_qualifying_results(self, season: int) -> list[dict[str, Any]]:
        """Fetch Grand Prix qualifying results; empty means no source rows, not zero poles."""

        return self._fetch_races(season, "qualifying", "QualifyingResults")

    def fetch_current_drivers(self) -> FetchedDrivers:
        """Fetch drivers returned by Jolpica for its current season."""

        def parse(payload: Any) -> FetchedDrivers:
            table = _response_table(payload, "DriverTable")
            try:
                season = int(table["season"])
                self._validate_season(season)
            except (KeyError, ValueError, TypeError) as error:
                raise SourceValidationError("DriverTable must identify a valid season") from error
            return FetchedDrivers(season, _records(table, "Drivers"))

        pages = self._fetch_pages("current/drivers", parse, lambda page: len(page.drivers))
        season = pages[0].season
        if any(page.season != season for page in pages):
            raise SourceValidationError("current season changed between responses")
        return FetchedDrivers(season, [driver for page in pages for driver in page.drivers])

    def _fetch_races(
        self, season: int, endpoint: str, results_key: str
    ) -> list[dict[str, Any]]:
        self._validate_season(season)

        def parse(payload: Any) -> list[dict[str, Any]]:
            table = _response_table(payload, "RaceTable")
            if str(table.get("season")) != str(season):
                raise SourceValidationError(
                    f"requested season {season}, received {table.get('season')!r}"
                )
            return _records(table, "Races")

        pages = self._fetch_pages(
            f"{season}/{endpoint}",
            parse,
            lambda races: sum(len(_records(race, results_key)) for race in races),
        )
        by_round: dict[int, dict[str, Any]] = {}
        for page in pages:
            for race in page:
                try:
                    round_number = int(race["round"])
                    if round_number < 1:
                        raise ValueError
                except (KeyError, TypeError, ValueError) as error:
                    raise SourceValidationError("race must identify a valid round") from error
                if str(race.get("season")) != str(season):
                    raise SourceValidationError("race season does not match the requested season")
                metadata = {key: value for key, value in race.items() if key != results_key}
                combined = by_round.setdefault(round_number, {**metadata, results_key: []})
                if any(combined.get(key) != value for key, value in metadata.items()):
                    raise SourceValidationError(f"race metadata changed for round {round_number}")
                combined[results_key].extend(race[results_key])
        return list(by_round.values())

    @staticmethod
    def _validate_season(season: int) -> None:
        if season < 1950:
            raise ValueError("Formula 1 seasons start in 1950")

    def _fetch_pages(
        self, endpoint: str, parse: Callable[[Any], Page], row_count: Callable[[Page], int]
    ) -> list[Page]:
        pages: list[Page] = []
        offset = 0
        expected_total: int | None = None
        while True:
            response = self._request(endpoint, offset)
            try:
                payload = response.json()
            except ValueError as error:
                raise AcquisitionError(
                    f"invalid JSON returned by {response.request.url}"
                ) from error
            total, received_offset = pagination(payload)
            if received_offset != offset:
                raise AcquisitionError(
                    f"requested offset {offset}, received offset {received_offset}"
                )
            if expected_total is not None and total != expected_total:
                raise SourceValidationError("pagination total changed between responses")
            expected_total = total
            page = parse(payload)
            pages.append(page)
            count = row_count(page)
            if offset + count == total:
                return pages
            if offset + count > total:
                raise SourceValidationError("response contains more rows than advertised")
            if not count:
                raise AcquisitionError("pagination returned an empty page before completion")
            offset += count

    def _request(self, endpoint: str, offset: int) -> httpx.Response:
        url = f"{self.settings.base_url.rstrip('/')}/{endpoint}/"
        params = {"limit": self.settings.page_size, "offset": offset}
        last_error: Exception | None = None
        for attempt in range(1, self.settings.max_attempts + 1):
            self._pace()
            try:
                response = self._client.get(url, params=params)
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                last_error = error
                if attempt == self.settings.max_attempts:
                    break
                self._sleep(self._backoff(attempt))
                continue

            if response.status_code < 400:
                return response
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == self.settings.max_attempts:
                    last_error = AcquisitionError(self._http_error(response))
                    break
                self._sleep(self._retry_delay(response, attempt))
                continue
            raise AcquisitionError(self._http_error(response))

        reason = str(last_error) if last_error else "unknown failure"
        raise AcquisitionError(
            f"request failed after {self.settings.max_attempts} attempts: {url}: {reason}"
        ) from last_error

    def _pace(self) -> None:
        now = self._monotonic()
        if self._last_request_at is not None:
            remaining = self.settings.request_interval_seconds - (now - self._last_request_at)
            if remaining > 0:
                self._sleep(remaining)
                now = self._monotonic()
        self._last_request_at = now

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                try:
                    retry_time = parsedate_to_datetime(retry_after)
                    return max(0.0, (retry_time - self._now()).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    pass
        return self._backoff(attempt)

    def _backoff(self, attempt: int) -> float:
        base = self.settings.backoff_base_seconds * (2 ** (attempt - 1))
        jittered = base * (0.5 + self._random_value() * 0.5)
        return min(self.settings.backoff_max_seconds, jittered)

    @staticmethod
    def _http_error(response: httpx.Response) -> str:
        reason = response.reason_phrase or "HTTP error"
        return f"{response.status_code} {reason} from {response.request.url}"

