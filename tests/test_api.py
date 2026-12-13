"""Exercise Flask routes with a deterministic sequence of local provider replies."""
import runpy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import aiohttp
import pytest

import app

BASE = {"login": "account", "password": "private", "keywords": ["tea"], "location_code": 2840}
SOURCES = ["google_ads", "labs_ideas", "labs_suggestions", "labs_related", "autocomplete", "trends", "serp"]


def success(*records, cost=0.03):
    return {"cost": cost, "tasks": [{"status_code": 20000, "cost": cost, "result": list(records)}]}


def failure(message=None):
    return {"cost": 0, "tasks": [{"status_code": 40101, "cost": 0, "status_message": message}]}


def provider(monkeypatch, *responses, method="post"):
    mock = Mock(side_effect=responses)
    monkeypatch.setattr(app, "dfs_" + method, mock)
    return mock


def http_error():
    return aiohttp.ClientResponseError(None, (), status=429)


def discover(client, **kwargs):
    reply = client.post("/api/discover", json={**BASE, **kwargs})
    assert reply.status_code == 200, reply.json
    return reply.json


def test_startup_and_public_assets(client):
    with patch.object(app.Flask, "run") as run:
        runpy.run_path(app.__file__, run_name="__main__")
        run.assert_called_once_with(debug=False, port=5000)
    index = client.get("/")
    assert b"Search Demand Explorer" in index.data
    assert "no-store" in index.headers["Cache-Control"]
    assert "connect-src 'self'" in index.headers["Content-Security-Policy"]
    assert client.get("/health").json == {"ok": True}
    assert client.get("/icon.svg").mimetype == "image/svg+xml"
    assert client.get("/manifest.webmanifest").json["start_url"] == "/"
    assert client.get("/sw.js").mimetype == "application/javascript"


def test_catalog_credentials_and_language(client, monkeypatch):
    assert client.post("/api/catalog", json={}).status_code == 400
    country = {
        "location_type": "Country", "location_code": 2840,
        "location_name": "USA", "country_iso_code": "US",
        "available_languages": [{"available_sources": ["google"], "language_code": "en", "language_name": "English"}],
    }
    call = provider(monkeypatch, success(country), method="get")
    response = client.post("/api/catalog", json=BASE)
    assert response.status_code == 200
    assert response.json["locations"][0]["languages"][0]["language_code"] == "en"
    call.assert_called_once_with("dataforseo_labs/locations_and_languages", "account", "private")


@pytest.mark.parametrize("route, response, expected", [
    ("catalog", failure("account private"), "[redacted] [redacted]"),
    ("catalog", success(), "empty or invalid"),
    ("catalog", http_error(), "HTTP error: 429"),
    ("catalog", TimeoutError(), "Could not load"),
    ("volume", failure(), "Unknown DataForSEO error"),
    ("volume", app.InvalidDataForSEOResponse(), "empty or invalid"),
    ("volume", http_error(), "HTTP error: 429"),
    ("volume", aiohttp.ClientError(), "may have been processed and charged"),
    ("discover", http_error(), "HTTP error: 429"),
])
def test_upstream_errors(client, monkeypatch, route, response, expected):
    call = provider(monkeypatch, response, method="get" if route == "catalog" else "post")
    reply = client.post("/api/" + route, json=BASE)
    assert reply.status_code == 502
    assert expected in reply.json["error"]
    assert call.call_count == 1


def test_volume_retains_unknown_zero_and_monthly_series(client, monkeypatch):
    months = [{"year": 2024, "month": 2, "search_volume": 10}]
    data = success({"keyword": "tea", "search_volume": None},
                   {"keyword": "milk", "search_volume": 0, "monthly_searches": months})
    data["cost"] = 0  # fall back to per-task amounts
    call = provider(monkeypatch, data)
    reply = client.post("/api/volume", json={**BASE, "keywords": ["tea", "milk"], "language_code": " en "})
    assert call.call_args.args[1][0]["language_code"] == "en"
    assert reply.json["cost"] == 0.03
    assert [r["volume"] for r in reply.json["rows"]] == [None, 0]
    assert reply.json["rows"][1]["monthly_searches"] == months


