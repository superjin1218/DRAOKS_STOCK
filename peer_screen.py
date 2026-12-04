"""Pair two issuers' stated offerings, keeping screening results separate from named competitors."""
import math
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date
from itertools import chain

from filing_research import confirms_product,offering,open_store

# Shared boilerplate and broad industry words cannot establish a comparable market.
STOP=set("""the to of in for and or with a an on as from at is are our their this by through it has and that
we company companies business businesses corporation group global leading customers customer clients
products product services service solutions solution markets market industry industries platforms platform
focused provider providing provides provide manufacture manufacturing designs develop development developing
commercial stage clinical company biotechnology biopharmaceutical pharmaceutical financial institution
across primary principal portfolio strategy operates operations operate operating revenue investments
technology technologies innovative proprietary broad including include consists range offering offer offers
manufactures designer manufacturer distributor lead use used applications enables also other substantially
segment segments sale sales united states headquartered incorporated countries geographic subsidiary subsidiaries
largest primarily particular rapidly one more its well purpose special acquisition blank check capital common stock""".split())
PRODUCT=re.compile(r"therap|cancer|oncolog|syndrome|disease|drug|receptor|transplant|device|surgic|diagnos|imaging|valve|implant|biomarker|assay|dialysis|vaccine|antibod|clinic|mortgage|lending|deposit|loans?|leasing|insurance|merchant|brokerage|reinsurance|banking|payment|retail|grocer|restaurant|apparel|beverage|casino|ethanol|grain|fertiliz|feedstock|oilfield|pipeline|drilling|refin|tanker|vessel|shipping|container|freight|aircraft|semiconductor|memory|wafer|substrate|switch|network|storage|chip|processor|wireless|fiber|optical|data cent|cloud|enterprise|software|authentication|identity|endpoint|advertis|streaming|photovolt|solar|wind|batter|lithium|copper|gold|mining|steel|aluminum|coating|polymer|filtration|automotive|transformer|electricity|multifamily|residential|warehouse|hotel|gaming|sensor|robot|engine|packaging|machine|satellite|wastewater",re.I)
CLINICAL=re.compile(r"(?:clinical|preclinical|commercial)[ -]stage",re.I)
GENERIC=set("commercial banking|real estate|small businesses|clinical trials|business banking|drug candidate|drug candidates|medical devices|digital transformation|commercial real estate|clinical development|clinical stage|public cloud|broad range|clinical trial|improve patient|financial services|therapeutic candidates|life sciences|healthcare providers|enterprise customers|clinical studies|cancer patients|patient care|commercial operations|software products".split("|"))
GENERIC.update("semiconductor wafer|semiconductor wafers|data center|data centers|computing devices|healthcare retail|independent software vendors|software vendors|software stacks|enterprise-grade software|comprehensive software|semiconductor industry|semiconductor manufacturing|semiconductor companies|critical infrastructure|retail investors|commercial customers".split("|"))
GENERIC.update("electronic devices|mobile devices|data storage|data storage devices|storage devices|consumer electronics|software systems|payment obligations|commercial lending|consumer loans|certificate deposit|certificates deposit|loans secured|secured deposit accounts|variety deposit accounts|loans individuals who".split("|"))
GENERIC.update("deposit accounts|variety deposit|medical device|commercial-stage medical device|medical device company|clinical-stage medical device|clinical-stage biotechnology|vision life insurance|dental vision life|life insurance coverage|group health insurance|vision insurance|automobile loans|variety consumer loans|consumer loans individuals".split("|"))
PROHIBITED={"MU":{"AXTI"},"AXTI":{"MU"}}
CONTEXT=re.compile(r"\b(?:for use (?:in|by|with)|to customers|to enterprise|by customers|used (?:in|by|for)|end[- ]use[r]?|directly and through|third.party channels|working closely with|across a range of|in various industries|including distributors|through distributors|for various|at our headquarters|to a diversified|seasonal fluctuations?)\b",re.I)
QUALIFIED=re.compile(r"\b(?:[a-z0-9-]+(?: [a-z0-9-]+)? (?:therapy|therapies|receptor|vaccine|cancer|syndrome|disease|valves?|implants?|assays?|catheters?|microscopes?|inhibitors?|antibodies|sensors?|lasers?|amplifiers?|substrates?|etching|deposition|vessels?|tankers?|carriers?|freight|terminals?|loans?|mortgages?|deposits?|insurance|lease|leasing|turbines?|modules?|batteries|inverters?|networks?|payments?|cards?|retailers?|restaurants?|processors?|drives?|switches|reactors?|coatings?|resins?|polymers?|cabinets?|treatment|factoring|brokerage|refining|drilling|devices?|equipment|testing|monitoring|detection|lodging|apartments|facilities))\b",re.I)


