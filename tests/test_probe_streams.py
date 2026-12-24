from datetime import UTC, datetime, timedelta
from xml.etree import ElementTree as ET

from scripts.probe_streams import recording_description, stream_ids


def test_advertised_streams_ignore_other_ids():
    raw = b'<List xmlns="urn:test"><id>99</id><StreamingChannel><id>301</id></StreamingChannel><StreamingChannel><id>302</id></StreamingChannel><StreamingChannel><id>bad</id></StreamingChannel></List>'
    assert stream_ids(raw) == [301, 302]


def test_recording_search_targets_channel_and_utc_window():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    root = ET.fromstring(recording_description(3, start, start + timedelta(seconds=8)))
    ns = {"h": "http://www.isapi.org/ver20/XMLSchema"}
    assert root.findtext("h:trackIDList/h:trackID", namespaces=ns) == "301"
    assert root.findtext("h:timeSpanList/h:timeSpan/h:startTime", namespaces=ns) == "2026-01-01T00:00:00Z"
    assert root.findtext("h:timeSpanList/h:timeSpan/h:endTime", namespaces=ns) == "2026-01-01T00:00:08Z"
