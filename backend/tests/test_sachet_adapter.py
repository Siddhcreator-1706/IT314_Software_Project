"""SACHET CAP adapter: taxonomy mapping, coordinate and XML parsing, RSS link following and fetch paths.

No network: HTTP goes through an httpx MockTransport, and the Gujarat geofence is replaced by a
fixed bounding box so results do not depend on the polygon cache or a live geocoder.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services.ingest import sachet
from app.services.ingest.sachet import (
    SachetAdapter,
    _parse_iso_datetime,
    map_cap_event,
    map_cap_severity,
    parse_cap_coordinates,
    parse_cap_xml,
)

_REAL_HTTPX_CLIENT = httpx.Client
CAP_NS = "urn:oasis:names:tc:emergency:cap:1.2"


def _in_box(lat, lon):
    return 20 <= lat <= 25 and 68 <= lon <= 75


@pytest.fixture
def gujarat_box(monkeypatch):
    """A deterministic stand-in for the Gujarat geofence (20-25 N, 68-75 E)."""
    monkeypatch.setattr(sachet, "is_in_gujarat", _in_box)
    monkeypatch.setattr(
        sachet, "circle_intersects_gujarat", lambda lat, lon, radius_km: _in_box(lat, lon)
    )


@pytest.fixture
def http(monkeypatch):
    """Route the adapter's httpx.Client through a MockTransport and give it a fresh ETag cache."""
    monkeypatch.setattr(sachet, "_HTTP_CACHE", {})
    seen: list[httpx.Request] = []

    def install(handler):
        def recording(request):
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(
            sachet.httpx,
            "Client",
            lambda **kwargs: _REAL_HTTPX_CLIENT(transport=httpx.MockTransport(recording), **kwargs),
        )
        return seen

    return install


def _alert(identifier="cap-guj-1", info="", wrap_ns=True):
    ns = f' xmlns="{CAP_NS}"' if wrap_ns else ""
    ident = f"<identifier>{identifier}</identifier>" if identifier is not None else ""
    return f"<alert{ns}>{ident}{info}</alert>"


def _info(event="Cyclone Warning", severity="Severe", area="<area><areaDesc>Gujarat coast</areaDesc>"
          "<circle>22.3,70.8</circle></area>", extra=""):
    return f"<info><event>{event}</event><severity>{severity}</severity>{extra}{area}</info>"


# ---------------------------------------------------------------- taxonomy mapping


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ("Severe Cyclonic Storm", "CYCLONE"),
        ("Typhoon watch", "CYCLONE"),
        ("Flash Flood", "URBAN_FLOODING"),
        ("Waterlogging advisory", "URBAN_FLOODING"),
        ("Chemical plant blast", "INDUSTRIAL_FIRE"),
        ("Gas Leak", "INDUSTRIAL_FIRE"),
        ("Heat Wave", "OTHER"),
        ("", "OTHER"),
    ],
)
def test_cap_event_maps_to_supported_scenarios_or_other(event, expected):
    assert map_cap_event(event) == expected


@pytest.mark.parametrize(
    ("severity", "expected"),
    [
        ("Extreme", "CRITICAL"),
        ("critical", "CRITICAL"),
        ("Severe", "HIGH"),
        ("HIGH", "HIGH"),
        ("Moderate", "MEDIUM"),
        ("medium", "MEDIUM"),
        ("Minor", "LOW"),
        ("low", "LOW"),
        ("Unknown", "MEDIUM"),
        ("", "MEDIUM"),
    ],
)
def test_cap_severity_maps_to_drch_levels_with_medium_default(severity, expected):
    assert map_cap_severity(severity) == expected


def test_iso_datetime_parsing_handles_zulu_offsets_and_garbage():
    assert _parse_iso_datetime("2026-11-03T10:00:00Z") == datetime(2026, 11, 3, 10, 0, tzinfo=UTC)
    assert _parse_iso_datetime("2026-11-03T15:30:00+05:30").utcoffset().total_seconds() == 5.5 * 3600
    assert _parse_iso_datetime("") is None
    assert _parse_iso_datetime("not-a-date") is None


# ------------------------------------------------------------- coordinate parsing


