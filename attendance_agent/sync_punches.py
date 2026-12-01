import json
import logging
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from zk import ZK

BASE = Path(__file__).resolve().parent
DAYS_BACK = 7

logging.basicConfig(filename=BASE / "sync.log", level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")


def main():
    cfg = json.loads((BASE / "sync_config.json").read_text(encoding="utf-8"))
    conn = ZK(cfg["device_ip"], port=4370, timeout=8, password=0).connect()
    try:
        records = conn.get_attendance()
    finally:
        conn.disconnect()

    since = datetime.now() - timedelta(days=DAYS_BACK)
    punches = [
        {"user_id": str(r.user_id),
         "timestamp": r.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
         "punch": r.punch}
        for r in records if r.timestamp >= since
    ]

    request = urllib.request.Request(
        cfg["server_url"],
        data=json.dumps({"punches": punches}).encode(),
        headers={"Content-Type": "application/json", "X-Sync-Key": cfg["key"]},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        result = response.read().decode()
    logging.info(result)
    print(result)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        logging.error("Server returned %s: %s", e.code, e.read()[:300])
        sys.exit(f"Server returned {e.code}")
    except Exception as e:
        logging.exception("Sync failed")
        sys.exit(f"Sync failed: {e!r}")
