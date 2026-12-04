"""Resume the three-year document register, keeping historical evidence out of current memberships."""
import argparse
import binascii
import csv
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from contextlib import closing, nullcontext
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from zipfile import BadZipFile, ZipFile

import requests
from lxml import etree
from pypdf.errors import PyPdfError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from filing_window import NAME, bounds, connection, initialize, publish_totals
from filing_terms import extract as extract_terms
from tools.collect_research_filings import HEADERS, _blocks, get, write

BULK = "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/"
ACC = re.compile(r"\d{10}-\d{2}-\d{6}")
LEAF = re.compile(r"(?!\.{1,2}$)(?!.*%(?:2f|5c|2e))[A-Za-z0-9_.%+~-]+",re.I)
ANNUALS = {"10-K","10-Q","20-F","40-F","N-CSR"}
REGISTRATIONS = {"S-1","F-1","S-3","F-3","S-4","F-4","N-2","20FR12B"}
PILOTS = {"CCL","AXTI","QURE","AAPL"}
EFR = "https://efr.fdic.gov/fcxweb/efr/index.html"
ANALYSIS = 3


def important(form):
    base = form.removesuffix("/A")
    if base in ANNUALS:
        return 0
    if base in {"8-K","6-K"} or base in REGISTRATIONS or base.startswith("424B"):
        return 1
    return 2 if base in {"3","4","5","DEF 14A","SC 13D","SCHEDULE 13D"} else 3


def download_bulk(cache):
    path = cache / "submissions.zip"
    # The file is recompiled nightly. Leave the previous validated archive intact on failure.
    headers = dict(HEADERS)
    if path.is_file():
        from email.utils import formatdate
        headers["If-Modified-Since"] = formatdate(path.stat().st_mtime, usegmt=True)
    with requests.get(BULK, headers=headers, stream=True, timeout=(15,90)) as response:
        if response.status_code == 304:
            return path
        response.raise_for_status()
        part = path.with_suffix(".zip."+str(os.getpid())+".part")
        try:
            with part.open("wb") as handle:
                for chunk in response.iter_content(1024*1024):
                    handle.write(chunk)
            with ZipFile(part) as check:
                check.getinfo("CIK0000320193.json")
            if stamp := response.headers.get("Last-Modified"):
                epoch = parsedate_to_datetime(stamp).timestamp()
                os.utime(part, (epoch,epoch))
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
    return path


def rows(table, cik, start, end):
    required = ["accessionNumber","filingDate","form"]
    if not all(isinstance(table.get(k), list) for k in required):
        raise ValueError("불완전한 SEC 제출 목록")
    n = len(table[required[0]])
    cols = [table.get(k, [""]*n) for k in required + ["primaryDocument","reportDate"]]
    if any(len(col)!=n for col in cols):
        raise ValueError("SEC 제출 목록 열 길이 불일치")
    for acc, filed, form, primary, period in zip(*cols):
        if not ACC.fullmatch(acc) or not re.fullmatch(r"\d{4}-\d\d-\d\d",filed) or not form:
            raise ValueError("SEC 제출 식별자 또는 제출일 오류")
        if start <= filed <= end:
            leaf = (primary or "").rsplit("/",1)[-1]
            folder = ARCHIVE+cik+"/"+acc.replace("-","")+"/"
            yield (cik,acc,filed,form,period,folder+(leaf if LEAF.fullmatch(leaf) else acc+"-index.htm"),important(form))


UPSERT = """INSERT INTO filings(issuer,accession,filed,form,period,url,priority) VALUES(?,?,?,?,?,?,?)
    ON CONFLICT(issuer,accession) DO UPDATE SET filed=excluded.filed,form=excluded.form,
        period=excluded.period,url=excluded.url,priority=excluded.priority
    WHERE filings.url!=excluded.url OR filings.filed!=excluded.filed OR filings.form!=excluded.form
       OR filings.period!=excluded.period"""