def _tokens(text):
    return re.findall(r"[a-z][a-z0-9-]{2,}",text.lower())


def _phrases(text):
    if re.search(r"forward.looking|may be classified|working closely with|subject to seasonal fluctuation|sales channels|customers include|manufacturing facilities at our|end.user consumer applications|employee benefits|benefits to our employees|medical.{0,25}dental.{0,35}vision|paid time off|health and wellness",text,re.I):
        return set()
    text=offering(text)
    if not text:
        return set()
    text=CONTEXT.split(text,maxsplit=1)[0]
    tokens=_tokens(text)
    output=set()
    for n in (2,3):
        for i in range(len(tokens)-n+1):
            parts=tokens[i:i+n]
            if any(t in STOP for t in parts):
                continue
            phrase=" ".join(parts)
            if phrase not in GENERIC and PRODUCT.search(phrase):
                output.add(phrase)
    return output


def ensure(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS screened_peers(cik TEXT,peer_cik TEXT,ticker TEXT,other_ticker TEXT,
            phrase TEXT,score REAL,url TEXT,other_url TEXT,quote TEXT,other_quote TEXT,
            label TEXT,scope TEXT,PRIMARY KEY(cik,peer_cik));
        CREATE INDEX IF NOT EXISTS rf_screened_cik ON screened_peers(cik,score);
        CREATE TABLE IF NOT EXISTS screen_meta(key TEXT PRIMARY KEY,value TEXT);
    """)


def build(data):
    # An abandoned worker releases this OS-backed SQLite write lock on exit.
    # Keep the lease in its own file so issuer/filing inserts can continue.
    gate=sqlite3.connect(data/".peer-screen-lock.sqlite3",timeout=0)
    try:
        try:
            gate.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            return {"status":"refreshing"}
        return _build(data)
    finally:
        gate.close()


def _build(data):
    from industry_analysis import csv_rows,pilots
    import clinical_markets
    import segment_markets
    import spac_peers
    roster=csv_rows(data/"universe.csv")
    catalog={r["cik"]:r for r in reversed(roster) if r["cik"]}
    segments=segment_markets.update(data,catalog)
    spac_peers.update_recent(data)
    exchange={r["cik"]:r for r in csv_rows(data/"exchange_peer_metrics.csv") if r["cik"]}
    companies={**exchange,**catalog}
    broad={r["cik"]:r["industry"] for r in csv_rows(data/"nasdaq_industries.csv") if r["cik"]}
    clinical_markets.update(data)
    with open_store(data) as db:
        ensure(db)
        trials=clinical_markets.rows(db)
        sic={r[0]:r[1] for r in db.execute("SELECT cik,sic FROM issuers")}
        rows=db.execute("""SELECT e.cik,e.quote,e.source_url FROM filing_evidence e JOIN filings f USING(accession)
                WHERE f.active=1 AND f.priority=0 AND e.category IN ('business_description','business')
                ORDER BY f.filed DESC""").fetchall()
        products=db.execute("""SELECT e.cik,e.code,e.label,e.quote,e.source_url FROM filing_evidence e JOIN filings f USING(accession)
                WHERE f.active=1 AND f.priority=0 AND e.category='business' ORDER BY f.filed DESC""").fetchall()
    from peer_passages import collect
    extra,named=collect(data,PRODUCT,companies)
    docs=defaultdict(dict)
    inverse=defaultdict(set)
    by_product=defaultdict(dict)
    narrow=defaultdict(set)
    clinical=defaultdict(dict)
    programs=defaultdict(set)
    for r in segments:
        code=r["code"]
        if code.count(".")<2:
            continue
        name=segment_markets.rules()[0][code]["name_ko"]
        by_product[code][r["cik"]]=(name,r["period"]+" · "+r["quote"],r["url"])
        narrow[r["cik"]].add(code)
    for r in trials:
        if r["cik"] in catalog and r["stage"]:
            key=(r["code"],r["stage"])
            clinical[key][r["cik"]]=(r["quote"],r["url"])
            programs[r["cik"]].add(key)
    for issuer,code,label,sentence,url in products:
        if issuer not in catalog or code.count(".")<2 or code in {"FIN.BANK.REG","FIN.BANK.REG.COMM","SOFT.APP.VERT","HEALTH.CRO.CDMO"} or code.startswith("HEALTH.DRUG."):
            continue
        if confirms_product(code,sentence):
            by_product[code].setdefault(issuer,(label,sentence,url))
            narrow[issuer].add(code)
    for cik,text,url in chain(rows,extra):
        if cik not in catalog:
            continue
        for phrase in _phrases(text):
            docs[cik].setdefault(phrase,(text,url))
            inverse[phrase].add(cik)
    count=len(docs)
    records=[]
    names_by_issuer=defaultdict(list)
    for key,pair in named.items():
        names_by_issuer[key[0]].append((key,pair))
    for cik in docs.keys() | narrow.keys() | names_by_issuer.keys() | programs.keys():
        if cik not in catalog:
            continue
        tokens=docs.get(cik,{})
        symbol=catalog[cik]["ticker"]
        curated=symbol in pilots()
        grouped=defaultdict(list)
        for phrase in tokens:
            group=inverse[phrase]
            if not 2<=len(group)<=max(18,int(count*.055)):
                continue
            for peer in group-{cik}:
                if catalog[peer]["ticker"] in PROHIBITED.get(symbol,set()):
                    continue
                same_sic=bool(sic.get(cik)) and sic[cik]==sic.get(peer)
                same_exchange=bool(broad.get(cik)) and broad[cik]==broad.get(peer)
                if not same_sic and not same_exchange:
                    continue
                grouped[peer].append(phrase)
        ranked=[]
        for peer,shared in grouped.items():
            if programs.get(cik) and programs.get(peer) and programs[cik].isdisjoint(programs[peer]):
                continue
            ordered=sorted(shared,key=lambda p:(len(inverse[p]),-len(p.split()),p))
            chosen=ordered[0]
            independent=[]
            for phrase in ordered:
                if not any(phrase in p or p in phrase for p in independent):
                    independent.append(phrase)
            qualified=[p for p in independent if QUALIFIED.search(p)]
            if not qualified or (len(independent)<2 and (len(chosen.split())<3 or len(inverse[chosen])>9)):
                continue
            chosen=qualified[0]
            left,url=tokens[chosen]
            right,other=docs[peer][chosen]
            stage_a,stage_b=CLINICAL.search(left),CLINICAL.search(right)
            if stage_a and stage_b and stage_a[0].lower()!=stage_b[0].lower():
                continue
            score=sum(math.log((count+1)/(len(inverse[p])+1)) for p in independent[:4])
            ranked.append((score,peer,chosen,left,url,right,other,independent))
        # An explicit name in the issuer's competition paragraph is stronger than
        # a lexical match. Keep the other issuer's independent description, and
        # distinguish its segment-level finances from approved comparables.
        explicit=[]
        for (subject,peer),(quote,url) in names_by_issuer.get(cik,()):
            external=exchange.get(peer,{}) if peer not in docs else {}
            if (peer in docs or external.get("source")) and companies[peer]["ticker"] not in PROHIBITED.get(symbol,set()):
                if peer in docs:
                    right,other=next(iter(docs[peer].values()))
                else:
                    right,other=external["name"]+" · "+external["period"]+" 연차 재무제표",external["source"]
                explicit.append(peer)
                records.append((cik,peer,symbol,companies[peer]["ticker"],"issuer_named",1000,url,other,quote,right,
                                "연차보고서의 경쟁사 명시","issuer_named_external" if external else "issuer_named"))
        if curated:
            continue
        for key in sorted(programs[cik],key=lambda k:(len(clinical[k]),k)):
            if len(explicit)>=8:
                break
            code,stage=key
            label=clinical_markets.lexicon()[0][code]["name_ko"]+" · "+stage
            left,url=clinical[key][cik]
            for peer,(right,other) in clinical[key].items():
                if peer==cik or peer in explicit:
                    continue
                explicit.append(peer)
                records.append((cik,peer,symbol,companies[peer]["ticker"],code,250,url,other,left,right,label,"matched_clinical_program"))
                if len(explicit)>=8:
                    break
        # First-party offerings in exactly the same detailed product node remain
        # a segment-level screen until whole-company comparability is checked.
        for code in sorted(narrow[cik],key=lambda k:(len(by_product[k]),-k.count("."),k)):
            if len(explicit)>=8:
                break
            label,left,url=by_product[code][cik]
            for peer,(_,right,other) in by_product[code].items():
                if peer==cik or peer in explicit or companies[peer]["ticker"] in PROHIBITED.get(symbol,set()):
                    continue
                explicit.append(peer)
                records.append((cik,peer,symbol,companies[peer]["ticker"],code,200,url,other,left,right,label,"same_specific_offering"))
                if len(explicit)>=8:
                    break
        eligible=[r for r in ranked if r[1] not in explicit]
        for score,peer,chosen,left,url,right,other,shared in sorted(eligible,key=lambda x:(-x[0],x[1]))[:max(0,8-len(explicit))]:
            records.append((cik,peer,symbol,catalog[peer]["ticker"],chosen,round(score,4),url,other,left,right,
                      " · ".join(shared[:3]),"matched_offering"))
    with open_store(data) as db:
        db.execute("DELETE FROM screened_peers")
        db.execute("CREATE INDEX IF NOT EXISTS screen_named_reverse ON screened_peers(peer_cik,scope)")
        db.executemany("INSERT INTO screened_peers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",records)
        cnt=Counter(r[0] for r in records)
        financial={r["ticker"] for filename in ("exchange_peer_metrics.csv","industry_metrics.csv") for r in csv_rows(data/filename)
                   if any(r.get(k) for k in ("per","pbr","psr","operating_margin","roic","annual_operating_margin","annual_revenue_growth"))}
        usable=Counter(r[0] for r in records if r[3] in financial)
        metadata={"business_evidence_issuers":count,"screened_peer_issuers":len(cnt),"screened_at_least_three":sum(n>=3 for n in cnt.values()),
                  "screened_edges":len(records),"named_edges":sum(r[-1].startswith("issuer_named") for r in records),
                  "disclosed_therapeutic_programs":len(trials),"clinical_program_issuers":len({r["cik"] for r in trials}),
                  "mapped_revenue_lines":len(segments),"mapped_revenue_issuers":len({r["cik"] for r in segments}),
                  "matched_clinical_edges":sum(r[-1]=="matched_clinical_program" for r in records),
                  "screened_three_with_metrics":sum(n>=3 for n in usable.values()),"date":date.today().isoformat()}
        db.executemany("INSERT OR REPLACE INTO screen_meta VALUES (?,?)",[(k,str(v)) for k,v in metadata.items()])
    return metadata


def candidates(data,cik):
    if not (data/"filing_research.sqlite3").is_file() or not cik:
        return []
    with open_store(data) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='screened_peers'").fetchone():
            return []
        rows=[dict(r) for r in db.execute("SELECT * FROM screened_peers WHERE cik=? ORDER BY score DESC,other_ticker",(cik,))]
        def supported(code,quote,issuer):
            if confirms_product(code,quote):
                return True
            # Numeric weights are first-party statement captions with period
            # and source, so they do not need a narrative issuer verb.
            if not re.match(r"^\d{4}-\d{2}-\d{2}\s*~",quote):
                return False
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='disclosed_segments'").fetchone():
                return False
            return bool(db.execute("SELECT 1 FROM disclosed_segments WHERE cik=? AND code=? AND period||' · '||quote=?",
                                   (issuer,code,quote)).fetchone())
        result=[]
        from peer_passages import live_aliases,valid_stored_mention
        named_index=live_aliases(data) if any(r["scope"].startswith("issuer_named") for r in rows) else None
        for r in rows:
            if r["scope"].startswith("issuer_named") and not valid_stored_mention(r["quote"],r["peer_cik"],named_index):
                continue
            if r["scope"]=="same_specific_offering" and not (supported(r["phrase"],r["quote"],r["cik"])
                    and supported(r["phrase"],r["other_quote"],r["peer_cik"])):
                continue
            if r["scope"]=="matched_offering" and (r["phrase"] not in _phrases(r["quote"]) or r["phrase"] not in _phrases(r["other_quote"])):
                continue
            result.append(r)
        for raw in db.execute("""SELECT * FROM screened_peers WHERE peer_cik=?
            AND scope IN ('issuer_named','issuer_named_external') ORDER BY ticker""",(cik,)):
            r=dict(raw)
            if named_index is None:
                named_index=live_aliases(data)
            if valid_stored_mention(r["quote"],cik,named_index):
                result.append({**r,"other_ticker":r["ticker"],"scope":"competitor_named_issuer"})
        return result