def test_circle_centre_is_used_and_rounded():
    assert parse_cap_coordinates("22.12345678,70.87654321 15", "") == (22.123457, 70.876543)


def test_malformed_circle_falls_back_to_polygon_centroid():
    polygon = "22.0,70.0 24.0,70.0 24.0,72.0 22.0,72.0"
    assert parse_cap_coordinates("abc,def 10", polygon) == (23.0, 71.0)
    # A circle with only one number has no usable centre either.
    assert parse_cap_coordinates("22.5 10", polygon) == (23.0, 71.0)


def test_polygon_skips_unparseable_pairs():
    assert parse_cap_coordinates("", "22.0,70.0 x,y 24.0,72.0 nocomma") == (23.0, 71.0)


def test_no_usable_geometry_yields_no_location():
    assert parse_cap_coordinates("", "") == (None, None)
    assert parse_cap_coordinates("", "a,b c,d") == (None, None)
    assert parse_cap_coordinates("bad,circle", "") == (None, None)


# ---------------------------------------------------------------- CAP XML parsing


def test_full_alert_fields_are_mapped_and_raw_payload_kept(gujarat_box):
    extra = (
        "<urgency>Expected</urgency><certainty>Likely</certainty>"
        "<effective>2026-06-01T06:00:00Z</effective><expires>2026-06-02T06:00:00+05:30</expires>"
        "<headline>Cyclone nearing Saurashtra</headline><description>Move to shelters.</description>"
    )
    xml = _alert("cap-full", _info(severity="Extreme", extra=extra))

    [row] = parse_cap_xml(xml, source_name="SACHET-TEST")

    assert row["source"] == "SACHET-TEST"
    assert row["source_uid"] == "cap-full"
    assert row["event_type"] == "CYCLONE"
    assert row["severity"] == "CRITICAL"
    assert row["urgency"] == "EXPECTED" and row["certainty"] == "LIKELY"
    assert row["language"] == "en-US"  # CAP default when <language> is absent
    assert row["area_text"] == "Gujarat coast"
    assert (row["latitude"], row["longitude"]) == (22.3, 70.8)
    assert row["effective_at"] == datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
    assert row["expires_at"].utcoffset().total_seconds() == 5.5 * 3600
    assert row["raw_payload"]["headline"] == "Cyclone nearing Saurashtra"
    assert row["raw_payload"]["description"] == "Move to shelters."
    assert row["raw_payload"]["severity"] == "Extreme"


def test_alert_without_identifier_or_info_is_skipped(gujarat_box):
    xml = (
        "<feed>"
        + _alert(None, _info())
        + _alert("cap-no-info", "")
        + _alert("cap-kept", _info())
        + "</feed>"
    )
    assert [a["source_uid"] for a in parse_cap_xml(xml)] == ["cap-kept"]


def test_missing_optional_fields_become_none_or_fallback_text(gujarat_box):
    # No areaDesc: area text falls back to the headline, then to "Gujarat".
    with_headline = _alert(
        "cap-headline",
        _info(area="<area><circle>22.3,70.8 5</circle></area>", extra="<headline>Rain alert</headline>",
              event="Heavy Rain", severity=""),
    )
    bare = _alert("cap-bare", _info(area="<area><circle>22.3,70.8 5</circle></area>", event="Heavy Rain"))

    [a] = parse_cap_xml(with_headline)
    [b] = parse_cap_xml(bare)

    assert a["area_text"] == "Rain alert"
    assert a["severity"] == "MEDIUM"
    assert a["urgency"] is None and a["certainty"] is None
    assert a["effective_at"] is None and a["expires_at"] is None
    assert b["area_text"] == "Gujarat"


def test_area_named_gujarat_is_kept_even_without_coordinates(gujarat_box):
    xml = _alert("cap-text-only", _info(area="<area><areaDesc>Surat, Gujarat</areaDesc></area>"))
    [row] = parse_cap_xml(xml)
    assert row["area_text"] == "Surat, Gujarat"
    assert row["latitude"] is None and row["longitude"] is None


