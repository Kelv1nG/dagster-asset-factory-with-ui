"""Write the supplied JSON value with its report period."""

import json


def fetch(*, settings, period, variant, staging_path):
    with staging_path.open("w", encoding="utf-8") as stream:
        json.dump(
            {"period": period.key, "payload": json.loads(settings["payload"])}, stream
        )
    return "json"
