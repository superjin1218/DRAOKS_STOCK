"""Build a compact, price-independent industry distribution index from audited local CSVs."""
import csv
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv,_write_csv,load_company
from statement_revenue import manifest as sales_manifest

FIELDS="ticker cik date source operating_margin roic price_date per pbr psr fundamentals_source pbr_fundamentals_source".split()


def build(data):
    universe=_csv(data/"universe.csv")
    file=data/"financials_10y.zip"
    results={}
    with zipfile.ZipFile(file) as archive:
        entries=json.loads(archive.read("manifest.json"))["issuers"]
        for s in universe:
            cik=s["cik"]
            if cik not in entries:
                continue
            with archive.open(cik+"/fundamentals.csv") as stream:
                last=next(reversed(list(csv.DictReader(io.TextIOWrapper(stream,encoding="utf-8-sig")))),None)
            if last:
                results[s["ticker"]]={**last,"ticker":s["ticker"],"cik":cik}
    corrected=sales_manifest(data).get("corrected",{})
    for s in universe:
        if s["cik"] and (s["cik"] in corrected or (data/"prices"/(s["ticker"]+".csv")).exists()):
            points=load_company(s["ticker"],s["cik"],data).get("fundamentals",[])
            if points:
                results[s["ticker"]]={**points[-1],"ticker":s["ticker"],"cik":s["cik"]}
    _write_csv(data/"industry_metrics.csv",FIELDS,results.values())
    return len(results)


if __name__=="__main__":
    print(build(ROOT/"data"),"issuers and share classes",flush=True)
