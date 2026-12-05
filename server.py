#!/usr/bin/env python3
"""
AlergiQ Backoffice Server — Live Google Sheets Bridge (via gsheets CLI)
Port: 3060 (override with PORT env var)
"""

import csv
import json
import os
import subprocess
import tempfile
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT / "public"
FLUTTER_JSON = Path("/Users/biru/Documents/semester_5/sistem-packar/alergen_ver2/assets/data/allergens.json")
LOCAL_CSV_DIR = Path("/Users/biru/Documents/semester_5/sistem-packar/alergen_ver2/dataset/csv")

SPREADSHEET_ID = os.environ.get(
    "SPREADSHEET_ID",
    "1N23TQyJFGvwqf0WLE_Nwf0Xw2KGg9F9lveWksO1vGo4",
)
PORT = int(os.environ.get("PORT", "3060"))

TABS = [
    {"id": "1_Penyakit_Kulit_Alergi", "label": "Penyakit Kulit & Alergi", "json_key": "skin_conditions"},
    {"id": "2_Indikator_Gejala", "label": "Indikator Gejala", "json_key": "indicators"},
    {"id": "3_Makanan_Pemicu", "label": "Makanan Pemicu", "json_key": "food_triggers"},
    {"id": "4_Skincare_INCI", "label": "Skincare INCI", "json_key": "skincare_inci"},
    {"id": "5_Rules_Forward_Chaining", "label": "Rules Forward Chaining", "json_key": "rules"},
    {"id": "6_Red_Flags_Darurat", "label": "Red Flags Darurat", "json_key": "red_flags"},
    {"id": "7_Visual_Patterns", "label": "Visual Patterns", "json_key": "visual_patterns"},
]
TAB_MAP = {t["id"]: t for t in TABS}

# In-memory cache: { tab_id: {"headers": [...], "rows": [[...], ...]} }
CACHE = {}
DATA_SOURCE = "not_loaded"


def run_gsheets(args, timeout=30):
    proc = subprocess.run(
        ["gsheets"] + args,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "gsheets error").strip())
    return proc.stdout


def load_tab_from_gsheets(tab_id):
    out = run_gsheets(["readonly", "read", SPREADSHEET_ID, f"{tab_id}!A1:Z500", "--json"])
    raw = json.loads(out)
    # gsheets --json may return {"values": [[...]]} or [[...]]
    values = raw.get("values", raw) if isinstance(raw, dict) else raw
    if not values:
        return {"headers": [], "rows": []}
    headers = [str(h) for h in values[0]]
    rows = []
    for r in values[1:]:
        padded = [str(c) for c in r] + [""] * max(0, len(headers) - len(r))
        rows.append(padded[: len(headers)])
    return {"headers": headers, "rows": rows}


def load_tab_from_local_csv(tab_id):
    csv_path = LOCAL_CSV_DIR / f"{tab_id}.csv"
    if not csv_path.exists():
        return {"headers": [], "rows": []}
    with open(csv_path, encoding="utf-8") as f:
        data = list(csv.reader(f))
    if not data:
        return {"headers": [], "rows": []}
    return {"headers": data[0], "rows": data[1:]}


def sync_all(force_sheets=True):
    global DATA_SOURCE
    if force_sheets:
        try:
            for t in TABS:
                CACHE[t["id"]] = load_tab_from_gsheets(t["id"])
            DATA_SOURCE = "google_sheets"
            return DATA_SOURCE
        except Exception as e:
            print(f"[warn] gsheets sync failed ({e}), falling back to local CSV")
    for t in TABS:
        CACHE[t["id"]] = load_tab_from_local_csv(t["id"])
    DATA_SOURCE = "local_csv_fallback"
    return DATA_SOURCE


