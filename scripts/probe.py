import re, requests
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"})
for u in ["https://www.funetf.co.kr/product/etf/view/KR70219E0005","https://www.funetf.co.kr/product/etf/distribution"]:
    r=S.get(u,timeout=30);t=r.text;print("==",u,r.status_code,len(t))
    for m in sorted(set(re.findall(r"""['"](/[A-Za-z0-9_/\-\.]*(?:api|ajax|Distr|distr|Divi|divi|list|List)[A-Za-z0-9_/\-\.]*)['"]""",t)))[:60]:print("  EP",m)
    js=sorted(set(re.findall(r'<script[^>]+src="([^"]+)"',t)));print("  JS",js[:30])
    for j in js:
        if j.startswith("/") and ("product" in j or "etf" in j.lower() or "distr" in j.lower()):
            jt=S.get("https://www.funetf.co.kr"+j,timeout=30).text
            for m in sorted(set(re.findall(r"""['"`](/[A-Za-z0-9_/\-\.]*(?:api|ajax|Distr|distr|Divi|divi)[A-Za-z0-9_/\-\.]*)['"`]""",jt)))[:40]:print("   JSEP",j,m)
    i=t.find("과세");print("  CTX",re.sub(r"\s+"," ",t[max(0,i-1500):i+500]) if i>0 else None)