def index_issuer(db, cache, archive, bulk_stamp, issuer, start, end):
    cik = issuer["cik"]
    fname = "CIK"+cik.zfill(10)+".json"
    source = "https://data.sec.gov/submissions/"+fname
    local = cache / "submissions" / (cik+".json.gz")
    local_time = local.stat().st_mtime if local.is_file() else 0
    available = archive and fname in archive.NameToInfo
    last_update = max(local_time, bulk_stamp if available else 0)
    stamp = str((start,end,last_update,bulk_stamp))
    prior = db.execute("SELECT stamp,status,observed_through FROM issuers WHERE issuer=?",(cik,)).fetchone()
    if prior and prior["stamp"]==stamp and prior["status"]=="indexed":
        return
    if available and bulk_stamp >= local_time:
        raw = json.loads(archive.read(fname))
    elif local_time:
        raw = json.loads(gzip.decompress(local.read_bytes()))
    else:
        raw = json.loads(get(source))
        (cache/"submissions").mkdir(exist_ok=True)
        write(local,gzip.compress(json.dumps(raw).encode()))
        last_update = time.time()
    if int(raw.get("cik",-1))!=int(cik):
        raise ValueError("회사 CIK 불일치")
    filings = raw["filings"]
    records = list(rows(filings["recent"],cik,start,end))
    problems = []
    for f in filings.get("files",[]):
        if f.get("filingTo","9999-12-31") < start or f.get("filingFrom","") > end:
            continue
        page = f.get("name","")
        if not re.fullmatch(re.escape(fname[:-5])+r"-submissions-\d{3,}\.json",page):
            problems.append("과거 목록 파일명 확인 필요")
            continue
        try:
            if archive and page in archive.NameToInfo:
                historical = json.loads(archive.read(page))
            else:
                cached = cache / "submissions" / (page+".gz")
                if cached.is_file():
                    historical = json.loads(gzip.decompress(cached.read_bytes()))
                else:
                    content = get("https://data.sec.gov/submissions/"+page)
                    historical = json.loads(content)
                    write(cached,gzip.compress(content))
            records.extend(rows(historical,cik,start,end))
        except (ValueError, OSError, requests.RequestException, RuntimeError) as exc:
            problems.append(page+" "+str(exc)[:100])
    # EDGAR's bulk timestamp is publication time, not the last trading day's close.
    observed = datetime.fromtimestamp(last_update,timezone.utc).isoformat(timespec="minutes")
    if prior and prior["status"]=="indexed" and observed<prior["observed_through"]:
        return
    if prior and not problems and observed>=prior["observed_through"]:
        # Only a fully enumerated issuer snapshot may confirm a later SEC withdrawal or correction.
        known={r[0] for r in db.execute("SELECT accession FROM filings WHERE issuer=? AND filed BETWEEN ? AND ?",
                                        (cik,start,end)) if not r[0].startswith("FDIC-")}
        removed=known-{r[1] for r in records}
        if removed:
            for table in ("exhibits","excerpts","terms","filings"):
                db.executemany(f"DELETE FROM {table} WHERE issuer=? AND accession=?",((cik,acc) for acc in removed))
    db.executemany(UPSERT,records)
    db.execute("INSERT OR REPLACE INTO issuers VALUES(?,?,?,?,?,?,?)",
        (cik,issuer["ticker"],"partial" if problems else "indexed",observed,source," / ".join(problems),stamp))


def bank_index(db, issuer, bank, start, end, disclosure_note=""):
    from tools.collect_bank_peers import endpoint
    key = issuer["cik"] or issuer["ticker"]
    cert = bank["cert"]
    params = dict(filters=f'CERT:{cert} AND REPDTE:[{start.replace("-","")} TO {end.replace("-","")}]',
                  sort_by="REPDTE",sort_order="DESC",limit=100)
    url = endpoint("financials",**params)
    record = json.loads(get(url))
    periods = [p["data"] for p in record["data"]]
    if not periods or len(periods)!=int(record["meta"]["total"]):
        raise ValueError("FDIC 분기 공시 목록 불완전")
    for item in periods:
        if str(item["CERT"]) != cert:
            raise ValueError("FDIC 기관번호 불일치")
        day = str(item["REPDTE"])
        period = date.fromisoformat(day[:4]+"-"+day[4:6]+"-"+day[6:]).isoformat()
        if not start<=period<=end:
            raise ValueError("FDIC 회계기간 불일치")
        link = endpoint("financials",filters=f"CERT:{cert} AND REPDTE:{day}",limit=1)
        db.execute(UPSERT,(key,"FDIC-"+cert+"-"+day,period,"FDIC 분기 재무 원표",period,link,0))
        db.execute("INSERT OR REPLACE INTO regulator_financials VALUES(?,?,?,?)",
                   (key,period,link,json.dumps(item,ensure_ascii=False,separators=(",",":"))))
        db.execute("UPDATE filings SET body=1,manifest=1,analysis=1 WHERE issuer=? AND accession=?",
                   (key,"FDIC-"+cert+"-"+day))
    note=f"FDIC BankFind 분기 재무 원표 {len(periods)}건은 보고기말 기준입니다. {disclosure_note}"
    prior=db.execute("SELECT status,source,note,observed_through FROM issuers WHERE issuer=?",(key,)).fetchone()
    if prior and prior["source"].startswith("https://data.sec.gov/"):
        note += " SEC 제출목록 병합. "+prior["note"]
    db.execute("INSERT OR REPLACE INTO issuers VALUES(?,?,?,?,?,?,?)",
               (key,issuer["ticker"],"regulator",datetime.now(timezone.utc).isoformat(timespec="minutes"),url,note,end))


