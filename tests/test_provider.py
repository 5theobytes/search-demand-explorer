"""Exercise the HTTP adapters with local responses and validate provider contracts."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app


def envelope(**changes):
    return {"status_code": 20000, "cost": 0.01, "tasks": [task()], **changes}


def task(**changes):
    return {"status_code": 20000, "cost": 0.01, "result": None, **changes}


def result(record):
    return envelope(tasks=[task(result=[record])])


def item(record):
    return result({"items": [record]})


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("invalid_json", [False, True])
def test_http_adapter(method, invalid_json):
    data = envelope()
    reply = MagicMock()
    reply.json = AsyncMock(return_value=data, side_effect=ValueError if invalid_json else None)
    with patch.object(app.aiohttp, "ClientSession") as session:
        session.return_value.__aenter__.return_value = MagicMock()
        send = getattr(session.return_value.__aenter__.return_value, method)
        send.return_value.__aenter__.return_value = reply
        kwargs = {"headers": {"Authorization": "Basic YTpi", "Content-Type": "application/json"}}
        if method == "post":
            kwargs["json"] = [{"keyword": "tea"}]

        def call():
            if method == "post":
                return app.dfs_post("test", kwargs["json"], "a", "b", timeout=3)
            return app.dfs_get("test", "a", "b", timeout=3)

        if invalid_json:
            with pytest.raises(app.InvalidDataForSEOResponse, match="invalid or empty JSON"):
                call()
        else:
            assert call() == data
        assert session.call_args.kwargs["timeout"].total == 3
        send.assert_called_once_with(app.DFS_BASE + "/test", **kwargs)
        reply.raise_for_status.assert_called_once_with()
        reply.json.assert_awaited_once_with()


TRENDS = {"type": "google_trends_queries_list"}


@pytest.mark.parametrize(("data", "message"), [
    ([], "unexpected JSON"),
    (envelope(status_code=True), "invalid status_code"),
    (envelope(cost="bad"), "invalid cost"),
    (envelope(cost=float("inf")), "invalid cost"),
    (envelope(cost=True), "invalid cost"),
    (envelope(tasks=[]), "without a tasks array"),
    (envelope(tasks=[None]), "invalid record in task"),
    (envelope(tasks=[task(status_code=None)]), "invalid task status_code"),
    (envelope(tasks=[task(cost=-1)]), "invalid task cost"),
    (envelope(tasks=[task(result={})]), "array for result"),
    (envelope(tasks=[task(result=[1])]), "invalid record in result"),
    (result({"search_volume": False}), "invalid search_volume"),
    (result({"search_volume": -1}), "invalid search_volume"),
    (result({"search_volume": 1.1}), "invalid search_volume"),
    (result({"items": {}}), "list for items"),
    (result({"items": [1]}), "list for items"),
    (item({"type": "organic", "extended_people_also_search": [1]}), "invalid extended"),
    (item({"options": ["a"]}), "list for options"),
    (item({"keyword_info": {"search_volume": "15"}}), "keyword_info.search_volume"),
    (item({"keyword_data": {"keyword_info": {"search_volume": -1}}}), "keyword_data.keyword_info.search_volume"),
    (item({"keyword_info": 0}), "invalid field: keyword_info"),
    (item({"keyword_data": {"keyword_info": []}}), "invalid field: keyword_data.keyword_info"),
    (item({**TRENDS, "data": "bad"}), "invalid field: data"),
    (item({**TRENDS, "data": {"rising": ["bad"]}}), "list for rising"),
])
def test_rejects_invalid_provider_data(data, message):
    with pytest.raises(app.InvalidDataForSEOResponse, match=message):
        app.validate_dataforseo_response(data)


def test_valid_response_preserves_nullable_and_nested_fields():
    data = result({"items": [
        {"search_volume": None}, {"keyword_info": {"search_volume": 0}},
        {"keyword_data": {"keyword_info": {"search_volume": 1.0}}},
        {"type": "organic", "options": [{"extended_people_also_search": ["tea", {}]}]},
        TRENDS, {**TRENDS, "data": {"top": [{"query": "tea"}]}},
    ]})
    assert app.validate_dataforseo_response(data) is data
    assert app.validate_dataforseo_response(result({"items": None}))["tasks"]


LANG = {"language_code": "en", "language_name": "English", "available_sources": ["google"]}
COUNTRY = {"location_type": "Country", "location_code": 1, "location_name": " Test ",
           "country_iso_code": " XX ", "available_languages": [LANG]}


@pytest.mark.parametrize(("change", "message"), [
    ({"location_code": False}, "Invalid country"),
    ({"location_name": " "}, "Invalid country"),
    ({"country_iso_code": None}, "Invalid country"),
    ({"available_languages": None}, "country language list"),
    ({"available_languages": [None]}, "language in the catalog"),
    ({"available_languages": [{}]}, "language sources"),
    ({"available_languages": [{**LANG, "language_name": ""}]}, "language data"),
    ({"available_languages": [{"available_sources": ["bing"]}]}, "no supported Google countries"),
])
def test_catalog_rejects_invalid_country(change, message):
    with pytest.raises(app.InvalidDataForSEOResponse, match=message):
        app.normalize_country_catalog(result({**COUNTRY, **change}))


def test_catalog_filters_and_sorts():
    data = envelope(tasks=[task(status_code=40000), task(result=[
        COUNTRY, {"location_type": "City"}, {**COUNTRY, "location_code": 2,
            "location_name": "Archive", "available_languages": [
                LANG, {**LANG, "language_name": " Arabic ", "language_code": " ar "}, LANG,
            ]},
    ])])
    countries = app.normalize_country_catalog(data)
    assert [row["location_name"] for row in countries] == ["Archive", "Test"]
    assert countries[0]["languages"] == [
        {"language_name": "Arabic", "language_code": "ar"},
        {"language_name": "English", "language_code": "en"},
    ]
    assert countries[1]["country_iso_code"] == "XX"
