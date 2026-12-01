"""적립식 시뮬레이터용 과거 일별 시세·분배금 수집기.

GitHub Actions에서 주 1회(그리고 종목 목록이 바뀔 때) 실행돼 data/hist/ 아래에 종목별 파일을 만듭니다.
- 미국 종목: Yahoo Finance (yfinance) 일별 종가(분할 반영, 배당 미반영) + 분배금
- 국내 ETF: 네이버 차트 일별 종가 + 분배금(Yahoo .KS, 한국거래소 KIND 공시 캐시 합본)
- 원달러 환율: Yahoo KRW=X

파일 형식 (용량을 줄이려고 날짜는 간격만 저장):
  {"c": 코드, "n": 이름, "t": "us"|"kr", "r": 분배금 과세분 %, "k": "dom"|"oth"(국내 ETF 매매차익 과세 구분),
   "t0": 첫 거래일(1970-01-01부터 일수), "g": [다음 거래일까지 간격...], "p": [종가...], "v": [[행 번호, 주당 분배금], ...]}
한 종목이 실패해도 이전 파일을 그대로 두고 나머지는 계속합니다.
"""
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HIST = DATA / "hist"
KST = timezone(timedelta(hours=9))
EPOCH = date(1970, 1, 1)
UA = {"User-Agent": "Mozilla/5.0 (fire-dividend history bot; github.com/butlersiru/fire-dividend)"}

warnings = []


def warn(msg):
    warnings.append(msg)
    print("WARN:", msg, file=sys.stderr)


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


# 국내 ETF 이름으로 매매차익 과세 구분을 추정 (국내주식형만 매매차익 비과세)
FOREIGN_WORDS = ("미국", "나스닥", "S&P", "글로벌", "차이나", "중국", "항셍", "일본", "니케이", "인도", "베트남", "유럽",
                 "선진국", "신흥국", "국채", "채권", "회사채", "금리", "금현물", "골드", "금선물", "은선물", "달러", "엔화",
                 "TDF", "TRF", "원유", "WTI", "리츠", "혼합", "선물", "합성", "머니마켓", "CD", "KOFR", "단기", "대만", "테슬라",
                 "엔비디아", "애플", "필라델피아", "빅테크", "다우존스")
DOMESTIC_OK = ("코리아배당다우존스",)


def kr_gain_kind(name):
    if any(w in name for w in DOMESTIC_OK):
        return "dom"
    return "oth" if any(w in name for w in FOREIGN_WORDS) else "dom"


def encode(code, name, kind, ratio, rows, divs, gain_kind=None):
    """rows: [(date, close)] 오름차순, divs: {date: 주당 분배금}"""
    if len(rows) < 2:
        return None
    usd = kind == "us"
    t0 = (rows[0][0] - EPOCH).days
    gaps, prices, idx = [], [], {}
    prev = rows[0][0]
    for i, (d, c) in enumerate(rows):
        if i:
            gaps.append((d - prev).days)
            prev = d
        prices.append(round(c, 4) if usd else round(c, 1) if c < 1000 else int(round(c)))
        idx[d] = i
    v = []
    for d, amt in sorted(divs.items()):
        if amt <= 0:
            continue
        i = idx.get(d)
        if i is None:  # 휴장일에 잡힌 분배금은 그 다음 거래일로
            later = [k for k in idx if k > d]
            if not later:
                continue
            i = idx[min(later)]
        v.append([i, round(amt, 6) if usd else round(amt, 2)])
    out = {"c": code, "n": name, "t": kind, "r": ratio, "t0": t0, "g": gaps, "p": prices, "v": v}
    if gain_kind:
        out["k"] = gain_kind
    return out


def to_rows(series):
    rows = []
    for ts, val in series.items():
        try:
            f = float(val)
        except (TypeError, ValueError):
            continue
        if f != f or f <= 0:
            continue
        rows.append((ts.date() if hasattr(ts, "date") else ts, f))
    rows.sort()
    dedup = []
    for d, c in rows:
        if dedup and dedup[-1][0] == d:
            dedup[-1] = (d, c)
        else:
            dedup.append((d, c))
    return dedup


# ---------- Yahoo ----------
def yahoo():
    try:
        import yfinance as yf
        return yf
    except Exception as e:
        warn(f"yfinance를 불러오지 못했습니다: {e}")
        return None