def seed_legacy(db, data):
    path=data/"filing_research.sqlite3"
    if not path.is_file():
        return
    with closing(connection(path,readonly=True)) as legacy:
        records=legacy.execute("""SELECT cik,accession,url FROM filings WHERE status='reviewed'
                              ORDER BY cik,accession""")
        while batch:=records.fetchmany(1000):
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.executemany("UPDATE filings SET body=1 WHERE issuer=? AND accession=? AND url=? AND body=0",batch)
        records=legacy.execute("""SELECT f.cik,x.accession,x.url,x.description,x.status='reviewed'
            FROM reviewed_exhibits x JOIN filings f ON f.accession=x.accession ORDER BY f.cik,x.accession""")
        while batch:=records.fetchmany(1000):
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.executemany("""INSERT INTO exhibits SELECT ?,?,?,?,?
                    WHERE EXISTS(SELECT 1 FROM filings WHERE issuer=? AND accession=? AND manifest=0)
                    ON CONFLICT(issuer,accession,url) DO UPDATE SET reviewed=excluded.reviewed
                    WHERE excluded.reviewed>reviewed""",(tuple(r)+(r[0],r[1]) for r in batch))
        with db:
            db.execute("""UPDATE filings SET exhibits=e.n,extracted=e.checked FROM
                (SELECT issuer,accession,COUNT(*) n,SUM(reviewed) checked FROM exhibits GROUP BY issuer,accession) e
                WHERE filings.issuer=e.issuer AND filings.accession=e.accession AND filings.manifest=0
                AND (filings.exhibits!=e.n OR filings.extracted!=e.checked)""")


def inventory(db,data,cache,refresh=False):
    start,end = bounds()
    roster = list(csv.DictReader((data/"universe.csv").open(encoding="utf-8-sig")))
    companies={r["cik"] or r["ticker"]:r for r in reversed(roster)}
    fdic_path=data/"fdic_bank_review.csv"
    banks={r["ticker"]:r for r in csv.DictReader(fdic_path.open(encoding="utf-8-sig"))} if fdic_path.exists() else {}
    bank_note=""
    if banks:
        try:
            response=requests.get(EFR,headers=HEADERS,timeout=(6,12))
            response.raise_for_status()
            bank_note="증권·내부자 신고의 별도 FDIC EFR 목록은 분기 Call Report 집계에서 제외합니다."
        except requests.RequestException as exc:
            bank_note="FDIC EFR 증권·내부자 원문 목록 연결 실패 ("+type(exc).__name__+"), 다음 수집 때 재조회합니다."
    with db:
        db.execute("CREATE TEMP TABLE IF NOT EXISTS current_roster(issuer TEXT PRIMARY KEY)")
        db.execute("DELETE FROM current_roster")
        db.executemany("INSERT INTO current_roster VALUES(?)",((k,) for k in companies))
        db.execute("DELETE FROM issuers WHERE issuer NOT IN (SELECT issuer FROM current_roster)")
        db.executemany("INSERT OR IGNORE INTO issuers VALUES(?,?,'pending','','','','')",
                       ((k,r["ticker"]) for k,r in companies.items()))
    archive_path=cache/"submissions.zip"
    if refresh or not archive_path.is_file():
        try:
            download_bulk(cache)
        except (ValueError,OSError,BadZipFile,requests.RequestException) as exc:
            print("SEC bulk:",str(exc)[:180],flush=True)
    try:
        source_archive=ZipFile(archive_path) if archive_path.is_file() else nullcontext(None)
    except BadZipFile as exc:
        print("SEC bulk cache:",str(exc),flush=True)
        source_archive=nullcontext(None)
    with source_archive as archive:
        stamp=archive_path.stat().st_mtime if archive else 0
        for i,(key,item) in enumerate(sorted(companies.items(),key=lambda kv:(kv[1]["ticker"] not in PILOTS,kv[1]["ticker"]))):
            try:
                if item["cik"]:
                    index_issuer(db,cache,archive,stamp,item,start,end)
                elif item["ticker"] not in banks:
                    raise ValueError("공시기관 식별자 확인 필요")
                if item["ticker"] in banks:
                    bank_index(db,item,banks[item["ticker"]],start,end,bank_note)
            except (ValueError,KeyError,RuntimeError,OSError,requests.RequestException) as exc:
                db.execute("UPDATE issuers SET status='partial',note=?,stamp='' WHERE issuer=?",(str(exc)[:250],key))
            if i%40==0:
                db.commit()
            if i%500==0:
                print("issuers",i+1,"/",len(companies),flush=True)
    db.commit()
    seed_legacy(db,data)
    from tools.index_filing_receipts import refresh as structured_receipts
    structured_receipts(db,data)
    publish_totals(db)
    with db:
        db.execute("INSERT OR REPLACE INTO progress VALUES('inventory_at',?)",(str(time.time()),))


