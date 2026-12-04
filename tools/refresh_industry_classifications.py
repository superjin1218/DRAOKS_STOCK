"""Refresh source-based issuer roles; publish each specialist batch as it becomes available."""
import argparse
from contextlib import contextmanager
import runpy
import sqlite3
import time
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import classification_review
import industry_roles
import research


@contextmanager
def claim(graph):
    db=sqlite3.connect(graph.parent/"classification-refresh-lock.sqlite3",timeout=.1)
    try:
        try:db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):raise SystemExit(75) from exc
            raise
        yield
    finally:db.close()


def refresh(data,graph):
    industry_roles.promote_listed_sources(data)
    jobs=(("collect_registration_filings",()),("collect_annual_segments",()),("review_listed_businesses",()),("collect_sector_evidence",()),("collect_bank_peers",("--sector-history",)),("build_mineral_roles",()),("review_reit_portfolios",()),("build_shell_roles",("--fetch",)),("screen_semiconductor_roles",("--publish",)),
          ("build_healthcare_roles",()),("build_software_roles",()),("collect_operating_peers",()),("screen_transport_finance_cx",("--verify",)),
          ("collect_product_passages",("--graph",str(graph))),("classify_filing_passages",("--graph",str(graph))),("verify_market_labels",("--graph",str(graph))))
    failures=[]
    for name,extra in jobs:
        marker=graph.parent/(name+".classification-updated")
        if marker.is_file() and time.time()-marker.stat().st_mtime<86400:continue
        previous=sys.argv
        try:
            sys.argv=[str(ROOT/"tools"/(name+".py")),"--data",str(data),*extra]
            runpy.run_path(sys.argv[0],run_name="__main__")
        except (OSError,RuntimeError,ValueError) as exc:
            print(name,str(exc),flush=True)
            failures.append(name)
            continue
        finally:sys.argv=previous
        with research._connection(graph) as db:research.load_taxonomies(db,data,research.ROLE_TAXONOMIES)
        classification_review.record_history(data)
        marker.touch()
    if failures:raise RuntimeError("다음 수집 재시도 대상 "+", ".join(failures))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--graph",type=Path,default=ROOT/".local"/"folio.sqlite3")
    args=parser.parse_args()
    with claim(args.graph):refresh(args.data,args.graph)
