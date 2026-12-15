from __future__ import annotations

import httpx
import pytest

from f1_alltime.acquisition import AcquisitionError, JolpicaClient
from f1_alltime.source_models import SourceValidationError


def payload(table_key, table, *, offset=0, total):
    return {"MRData": {"offset": str(offset), "total": str(total), table_key: table}}


def race(round_number, key, *results, season=2025):
    return {"season": str(season), "round": str(round_number), key: list(results)}


@pytest.mark.parametrize(
    ("endpoint", "key", "method"),
    [
        ("results", "Results", "fetch_race_results"),
        ("qualifying", "QualifyingResults", "fetch_qualifying_results"),
    ],
)
def test_paginates_rows_through_a_split_grand_prix(
    settings, client_factory, endpoint, key, method
):
    winner = {"Driver": {"driverId": "one"}, "position": "1"}
    retired = {"Driver": {"driverId": "two"}, "position": "3"}
    lapped = {"Driver": {"driverId": "three"}, "position": "2"}
    if key == "Results":
        winner.update(grid="2", positionText="1", status="Finished")
        retired.update(grid="3", positionText="R", status="Engine")
        lapped.update(grid="1", positionText="2", status="+1 Lap")

    offsets = []
    race_pages = {
        0: [race(1, key, winner), race(2, key, winner)],
        2: [race(2, key, retired, lapped)],
    }

    def handler(request):
        assert request.url.path == f"/ergast/f1/2025/{endpoint}/"
        assert request.url.params["limit"] == "2"
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        table = {"season": "2025", "Races": race_pages[offset]}
        return httpx.Response(200, json=payload("RaceTable", table, offset=offset, total=4))

    with JolpicaClient(settings, client=client_factory(handler)) as client:
        assert getattr(client, method)(2025) == [
            race(1, key, winner),
            race(2, key, winner, retired, lapped),
        ]
    assert offsets == [0, 2]


def test_empty_historical_qualifying(settings, client_factory):
    def handler(request):
        assert request.url.path == "/ergast/f1/1950/qualifying/"
        return httpx.Response(
            200, json=payload("RaceTable", {"season": "1950", "Races": []}, total=0)
        )

    with JolpicaClient(settings, client=client_factory(handler)) as client:
        assert client.fetch_qualifying_results(1950) == []


def test_current_drivers_returns_source_season_and_all_pages(settings, client_factory):
    drivers = [{"driverId": driver_id} for driver_id in ("one", "two", "three")]

    def handler(request):
        assert request.url.path == "/ergast/f1/current/drivers/"
        offset = int(request.url.params["offset"])
        table = {"season": "2026", "Drivers": drivers[offset : offset + 2]}
        return httpx.Response(200, json=payload("DriverTable", table, offset=offset, total=3))

    with JolpicaClient(settings, client=client_factory(handler)) as client:
        result = client.fetch_current_drivers()
    assert result.season == 2026
    assert result.drivers == drivers


def test_rejects_empty_page_before_total_is_reached(settings, client_factory):
    def handler(request):
        return httpx.Response(
            200, json=payload("RaceTable", {"season": "2025", "Races": []}, total=5)
        )

    with JolpicaClient(settings, client=client_factory(handler)) as client:
        with pytest.raises(AcquisitionError, match="empty page"):
            client.fetch_race_results(2025)


def test_rejects_results_for_wrong_season(settings, client_factory):
    def handler(request):
        return httpx.Response(
            200, json=payload("RaceTable", {"season": "2024", "Races": []}, total=0)
        )

    with JolpicaClient(settings, client=client_factory(handler)) as client:
        with pytest.raises(SourceValidationError, match="requested season 2025"):
            client.fetch_race_results(2025)