def document_parts(content, rec):
    acc=rec["accession"]
    # A complete SEC submission is one request containing the primary and every filed exhibit.
    if content.startswith(b"<SUBMISSION>"):
        content=content.replace(b"\r\n",b"\n").replace(b"\r",b"\n")
        valid=(b"<ACCESSION-NUMBER>"+acc.encode()+b"\n" in content[:1024] and b"</SUBMISSION>" in content[-512:])
        count=re.search(rb"<PUBLIC-DOCUMENT-COUNT>\s*(\d+)",content[:30000])
    else:
        valid=acc.encode() in content[:1024] and b"</SEC-DOCUMENT>" in content[-512:]
        count=re.search(rb"PUBLIC DOCUMENT COUNT:\s*(\d+)",content[:30000])
    if not valid or not count:
        raise ValueError("SEC 전체 제출 원문 식별 실패")
    documents=list(re.finditer(rb"(?mis)^<DOCUMENT>\s*(.*?)^</DOCUMENT>",content))
    if len(documents)!=int(count[1]) or not documents:
        raise ValueError("SEC 첨부 문서 수 불일치")
    result=[]
    folder=ARCHIVE+rec["issuer"]+"/"+acc.replace("-","")+"/"
    for i, match in enumerate(documents):
        blob=match[1]
        head,sep,body=blob.partition(b"<TEXT>")
        kind=re.search(rb"(?mi)^<TYPE>([^\r\n]+)",head)
        leaf=re.search(rb"(?mi)^<FILENAME>([^\r\n]+)",head)
        if not kind:
            raise ValueError("SEC 문서 종류 미확인")
        kind=kind[1].decode("ascii","replace").strip().upper()
        # The SEC also packages the rendered primary as generated XBRL, images and spreadsheet data.
        # Use document type, not filename extension, so a substantive XML ownership filing is read.
        if i and (kind in {"GRAPHIC","ZIP","XML","JSON","EXCEL","XBRL","EXTRACTED XBRL INSTANCE DOCUMENT"}
                  or kind.startswith(("EX-101","EX-104"))):
            continue
        name=leaf[1].decode("ascii","replace").strip() if leaf else ""
        if not sep or not LEAF.fullmatch(name) or b"</TEXT>" not in body:
            raise ValueError("SEC 첨부 원문 경로 확인 필요")
        result.append((folder+name,kind,body.rsplit(b"</TEXT>",1)[0].strip()))
    return result


OCR_MARKER="[OCR 전사 · 수치는 원본 대조 전]"


