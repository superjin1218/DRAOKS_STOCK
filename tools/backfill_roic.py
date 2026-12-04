"""Merge newly mapped SEC facts into already collected issuers and update their saved ROIC."""
import csv
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from market_data import FACT_FIELDS, FUND_FIELDS, TAGS, _csv, _write_csv, financial_rows


def backfill(data):
    metrics = set(TAGS) - {"income","operating_income","revenue","shares","split","preferred"}
    metrics.update({"statement_borrowings","statement_borrowings_no_current_caption"})
    before = after = count = quarters = 0
    with zipfile.ZipFile(data/"financials_10y.zip") as archive:
        members = set(archive.namelist())
        for path in data.glob("*/facts.csv"):
            source_time = path.stat().st_mtime_ns
            folder = path.parent
            original = _csv(path)
            name = folder.name + "/facts.csv"
            rows = list(original)
            if name in members:
                def key(r):
                    return tuple(r[k] for k in ("metric","start","end","filed","currency"))
                existing = {key(r) for r in original}
                with archive.open(name) as file:
                    for r in csv.DictReader(io.TextIOWrapper(file,encoding="utf-8-sig")):
                        if r["metric"] in metrics and key(r) not in existing:
                            rows.append(r)
            current = _csv(folder/"fundamentals.csv")
            inputs = rows + _csv(folder/"supplemental_facts.csv")
            calculated = {r["date"]:r for r in financial_rows(inputs,{}, {})}
            if not calculated:
                continue
            by_currency = {}
            # Preserve every cached price, share basis and point-in-time valuation field.
            records = []
            for r in current:
                new = calculated.pop(r["date"],None)
                if new is None or new["currency"] != r["currency"]:
                    unit = r["currency"]
                    if unit not in by_currency:
                        series = financial_rows([v for v in inputs if v["currency"] in {unit,"shares","pure"}],{}, {})
                        by_currency[unit] = {v["date"]:v for v in series}
                    new = by_currency[unit].get(r["date"])
                if new:
                    r["roic"], r["roic_status"] = new["roic"], new["roic_status"]
                else:
                    r["roic"], r["roic_status"] = None, "해당 보고 통화·분기 공시 입력 부족"
                records.append(r)
            records.extend(calculated.values())
            records.sort(key=lambda r:r["date"])
            if path.stat().st_mtime_ns != source_time:
                raise RuntimeError(f"Collector updated {folder.name}; retry after its job completes")
            old_count = sum(r["roic"] not in (None,"") for r in _csv(folder/"fundamentals.csv"))
            if len(rows) != len(original):
                _write_csv(path,FACT_FIELDS,rows)
            _write_csv(folder/"fundamentals.csv",FUND_FIELDS,records)
            before += old_count
            after += sum(r["roic"] not in (None,"") for r in records)
            quarters += len(records)
            count += 1
    return dict(issuers=count,quarters=quarters,roic_before=before,roic_after=after)


if __name__ == "__main__":
    print(json.dumps(backfill(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/"data")))