def test_out_of_state_and_unlocatable_areas_are_dropped(gujarat_box):
    outside = _alert("cap-mh", _info(area="<area><areaDesc>Mumbai</areaDesc><circle>19.07,72.87 5</circle></area>"))
    unlocatable = _alert("cap-nogeo", _info(area="<area><areaDesc>Coast</areaDesc><circle>x,y</circle></area>"))
    assert parse_cap_xml(outside) == []
    assert parse_cap_xml(unlocatable) == []


def test_circle_with_bad_radius_uses_centre_point(gujarat_box):
    inside = _alert("cap-r-in", _info(area="<area><areaDesc>Coast</areaDesc><circle>22.3,70.8 wide</circle></area>"))
    outside = _alert("cap-r-out", _info(area="<area><areaDesc>Coast</areaDesc><circle>19.0,72.8 wide</circle></area>"))
    assert [r["source_uid"] for r in parse_cap_xml(inside)] == ["cap-r-in"]
    assert parse_cap_xml(outside) == []


def test_polygon_with_junk_points_still_matches_on_a_valid_inside_vertex(gujarat_box):
    polygon = "nocomma 19.0,x 19.0,72.0 22.5,71.5 19.0,72.0"
    xml = _alert("cap-poly", _info(area=f"<area><areaDesc>Border</areaDesc><polygon>{polygon}</polygon></area>"))
    [row] = parse_cap_xml(xml)
    # The first vertex that is inside Gujarat is stored, not the centroid.
    assert (row["latitude"], row["longitude"]) == (22.5, 71.5)


def test_polygon_with_all_vertices_outside_falls_back_to_centroid(gujarat_box):
    # Vertices straddle the box, so none is inside but the centroid (22.0, 71.0) is.
    polygon = "19.0,71.0 25.5,71.0 22.0,67.0 22.0,75.5"
    inside = _alert("cap-centroid", _info(area=f"<area><areaDesc>Big</areaDesc><polygon>{polygon}</polygon></area>"))
    far = _alert("cap-far", _info(area="<area><areaDesc>Far</areaDesc><polygon>10,10 11,10 11,11</polygon></area>"))
    [row] = parse_cap_xml(inside)
    assert row["source_uid"] == "cap-centroid"
    assert (row["latitude"], row["longitude"]) == (22.125, 71.125)
    assert parse_cap_xml(far) == []


def test_duplicate_area_descriptions_are_joined_once(gujarat_box):
    area = "<area><areaDesc>Kutch</areaDesc><circle>23.2,69.6 5</circle></area>"
    xml = _alert("cap-dup", _info(area=area + area))
    assert parse_cap_xml(xml)[0]["area_text"] == "Kutch"


def test_first_relevant_info_is_used_when_no_english_block(gujarat_box):
    gu = _info(event="Flood", extra="<language>gu-IN</language>")
    hi = _info(event="Cyclone", extra="<language>hi-IN</language>")
    [row] = parse_cap_xml(_alert("cap-lang", gu + hi))
    assert row["language"] == "gu-IN" and row["event_type"] == "URBAN_FLOODING"


def test_malformed_xml_raises_parse_error():
    with pytest.raises(Exception, match="(?i)syntax|mismatched|not well-formed|unclosed"):
        parse_cap_xml("<alert><identifier>oops</alert>")


# ------------------------------------------------------------------ RSS feed links


def test_feed_links_keep_only_https_sachet_links_without_duplicates():
    rss = """<rss><channel>
      <title>SACHET</title>
      <item><title>a</title><link>https://sachet.ndma.gov.in/cap/1.xml</link></item>
      <item><link>https://sachet.ndma.gov.in/cap/1.xml</link></item>
      <item><link>http://sachet.ndma.gov.in/cap/2.xml</link></item>
      <item><link>https://evil.example/cap/3.xml</link></item>
      <item><link>   </link></item>
    </channel></rss>"""
    assert SachetAdapter._feed_links(rss) == ["https://sachet.ndma.gov.in/cap/1.xml"]


def test_feed_links_read_atom_href_attributes():
    atom = """<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>x</id><link href="https://sachet.ndma.gov.in/cap/a.xml"/></entry>
      <entry><link href="https://sachet.ndma.gov.in.evil.example/cap/b.xml"/></entry>
    </feed>"""
    assert SachetAdapter._feed_links(atom) == ["https://sachet.ndma.gov.in/cap/a.xml"]


