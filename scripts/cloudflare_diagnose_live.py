"""Read-only comparison of actual public responses; never log product data."""
import json
import sys
import urllib.error
from pathlib import Path
import cloudflare_preview as cf

def main(site):
    names = cf.paths_in(site) - {"_headers"}
    failures = 0
    for name in sorted(names, key=lambda n: (n != "release-status.json", n != "index.html", n)):
        try:
            raw, robots = cf.fetch(name)
            expected = (site / name).read_bytes()
            same = raw == expected
            print(json.dumps({"file": name, "http": 200, "bytes": len(raw),
                              "expectedBytes": len(expected), "equal": same,
                              "noindex": "noindex" in robots.lower()}))
            if name == "release-status.json":
                try:
                    data = json.loads(raw)
                    print(json.dumps({"liveMode": data.get("mode"),
                                      "liveCollectedAt": data.get("collectedAt")}))
                except (ValueError, AttributeError):
                    print("LIVE_RELEASE_STATUS_NOT_JSON")
            if not same:
                failures += 1
        except urllib.error.HTTPError as e:
            print(json.dumps({"file": name, "http": e.code}))
            failures += 1
        except Exception as e:
            print(json.dumps({"file": name, "errorType": type(e).__name__}))
            failures += 1
    print("LIVE_DIAGNOSTIC_MISMATCHES:", failures)
    # Keep diagnostic independent of offline CI. Actual promotion still requires
    # a successful complete real public verification.
    return 0

if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