@pytest.mark.parametrize("language", ["en", ""])
def test_discovery_all_sources(client, monkeypatch, language):
    replies = [
        success({"keyword": "green", "search_volume": 100}),
        success({"items": [{"keyword": "chai", "keyword_info": {"search_volume": None}}]}),
        success({"items": [{"keyword": "tea set", "keyword_info": {"search_volume": 0}}]}),
        success({"items": [{"keyword_data": {"keyword": "cup", "keyword_info": {"search_volume": 20}}, "depth": 2}]}),
        success({"items": [{"suggestion": "tea time", "relevance": "2.5"}, {}]}),
        success({"items": [{}, {"type": "google_trends_queries_list", "data": {
            "rising": [{"query": "matcha", "value": "Breakout"}], "top": [{}, {"query": "milk", "value": "42"}],
        }}]}),
        success({"items": [{"type": "people_also_ask_element", "title": "Why?"}]}),
    ]
    call = provider(monkeypatch, *replies)
    data = discover(client, sources=SOURCES, language_code=language, related_depth=8, limit=5001)
    assert data["calls"] == {s: 1 for s in SOURCES}
    assert data["cost"] == 0.21 and data["cost_complete"]
    assert data["resume_at"] is None and not data["errors"]
    assert data["raw_rows"] == 8
    tasks = [args.args[1][0] for args in call.call_args_list]
    assert all(t.get("language_code", "") == language for t in tasks)
    assert [t["limit"] for t in tasks[1:4]] == [1000, 300, 1000]
    assert tasks[3]["depth"] == 4
    rows = {r["keyword"]: r for r in data["rows"]}
    assert list(rows)[:2] == ["green", "cup"]
    assert rows["cup"]["depth"] == 2
    assert rows["tea set"]["volume"] == 0
    assert rows["tea time"]["score"] == 2.5 and rows["milk"]["score"] == 42
    assert rows["matcha"]["score_label"] == "Breakout"
    assert rows["Why?"]["kind"] == "question"
    for key in ["chai", "Why?", "matcha", "milk", "tea time"]:
        assert rows[key]["volume"] is None


def test_task_errors_are_named_and_invalid_settings_use_defaults(client, monkeypatch):
    call = provider(monkeypatch, *[failure("invalid") for _ in SOURCES])
    data = discover(client, sources=SOURCES, limit=None, related_depth="x")
    assert len(data["errors"]) == len(SOURCES)
    assert all("40101: invalid" in msg for msg in data["errors"])
    task = call.call_args_list[3].args[1][0]
    assert (task["limit"], task["depth"]) == (200, 1)
    assert data["rows"] == []


def test_ideas_keep_whole_seed_batch_even_after_merge(client, monkeypatch):
    seeds = ["apples", "oranges"]
    provider(monkeypatch, success({"keyword": "fruit", "search_volume": 0}),
             success({"items": [{"keyword": "Fruit"}, {"keyword": "red apples"}]}))
    data = discover(client, sources=["google_ads", "labs_ideas"], keywords=seeds + [" APPLES "])
    assert data["raw_rows"] == 3
    merged, idea = data["rows"]
    assert merged["seed_batch"] == idea["seed_batch"] == seeds
    assert idea["seed"] == "" and idea["seeds"] == []
    assert merged["sources"] == ["google_ads", "labs_ideas"] and merged["volume"] == 0
    assert idea["volume"] is None


@pytest.mark.parametrize("error,message", [
    (http_error(), "autocomplete: HTTP 429"),
    (TimeoutError(), "autocomplete: DataForSEO timed out"),
    (app.InvalidDataForSEOResponse(), "invalid response"),
])
def test_partial_run_preserves_paid_results_and_resumes_once(client, monkeypatch, error, message):
    call = provider(monkeypatch, success({"keyword": "green", "search_volume": 0}), error,
                    success({"items": [{"suggestion": "tea time"}]}))
    sources = ["google_ads", "autocomplete"]
    partial = discover(client, sources=sources)
    assert call.call_count == 2
    assert partial["rows"][0]["keyword"] == "green"
    assert partial["cost"] == 0.03 and partial["costs"] == {"google_ads": 0.03}
    assert partial["calls"] == {"google_ads": 1} and not partial["cost_complete"]
    assert message in partial["errors"][0] and "unknown" in partial["errors"][0]
    assert partial["resume_at"] == 1
    delta = discover(client, sources=sources, start_at=partial["resume_at"])
    assert delta["resume_at"] is None
    assert delta["calls"] == {"autocomplete": 1}
    assert delta["rows"][0]["keyword"] == "tea time"
    assert call.call_count == 3
    assert call.call_args_list[1] == call.call_args_list[2]


