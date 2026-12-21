"""Test offline migration without touching a Home Assistant instance."""

import json

import pytest

from scripts.migrate_legacy import plan_migration


def write_store(directory, name, data):
    (directory / name).write_text(json.dumps({"key": name, "version": 1, "data": data}), encoding="utf-8")


@pytest.fixture
def storage(tmp_path):
    write_store(tmp_path, "core.config_entries", {"entries": [
        {"entry_id": "a", "domain": "hikvision_next", "unique_id": "serial-a", "data": {}},
        {"entry_id": "b", "domain": "hikvision_next", "unique_id": "serial-b", "data": {}},
    ]})
    write_store(tmp_path, "core.entity_registry", {"entities": [
        {"entity_id": "camera.old_a", "platform": "hikvision_next", "unique_id": "a", "config_entry_id": "a"},
        {"entity_id": "camera.old_b", "platform": "hikvision_next", "unique_id": "b", "config_entry_id": "b"},
    ]})
    write_store(tmp_path, "core.device_registry", {"devices": [
        {"id": "dev-a", "config_entries": ["a"], "identifiers": [["hikvision_next", "serial-a"]],
         "connections": [["mac", "00:11:22:33:44:55"]]},
        {"id": "dev-b", "config_entries": ["b"], "identifiers": [["hikvision_next", "serial-b"]],
         "connections": []},
    ]})
    write_store(tmp_path, "hikvision_next.explorer", {
        "policy": {"users": {"user": {"a:1": {"local": ["live"]}, "b:1": {"local": ["live"]}}}},
        "marks": {"a:1": {"ABC": "review"}, "b:1": {"DEF": "review"}},
        "audit": [{"entry": "a"}, {"entry": "b"}],
        "plates": [{"entry_id": "a"}, {"entry_id": "b"}],
        "access_links": [{"entry": "a", "device": "gate"}, {"entry": "b", "device": "other"}],
    })
    write_store(tmp_path, "hikvision_next.event_snapshots", {"entries": {
        "one": {"entry": "a"}, "two": {"entry": "b"},
    }})
    write_store(tmp_path, "hikvision_next.access_frames", {"event:a:1": {}, "event:b:1": {}})
    write_store(tmp_path, "hikvision_next.linked_access_events", {
        "one": {"device": "gate"}, "two": {"device": "other"},
    })
    return tmp_path


def test_migration_preserves_selected_ids_and_is_dry_run(storage):
    changes = plan_migration(storage, {"a"})
    entries = changes["core.config_entries"]["data"]["entries"]
    assert entries[0]["domain"] == "hik_assistant"
    assert entries[0]["data"]["set_alarm_server"] is False
    assert entries[1]["domain"] == "hikvision_next"
    entities = changes["core.entity_registry"]["data"]["entities"]
    assert entities[0]["entity_id"] == "camera.old_a"
    assert entities[0]["platform"] == "hik_assistant"
    assert entities[1]["platform"] == "hikvision_next"
    devices = changes["core.device_registry"]["data"]["devices"]
    assert devices[0]["identifiers"] == [["hik_assistant", "serial-a"]]
    assert devices[0]["connections"] == []
    assert devices[1]["identifiers"] == [["hikvision_next", "serial-b"]]
    explorer = changes["hik_assistant.explorer"]["data"]
    assert set(explorer["marks"]) == {"a:1"}
    assert set(explorer["policy"]["users"]["user"]) == {"a:1"}
    assert set(changes["hik_assistant.event_snapshots"]["data"]["entries"]) == {"one"}
    assert set(changes["hik_assistant.access_frames"]["data"]) == {"event:a:1"}
    assert set(changes["hik_assistant.linked_access_events"]["data"]) == {"one"}
    assert not (storage / "hik_assistant.explorer").exists()
    assert json.loads((storage / "core.config_entries").read_text())["data"]["entries"][0]["domain"] == "hikvision_next"


def test_migration_rejects_shared_devices(storage):
    path = storage / "core.device_registry"
    record = json.loads(path.read_text())
    record["data"]["devices"][0]["config_entries"].append("b")
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="shared"):
        plan_migration(storage, {"a"})


def test_migration_rejects_existing_assistant_store(storage):
    write_store(storage, "hik_assistant.explorer", {})
    with pytest.raises(ValueError, match="already exists"):
        plan_migration(storage, {"a"})
