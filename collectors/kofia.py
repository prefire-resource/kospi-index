"""금융투자협회 freesis 수집기 — 증시자금추이

kofia_funds.csv (단위: 백만원)
  deposits   투자자예탁금
  unsettled  위탁매매 미수금
  forced     미수금 대비 실제 반대매매 금액
  forced_pct 반대매매 비중(%)
  credit     신용거래융자 전체
  credit_kospi 신용거래융자 유가증권시장

freesis 는 브라우저로 보는 화면을 전제로 만들어져 있다. 쿠키 없이 바로
POST 하면 JSON 대신 HTML 이 돌아온다. 그래서 메인 페이지를 먼저 열어
세션 쿠키를 받은 뒤 요청한다. 그래도 실패하면 응답 본문 앞부분을 로그에
남겨, 차단인지 구조 변경인지 눈으로 구분할 수 있게 한다.
"""
from __future__ import annotations

import time

import pandas as pd
import requests

from .common import UA, log, upsert_csv, last_date

BASE = "https://freesis.kofia.or.kr"
URL = f"{BASE}/meta/getMetaDataList.do"
MAIN = f"{BASE}/stat/main.do"
OBJ_FUNDS = "STATSCU0100000060BO"    # 예탁금·미수금·반대매매
OBJ_CREDIT = "STATSCU0100000070BO"   # 신용거래융자·대주

_SESSION: requests.Session | None = None


def _session() -> requests.Session:
    """메인 페이지를 먼저 열어 세션 쿠키를 받아 둔다."""
    global _SESSION
    if _SESSION is not None:
        return _SESSION
    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Upgrade-Insecure-Requests": "1",
    })
    try:
        r = s.get(MAIN, timeout=30)
        log.info("금투협 세션 준비: HTTP %s, 쿠키 %s, 본문 %d자",
                 r.status_code, list(s.cookies.keys()), len(r.text))
    except Exception as e:
        log.warning("금투협 메인 페이지 접속 실패 (쿠키 없이 진행): %s", str(e)[:200])
    _SESSION = s
    return s


def _post(payload: dict, retries: int = 3) -> dict:
    hdr = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/json; charset=UTF-8",
        "Origin": BASE,
        "Referer": MAIN,
        "X-Requested-With": "XMLHttpRequest",
    }
    last = None
    for i in range(retries):
        try:
            r = _session().post(URL, json=payload, headers=hdr, timeout=30)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code} / 본문 앞부분: "
                                   f"{r.text[:200].replace(chr(10), ' ')}")
            try:
                return r.json()
            except ValueError:
                ct = r.headers.get("Content-Type", "?")
                body = r.text[:300].replace("\n", " ").replace("\r", " ")
                raise RuntimeError(f"JSON 아님 (Content-Type {ct}, {len(r.text)}자): {body}")
        except Exception as e:
            last = e
            log.warning("금투협 재시도 %d/%d: %s", i + 1, retries, str(e)[:280])
            if i < retries - 1:
                time.sleep(2 * (i + 1))
    raise RuntimeError(f"금투협 요청 실패: {str(last)[:300]}")


def _query(obj: str, frm: str, to: str) -> pd.DataFrame:
    payload = {"dmSearch": {"tmpV40": "1000000", "tmpV41": "1", "tmpV6": "2", "tmpV7": "1",
                            "tmpV4": "", "tmpV11": "", "tmpV1": "RD",
                            "tmpV45": frm, "tmpV46": to, "OBJ_NM": obj}}
    rows = _post(payload).get("ds1", [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df = df[df["TMPV1"].notna()]
    df["date"] = pd.to_datetime(df["TMPV1"], format="%Y%m%d", errors="coerce")
    return df.dropna(subset=["date"])


def collect(start: str, end: str | None = None, pause: float = 0.4) -> pd.DataFrame:
    end = end or pd.Timestamp.today().strftime("%Y%m%d")
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    funds, credit = [], []
    for y in range(s.year, e.year + 1):
        a = max(s, pd.Timestamp(f"{y}-01-01")).strftime("%Y%m%d")
        b = min(e, pd.Timestamp(f"{y}-12-31")).strftime("%Y%m%d")
        f = _query(OBJ_FUNDS, a, b)
        time.sleep(pause)
        c = _query(OBJ_CREDIT, a, b)
        time.sleep(pause)
        log.info("금투협 %s: 자금 %d행, 신용 %d행", y, len(f), len(c))
        if not f.empty:
            funds.append(f[["date", "TMPV2", "TMPV5", "TMPV6", "TMPV7"]]
                         .rename(columns={"TMPV2": "deposits", "TMPV5": "unsettled",
                                          "TMPV6": "forced", "TMPV7": "forced_pct"}))
        if not c.empty:
            credit.append(c[["date", "TMPV2", "TMPV3"]]
                          .rename(columns={"TMPV2": "credit", "TMPV3": "credit_kospi"}))
    if not funds and not credit:
        return pd.DataFrame()
    out = pd.concat(funds) if funds else pd.DataFrame(columns=["date"])
    if credit:
        out = out.merge(pd.concat(credit), on="date", how="outer")
    num = [c for c in out.columns if c != "date"]
    out[num] = out[num].apply(pd.to_numeric, errors="coerce")
    return out.sort_values("date")


def run(start: str | None = None, days_back: int = 20) -> None:
    if start is None:
        prev = last_date("kofia_funds.csv")
        start = ((prev - pd.Timedelta(days=days_back)) if prev is not None
                 else pd.Timestamp("2008-01-01")).strftime("%Y%m%d")
    df = collect(start)
    if df.empty:
        raise RuntimeError("금투협에서 받은 데이터가 없습니다 (차단 또는 응답 구조 변경 가능성)")
    upsert_csv("kofia_funds.csv", df)


if __name__ == "__main__":
    import sys
    run(sys.argv[1] if len(sys.argv) > 1 else None)