def test_resume_skips_already_completed_seeds_even_on_repeated_429(client, monkeypatch):
    call = provider(monkeypatch, success(), http_error(), http_error(), success(), success())
    args = {"sources": ["autocomplete"], "keywords": ["a", "b", "c"]}
    first = discover(client, **args)
    second = discover(client, **args, start_at=first["resume_at"])
    final = discover(client, **args, start_at=second["resume_at"])
    assert first["resume_at"] == second["resume_at"] == 1
    assert final["resume_at"] is None and final["cost"] == 0.06
    assert [c.args[1][0]["keyword"] for c in call.call_args_list] == ["a", "b", "b", "b", "c"]


@pytest.mark.parametrize("count, start_at, expected", [
    (51, 0, "at most 50"), (31, 0, "requires 31"), (1, -1, "starting position"),
    (1, True, "starting position"), (1, 2, "starting position"),
])
def test_discovery_rejects_unsafe_runs(client, count, start_at, expected):
    response = client.post("/api/discover", json={
        **BASE, "keywords": list(map(str, range(count))), "sources": ["serp"], "start_at": start_at,
    })
    assert response.status_code == 400 and expected in response.json["error"]


def test_dynamic_request_cap_stops_before_next_call(client, monkeypatch):
    def lower_cap(*args, **kwargs):
        monkeypatch.setattr(app, "DISCOVERY_MAX_CALLS", 1)
        return success({"keyword": "green"})

    monkeypatch.setattr(app, "dfs_post", lower_cap)
    data = discover(client, sources=["google_ads", "serp"])
    assert data["calls"] == {"google_ads": 1}
    assert "request limit" in data["errors"][0]


def test_deadlines_stop_new_calls_and_expensive_processing(client, monkeypatch):
    clock = iter([0, 39, 45, 46, 56, 57])
    monkeypatch.setattr(app, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    call = provider(monkeypatch, success({"keyword": "tea"}))
    data = discover(client, sources=["google_ads", "serp"])
    assert call.call_count == 1 and call.call_args.kwargs["timeout"] == 1
    assert data["raw_rows"] == 1 and data["rows"] == []
    assert data["cost"] == 0.03 and data["cost_complete"]
    assert "available results" in data["errors"][0]
    assert "partial results" in data["errors"][1]
    assert "Result processing" in data["errors"][2]


def test_duplicate_evidence_and_unknown_scores():
    assert app.numeric_score("inf") is None
    data = app.dedupe_rows([
        {"keyword": " "}, {"keyword": "tea", "volume": None, "score": None},
        {"keyword": "TEA", "volume": 0, "score": 5, "source": "a", "seed": "x"},
        {"keyword": "tea", "volume": None, "score": "Breakout", "source": "a", "seed": "x"},
        {"keyword": "tea", "kind": "question"},
    ])
    assert len(data) == 2 and data[1]["kind"] == "question"
    assert data[0]["volume"] == 0 and data[0]["score"] == 5
    assert data[0]["sources"] == ["a"] and data[0]["seeds"] == ["x"]
    assert data[0]["score_label"] == "Breakout"


def test_nested_serp_options_inherit_parent_type():
    data = app.serp_direction_rows({"items": [
        {"type": "related_searches", "items": [{"query": "tea"}]},
        {"type": "people_also_search", "keyword": "milk"},
        {"type": "organic", "extended_people_also_search": ["coffee", {"title": " cup "}, None]},
        {"options": [{"type": "refinement_chips_option", "title": "iced"}]}, None,
    ]}, "drink")
    assert [r["keyword"] for r in data] == ["tea", "milk", "coffee", "cup", "iced"]
    assert all(r["seed"] == "drink" and r["volume"] is None for r in data)