def yahoo_history(yf, symbol):
    """(종가 rows, {날짜: 분배금})"""
    h = yf.Ticker(symbol).history(period="max", interval="1d", auto_adjust=False, actions=True)
    if h is None or len(h) == 0:
        return [], {}
    idx = h.index
    if getattr(idx, "tz", None) is not None:
        h.index = idx.tz_localize(None)
    rows = to_rows(h["Close"])
    divs = {}
    if "Dividends" in h:
        for ts, v in h["Dividends"].items():
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f > 0:
                divs[ts.date()] = divs.get(ts.date(), 0) + f
    return rows, divs


# ---------- 네이버 차트 (국내) ----------
def naver_history(code):
    r = requests.get("https://fchart.stock.naver.com/sise.nhn",
                     params={"symbol": code, "timeframe": "day", "count": 9000, "requestType": 0},
                     headers=UA, timeout=30)
    r.raise_for_status()
    rows = []
    for item in re.findall(r'data="([^"]+)"', r.text):
        parts = item.split("|")
        if len(parts) < 5:
            continue
        try:
            d = datetime.strptime(parts[0], "%Y%m%d").date()
            c = float(parts[4])
        except ValueError:
            continue
        if c > 0:
            rows.append((d, c))
    rows.sort()
    return rows


def kind_dists(code, cache):
    """KIND 캐시의 지급기준일 분배금 → 배당락일(기준일 직전 거래일)로 옮기기 전 원본 {기준일: 금액}"""
    out = {}
    for key, val in (cache.get("rows") or {}).items():
        c, _, day = key.partition("|")
        if c != code:
            continue
        try:
            out[date.fromisoformat(day)] = float(val[0] if isinstance(val, list) else val)
        except (ValueError, TypeError, IndexError):
            continue
    return out


KIND_ARCHIVE = HIST / "_kind.json"
KIND_FROM = date(2022, 1, 1)
KIND_BUDGET_SEC = 18 * 60


