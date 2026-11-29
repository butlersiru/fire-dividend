"""한국거래소 KIND 'ETF이익금분배신고(분배금안내)' 공시에서 국내 ETF 분배금을 모읍니다.

운용사(사무관리회사)가 분배금을 확정하면 KIND에 표 형식으로 일괄 공시합니다.
표: 종목코드(ISIN) | 종목약명 | 지급기준일 | 지급예정일 | 분배금(원) | 기타

한 번 읽은 공시는 data/kr_dist_cache.json에 저장해 두고, 매일은 최근 며칠치만 새로 읽습니다.
정정 공시는 접수번호가 더 크므로 같은 (종목, 기준일)을 나중 값으로 덮어씁니다.
"""
import html
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

BASE = "https://kind.krx.co.kr"
UA = {"User-Agent": "Mozilla/5.0 (fire-dividend data bot; github.com/butlersiru/fire-dividend)",
      "Referer": BASE + "/disclosure/details.do"}
TITLE_OK = "분배금안내"
BACKFILL_DAYS = 400
OVERLAP_DAYS = 10


def _log(msg):
    print("KIND:", msg, file=sys.stderr)


def _search(s, fr, to, page):
    data = {k: "" for k in ("disclosureType01 disclosureType02 disclosureType03 disclosureType04 disclosureType05 "
                            "disclosureType06 disclosureType07 disclosureType08 disclosureType09 disclosureType10 "
                            "disclosureType11 disclosureType13 disclosureType14 disclosureType20 pDisclosureType01 "
                            "pDisclosureType02 pDisclosureType03 pDisclosureType04 pDisclosureType05 pDisclosureType06 "
                            "pDisclosureType07 pDisclosureType08 pDisclosureType09 pDisclosureType10 pDisclosureType11 "
                            "pDisclosureType13 pDisclosureType14 pDisclosureType20 searchCodeType repIsuSrtCd "
                            "allRepIsuSrtCd oldSearchCorpName disclosureType disTypevalue reportCd searchCorpName "
                            "business marketType settlementMonth securities submitOblgNm enterprise reportNmPop").split()}
    data.update({"method": "searchDetailsSub", "currentPageSize": "100", "pageIndex": str(page),
                 "orderMode": "1", "orderStat": "D", "forward": "details_sub",
                 "reportNm": "ETF이익금분배", "reportNmTemp": "ETF이익금분배",
                 "fromDate": fr.isoformat(), "toDate": to.isoformat(), "bfrDsclsType": "on"})
    r = s.post(BASE + "/disclosure/details.do", data=data, timeout=30)
    r.raise_for_status()
    out = []
    for acpt, title in re.findall(r"openDisclsViewer\('(\d+)'[^>]*title='([^']*)'", r.text):
        out.append((acpt, html.unescape(title)))
    return out


def _doc_url(s, acpt):
    v = s.get(BASE + "/common/disclsviewer.do", params={"method": "searchInitInfo", "acptNo": acpt}, timeout=30).text
    docs = re.findall(r"<option[^>]*value=['\"](\d+)\|", v)
    if not docs:
        docs = re.findall(r"docNo['\"]?\s*[:=]\s*['\"](\d+)", v)
    if not docs:
        return None
    same = [d for d in docs if d[:8] == acpt[:8]]
    doc = max(same or docs)
    c = s.get(BASE + "/common/disclsviewer.do", params={"method": "searchContents", "docNo": doc}, timeout=30).text
    m = re.search(r"(/external/[^'\"\s]+\.htm)", c)
    return BASE + m.group(1) if m else None


def _cells(row):
    return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S | re.I)]


def _parse(text):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, flags=re.S | re.I):
        c = _cells(tr)
        if len(c) < 5 or not re.fullmatch(r"KR7[0-9A-Z]{9}", c[0]):
            continue
        base = c[2]
        amt = c[4].replace(",", "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", base) or not re.fullmatch(r"\d+(\.\d+)?", amt):
            continue
        rows.append((c[0][3:9], base, float(amt)))
    return rows


