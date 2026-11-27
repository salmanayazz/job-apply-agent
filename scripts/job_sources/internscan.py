#!/usr/bin/env python3
"""Hourly scan: Simplify Summer2027 README + Jobright CA/US SWE -> big-tech filter -> Discord."""
import json, re, subprocess, time, os, html, urllib.request, urllib.error
from urllib.parse import urlsplit, urlunsplit
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

import creds  # noqa: E402
# The webhook is a secret: INTERNSCAN_WEBHOOK in secrets/job_host.env (or the environment), never in this file.
HOOK = os.environ.get("INTERNSCAN_WEBHOOK") or creds.load_env(os.path.join(creds.secrets_dir(), "job_host.env")).get("INTERNSCAN_WEBHOOK", "")
STATE = os.path.join(config.DATA_DIR, "intern_scan_seen.json")
SIMPLIFY = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md"
JR = {"jobright-ca": "https://jobright.ai/minisites-jobs/intern/ca/swe?embed=true",
      "jobright-us": "https://jobright.ai/minisites-jobs/intern/us/swe?embed=true"}

BIG = ["google", "alphabet", "youtube", "waymo", "deepmind", "meta", "facebook", "instagram", "whatsapp",
       "amazon", "aws", "amazon web services", "apple", "microsoft", "linkedin", "github", "netflix",
       "nvidia", "tesla", "openai", "anthropic", "uber", "lyft", "airbnb", "stripe", "salesforce",
       "adobe", "oracle", "ibm", "intel", "amd", "qualcomm", "cisco", "snowflake", "databricks",
       "palantir", "spacex", "doordash", "pinterest", "snap", "snap inc", "tiktok", "bytedance",
       "dropbox", "twitter", "x", "block", "square", "paypal", "shopify", "atlassian", "servicenow",
       "workday", "vmware", "broadcom", "samsung", "sony", "roblox", "coinbase", "robinhood"]
BIGSET = set(BIG)


def is_big(name):
    n = re.sub(r"[^a-z0-9 ]", " ", name.lower())
    n = re.sub(r"\b(inc|llc|ltd|corp|corporation|the)\b", " ", n)
    n = " ".join(n.split())
    if n in BIGSET:
        return True
    # allow "amazon web services", "google cloud", "meta platforms", "microsoft ai" etc. (first word match, multiword safe list)
    first = n.split(" ")[0] if n else ""
    return first in BIGSET and first not in ("x", "block", "square", "snap", "meta") or \
        (first in ("meta", "snap") and len(n.split()) <= 2)


def fetch(url):
    try:
        r = subprocess.run(["curl", "-sL", "-A", "Mozilla/5.0", "-m", "60", url], capture_output=True, timeout=75)
        return r.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def strip_url(u):
    s = urlsplit(u)
    return urlunsplit((s.scheme, s.netloc, s.path, "", ""))


def parse_simplify(md):
    jobs, company = [], ""
    for row in re.findall(r"<tr>(.*?)</tr>", md, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(tds) < 4:
            continue
        c = re.sub(r"<[^>]+>", "", tds[0]).strip()
        if c and c != "↳":
            company = html.unescape(c)
        role = html.unescape(re.sub(r"<[^>]+>", "", tds[1])).strip()
        loc = html.unescape(re.sub(r"<br\s*/?>", "; ", tds[2])); loc = re.sub(r"<[^>]+>", "", loc).strip()
        if "🔒" in tds[3] or "🔒" in row:
              continue
        m = re.search(r'href="([^"]+)"', tds[3])
        if not m:
            continue
        link = html.unescape(m.group(1))
        jobs.append(dict(src="simplify", company=company, role=role, loc=loc, link=link))
    return jobs


def parse_jobright(raw, src):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    if not m:
        return []
    try:
        jl = json.loads(m.group(1))["props"]["pageProps"]["initialJobs"]
    except Exception:
        return []
    return [dict(src=src, company=j.get("company", ""), role=j.get("title", ""),
                 loc=j.get("location", ""), link=j.get("applyUrl", "")) for j in jl if j.get("applyUrl")]


def post(content):
    if not HOOK:
        raise SystemExit("set INTERNSCAN_WEBHOOK (a Discord webhook URL) in secrets/job_host.env")
    req = urllib.request.Request(HOOK, data=json.dumps({"content": content}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "Hermes-Cron/1.0"})
    for _ in range(3):
        try:
            urllib.request.urlopen(req, timeout=30).read()
            return True
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(3); continue
            print("discord http", e.code); return False
        except Exception as e:
            print("discord err", e); time.sleep(2)
    return False


def main():
    seen = set()
    if os.path.exists(STATE):
        seen = set(json.load(open(STATE)))
    first_run = not os.path.exists(STATE)
    alljobs, status = [], {}
    md = fetch(SIMPLIFY); js = parse_simplify(md) if md else []
    status["simplify"] = len(js); alljobs += js
    for k, u in JR.items():
        js = parse_jobright(fetch(u), k); status[k] = len(js); alljobs += js
    inacc = [k for k, v in status.items() if v == 0]
    new, keys = [], set()
    for j in alljobs:
        if not is_big(j["company"]):
            continue
        key = "|".join([j["company"].lower(), j["role"].lower(), j["loc"].lower(), strip_url(j["link"])])
        if key in seen or key in keys:
            continue
        keys.add(key); new.append(j)
    print("status", status, "inaccessible", inacc, "new", len(new))
    lines = [f"**{j['company']}** — {j['role']} ({j['loc'] or 'n/a'})\n<{j['link']}>" for j in new]
    ok = True
    if lines or inacc:
        head = f"🆕 {len(lines)} new big-tech internship listing(s)" + (f" | inaccessible: {', '.join(inacc)}" if inacc else "")
        chunks, cur = [], head
        for l in lines:
            if len(cur) + len(l) + 2 > 1900:
                chunks.append(cur); cur = ""
            cur += "\n\n" + l if cur else l
        chunks.append(cur)
        for c in chunks:
            ok = post(c) and ok
            time.sleep(1.2)
    if ok:
        json.dump(sorted(seen | keys), open(STATE, "w"))
    else:
        print("posting failed; state not updated")


if __name__ == '__main__':
    main()
