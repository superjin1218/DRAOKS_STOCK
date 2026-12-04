"""Upgrade saved provider outcomes without refreshing or changing any published estimates."""
import argparse
from collections import Counter
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import consensus_retry as retry
from consensus import SCHEMA
from market_data import _read_json, _write_json


def migrate(data,write=False):
    paths=sorted((data/"consensus").glob("*.json"))
    # The earlier collector recorded the HTTP 429 but discarded its header. Apply a conservative
    # cooldown once using the latest actual response, never the timestamp of a skipped lookup.
    latest={}
    for path in paths:
        raw=_read_json(path)
        if raw.get("schema")!=SCHEMA or "provider_states" in raw:continue
        for key,err in raw.get("errors",{}).items():
            if key in retry.HOSTS and str(err).startswith("429 Client Error"):
                latest[key]=max(latest.get(key,0),raw.get("checked_epoch",0))
    holds=retry.gates(data)
    for key,stamp in latest.items():
        host=retry.HOSTS[key]
        until=stamp+retry.FALLBACK_SECONDS
        if until<=time.time() or until<=holds.get(host,(0,""))[0]:continue
        basis="기존 HTTP 429 · 서버 시각 미기록 · 1시간 기본 대기"
        holds[host]=(until,basis)
        if write:retry.embargo(data,host,until,basis)
    counts=Counter()
    changed=0
    for path in paths:
        raw=_read_json(path)
        if raw.get("schema")!=SCHEMA:continue
        upgraded={**raw,"provider_states":retry.states(raw),**retry.inspect(raw,holds)}
        counts[upgraded["status"]]+=1
        if upgraded!=raw:
            changed+=1
            if write:_write_json(path,upgraded)
    return dict(snapshots=sum(counts.values()),status=dict(counts),changed=changed,written=write)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=Path("data"))
    parser.add_argument("--write",action="store_true",help="Apply after stopping the previous collector.")
    args=parser.parse_args()
    print(migrate(args.data,args.write))
