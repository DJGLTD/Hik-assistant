"""Check runtime packaging for a fresh custom integration installation."""

import json
from pathlib import Path
import re


def test_runtime_dependencies_are_declared():
    manifest = json.loads(Path("custom_components/hikvision_next/manifest.json").read_text())
    requirements = {re.split(r"[<>=!~]", requirement, maxsplit=1)[0] for requirement in manifest["requirements"]}
    for dependency in ("httpx", "xmltodict", "requests-toolbelt", "aiohikvision[isapi,crypto]", "xlrd", "xlwt", "xlutils"):
        assert dependency in requirements
    assert manifest["domain"] == "hikvision_next"
