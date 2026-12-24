"""Check a recorder's plate-list export without changing or displaying entries."""

import argparse
from getpass import getpass
import os
from urllib.parse import urlsplit

import httpx

from custom_components.hik_assistant.plate_list import plate_entries, read_plate_list, update_plate_list


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--username", required=True)
    args = parser.parse_args()
    origin = urlsplit(args.host)
    if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username
            or origin.password or origin.path not in ("", "/") or origin.query or origin.fragment):
        parser.error("Host must be an HTTP or HTTPS origin")
    password = os.environ.get("HIK_PROBE_PASSWORD") or getpass("Recorder password: ")
    try:
        with httpx.Client(auth=httpx.DigestAuth(args.username, password), timeout=30,
                          follow_redirects=False) as client:
            response = client.get(args.host.rstrip("/") + "/ISAPI/Traffic/plateList")
            print(f"Export HTTP status: {response.status_code}")
            response.raise_for_status()
            _, sheet, _, _ = read_plate_list(response.content)
            entries = plate_entries(response.content)
            print(f"Supported template: {sheet.ncols} columns, {len(entries)} valid entries")
            # Exercise the import workbook locally. No request sends the modified data.
            test_plate = "HIKASSISTTEST"
            while test_plate.casefold() in entries:
                test_plate += "X"
                if len(test_plate) > 32:
                    raise ValueError("Could not select a temporary test value")
            updated, _ = update_plate_list(response.content, test_plate, 1)
            expected = {**entries, test_plate.casefold(): 1}
            if plate_entries(updated) != expected:
                raise ValueError("Local workbook round trip failed")
            changed, _ = update_plate_list(updated, test_plate, 0)
            expected[test_plate.casefold()] = 0
            if plate_entries(changed) != expected:
                raise ValueError("Local workbook update failed")
            print("Local add and group-change round trips passed. Recorder unchanged.")
    except (httpx.HTTPError, ValueError, OSError) as error:
        print(f"Export validation failed: {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
