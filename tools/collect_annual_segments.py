"""Backfill and refresh reconciled annual product/segment disclosures and source texts."""
import argparse
import gzip
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from filing_research import open_store
from market_data import _csv, parse_segments, store_segments
import segment_markets
from tools.collect_research_filings import _blocks, get, write
from tools.filing_exhibits import links


def collect(data, exchanges, workers):
    cache = data.parent / ".cache" / "filing-research" / "texts"
    cache.mkdir(parents=True, exist_ok=True)
    listed = {r["cik"]: r for r in _csv(data / "universe.csv") if r["cik"]}
    roster = {cik: r for cik, r in listed.items() if not exchanges or r["exchange"] in exchanges}
    with open_store(data) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS annual_segment_review(
                      accession TEXT PRIMARY KEY, cik TEXT, source TEXT, report_end TEXT, segment_count INTEGER)""")
        db.execute("CREATE TABLE IF NOT EXISTS annual_segment_exhibits(accession TEXT PRIMARY KEY,version INTEGER DEFAULT 1)")
        if "version" not in {r[1] for r in db.execute("PRAGMA table_info(annual_segment_exhibits)")}:
            db.execute("ALTER TABLE annual_segment_exhibits ADD COLUMN version INTEGER DEFAULT 1")
        annuals = db.execute("""SELECT f.*,a.segment_count,a.report_end AS checked_end,e.version AS exhibits_checked FROM filings f
                 LEFT JOIN annual_segment_review a ON a.accession=f.accession
                 LEFT JOIN annual_segment_exhibits e ON e.accession=f.accession
                 WHERE f.active=1 AND f.form IN ('10-K','20-F','40-F')
                 ORDER BY f.filed DESC""")
        records=[]
        for row in annuals:
            if row["cik"] not in roster:
                continue
            text_path=cache/(row["accession"]+".json.gz")
            missing_rows=row["segment_count"] and not (data/row["cik"]/"segments.csv").is_file()
            needs_exhibits=row["form"]=="40-F" and not row["segment_count"] and (row["exhibits_checked"] or 0)<2
            if row["checked_end"]!=row["period"] or row["segment_count"] is None or not text_path.is_file() or missing_rows or needs_exhibits:
                records.append(dict(row))
    records.sort(key=lambda r: (roster[r["cik"]]["exchange"] == "Nasdaq", roster[r["cik"]]["exchange"] == "NYSE", roster[r["cik"]]["ticker"]))

    def review(record):
        raw = get(record["url"])
        path = cache / (record["accession"] + ".json.gz")
        if not path.is_file():
            blocks = _blocks(raw)
            if sum(map(len, blocks)) < 350:
                raise ValueError("unreadable annual report")
            write(path, gzip.compress(json.dumps(blocks, ensure_ascii=False).encode(), compresslevel=2))
        filing = {"url": record["url"], "report": record["period"]}
        rows = parse_segments(raw, filing)
        if rows or record["form"]!="40-F":
            return rows, filing["url"]
        index=filing["url"].rsplit("/",1)[0]+"/"+record["accession"]+"-index.htm"
        exhibits=links(get(index),filing["url"]) or links(raw,filing["url"])
        for item in exhibits:
            if item["url"].lower().endswith(".pdf"):
                continue
            rows=parse_segments(get(item["url"]),{**filing,"url":item["url"]})
            if rows:
                return rows,item["url"]
        return [],filing["url"]

    checked = 0
    populated = 0
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as pool, open_store(data) as db:
        for at in range(0, len(records), 16):
            chunk = records[at:at + 16]
            jobs = [(record, pool.submit(review, record)) for record in chunk]
            completed = []
            checked_exhibits = []
            for record, future in jobs:
                try:
                    rows,source = future.result()
                    store_segments(data / record["cik"], rows, record["period"], replace_equal=False)
                except (ValueError, OSError, RuntimeError) as exc:
                    errors.append((roster[record["cik"]]["ticker"], str(exc)[:100]))
                    continue
                completed.append((record["accession"], record["cik"], source, record["period"], len(rows)))
                if record["form"]=="40-F":
                    checked_exhibits.append((record["accession"],))
                checked += 1
                populated += bool(rows)
            with db:
                db.executemany("INSERT OR REPLACE INTO annual_segment_review VALUES(?,?,?,?,?)", completed)
                db.executemany("INSERT OR REPLACE INTO annual_segment_exhibits(accession,version) VALUES(?,2)",checked_exhibits)
            if at % 64 == 0 or at + len(chunk) == len(records):
                print(f"{checked}/{len(records)} annual filings reviewed, {populated} reconciled breakdowns, {len(errors)} retries", flush=True)
    segment_markets.update(data, listed)
    if errors:
        print(errors[:8], flush=True)
        raise RuntimeError(f"{len(errors)} source filings pending retry")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--exchange", action="append")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    collect(args.data, args.exchange, args.workers)