def update(cache_path):
    """캐시를 최신으로 갱신하고 {종목코드: [(기준일, 분배금), ...]}을 돌려줍니다."""
    cache_path = Path(cache_path)
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    seen = set(cache.get("seen", []))
    rows = cache.get("rows", {})  # "코드|기준일": [분배금, 접수번호]
    today = date.today()
    last = cache.get("last")
    fr = (date.fromisoformat(last) - timedelta(days=OVERLAP_DAYS)) if last else today - timedelta(days=BACKFILL_DAYS)
    s = requests.Session()
    s.headers.update(UA)
    found = []
    try:
        # 기간을 90일 단위로 나눠 페이지를 넘기며 목록을 받습니다.
        start = fr
        while start <= today:
            end = min(start + timedelta(days=29), today)
            page = 1
            while True:
                got = _search(s, start, end, page)
                found += got
                if len(got) < 100:
                    break
                page += 1
                time.sleep(0.3)
            start = end + timedelta(days=1)
            time.sleep(0.3)
    except Exception as e:
        _log(f"목록 조회 실패: {e}")
        return _series(rows), False
    if not found:
        _log("목록이 비어 있어 캐시를 그대로 둡니다.")
        return _series(rows), False
    todo = sorted({a for a, t in found if TITLE_OK in t.replace(" ", "") and a not in seen})
    _log(f"새 분배금 공시 {len(todo)}건 (목록 {len(found)}건)")
    ok = 0
    for acpt in todo:
        try:
            url = _doc_url(s, acpt)
            if not url:
                continue
            r = s.get(url, timeout=30)
            r.encoding = r.apparent_encoding or "utf-8"
            for code, base, amt in _parse(r.text):
                key = f"{code}|{base}"
                if key not in rows or rows[key][1] <= acpt:
                    rows[key] = [amt, acpt]
            seen.add(acpt)
            ok += 1
        except Exception as e:
            _log(f"{acpt} 읽기 실패: {e}")
        time.sleep(0.25)
    # 오래된 기록은 정리 (기준일 2년 지난 것)
    cut = (today - timedelta(days=730)).isoformat()
    rows = {k: v for k, v in rows.items() if k.split("|")[1] >= cut}
    cache = {"last": today.isoformat(), "seen": sorted(seen)[-5000:], "rows": rows}
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    _log(f"공시 {ok}/{len(todo)}건 반영, 기록 {len(rows)}건")
    return _series(rows), True


def _series(rows):
    out = {}
    for k, (amt, _) in rows.items():
        code, base = k.split("|")
        out.setdefault(code, []).append((base, amt))
    for v in out.values():
        v.sort()
    return out


def summarize(series, today=None, name=""):
    """최근 1년 분배 기록을 계산기 형식으로 요약합니다.

    월배당인데 상장 1년이 안 돼 기록이 적으면 평균 × 12로 연환산하고 est=True를 붙입니다.
    """
    today = today or date.today()
    cut = (today - timedelta(days=365)).isoformat()
    rec = [(d, a) for d, a in series if d > cut and a > 0]
    if not rec:
        return None
    ds = [date.fromisoformat(d) for d, _ in rec]
    gaps = sorted((b - a).days for a, b in zip(ds, ds[1:]))
    med = gaps[len(gaps) // 2] if gaps else None
    n = len(rec)
    if med is not None and med <= 45:
        freq = "M"
    elif med is not None and med <= 120:
        freq = "Q"
    elif med is not None and med <= 220:
        freq = "S"
    else:
        freq = "M" if n >= 10 else "Q" if n >= 3 else "S" if n == 2 else "A"
    by = [0.0] * 12
    for d, a in rec:
        by[int(d[5:7]) - 1] += a
    total = sum(a for _, a in rec)
    est = 0
    # 기록이 1번뿐이고 최근(90일 이내)이면 막 상장한 ETF일 가능성이 큽니다.
    if n == 1 and (today - ds[0]).days <= 90:
        if re.search(r"배당|커버드콜|인컴|리츠|월지급|프리미엄|고정", name or ""):
            avg = total
            total, by, freq, est = avg * 12, [avg] * 12, "M", 2
            return {"dps12m": round(total, 4), "freq": freq, "payMonths": [], "byMonth": [round(x, 4) for x in by], "est": est, "n": n}
        est = 3
    if freq == "M":
        months = {d[:7] for d, _ in rec}
        if len(months) < 11 and (today - ds[0]).days < 330:
            avg = total / len(months)
            total = avg * 12
            by = [x if x > 0 else avg for x in by]
            est = 1
    pay = sorted({int(d[5:7]) for d, _ in rec}) if freq != "M" else []
    return {"dps12m": round(total, 4), "freq": freq, "payMonths": pay,
            "byMonth": [round(x, 4) for x in by], "est": est, "n": n}