def test_feed_links_extract_html_listing_cap_links_only():
    html = """<html>
    <head><META http-equiv="Content-Type" content="text/html; charset=UTF-8"></head>
    <body>
      <a href="https://sachet.ndma.gov.in/cap_public_website/index.html">Home</a>
      <a href="https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml">Self RSS</a>
      <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=101">Alert 1</a>
      <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=101">Dup</a>
      <a href="http://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=102">HTTP</a>
      <a href="https://evil.example/cap_public_website/FetchXMLFile?identifier=103">Off-host</a>
    </body></html>"""
    assert SachetAdapter._feed_links(html) == [
        "https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=101"
    ]


def test_fetch_follows_html_listing_links_to_cap_documents(http, gujarat_box):
    feed_url = "https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml"
    html = """<!DOCTYPE html><html><head><META charset="UTF-8"><br></head><body>
      <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=guj1">Guj</a>
    </body></html>"""
    docs = {
        "/cap_public_website/rss/rss_india.xml": html,
        "/cap_public_website/FetchXMLFile": _alert("cap-html-guj", _info()),
    }
    seen = http(lambda request: httpx.Response(200, text=docs[request.url.path]))

    rows = SachetAdapter(feed_url).fetch()

    assert [r["source_uid"] for r in rows] == ["cap-html-guj"]
    assert [r.url.path for r in seen] == [
        "/cap_public_website/rss/rss_india.xml",
        "/cap_public_website/FetchXMLFile",
    ]


def test_fetch_reuses_single_http_client_and_isolates_single_unreachable_link(monkeypatch, gujarat_box):
    monkeypatch.setattr(sachet, "_HTTP_CACHE", {})
    clients_created = 0
    html = """<html><body>
      <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=good">Good</a>
      <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=down">Down</a>
    </body></html>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("rss_india.xml"):
            return httpx.Response(200, text=html)
        if "identifier=good" in str(request.url):
            return httpx.Response(200, text=_alert("cap-good", _info()))
        return httpx.Response(503, text="upstream busy")

    def fake_client(**kwargs):
        nonlocal clients_created
        clients_created += 1
        return _REAL_HTTPX_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(sachet.httpx, "Client", fake_client)

    adapter = SachetAdapter("https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml")
    rows = adapter.fetch()

    assert clients_created == 1
    assert [r["source_uid"] for r in rows] == ["cap-good"]
    assert adapter.partial_failure is True
    assert "1 unreachable CAP record(s)" in (adapter.partial_failure_message or "")


def test_fetch_raises_when_all_linked_cap_requests_fail(http):
    html = """<html><body>
      <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=down">Down</a>
    </body></html>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("rss_india.xml"):
            return httpx.Response(200, text=html)
        return httpx.Response(503, text="down")

    http(handler)
    with pytest.raises(httpx.HTTPStatusError):
        SachetAdapter("https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml").fetch()


def test_fetch_retries_once_on_transient_transport_error(http, gujarat_box):
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("transient reset", request=request)
        return httpx.Response(200, text=_alert("cap-retried", _info()))

    http(handler)
    rows = SachetAdapter("https://sachet.ndma.gov.in/cap_public_website/rss/rss_gujarat.xml").fetch()
    assert attempts == 2
    assert [r["source_uid"] for r in rows] == ["cap-retried"]


def test_feed_links_ignore_non_feed_documents():
    assert SachetAdapter._feed_links(_alert("cap-x", _info())) == []


# ------------------------------------------------------------------ HTTP fetching


def test_http_304_without_cached_copy_is_an_error(http):
    http(lambda request: httpx.Response(304))
    with pytest.raises(RuntimeError, match="304 without a local cached response"):
        SachetAdapter._get_http_text("https://sachet.ndma.gov.in/cap/feed")


def test_http_error_status_is_raised(http):
    http(lambda request: httpx.Response(503, text="down"))
    with pytest.raises(httpx.HTTPStatusError):
        SachetAdapter._get_http_text("https://sachet.ndma.gov.in/cap/feed")
    assert sachet._HTTP_CACHE == {}


