"""Recover complete SEC submissions from a daily dissemination archive, one day on disk at a time."""
import argparse
from contextlib import closing
from datetime import date,timedelta
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tarfile
import time

import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_window import NAME,bounds,connection,initialize
from tools.collect_filing_window import ACC,HEADERS,inspect_remote
from tools.collect_research_filings import retry_seconds


def fetch_day(folder,day):
    y,m,_=map(int,day.split("-"))
    leaf=day.replace("-","")+".nc.tar.gz"
    target=folder/leaf
    if target.is_file():return target
    part=folder/(leaf+".part")
    resume=part.stat().st_size if part.is_file() else 0
    headers={**HEADERS,"Accept-Encoding":"identity"}
    if resume:headers["Range"]=f"bytes={resume}-"
    url=f"https://www.sec.gov/Archives/edgar/Feed/{y}/QTR{(m-1)//3+1}/{leaf}"
    with requests.get(url,headers=headers,stream=True,timeout=(15,90)) as response:
        if response.status_code==416 and resume and response.headers.get("Content-Range")==f"bytes */{resume}":
            part.replace(target)
            return target
        response.raise_for_status()
        if response.status_code==206:
            content_range=response.headers.get("Content-Range","")
            if not content_range.startswith(f"bytes {resume}-"):
                raise ValueError("SEC 일괄파일 이어받기 위치 불일치")
        elif resume:
            resume=0
        expected=int(response.headers.get("Content-Length") or 0)
        if expected and shutil.disk_usage(folder).free<expected:
            raise OSError("SEC 일괄파일 임시 저장 공간 부족")
        with part.open("ab" if resume else "wb") as stream:
            for chunk in response.iter_content(1024*1024):stream.write(chunk)
        if expected and part.stat().st_size!=resume+expected:raise OSError("SEC 일괄파일 일부 수신")
    part.replace(target)
    return target


