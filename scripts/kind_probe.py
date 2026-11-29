import re, requests, datetime as dt
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (fire-dividend data bot)","Referer":"https://kind.krx.co.kr/disclosure/details.do"})
to=dt.date.today();fr=to-dt.timedelta(days=40)
data={"method":"searchDetailsSub","currentPageSize":"100","pageIndex":"1","orderMode":"1","orderStat":"D","forward":"details_sub","disclosureType01":"","disclosureType02":"","disclosureType03":"","disclosureType04":"","disclosureType05":"","disclosureType06":"","disclosureType07":"","disclosureType08":"","disclosureType09":"","disclosureType10":"","disclosureType11":"","disclosureType13":"","disclosureType14":"","disclosureType20":"","pDisclosureType01":"","pDisclosureType02":"","pDisclosureType03":"","pDisclosureType04":"","pDisclosureType05":"","pDisclosureType06":"","pDisclosureType07":"","pDisclosureType08":"","pDisclosureType09":"","pDisclosureType10":"","pDisclosureType11":"","pDisclosureType13":"","pDisclosureType14":"","pDisclosureType20":"","searchCodeType":"","repIsuSrtCd":"","allRepIsuSrtCd":"","oldSearchCorpName":"","disclosureType":"","disTypevalue":"","reportNm":"ETF이익금분배","reportCd":"","searchCorpName":"","business":"","marketType":"","settlementMonth":"","securities":"","submitOblgNm":"","enterprise":"","fromDate":fr.isoformat(),"toDate":to.isoformat(),"reportNmTemp":"ETF이익금분배","reportNmPop":"","bfrDsclsType":"on"}
r=S.post("https://kind.krx.co.kr/disclosure/details.do",data=data,timeout=30)
print("STATUS",r.status_code,len(r.text));t=r.text
print(t[:2500])
ids=re.findall(r"openDisclsViewer\('(\d+)'",t);print("ACPT",len(ids),ids[:5])
if ids:
    a=ids[0];v=S.get(f"https://kind.krx.co.kr/common/disclsviewer.do?method=searchInitInfo&acptNo={a}",timeout=30).text
    print("VIEWER",v[:1500]);docs=re.findall(r"<option value=['\"](\d+)\|",v)+re.findall(r"docNo['\"]?\s*[:=]\s*['\"](\d+)",v);print("DOCS",docs[:5])
    if docs:
        c=S.get(f"https://kind.krx.co.kr/common/disclsviewer.do?method=searchContents&docNo={docs[0]}",timeout=30).text
        print("CONTENTS",c[:1500]);m=re.search(r"(https?://kind\.krx\.co\.kr)?(/external/[^'\"]+\.htm)",c);print("HTM",m and m.group(2))
        if m:
            h=S.get("https://kind.krx.co.kr"+m.group(2),timeout=30);h.encoding=h.apparent_encoding;print("DOC",re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",h.text))[:2000])