def pdf_blocks(raw,cache):
    from pypdf import PdfReader
    document=None
    try:
        document=PdfReader(io.BytesIO(raw))
        values=[page.extract_text() or "" for page in document.pages]
    except (PyPdfError,ValueError,IndexError):
        values=[]
    if values and all(len(text.strip())>=15 for text in values):
        return values
    try:
        import pymupdf
    except ImportError:
        if not values or any(len(v.strip())<15 and page.images for v,page in zip(values,document.pages)):
            raise ValueError("이미지 PDF 원문 OCR 대기")
        return values
    used=False
    checked_weights=False
    with pymupdf.open(stream=raw,filetype="pdf") as pdf:
        if len(values)!=len(pdf):
            values=[""]*len(pdf)
        for i,page in enumerate(pdf):
            if len(values[i].strip())>=15:continue
            values[i]=page.get_text()
            if len(values[i].strip())>=15:continue
            # Filings can encode all letters as vector paths, with no image object or selectable text.
            preview=page.get_pixmap(matrix=pymupdf.Matrix(.3,.3),colorspace=pymupdf.csGRAY,alpha=False)
            marks=sum(pixel<230 for pixel in preview.samples)
            if marks<max(8,len(preview.samples)//2000):
                continue
            tessdata=cache/"tessdata" if cache else None
            if tessdata is None:raise ValueError("이미지 PDF 원문 OCR 대기")
            tessdata.mkdir(exist_ok=True)
            weights=tessdata/"eng.traineddata"
            digest="7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
            if not checked_weights and (not weights.is_file() or hashlib.sha256(weights.read_bytes()).hexdigest()!=digest):
                uri=("https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
                     "87416418657359cb625c412a48b6e1d6d41c29bd/eng.traineddata")
                model=requests.get(uri,headers=HEADERS,timeout=(10,35))
                model.raise_for_status()
                if hashlib.sha256(model.content).hexdigest()!=digest:raise ValueError("OCR 언어 모델 검증 실패")
                write(weights,model.content)
            checked_weights=True
            textpage=page.get_textpage_ocr(language="eng",dpi=160,full=True,tessdata=str(tessdata))
            values[i]=page.get_text(textpage=textpage)
            if len(values[i].strip())<15:
                raise ValueError(f"이미지 PDF {i+1}쪽 OCR 결과 검토 필요")
            used=True
    return [OCR_MARKER,*values] if used else values


def blocks_for(url, raw,cache=None):
    if url.lower().endswith(".pdf"):
        if not raw.startswith(b"%PDF"):
            encoded=re.search(rb"(?mis)^begin [0-7]{3} [^\n]+\n(.*?)^end\s*$",raw)
            if not encoded:
                raise ValueError("PDF 첨부 인코딩 확인 필요")
            # SEC encoders can append a nonzero pad character to the final UU line.
            raw=b"".join(binascii.a2b_uu(line[:(((line[0]-32)&63)*4+5)//3])
                         for line in encoded[1].splitlines() if line.strip())
        if not raw.startswith(b"%PDF") or b"%%EOF" not in raw[-4096:]:
            raise ValueError("PDF 원본 시작·종료 표식 확인 필요")
        values=pdf_blocks(raw,cache)
    elif url.lower().endswith(".xml"):
        raw=raw.removeprefix(b"<XML>").removesuffix(b"</XML>").strip()
        root=etree.fromstring(raw,etree.XMLParser(huge_tree=True,resolve_entities=False,no_network=True))
        values=[" ".join([etree.QName(e).localname,e.text.strip()]) for e in root.iter()
                if isinstance(e.tag,str) and e.text and e.text.strip()]
    elif url.lower().endswith((".htm",".html",".xhtml")):
        values=_blocks(raw)
    elif url.lower().endswith((".txt",".mht")):
        values=raw.decode("utf-8","replace").splitlines()
    else:
        raise ValueError("첨부 형식 확인 필요: "+url.rsplit(".",1)[-1][:24])
    if not any(len(line.strip())>=6 for line in values):
        raise ValueError("읽을 수 있는 본문이 없음")
    return values


_TOPICS={
    "competition":r"principal competitors|major competitors|competitors include|compete (?:with|against)|market share",
    "dilution":r"warrants? (?:outstanding|to purchase|exercisable)|exercise price|conversion (?:price|rate)|convertible (?:senior |subordinated )?(?:notes?|bonds?|debentures?)|at.the.market offering",
    "expansion":r"capacity expansion|expand(?:ed|ing)? (?:our |its |the )?(?:capacity|manufacturing|production)|production capacity|nameplate capacity|new (?:manufacturing (?:facility|plant)|factory)|construction (?:costs|completion)|commercial production|new ship (?:contractual |growth )?capital commitments|shipbuilding orders",
    "customers":r"customers? (?:each )?(?:accounted for|represented)|(?:supply|offtake|purchase and sale|capacity reservation) agreement|customer concentration|purchase commitment"
}
_FIND=re.compile("|".join(f"(?P<{k}>{v})" for k,v in _TOPICS.items()),re.I)


def excerpts(blocks):
    """Retain cited passages for each subject. Interpretive conclusions belong to the report."""
    choices={}
    for i,line in enumerate(blocks):
        if len(line)<16 or len(line)>40000:
            continue
        for match in _FIND.finditer(line):
            topic=match.lastgroup
            left=max(0,match.start()-230)
            right=min(len(line),match.end()+410)
            text=" ".join(line[left:right].split())
            if len(text)<56 and i+1<len(blocks):
                text+=" "+" ".join(blocks[i+1].split())[:270]
            if len(text)<40:
                continue
            score=2*bool(re.search(r"\$\s*\d|\d[\d,.]*\s*(?:percent|%|shares|million|billion|tons|wafers)",text,re.I))
            score+=int(bool(re.search(r"entered into|outstanding|accounted for|completed|scheduled|commenced",text,re.I)))
            score-=2*bool(re.search(r"hypothetical|forward.looking statements|table of contents|may adversely",text,re.I))
            if topic not in choices or choices[topic][0]<score:
                choices[topic]=(score,i+1,text)
    return [(topic,f"원문 단락 {n}",quote) for topic,(_,n,quote) in choices.items()]


def doc_path(cache,rec,url,primary):
    suffix="" if primary else ".exhibit."+hashlib.sha256(url.encode()).hexdigest()[:14]
    return cache/"texts"/(rec["accession"]+suffix+".json.gz")


def save_excerpts(db,rec,url,blocks):
    db.execute("DELETE FROM terms WHERE issuer=? AND accession=? AND url=?",(rec["issuer"],rec["accession"],url))
    db.executemany("INSERT OR REPLACE INTO excerpts VALUES(?,?,?,?,?,?)",
        [(rec["issuer"],rec["accession"],topic,url,locator,quote) for topic,locator,quote in excerpts(blocks)])
    db.executemany("INSERT OR REPLACE INTO terms VALUES(?,?,?,?,?,?,?,?,?)",
        [(rec["issuer"],rec["accession"],topic,key,url,locator,label,value,quote)
         for topic,key,locator,label,value,quote in extract_terms(blocks)])


def inspect_cached(db,cache,limit):
    start,end=bounds()
    records=db.execute("""SELECT f.* FROM filings f JOIN issuers i USING(issuer)
        WHERE f.body=1 AND f.analysis<? AND f.filed BETWEEN ? AND ? AND f.priority<2 AND f.accession NOT LIKE 'FDIC-%'
          AND f.retry_after<=? ORDER BY i.ticker IN ('CCL','AXTI','QURE') DESC, f.filed DESC,f.priority
          LIMIT ?""",(ANALYSIS,start,end,time.time(),limit)).fetchall()
    scanned=0
    for rec in records:
        queue=[(rec["url"],True)]
        queue += [(r[0],False) for r in db.execute("SELECT url FROM exhibits WHERE issuer=? AND accession=? AND reviewed=1",
                                                    (rec["issuer"],rec["accession"]))]
        primary_found=False
        try:
            for url,primary in queue:
                path=doc_path(cache,rec,url,primary)
                if path.is_file():
                    with gzip.open(path,"rt",encoding="utf-8") as source:
                        save_excerpts(db,rec,url,json.load(source))
                    primary_found |= primary
            if primary_found:
                db.execute("UPDATE filings SET analysis=? WHERE issuer=? AND accession=?",(ANALYSIS,rec["issuer"],rec["accession"]))
                scanned+=1
            else:
                db.execute("UPDATE filings SET retry_after=? WHERE issuer=? AND accession=?",
                           (int(time.time())+1800,rec["issuer"],rec["accession"]))
        except (ValueError,OSError) as exc:
            db.execute("UPDATE filings SET error=?,retry_after=? WHERE issuer=? AND accession=?",
                       (str(exc)[:250],int(time.time())+3600,rec["issuer"],rec["accession"]))
        if scanned%20==0:
            db.commit()
    db.commit()
    return scanned


def inspect_remote(db,data,cache,rec,fetch=get):
    acc,key=rec["accession"],rec["issuer"]
    folder=ARCHIVE+key+"/"+acc.replace("-","")+"/"
    parts=document_parts(fetch(folder+acc+".txt"),rec)
    if not parts:
        raise ValueError("SEC 제출 본문 누락")
    complete=set()
    errors=[]
    new=[]
    terms=[]
    ocr_urls=set()
    for i,(url,kind,raw) in enumerate(parts):
        try:
            path=doc_path(cache,rec,url,i==0)
            ocr_path=cache/"ocr"/path.name
            prior=path if path.is_file() else ocr_path
            blocks=None
            if prior.is_file():
                try:
                    with gzip.open(prior,"rt",encoding="utf-8") as source:
                        saved=json.load(source)
                    if isinstance(saved,list) and saved and all(isinstance(v,str) for v in saved) and any(v.strip() for v in saved):
                        blocks=saved
                except (OSError,ValueError,EOFError):
                    pass
            if blocks is None:
                blocks=blocks_for(url,raw,cache)
                # Ownership forms remain available at EDGAR. Their raw XML is consumed by the ownership collector.
                if important(rec["form"])<2:
                    if blocks[0]==OCR_MARKER:
                        path=ocr_path
                        path.parent.mkdir(exist_ok=True)
                    write(path,gzip.compress(json.dumps(blocks,ensure_ascii=False,separators=(",",":")).encode(),compresslevel=3))
            if blocks[0]==OCR_MARKER:
                # OCR is a reading receipt. It cannot substantiate an amount, forecast, or security term on its own.
                ocr_urls.add(url)
            elif important(rec["form"])<2:
                if (i==0 and rec["form"].removesuffix("/A") in {"10-K","10-Q","20-F","40-F"}
                        and b"earnings for basic computations" in raw.lower()):
                    from shareholder_eps import record_basic_computation
                    record_basic_computation(raw,data/key,{"date":rec["filed"],"url":url},key)
                new.extend((topic,url,loc,quote) for topic,loc,quote in excerpts(blocks))
                terms.extend((topic,k,url,loc,label,value,quote) for topic,k,loc,label,value,quote in extract_terms(blocks))
                from guidance import record_document
                from sector_watch import extract_document
                record_document(data,key,rec["filed"],url,blocks,accession=acc,
                                raw=raw if url.lower().endswith((".html",".htm",".xhtml")) else None)
                extract_document(data,{**rec,"cik":key},blocks,url)
            elif i==0 and rec["form"].removesuffix("/A") in {"4","5"} and url.lower().endswith(".xml"):
                from insider_snapshot import record_ownership
                xml=raw.removeprefix(b"<XML>").removesuffix(b"</XML>").strip()
                owner=etree.fromstring(xml,etree.XMLParser(resolve_entities=False,no_network=True))
                company="".join(owner.xpath("//*[local-name()='issuerCik']/text()")).strip().lstrip("0")
                if not company.isdigit():
                    raise ValueError("내부자 신고 대상 발행사 CIK 미확인")
                # A registrant can file as an insider in a different company.
                if company==key or db.execute("SELECT 1 FROM issuers WHERE issuer=?",(company,)).fetchone():
                    record_ownership(data,company,dict(accession=acc,date=rec["filed"],form=rec["form"],url=url),xml)
            complete.add(url)
        except (ValueError,RuntimeError,OSError,ImportError,sqlite3.Error,PyPdfError,etree.XMLSyntaxError) as exc:
            errors.append(kind+" "+str(exc)[:140])
    with db:
        db.execute("DELETE FROM exhibits WHERE issuer=? AND accession=?",(key,acc))
        db.executemany("INSERT INTO exhibits VALUES(?,?,?,?,?)",
                       [(key,acc,u,k+(" · OCR 전사" if u in ocr_urls else ""),int(u in complete)) for u,k,_ in parts[1:]])
        db.executemany("INSERT OR REPLACE INTO excerpts VALUES(?,?,?,?,?,?)",
                       [(key,acc,t,u,l,q) for t,u,l,q in new])
        db.executemany("DELETE FROM terms WHERE issuer=? AND accession=? AND url=?",((key,acc,url) for url in complete))
        db.executemany("INSERT OR REPLACE INTO terms VALUES(?,?,?,?,?,?,?,?,?)",[(key,acc,*row) for row in terms])
        primary=parts[0][0]
        db.execute("""UPDATE filings SET url=?,body=?,manifest=1,exhibits=?,extracted=?,analysis=?,error=?,retry_after=?
            WHERE issuer=? AND accession=?""",(primary,int(primary in complete),len(parts)-1,
                    len(complete-{primary}),ANALYSIS if not errors else 0," / ".join(errors)[:400],
                    int(time.time())+86400 if errors else 0,key,acc))
    return not errors


def inspect_batch(db,data,cache,limit):
    start,end=bounds()
    records={}
    # Spread source capacity across major reports, insiders and the remaining official register.
    for predicate, quota in [
        ("issuer IN (SELECT issuer FROM issuers WHERE ticker IN ('CCL','AXTI','QURE')) AND priority<=1",max(1,limit//4)),
        ("priority<=1",max(1,limit//2)),("priority=2",max(1,limit//5)),("priority>=0",limit)]:
        remaining=limit-len(records)
        if remaining<=0:break
        rows=db.execute("""SELECT * FROM filings f WHERE (manifest=0 OR body=0 OR exhibits!=extracted)
            AND filed BETWEEN ? AND ? AND retry_after<=? AND """+predicate+
            """ AND issuer IN (SELECT issuer FROM issuers) ORDER BY filed DESC,priority,accession DESC LIMIT ?""",
            (start,end,time.time(),min(limit,min(quota,remaining)+len(records))))
        initial=len(records)
        for row in rows:
            records[row["issuer"],row["accession"]]=dict(row)
            if len(records)-initial>=min(remaining,quota):break
    def review(rec):
        with closing(connection(data/NAME)) as worker:
            try:
                inspect_remote(worker,data,cache,rec)
            except (ValueError,OSError,RuntimeError,sqlite3.Error,etree.XMLSyntaxError,requests.RequestException) as exc:
                with worker:
                    worker.execute("UPDATE filings SET error=?,retry_after=? WHERE issuer=? AND accession=?",
                        (str(exc)[:300],int(time.time())+3600,rec["issuer"],rec["accession"]))
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(review,records.values()))
    return len(records)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--cache",type=Path,default=None)
    parser.add_argument("--inventory-only",action="store_true")
    parser.add_argument("--cached-only",action="store_true")
    parser.add_argument("--once",action="store_true",help="Run one local and online review batch")
    parser.add_argument("--refresh",action="store_true",help="Check EDGAR for a newer bulk archive")
    args=parser.parse_args()
    cache=args.cache or args.data.resolve().parent/".cache"/"filing-research"
    cache.mkdir(exist_ok=True,parents=True)
    (cache/"texts").mkdir(exist_ok=True)
    with closing(sqlite3.connect(cache/"window-worker.lock.sqlite3",timeout=.2)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                raise SystemExit(75) from exc
            raise
        with closing(connection(args.data/NAME)) as db:
            initialize(db)
            saved=db.execute("SELECT value FROM progress WHERE key='inventory_at'").fetchone()
            last_inventory=float(saved["value"]) if saved and not args.refresh and not args.inventory_only else 0
            last_stats=0
            while True:
                try:
                    if time.time()-last_inventory>=6*3600:
                        inventory(db,args.data,cache,refresh=bool(last_inventory or args.refresh))
                        last_inventory=time.time()
                    if args.inventory_only:
                        return
                    scanned=inspect_cached(db,cache,100)
                    online=0 if args.cached_only else inspect_batch(db,args.data,cache,15)
                    if time.monotonic()-last_stats>180 or not last_stats:
                        publish_totals(db)
                        last_stats=time.monotonic()
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc).lower():raise
                    db.rollback()
                    print("공시 저장 경합, 재시도",flush=True)
                    time.sleep(3)
                    continue
                print("3y cached",scanned,"online",online,flush=True)
                if args.once or (args.cached_only and not scanned):
                    return
                if not scanned and not online:
                    time.sleep(60)


if __name__=="__main__":
    main()
