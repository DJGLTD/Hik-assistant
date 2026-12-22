"""Exercise the documented read-only channel plate search protocol."""

from types import SimpleNamespace
from xml.etree import ElementTree as ET

import httpx
import pytest

from custom_components.hik_assistant.explorer import search_channel_plate_list
from custom_components.hik_assistant.plate_list import parse_plate_search, plate_search_request


def result(items, total):
    root = ET.Element("LPListAuditSearchResult", xmlns="http://www.isapi.org/ver20/XMLSchema")
    for name, value in (("responseStatus", "true"), ("numOfMatches", len(items)), ("totalMatches", total)):
        ET.SubElement(root, name).text = str(value)
    entries = ET.SubElement(root, "LicensePlateInfoList")
    for plate, group in items:
        entry = ET.SubElement(entries, "LicensePlateInfo")
        ET.SubElement(entry, "LicensePlate").text = plate
        ET.SubElement(entry, "type").text = group
    return ET.tostring(root)


async def test_channel_plate_search_paginates():
    offsets = []

    async def handler(request):
        root = ET.fromstring(await request.aread())
        offset = int(root.find("{*}searchResultPosition").text)
        offsets.append(offset)
        pages = [[("ABC1", "blackList")], [("ABC2", "whiteList")]]
        return httpx.Response(200, content=result(pages[len(offsets) - 1], 2))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/" + path)
        assert await search_channel_plate_list(device, 2) == [
            {"plate": "ABC1", "group": 0}, {"plate": "ABC2", "group": 1}]
    assert offsets == [0, 1]


@pytest.mark.parametrize("status,substatus,fallback", [(403, "notSupport", True), (404, "", True),
                                                       (403, "noPermission", False)])
async def test_channel_plate_search_only_falls_back_for_unsupported(status, substatus, fallback):
    transport = httpx.MockTransport(lambda _: httpx.Response(
        status, content=f"<ResponseStatus><subStatusCode>{substatus}</subStatusCode></ResponseStatus>".encode()))
    async with httpx.AsyncClient(transport=transport) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/" + path)
        if fallback:
            assert await search_channel_plate_list(device, 1) is None
        else:
            with pytest.raises(httpx.HTTPStatusError):
                await search_channel_plate_list(device, 1)


def test_plate_search_rejects_unknown_groups_and_incomplete_pages():
    assert ET.fromstring(plate_search_request("id", 4)).find("{*}searchResultPosition").text == "4"
    with pytest.raises(ValueError, match="Unsupported"):
        parse_plate_search(result([("ABC", "otherVehicleList")], 1))
    with pytest.raises(ValueError):
        parse_plate_search(b"<ResponseStatus><statusCode>4</statusCode></ResponseStatus>")