def test_http_oversized_response_is_refused_and_not_cached(http):
    http(lambda request: httpx.Response(200, text="x" * 5_000_001))
    with pytest.raises(ValueError, match="5 MB"):
        SachetAdapter._get_http_text("https://sachet.ndma.gov.in/cap/feed")
    assert sachet._HTTP_CACHE == {}


def test_http_redirects_are_not_followed(http):
    seen = http(lambda request: httpx.Response(302, headers={"location": "https://evil.example/cap"}))
    with pytest.raises(httpx.HTTPStatusError):
        SachetAdapter._get_http_text("https://sachet.ndma.gov.in/cap/feed")
    assert [r.url.host for r in seen] == ["sachet.ndma.gov.in"]


def test_fetch_follows_rss_links_to_cap_documents(http, gujarat_box):
    feed_url = "https://sachet.ndma.gov.in/rss"
    rss = """<rss><channel>
      <item><link>https://sachet.ndma.gov.in/cap/guj.xml</link></item>
      <item><link>https://sachet.ndma.gov.in/cap/other.xml</link></item>
      <item><link>https://elsewhere.example/cap/x.xml</link></item>
    </channel></rss>"""
    docs = {
        "/rss": rss,
        "/cap/guj.xml": _alert("cap-linked-guj", _info()),
        "/cap/other.xml": _alert(
            "cap-linked-mh", _info(area="<area><areaDesc>Mumbai</areaDesc><circle>19.07,72.87</circle></area>")
        ),
    }
    seen = http(lambda request: httpx.Response(200, text=docs[request.url.path]))

    rows = SachetAdapter(feed_url).fetch()

    assert [r["source_uid"] for r in rows] == ["cap-linked-guj"]
    assert all(r["source"] == "SACHET" for r in rows)
    assert [r.url.path for r in seen] == ["/rss", "/cap/guj.xml", "/cap/other.xml"]


def test_fetch_returns_direct_cap_alerts_without_following_links(http, gujarat_box):
    seen = http(lambda request: httpx.Response(200, text=_alert("cap-direct", _info())))
    rows = SachetAdapter("https://sachet.ndma.gov.in/cap/direct.xml").fetch()
    assert [r["source_uid"] for r in rows] == ["cap-direct"]
    assert len(seen) == 1


# --------------------------------------------------------------- feed URL handling


def test_empty_feed_url_disables_the_adapter(monkeypatch):
    monkeypatch.setattr(sachet, "get_settings", lambda: SimpleNamespace(sachet_feed_url="   "))
    assert SachetAdapter().fetch() == []


def test_relative_path_feed_is_read_from_disk(tmp_path, monkeypatch, gujarat_box):
    (tmp_path / "feed.xml").write_text(_alert("cap-local", _info()), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert [r["source_uid"] for r in SachetAdapter("feed.xml").fetch()] == ["cap-local"]


def test_missing_relative_path_feed_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError, match="missing.xml"):
        SachetAdapter("missing.xml").fetch()


def test_file_uri_with_leading_slash_falls_back_to_relative_path(tmp_path, monkeypatch, gujarat_box):
    (tmp_path / "rooted-feed.xml").write_text(_alert("cap-rooted", _info()), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rows = SachetAdapter("file:/rooted-feed.xml").fetch()
    assert [r["source_uid"] for r in rows] == ["cap-rooted"]


def test_file_uri_with_host_is_resolved_as_a_share_path_and_missing_file_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    requested = []

    def fake_url2pathname(raw):
        # Record the share-style path, but resolve it locally so no network share lookup happens.
        requested.append(raw)
        return str(tmp_path / "no-such-share" / "x.xml")

    monkeypatch.setattr(sachet, "url2pathname", fake_url2pathname)
    with pytest.raises(FileNotFoundError, match="Fixture feed file not found: file://fixture-host/share/x.xml"):
        SachetAdapter("file://fixture-host/share/x.xml").fetch()
    assert requested == ["//fixture-host/share/x.xml"]


def test_file_uri_feed_is_read(tmp_path, gujarat_box):
    path = tmp_path / "uri-feed.xml"
    path.write_text(_alert("cap-uri", _info()), encoding="utf-8")
    assert [r["source_uid"] for r in SachetAdapter(path.as_uri()).fetch()] == ["cap-uri"]