def write_batch_op(op_dict):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump([op_dict], tf, ensure_ascii=False)
        tmp_path = tf.name
    try:
        run_gsheets(["mutate", "batch", SPREADSHEET_ID, "-f", tmp_path, "--value-input", "RAW"])
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def export_to_flutter_json():
    if not CACHE:
        sync_all()
    existing = {}
    if FLUTTER_JSON.exists():
        with open(FLUTTER_JSON, encoding="utf-8") as f:
            existing = json.load(f)

    for t in TABS:
        tab_data = CACHE.get(t["id"], {"headers": [], "rows": []})
        headers = tab_data["headers"]
        items = []
        for row in tab_data["rows"]:
            obj = {}
            for i, h in enumerate(headers):
                val = row[i] if i < len(row) else ""
                if h in ("bobot_cf", "cf_pakar"):
                    try:
                        val = float(val)
                    except ValueError:
                        pass
                elif h == "skor_risiko":
                    try:
                        val = int(float(val))
                    except ValueError:
                        pass
                obj[h] = val
            items.append(obj)
        existing[t["json_key"]] = items

    FLUTTER_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(FLUTTER_JSON, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2)
    return str(FLUTTER_JSON)


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        if not path.exists():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        return json.loads(raw)

    def log_message(self, fmt, *args):
        print(f"[{self.command}] {self.path} -> {args[1] if len(args) > 1 else ''}")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            return self._send_file(PUBLIC_DIR / "index.html", "text/html; charset=utf-8")

        if path == "/api/meta":
            if not CACHE:
                sync_all()
            counts = {t["id"]: len(CACHE.get(t["id"], {}).get("rows", [])) for t in TABS}
            return self._send_json(200, {
                "spreadsheet_id": SPREADSHEET_ID,
                "spreadsheet_url": f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit",
                "source": DATA_SOURCE,
                "tabs": TABS,
                "counts": counts,
            })

        if path.startswith("/api/sheets/"):
            tab_id = urllib.parse.unquote(path[len("/api/sheets/"):])
            if tab_id not in TAB_MAP:
                return self._send_json(404, {"error": "Unknown tab"})
            if tab_id not in CACHE:
                sync_all()
            return self._send_json(200, {
                "tab": tab_id,
                "source": DATA_SOURCE,
                **CACHE[tab_id],
            })

        self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/sync":
            src = sync_all(force_sheets=True)
            counts = {t["id"]: len(CACHE.get(t["id"], {}).get("rows", [])) for t in TABS}
            return self._send_json(200, {"ok": True, "source": src, "counts": counts})

        if path == "/api/export-flutter":
            try:
                out_path = export_to_flutter_json()
                return self._send_json(200, {"ok": True, "path": out_path})
            except Exception as e:
                return self._send_json(500, {"error": str(e)})

        if path.startswith("/api/sheets/") and path.endswith("/row"):
            tab_id = urllib.parse.unquote(path[len("/api/sheets/"):-len("/row")])
            if tab_id not in TAB_MAP:
                return self._send_json(404, {"error": "Unknown tab"})
            body = self._read_body_json()
            row = [str(v) for v in body.get("row", [])]
            if not row:
                return self._send_json(400, {"error": "Empty row"})
            try:
                write_batch_op({"op": "append", "range": f"{tab_id}!A1", "data": [row]})
                CACHE.setdefault(tab_id, {"headers": [], "rows": []})["rows"].append(row)
                return self._send_json(200, {"ok": True, "row": row})
            except Exception as e:
                return self._send_json(500, {"error": str(e)})

        self.send_error(404)

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # PUT /api/sheets/<tab>/row/<row_index_0based>
        if path.startswith("/api/sheets/") and "/row/" in path:
            rest = path[len("/api/sheets/"):]
            tab_part, row_part = rest.split("/row/", 1)
            tab_id = urllib.parse.unquote(tab_part)
            if tab_id not in TAB_MAP:
                return self._send_json(404, {"error": "Unknown tab"})
            try:
                row_idx = int(row_part)
            except ValueError:
                return self._send_json(400, {"error": "Invalid row index"})
            body = self._read_body_json()
            row = [str(v) for v in body.get("row", [])]
            sheet_row_num = row_idx + 2  # +1 for 1-based, +1 for header row
            try:
                write_batch_op({
                    "op": "write",
                    "range": f"{tab_id}!A{sheet_row_num}",
                    "data": [row],
                })
                if tab_id in CACHE and 0 <= row_idx < len(CACHE[tab_id]["rows"]):
                    CACHE[tab_id]["rows"][row_idx] = row
                return self._send_json(200, {"ok": True, "row_num": sheet_row_num})
            except Exception as e:
                return self._send_json(500, {"error": str(e)})

        self.send_error(404)


if __name__ == "__main__":
    print(f"AlergiQ Backoffice listening on http://localhost:{PORT}")
    print(f"Target Google Sheet: https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.serve_forever()
