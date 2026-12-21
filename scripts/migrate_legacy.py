"""Move explicitly selected legacy Hik Assistant entries while Home Assistant is stopped."""

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import tempfile

OLD = "hikvision_next"
NEW = "hik_assistant"
REGISTRIES = ("core.config_entries", "core.entity_registry", "core.device_registry")
STORES = ("explorer", "event_snapshots", "access_frames", "linked_access_events")


def read_store(path):
    return json.loads(path.read_text(encoding="utf-8"))


def plan_migration(storage, selected):
    """Build changes in memory, refusing ambiguous or conflicting ownership."""
    if not selected:
        raise ValueError("Select at least one legacy config entry ID.")
    changes = {name: read_store(storage / name) for name in REGISTRIES}
    entries = changes[REGISTRIES[0]]["data"]["entries"]
    entities = changes[REGISTRIES[1]]["data"]["entities"]
    devices = changes[REGISTRIES[2]]["data"]["devices"]
    by_id = {entry["entry_id"]: entry for entry in entries}
    if any(key not in by_id or by_id[key]["domain"] != OLD for key in selected):
        raise ValueError("Every selected ID must belong to the legacy domain.")
    existing = {e.get("unique_id") for e in entries if e["domain"] == NEW and e.get("unique_id")}
    for key in selected:
        uid = by_id[key].get("unique_id")
        if uid and uid in existing:
            raise ValueError("A Hik Assistant entry already uses a selected unique ID.")
        if uid:
            existing.add(uid)
    entity_keys = {(e["entity_id"].split(".", 1)[0], e["unique_id"])
                   for e in entities if e["platform"] == NEW}
    for entity in entities:
        if entity.get("config_entry_id") not in selected or entity["platform"] != OLD:
            continue
        key = (entity["entity_id"].split(".", 1)[0], entity["unique_id"])
        if key in entity_keys:
            raise ValueError("An entity unique ID already exists in Hik Assistant.")
        entity_keys.add(key)
        entity["platform"] = NEW
    identifiers_in_use = {tuple(identifier) for d in devices for identifier in d.get("identifiers", [])
                          if identifier[0] == NEW}
    for device in devices:
        owners = set(device.get("config_entries", []))
        if not owners.intersection(selected):
            continue
        if owners - selected:
            raise ValueError("A selected device is shared with another entry. Resolve the shared device first.")
        identifiers = device.get("identifiers", [])
        if not any(domain == OLD for domain, _ in identifiers) or any(domain != OLD for domain, _ in identifiers):
            raise ValueError("A selected device has mixed or unexpected identifiers. Resolve it first.")
        for domain, value in identifiers:
            if domain == OLD:
                if (NEW, value) in identifiers_in_use:
                    raise ValueError("A Hik Assistant device already uses a selected identifier.")
                identifiers_in_use.add((NEW, value))
        device["identifiers"] = [[NEW if domain == OLD else domain, value] for domain, value in identifiers]
        device["connections"] = [item for item in device.get("connections", []) if item[0] != "mac"]
    for key in selected:
        by_id[key]["domain"] = NEW
        # Leave the recorder's current destination untouched during migration.
        by_id[key]["data"]["set_alarm_server"] = False

    def selected_key(key):
        return isinstance(key, str) and key.split(":", 1)[0] in selected

    for suffix in STORES:
        old_name, new_name = f"{OLD}.{suffix}", f"{NEW}.{suffix}"
        source = storage / old_name
        if not source.exists():
            continue
        if (storage / new_name).exists():
            raise ValueError(f"{new_name} already exists; merge its data manually.")
        record = copy.deepcopy(read_store(source))
        data = record["data"]
        if suffix == "explorer":
            policy = data.get("policy", {})
            for user, scopes in policy.get("users", {}).items():
                policy["users"][user] = {k: v for k, v in scopes.items() if selected_key(k)}
            data["marks"] = {k: v for k, v in data.get("marks", {}).items() if selected_key(k)}
            data["audit"] = [r for r in data.get("audit", []) if r.get("entry") in selected]
            data["plates"] = [r for r in data.get("plates", []) if r.get("entry_id") in selected]
            data["access_links"] = [r for r in data.get("access_links", []) if r.get("entry") in selected]
            data.pop("native_visible_entries", None)
            data.pop("hidden_camera_entries", None)
        elif suffix == "event_snapshots":
            data["entries"] = {k: v for k, v in data.get("entries", {}).items() if v.get("entry") in selected}
        elif suffix == "access_frames":
            data = {k: v for k, v in data.items() if len(k.rsplit(":", 2)) == 3 and k.rsplit(":", 2)[1] in selected}
        elif suffix == "linked_access_events":
            links = changes.get(f"{NEW}.explorer", {}).get("data", {}).get("access_links", [])
            devices_used = {link.get("device") for link in links}
            data = {k: v for k, v in data.items() if v.get("device") in devices_used}
        record["key"], record["data"] = new_name, data
        changes[new_name] = record
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, required=True)
    parser.add_argument("--entry-id", action="append", default=[])
    parser.add_argument("--list", action="store_true", help="List legacy entries without showing credentials")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--ha-stopped", action="store_true", help="Confirm Home Assistant Core is stopped")
    args = parser.parse_args()
    if args.apply and not args.ha_stopped:
        parser.error("--apply requires --ha-stopped")
    storage = args.config_dir.resolve() / ".storage"
    if args.list:
        for entry in read_store(storage / "core.config_entries")["data"]["entries"]:
            if entry["domain"] == OLD:
                print(entry["entry_id"], entry.get("title", ""))
        return
    try:
        changes = plan_migration(storage, set(args.entry_id))
    except (OSError, ValueError, KeyError, TypeError) as err:
        parser.error(str(err))
    print("Selected entries:", ", ".join(args.entry_id))
    print("Files to write:", ", ".join(changes))
    if not args.apply:
        print("Dry run. Stop Home Assistant and use --apply --ha-stopped to write.")
        return
    backup = Path(tempfile.mkdtemp(prefix="hik-assistant-migration-backup-", dir=args.config_dir))
    originals = set()
    for name in changes:
        path = storage / name
        if path.exists():
            shutil.copy2(path, backup / name)
            originals.add(name)
    try:
        for name, data in changes.items():
            path = storage / name
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=storage, delete=False) as out:
                json.dump(data, out, ensure_ascii=False, separators=(",", ":"))
                temp = out.name
            os.replace(temp, path)
    except Exception:
        for name in changes:
            if name in originals:
                shutil.copy2(backup / name, storage / name)
            else:
                (storage / name).unlink(missing_ok=True)
        raise
    print("Backup:", backup)
    print("Restart Home Assistant. Alarm destination management remains disabled.")


if __name__ == "__main__":
    main()
