"""Save the API responses the web page needs into one JSON (for rendering the page elsewhere)."""
import json, urllib.request, sys
B = "http://localhost:8080"
out = {}
def get(p):
    try: return json.loads(urllib.request.urlopen(B + p, timeout=60).read())
    except Exception as e: return {"error": str(e)}
for p in ["/api/meta", "/api/hw?force=1", "/api/metrics?seconds=3600&buckets=300", "/api/rawcap?seconds=900", "/api/ble?seconds=900",
          "/api/events?seconds=3600", "/api/pilink?seconds=3600", "/api/quiet?seconds=3600", "/api/scan", "/api/modem?seconds=3600"]:
    out[p.split("?")[0]] = get(p)
for b in ["wifi", "wifi5", "dect", "n41"]:
    out[f"/api/latest|{b}"] = get(f"/api/latest?band={b}")
    out[f"/api/waterfall|{b}"] = get(f"/api/waterfall?band={b}&seconds=3600&rows=300&kind=max")
    out[f"/api/classify|{b}"] = get(f"/api/classify?band={b}&seconds=300")
    out[f"/api/classify_timeline|{b}"] = get(f"/api/classify_timeline?band={b}&seconds=3600")
json.dump(out, open(sys.argv[1], "w"))
print("saved", len(out))
