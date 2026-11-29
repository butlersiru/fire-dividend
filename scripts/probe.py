import re, requests
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36","Accept-Language":"ko-KR,ko;q=0.9"})
U=["https://investments.miraeasset.com/tigeretf/ko/distribution/overall/list.do",
"https://www.samsungfund.com/etf/lounge/notice.do",
"https://www.samsungfund.com/etf/product/list.do",
"https://www.riseetf.co.kr/",
"https://www.aceetf.co.kr/",
"https://www.plusetf.co.kr/",
"https://www.soletf.com/",
"https://seibro.or.kr/websquare/control.jsp?w2xPath=/IPORTAL/user/etf/BIP_CNTS06030V.xml&menuNo=179",
"https://www.funetf.co.kr/",
"https://data.krx.co.kr/contents/MDC/MAIN/main/index.cmd"]
for u in U:
    try:
        r=S.get(u,timeout=30);t=r.text;print("==",r.status_code,len(t),u)
        if "tiger" in u:
            i=t.find("과세표준");print("   ",re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",t[i-200:i+3000]))[:1500] if i>0 else "no 과세표준")
            for m in sorted(set(re.findall(r"""['"](/tigeretf/[A-Za-z0-9_/\-\.]*(?:distribution|Distribution)[A-Za-z0-9_/\-\.]*)['"]""",t)))[:30]:print("   EP",m)
    except Exception as e:print("== ERR",u,e)