def kind_archive(codes, cache):
    """시뮬레이터용 국내 ETF 분배금 장기 보관본.

    계산기용 캐시(kr_dist_cache.json)는 최근 2년만 남기므로, 모으는 종목의 기록을 여기에 지우지 않고 쌓아요.
    캐시가 시작되기 전 기간은 KIND 공시를 오래된 달부터 조금씩(실행마다 최대 18분) 거슬러 채워요.
    """
    arc = load_json(KIND_ARCHIVE, {"next": KIND_FROM.isoformat(), "seen": [], "rows": {}})
    rows = arc.setdefault("rows", {})
    for key, val in (cache.get("rows") or {}).items():
        if key.split("|")[0] in codes:
            rows[key] = val
    starts = [k.split("|")[1] for k in (cache.get("rows") or {})]
    stop = date.fromisoformat(min(starts)) if starts else date.today()
    nxt = date.fromisoformat(arc.get("next") or KIND_FROM.isoformat())
    if nxt < stop:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import kind
            s = requests.Session()
            s.headers.update(kind.UA)
            orig_get, orig_post = s.get, s.post

            def polite(fn):
                def call(*args, **kw):
                    for wait in (0, 30, 90, 180):
                        if wait:
                            print(f"KIND 요청 제한(429) — {wait}초 쉬었다가 다시 시도")
                            time.sleep(wait)
                        time.sleep(1.2)
                        r = fn(*args, **kw)
                        if r.status_code != 429:
                            return r
                    return r
                return call
            s.get, s.post = polite(orig_get), polite(orig_post)
            seen = set(arc.get("seen", []))
            t0 = time.time()
            while nxt < stop and time.time() - t0 < KIND_BUDGET_SEC:
                end = min(nxt + timedelta(days=29), stop)
                found, page = [], 1
                while True:
                    got = kind._search(s, nxt, end, page)
                    found += got
                    if len(got) < 100:
                        break
                    page += 1
                    time.sleep(0.3)
                todo = sorted({a for a, t in found if kind.TITLE_OK in t.replace(" ", "") and a not in seen})
                for acpt in todo:
                    if time.time() - t0 > KIND_BUDGET_SEC:
                        break
                    try:
                        url = kind._doc_url(s, acpt)
                        if url:
                            r = s.get(url, timeout=30)
                            r.encoding = r.apparent_encoding or "utf-8"
                            for code, base, amt in kind._parse(r.text):
                                if code in codes:
                                    key = f"{code}|{base}"
                                    if key not in rows or rows[key][1] <= acpt:
                                        rows[key] = [amt, acpt]
                        seen.add(acpt)
                    except Exception as e:
                        warn(f"KIND {acpt} 읽기 실패: {e}")
                    time.sleep(0.25)
                else:
                    nxt = end + timedelta(days=1)
                    seen = {a for a in seen if a[:8] >= nxt.strftime("%Y%m%d")}
                    continue
                break
            arc["seen"] = sorted(seen)
            print(f"KIND 보관본: {nxt.isoformat()}까지 채움 (목표 {stop.isoformat()}), 기록 {len(rows)}건")
        except Exception as e:
            warn(f"KIND 보관본 채우기 실패: {e}")
    arc["next"] = nxt.isoformat()
    KIND_ARCHIVE.write_text(json.dumps(arc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"rows": rows}


def unadjust(rows, divs):
    """네이버 차트 종가는 분배금만큼 과거 가격을 깎은 수정주가예요. 분배금 기록으로 원래 종가를 되살려요.
    배당락일 t의 분배금 D에 대해 수정계수 f = 1 - D / 전날 원래 종가 를 그 전 가격에 곱했다고 보고 거꾸로 풀어요."""
    n = len(rows)
    out = [0.0] * n
    exd = {d for d, a in divs.items() if a > 0}
    F = 1.0
    for i in range(n - 1, -1, -1):
        d, adj = rows[i]
        if i + 1 < n and rows[i + 1][0] in exd:
            D = divs[rows[i + 1][0]]
            raw = adj / F + D
            if raw > D:
                F *= 1 - D / raw
        out[i] = (d, adj / F)
    return out


def compare(a, b):
    """두 종가 시계열의 같은 날 상대 차이 (중앙값, 최댓값)"""
    m = dict(b)
    diffs = sorted(abs(c / m[d] - 1) for d, c in a if d in m and m[d] > 0)
    if not diffs:
        return None
    return diffs[len(diffs) // 2], diffs[-1]


def merge_kr_divs(rows, yahoo_divs, kind):
    """Yahoo 분배금을 기본으로, 그 근처(±7일)에 없는 KIND 분배금을 배당락일 기준으로 더합니다."""
    days = [d for d, _ in rows]
    divs = dict(yahoo_divs)
    for rec, amt in kind.items():
        if any(abs((d - rec).days) <= 7 for d in divs):
            continue
        before = [d for d in days if d < rec]
        if before:
            divs[before[-1]] = amt
    return divs


BOK_URL = "https://www.bok.or.kr/portal/singl/baseRate/list.do"


def update_base_rate():
    """한국은행 기준금리 변동 표를 읽어 data/hist/base_rate.json을 갱신해요 (샤프지수 무위험 수익률용).
    읽은 표가 이상하면(행이 너무 적거나 최근 기록이 사라지면) 기존 파일을 그대로 둬요."""
    path = HIST / "base_rate.json"
    old = load_json(path, {"items": []})
    try:
        r = requests.get(BOK_URL, params={"dataSeCd": "01", "menuNo": "200643"}, headers=UA, timeout=30)
        r.raise_for_status()
        text = re.sub(r"\s+", " ", r.text)
        rows = []
        for y, m, d, rate in re.findall(r"<td[^>]*>\s*(\d{4})\s*</td>\s*<td[^>]*>\s*(\d{1,2})월\s*(\d{1,2})일\s*</td>\s*<td[^>]*>\s*([\d.]+)\s*</td>", text):
            rows.append([f"{int(y):04d}-{int(m):02d}-{int(d):02d}", float(rate)])
        rows = sorted({k: v for k, v in rows}.items())
        rows = [[k, v] for k, v in rows]
        prev = old.get("items", [])
        if len(rows) < 40 or (prev and rows[-1][0] < prev[-1][0]) or not all(0 <= v < 20 for _, v in rows):
            warn(f"기준금리 표가 이상해 기존 파일을 유지해요 ({len(rows)}행)")
            return
        if rows != prev:
            path.write_text(json.dumps({"source": old.get("source", "한국은행 기준금리 변동추이"),
                                        "updatedAt": datetime.now(KST).date().isoformat(), "items": rows},
                                       ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"기준금리 {len(rows)}건, 최근 {rows[-1][0]} {rows[-1][1]}%")
    except Exception as e:
        warn(f"기준금리 갱신 실패: {e}")


def main():
    HIST.mkdir(parents=True, exist_ok=True)
    update_base_rate()
    cfg = load_json(DATA / "tickers.json", {"us": [], "kr": []})
    extra = load_json(DATA / "hist_list.json", {"us": [], "kr": []})
    etf = load_json(DATA / "etf.json", {})
    kr_names = {u["c"]: u["n"] for u in etf.get("krEtfs", [])}
    kr_names.update({i["code"]: i["name"] for i in etf.get("items", []) if i.get("type") == "kr_etf"})
    cache = load_json(DATA / "kr_dist_cache.json", {})
    yf = yahoo()

    us = {}
    for t in cfg.get("us", []):
        us[t["symbol"]] = {"n": t.get("name") or t["symbol"]}
    for t in extra.get("us", []):
        us.setdefault(t["s"], {"n": t.get("n") or t["s"]})
    kr = {}
    for t in cfg.get("kr", []):
        kr[t["code"]] = {"r": t.get("taxableRatio", 100)}
    for t in extra.get("kr", []):
        kr.setdefault(t["c"], {}).update({k: v for k, v in t.items() if k in ("r", "k", "n")})

    try:
        cache = kind_archive(set(kr), cache)
    except Exception as e:
        warn(f"KIND 보관본 실패: {e}")

    index = []
    prev_index = {e["c"]: e for e in load_json(HIST / "index.json", {}).get("items", [])}

    def save(code, obj):
        path = HIST / f"{code}.json"
        path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        d0 = EPOCH + timedelta(days=obj["t0"])
        d1 = d0 + timedelta(days=sum(obj["g"]))
        e = {"c": code, "n": obj["n"], "t": obj["t"], "s": d0.isoformat(), "e": d1.isoformat()}
        if obj["t"] != "us":
            e["r"] = obj["r"]
            e["k"] = obj.get("k", "oth")
        index.append(e)

    def keep_old(code):
        if (HIST / f"{code}.json").exists() and code in prev_index:
            index.append(prev_index[code])

    # 환율
    if yf:
        try:
            rows, _ = yahoo_history(yf, "KRW=X")
            obj = encode("USDKRW", "원달러 환율", "fx", 0, rows, {})
            if obj:
                (HIST / "USDKRW.json").write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
                print(f"환율 {len(rows)}일")
        except Exception as e:
            warn(f"환율 실패: {e}")

    for sym, meta in sorted(us.items()):
        try:
            rows, divs = yahoo_history(yf, sym) if yf else ([], {})
            obj = encode(sym, meta["n"], "us", 100, rows, divs)
            if not obj:
                raise ValueError("시세 없음")
            save(sym, obj)
            print(f"{sym} {len(rows)}일, 분배 {len(obj['v'])}회")
        except Exception as e:
            warn(f"{sym} 실패: {e}")
            keep_old(sym)

    for code, meta in sorted(kr.items()):
        name = meta.get("n") or kr_names.get(code) or code
        try:
            try:
                nrows = naver_history(code)
            except Exception as e:
                warn(f"{code} 네이버 시세 실패: {e}")
                nrows = []
            yrows, ydiv = [], {}
            if yf and code.isdigit():
                try:
                    yrows, ydiv = yahoo_history(yf, code + ".KS")
                except Exception as e:
                    warn(f"{code} Yahoo 실패: {e}")
            base = sorted({d: 0 for d, _ in yrows + nrows}.items())
            divs = merge_kr_divs(base, ydiv, kind_dists(code, cache))
            if yrows:
                # 숫자 코드는 Yahoo 원래 종가(분배금 미반영)를 그대로 써요. 네이버 되살린 값과 맞는지 로그로 확인.
                rows = yrows
                if nrows:
                    c = compare(unadjust(nrows, divs), yrows)
                    if c:
                        print(f"  {code} 네이버 복원 vs Yahoo 차이: 중앙 {c[0]*100:.2f}%, 최대 {c[1]*100:.2f}%")
                last = yrows[-1][0]
                rows = rows + [r for r in unadjust(nrows, divs) if r[0] > last] if nrows else rows
            else:
                rows = unadjust(nrows, divs) if nrows else []
            obj = encode(code, name, "kr", meta.get("r", 100), rows, divs, meta.get("k") or kr_gain_kind(name))
            if not obj:
                raise ValueError("시세 없음")
            save(code, obj)
            print(f"{code} {name} {len(rows)}일, 분배 {len(obj['v'])}회")
        except Exception as e:
            warn(f"{code} 실패: {e}")
            keep_old(code)

    if len(index) < 0.5 * len(prev_index):
        warn(f"종목 수가 {len(index)}개로 급감해 이전 목록을 유지합니다.")
        index = list(prev_index.values())
    (HIST / "index.json").write_text(json.dumps({"updatedAt": datetime.now(KST).isoformat(timespec="seconds"),
                                                 "items": sorted(index, key=lambda e: (e["t"], e["c"])),
                                                 "warnings": warnings}, ensure_ascii=False, separators=(",", ":")),
                                     encoding="utf-8")
    print(f"저장 완료: {len(index)}종목, 경고 {len(warnings)}건")


if __name__ == "__main__":
    main()
