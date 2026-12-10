"""Write a SynthWorld to disk as the heterogeneous files an analyst would receive, plus ground truth."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from atlas.synth.generator import SynthWorld

# source name -> (file name, format)
FILES: dict[str, tuple[str, str]] = {
    "locations": ("locations.csv", "csv"),
    "civil_registry": ("civil_registry.csv", "csv"),
    "hr_feed": ("hr_feed.json", "json"),
    "corporate_registry": ("corporate_registry.xml", "xml"),
    "supplier_master": ("supplier_master.csv", "csv"),
    "infrastructure": ("infrastructure.csv", "csv"),
    "assets": ("assets.csv", "csv"),
    "events": ("events.json", "json"),
    "transactions": ("transactions.csv", "csv"),
    "ownership_filings": ("ownership_filings.csv", "csv"),
    "operations_feed": ("operations_feed.csv", "csv"),
    "documents": ("documents.json", "json"),
}


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    cols: list[str] = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if v is None else v) for k, v in r.items()})


def _write_xml(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<registry>\n')
        for r in rows:
            f.write("  <company>\n")
            for k, v in r.items():
                if v is not None:
                    f.write(f"    <{k}>{escape(str(v))}</{k}>\n")
            f.write("  </company>\n")
        f.write("</registry>\n")


def write_world(world: SynthWorld, out_dir: str | Path) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for source, rows in world.sources.items():
        name, fmt = FILES[source]
        if fmt == "csv":
            _write_csv(out / name, rows)
        elif fmt == "xml":
            _write_xml(out / name, rows)
        else:
            (out / name).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    truth = {
        "record_truth": world.record_truth,
        "kinds": world.kinds,
        "planted_anomalies": world.planted_anomalies,
        "doc_mentions": world.doc_mentions,
    }
    (out / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
    manifest = {
        "SYNTHETIC": True,
        "seed": world.config.seed,
        "config": world.config.__dict__,
        "stats": world.stats(),
        "files": {s: FILES[s][0] for s in world.sources},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")
    return manifest