def restore(db,data,cache,day,path):
    # Effective filing dates around holidays and after-hours acceptances can differ from the feed date.
    current=date.fromisoformat(day)
    records={}
    for row in db.execute("""SELECT f.* FROM filings f WHERE filed BETWEEN ? AND ?
        AND (manifest=0 OR body=0 OR exhibits!=extracted)
        AND EXISTS(SELECT 1 FROM issuers i WHERE i.issuer=f.issuer)""",
        ((current-timedelta(days=8)).isoformat(),(current+timedelta(days=8)).isoformat())):
        records.setdefault(row["accession"],[]).append(dict(row))
    matched=processed=0
    with tarfile.open(path,mode="r|gz") as archive:
        for member in archive:
            name=member.name.removeprefix("./")
            if not member.isfile() or not name.endswith(".nc") or not ACC.fullmatch(name[:-3]):
                continue
            group=records.pop(name[:-3],())
            if not group:continue
            raw=archive.extractfile(member).read()
            if len(raw)!=member.size:raise OSError("SEC 일괄파일의 원문 길이 불일치")
            for rec in group:
                matched+=1
                try:
                    processed+=int(inspect_remote(db,data,cache,rec,fetch=lambda _,raw=raw:raw))
                except (RuntimeError,ValueError,sqlite3.Error,OSError) as exc:
                    with db:
                        db.execute("UPDATE filings SET error=?,retry_after=? WHERE issuer=? AND accession=?",
                            (str(exc)[:300],int(time.time())+3600,rec["issuer"],rec["accession"]))
                if matched%100==0:
                    print(day,"일괄 원문",matched,"건 처리",flush=True)
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='feed_days'").fetchone():
                        with db:
                            db.execute("UPDATE feed_days SET matched=?,processed=? WHERE day=? AND status='reading'",
                                       (matched,processed,day))
    return matched,processed


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--date",type=date.fromisoformat,help="Restore one specific public filing day")
    p.add_argument("--once",action="store_true")
    args=p.parse_args()
    cache=args.data.resolve().parent/".cache"/"filing-research"
    folder=cache/"window-feeds"
    folder.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(folder/"worker.lock.sqlite3",timeout=.2)) as lock:
        try:lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):raise SystemExit(75) from exc
            raise
        with closing(connection(args.data/NAME)) as db:
            initialize(db)
            db.execute("""CREATE TABLE IF NOT EXISTS feed_days(day TEXT PRIMARY KEY,status TEXT,download_bytes INTEGER,
                matched INTEGER,processed INTEGER,note TEXT,retry_after INTEGER)""")
            while True:
                available=next((p for p in folder.iterdir() if re.fullmatch(r"\d{8}\.nc\.tar\.gz",p.name)),None)
                if available and args.date and available.name[:8]!=args.date.strftime("%Y%m%d"):
                    available=None
                hold=db.execute("SELECT value FROM progress WHERE key='feed_hold'").fetchone()
                if not available and hold and float(hold[0])>time.time():
                    if args.once or args.date:return
                    time.sleep(60)
                    continue
                day=args.date.isoformat() if args.date else None
                retained=available.name[:8] if available else next((p.name[:8] for p in folder.iterdir() if re.fullmatch(r"\d{8}\.nc\.tar\.gz\.part",p.name)),None)
                if not day and retained:
                    day=date.fromisoformat(retained).isoformat()
                    retry=db.execute("SELECT retry_after,status FROM feed_days WHERE day=?",(day,)).fetchone()
                    if available and retry and retry[1]=="read":
                        try:available.unlink()
                        except PermissionError:time.sleep(5)
                        continue
                    if not available and retry and retry[0]>time.time():
                        if args.once:return
                        time.sleep(60)
                        continue
                if not day:
                    row=db.execute("""SELECT filed FROM filings f WHERE filed BETWEEN ? AND ?
                        AND (manifest=0 OR body=0 OR exhibits!=extracted) AND accession NOT LIKE 'FDIC-%'
                        AND NOT EXISTS(SELECT 1 FROM feed_days d WHERE d.day=f.filed AND (d.status='read' OR d.retry_after>?))
                        ORDER BY filed DESC LIMIT 1""",(*bounds(),time.time())).fetchone()
                    if row:day=row[0]
                if not day:
                    if args.once:return
                    time.sleep(60)
                    continue
                path=None
                try:
                    path=fetch_day(folder,day)
                    with db:
                        db.execute("INSERT OR REPLACE INTO feed_days VALUES(?,'reading',?,0,0,'',0)",(day,path.stat().st_size))
                    matched,processed=restore(db,args.data,cache,day,path)
                    with db:
                        note=f"본문·첨부 추가 검토 {matched-processed}건은 개별 재시도" if matched>processed else ""
                        db.execute("INSERT OR REPLACE INTO feed_days VALUES(?,'read',?,?,?,?,0)",
                                   (day,path.stat().st_size,matched,processed,note))
                    print(day,"일괄파일 검토",matched,processed,flush=True)
                    # This path is the cache-only copy downloaded by this worker for one filing day.
                    try:path.unlink()
                    except PermissionError:pass
                except (OSError,ValueError,RuntimeError,sqlite3.Error,tarfile.TarError,EOFError,requests.RequestException) as exc:
                    if path and isinstance(exc,(tarfile.ReadError,EOFError)):
                        path.unlink(missing_ok=True)
                    with db:
                        delay=3600
                        response=getattr(exc,"response",None)
                        if response is not None and response.status_code in {403,429,503}:
                            delay=max(delay,retry_seconds(response.headers.get("Retry-After")))
                            db.execute("INSERT OR REPLACE INTO progress VALUES('feed_hold',?)",(str(time.time()+delay),))
                        db.execute("INSERT OR REPLACE INTO feed_days VALUES(?,'retry',0,0,0,?,?)",
                                   (day,str(exc)[:300],int(time.time())+delay))
                    print(day,"일괄파일 재시도",str(exc)[:200],flush=True)
                    # Keep at most one partially restored/downloaded large archive.
                    if path or (folder/(day.replace("-","")+".nc.tar.gz.part")).is_file() or "공간 부족" in str(exc):
                        if args.once or args.date:return
                        time.sleep(60)
                        continue
                if args.once or args.date:return


if __name__=="__main__":
    main()
