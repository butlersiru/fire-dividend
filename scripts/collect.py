"""월배당 계산기용 시세·배당 데이터 수집기.

GitHub Actions에서 하루 한 번 실행돼 data/etf.json을 만듭니다.
- 국내 ETF 종가: 금융위원회 증권상품시세정보 (공공데이터포털, DATA_GO_KR_KEY 필요)
- 미국 종목 시세·배당, 국내 ETF 분배금, 환율: Yahoo Finance (yfinance)
한 소스가 실패해도 이전 값이나 기본값을 유지하고 나머지는 계속 갱신합니다.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kind  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TICKERS = ROOT / "data" / "tickers.json"
OUT = ROOT / "data" / "etf.json"
KST = timezone(timedelta(hours=9))

DATA_GO_KR_URLS = [
    "https://apis.data.go.kr/1160100/GetSecuritiesProductInfoService_V2/getETFPriceInfo_V2",
    "https://apis.data.go.kr/1160100/service/GetSecuritiesProductInfoService/getETFPriceInfo",
]

warnings = []


def warn(msg):
    warnings.append(msg)
    print("WARN:", msg, file=sys.stderr)


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------- 국내 ETF 종가 (공공데이터포털) ----------
def fetch_kr_etf_prices(key):
    """가장 최근 거래일의 전체 ETF 종가를 {코드: {n, p}}로 돌려줍니다."""
    if not key:
        warn("DATA_GO_KR_KEY가 없어 국내 ETF 시세를 건너뜁니다.")
        return {}, None
    today = datetime.now(KST).date()
    for url in DATA_GO_KR_URLS:
        for back in range(0, 10):
            day = (today - timedelta(days=back)).strftime("%Y%m%d")
            try:
                r = requests.get(url, params={"serviceKey": key, "resultType": "json",
                                              "numOfRows": 3000, "pageNo": 1, "basDt": day}, timeout=30)
                if r.status_code != 200:
                    warn(f"공공데이터 {url.rsplit('/', 1)[-1]} HTTP {r.status_code}")
                    break
                body = r.json().get("response", {}).get("body", {})
                items = body.get("items", {}) or {}
                rows = items.get("item", []) if isinstance(items, dict) else []
                if isinstance(rows, dict):
                    rows = [rows]
                if not rows:
                    continue
                out = {}
                for it in rows:
                    code = str(it.get("srtnCd", "")).strip()
                    if code.startswith("A") and len(code) == 7:
                        code = code[1:]
                    try:
                        price = float(it.get("clpr"))
                    except (TypeError, ValueError):
                        continue
                    if code and price > 0:
                        out[code] = {"n": str(it.get("itmsNm", "")).strip(), "p": price}
                if out:
                    print(f"국내 ETF {len(out)}종 시세 ({day})")
                    return out, f"{day[:4]}-{day[4:6]}-{day[6:]}"
            except Exception as e:  # 네트워크·형식 오류
                warn(f"공공데이터 조회 실패: {type(e).__name__}: {e}")
                break
    warn("국내 ETF 시세를 가져오지 못했습니다.")
    return {}, None


# ---------- Yahoo Finance ----------
def yahoo():
    try:
        import yfinance as yf
        return yf
    except Exception as e:
        warn(f"yfinance를 불러오지 못했습니다: {e}")
        return None


def dividend_info(yf, symbol):
    """최근 1년 배당 합계, 지급 주기, 지급월(배당락 기준)."""
    divs = yf.Ticker(symbol).dividends
    if divs is None or len(divs) == 0:
        return None
    idx = divs.index
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    cutoff = datetime.utcnow() - timedelta(days=365)
    recent = divs[idx >= cutoff]
    recent.index = idx[idx >= cutoff]
    if len(recent) == 0:
        return None
    n = len(recent)
    freq = "M" if n >= 10 else "Q" if n >= 3 else "S" if n == 2 else "A"
    months = sorted({int(d.month) for d in recent.index}) if freq != "M" else []
    by = [0.0] * 12
    for d, v in zip(recent.index, recent.values):
        by[int(d.month) - 1] += float(v)
    return {"dps12m": round(float(recent.sum()), 4), "freq": freq, "payMonths": months, "byMonth": [round(x, 4) for x in by]}


def last_close(yf, symbol):
    h = yf.Ticker(symbol).history(period="7d")
    if h is None or len(h) == 0:
        return None
    return float(h["Close"].dropna().iloc[-1])


def sane(new, old, label):
    """이전 값 대비 60% 넘게 바뀌면 의심스러운 값으로 보고 이전 값을 유지."""
    if old and new and abs(new - old) / old > 0.6:
        warn(f"{label}: {old} → {new} 변동이 커서 이전 값을 유지합니다.")
        return old
    return new or old


# ---------- 전체 종목 일괄 수집 ----------
SYMDIR = [
    ("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt", "Symbol", "ETF"),
    ("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt", "ACT Symbol", "ETF"),
]
STOCK_WORDS = ("Common Stock", "Ordinary Share", "Common Shares", "Depositary", "Beneficial Interest", "Class A", "Class B")
SKIP_WORDS = ("Warrant", "Right", " Unit", "Units", "Preferred", "Notes", "Debenture", "Depositary Share representing")


def us_universe():
    """나스닥 Symbol Directory에서 미국 상장 ETF·보통주 목록을 {티커: (이름, ETF여부)}로."""
    out = {}
    for url, col, etf_col in SYMDIR:
        try:
            r = requests.get(url, timeout=60)
            r.raise_for_status()
        except Exception as e:
            warn(f"미국 종목 목록 실패 {url.rsplit('/', 1)[-1]}: {e}")
            continue
        lines = [l for l in r.text.splitlines() if l and not l.startswith("File Creation Time")]
        head = lines[0].split("|")
        for l in lines[1:]:
            row = dict(zip(head, l.split("|")))
            sym = row.get(col, "").strip()
            name = row.get("Security Name", "").strip()
            if not sym or row.get("Test Issue") == "Y" or "$" in sym or len(sym) > 6:
                continue
            is_etf = row.get(etf_col) == "Y"
            if not is_etf:
                if not any(w in name for w in STOCK_WORDS) or any(w in name for w in SKIP_WORDS):
                    continue
            clean = name.split(" - ")[0].strip() if not is_etf else name
            if not is_etf:
                clean = re.sub(r"\s+(Class [A-Z]\s+)?(Common Stock|Common Shares|Ordinary Shares?|American Depositary Shares?).*$", "", clean).strip() or clean
            out[sym.replace(".", "-")] = (clean[:80], is_etf)
    print(f"미국 상장 목록 {len(out)}종 (ETF {sum(1 for v in out.values() if v[1])})")
    return out


def bulk_yahoo(yf, symbols, chunk=200):
    """여러 종목의 최근 종가와 최근 1년 배당을 묶어서 조회."""
    import pandas as pd
    res = {}
    cutoff = pd.Timestamp.utcnow().tz_localize(None) - pd.Timedelta(days=365)
    for i in range(0, len(symbols), chunk):
        part = symbols[i:i + chunk]
        try:
            df = yf.download(part, period="1y", interval="1d", actions=True, auto_adjust=False,
                             group_by="ticker", threads=True, progress=False)
        except Exception as e:
            warn(f"일괄 조회 실패 {i}~: {e}")
            continue
        if df is None or len(df) == 0:
            continue
        for sym in part:
            try:
                sub = df[sym] if isinstance(df.columns, pd.MultiIndex) else df
                close = sub["Close"].dropna()
                if len(close) == 0:
                    continue
                divs = sub["Dividends"].fillna(0) if "Dividends" in sub else pd.Series(dtype=float)
                idx = divs.index.tz_localize(None) if getattr(divs.index, "tz", None) is not None else divs.index
                divs = pd.Series(divs.values, index=idx)
                recent = divs[(divs.index >= cutoff) & (divs > 0)]
                n = len(recent)
                freq = "M" if n >= 10 else "Q" if n >= 3 else "S" if n == 2 else "A"
                by = [0.0] * 12
                for d, v in zip(recent.index, recent.values):
                    by[int(d.month) - 1] += float(v)
                res[sym] = {"price": round(float(close.iloc[-1]), 4), "dps12m": round(float(recent.sum()), 4),
                            "freq": freq, "payMonths": sorted({int(d.month) for d in recent.index}) if freq != "M" and n else [],
                            "byMonth": [round(x, 4) for x in by]}
            except Exception:
                continue
        print(f"일괄 조회 {min(i + chunk, len(symbols))}/{len(symbols)}")
    return res


def main():
    cfg = load_json(TICKERS, {"us": [], "kr": []})
    prev = load_json(OUT, {})
    prev_items = {i.get("id"): i for i in prev.get("items", [])}
    key = os.environ.get("DATA_GO_KR_KEY", "").strip()
    yf = yahoo()

    kr_prices, price_date = fetch_kr_etf_prices(key)
    items = []

    # 국내 ETF 분배금: 한국거래소 KIND 분배금 공시 (Yahoo에 없는 새 코드 ETF까지)
    kind_sum = {}
    try:
        series, _ok = kind.update(ROOT / "data" / "kr_dist_cache.json")
        for c, ser in series.items():
            sm = kind.summarize(ser, name=(kr_prices.get(c) or {}).get("n", ""))
            if sm:
                kind_sum[c] = sm
        print(f"KIND 분배금 {len(kind_sum)}종")
    except Exception as e:
        warn(f"KIND 분배금 수집 실패: {e}")

    # 미국 종목
    for t in cfg.get("us", []):
        old = prev_items.get(t["id"], {})
        price, info = None, None
        if yf:
            try:
                price = last_close(yf, t["symbol"])
                info = dividend_info(yf, t["symbol"])
            except Exception as e:
                warn(f"{t['symbol']} Yahoo 조회 실패: {e}")
        dps = sane(info and info["dps12m"], old.get("dps12m") or t.get("dps12m_fallback"), t["symbol"] + " 배당")
        price = sane(price, old.get("price"), t["symbol"] + " 주가")
        if not price:
            warn(f"{t['symbol']} 주가가 없어 목록에서 뺍니다.")
            continue
        name = t.get("name") or old.get("name")
        if not name and yf:
            try:
                name = yf.Ticker(t["symbol"]).info.get("shortName")
            except Exception:
                name = None
        items.append({"id": t["id"], "code": t["symbol"], "name": name or t["symbol"], "type": "us", "currency": "USD",
                      "price": round(price, 4), "dps12m": dps or 0,
                      "freq": (info or old).get("freq", "M"), "payMonths": (info or old).get("payMonths", []),
                      "byMonth": (info or old).get("byMonth"), "taxableRatio": 100})

    # 국내 ETF
    for t in cfg.get("kr", []):
        code = t["code"]
        old = prev_items.get(code, {})
        row = kr_prices.get(code, {})
        price = sane(row.get("p"), old.get("price"), code + " 주가")
        name = row.get("n") or old.get("name") or t.get("name") or code
        info = kind_sum.get(code)
        if not info and yf and code.isdigit():
            try:
                info = dividend_info(yf, code + ".KS")
            except Exception as e:
                warn(f"{code} 분배금 조회 실패: {e}")
        dps = sane(info and info["dps12m"], old.get("dps12m") or t.get("dps12m_fallback"), code + " 분배금")
        if not price:
            warn(f"{code} 시세가 없어 목록에서 뺍니다.")
            continue
        it = {"id": code, "code": code, "name": name, "type": "kr_etf", "currency": "KRW",
              "price": price, "dps12m": dps or 0,
              "freq": (info or old).get("freq", "M"), "payMonths": (info or old).get("payMonths", []),
              "byMonth": (info or old).get("byMonth"), "taxableRatio": t.get("taxableRatio", 100)}
        if t.get("note"):
            it["note"] = t["note"]
        elif not dps:
            it["note"] = "최근 1년 분배금 데이터를 아직 못 가져왔어요. 운용사 공지를 보고 주당 배당 칸에 직접 넣어주세요."
        items.append(it)

    # 환율
    fx = prev.get("fx")
    if yf:
        try:
            fx = sane(last_close(yf, "KRW=X"), fx, "원달러 환율")
        except Exception as e:
            warn(f"환율 조회 실패: {e}")

    kr_all = kr_prices or {u["c"]: {"n": u["n"], "p": u["p"]} for u in prev.get("krEtfs", [])}
    prev_kr = {u["c"]: u for u in prev.get("krEtfs", [])}

    # 국내 ETF 전체 분배금 (숫자 코드만 Yahoo에 있음)
    kr_div = {}
    if yf and kr_all:
        codes = [c for c in kr_all if c.isdigit()]
        got = bulk_yahoo(yf, [c + ".KS" for c in codes])
        kr_div = {k[:-3]: v for k, v in got.items()}
        print(f"국내 ETF 분배금 {sum(1 for v in kr_div.values() if v['dps12m'] > 0)}종")
    kr_list = []
    for c, v in sorted(kr_all.items()):
        e = {"c": c, "n": v["n"], "p": v["p"]}
        dv = kind_sum.get(c) or kr_div.get(c) or {}
        old = prev_kr.get(c, {})
        d = dv.get("dps12m") if dv else old.get("d")
        if d:
            e["d"] = d
            e["f"] = (dv or old).get("freq", old.get("f", "M")) if dv else old.get("f", "M")
            mo = dv.get("payMonths") if dv else old.get("m")
            if mo:
                e["m"] = mo
            hb = dv.get("byMonth") if dv else old.get("h")
            if hb and any(hb):
                e["h"] = hb
            if dv.get("est"):
                e["x"] = dv["est"]  # 1: 연환산, 2: 첫 분배로 월배당 가정, 3: 기록 1회뿐
        kr_list.append(e)

    # 미국 전체 (배당 주는 ETF·보통주)
    us_all = []
    uni = us_universe() if yf else {}
    curated = {u["symbol"] for u in cfg.get("us", [])}
    prev_us = load_json(OUT.parent / "us_all.json", {}).get("items", [])
    if uni:
        syms = [s for s in sorted(uni) if s not in curated]
        got = bulk_yahoo(yf, syms)
        for sym in syms:
            g = got.get(sym)
            if g and g["dps12m"] > 0 and g["price"] > 0:
                e = {"s": sym, "n": uni[sym][0], "p": g["price"], "d": g["dps12m"], "f": g["freq"], "e": 1 if uni[sym][1] else 0}
                if g["payMonths"]:
                    e["m"] = g["payMonths"]
                if g.get("byMonth") and any(g["byMonth"]):
                    e["h"] = g["byMonth"]
                us_all.append(e)
    if len(us_all) < 0.5 * len(prev_us):
        warn(f"미국 전체 종목이 {len(us_all)}개로 급감해 이전 목록({len(prev_us)}개)을 유지합니다.")
        us_all = prev_us
    (OUT.parent / "us_all.json").write_text(json.dumps({"updatedAt": datetime.now(KST).isoformat(timespec="seconds"), "items": us_all},
                                                       ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    out = {
        "updatedAt": datetime.now(KST).isoformat(timespec="seconds"),
        "priceDate": price_date or prev.get("priceDate"),
        "fx": round(fx, 2) if fx else None,
        "items": items,
        "krEtfs": kr_list,
        "usCount": len(us_all),
        "warnings": warnings,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"저장 완료: 대표 종목 {len(items)}개, 국내 ETF {len(kr_list)}개, 미국 배당 종목 {len(us_all)}개, 경고 {len(warnings)}건")


if __name__ == "__main__":
    main()
