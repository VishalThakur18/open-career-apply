import argparse
import concurrent.futures
import datetime as dt
import html
import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.request
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

ROOT = Path(__file__).resolve().parents[1]
TRACKS = {
    "Applied AI": r"applied ai|ai engineer|ml engineer|machine learning engineer|mlops|ai platform",
    "Cloud": r"cloud (?:engineer|support|platform|infrastructure)",
    "DevOps": r"devops|\bsre\b|site reliability|platform engineer|infrastructure engineer",
}
SKILLS = r"\b(?:AWS|Azure|GCP|Linux|Terraform|Docker|Kubernetes|Python|PyTorch|FastAPI|LLMs?|CI/CD|model serving)\b"
EXPERIENCE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:(?:[-–—]|to)\s*(\d+(?:\.\d+)?))?\s*(\+)?\s*(years?|yrs?|months?)\b\s*(\+|or more|and above|and up)?", re.I)
ADDRESS = re.compile(r"[A-Z0-9._+%-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
EXCLUDED = re.compile(r"privacy|legal|accessibility|accommodation|disabilit|support|scam|fraud|security", re.I)


class JobText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.words = []
        self.ignored = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.ignored = True
        if self.ignored:
            return
        if tag in {"br", "p", "li", "div", "ul", "ol", "h2", "h3"}:
            self.words.append("\n")
        href = dict(attrs).get("href") or ""
        if tag == "a" and href.lower().startswith("mailto:"):
            self.words.append(" " + href[7:].split("?")[0] + " ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.ignored = False
        if tag in {"p", "li", "div"}:
            self.words.append("\n")

    def handle_data(self, data):
        if not self.ignored:
            self.words.append(data)


def text_of(value):
    parser = JobText()
    parser.feed(html.unescape(value or ""))
    return "".join(parser.words)


def required_experience(description):
    evidence = []
    for clause in re.split(r"[\n;]|\.(?=\s|$)", description):
        if not re.search(r"experience|\byears?\s+(?:in|with|working|of)\b", clause, re.I):
            continue
        for match in EXPERIENCE.finditer(clause):
            low, high, plus, unit, open_range = match.groups()
            if plus or open_range or float(high or low) > (24 if unit.lower().startswith("month") else 2):
                return None
            evidence.append(clause.strip())
    return next(iter(evidence), None)


def city_of(location):
    for pattern, label in [(r"\bnoida\b", "Noida"), (r"\b(?:gurugram|gurgaon)\b", "Gurugram"),
                           (r"\b(?:bangalore|bengaluru)\b", "Bangalore")]:
        if re.search(pattern, location, re.I):
            return label
    if re.search(r"\bremote\b", location, re.I) and re.search(r"\b(?:india|worldwide|anywhere|global)\b", location, re.I):
        return "Remote"
    if location.strip().lower() == "remote":
        return "Remote · confirm India eligibility"
    return None


def published_contact(description, company_domain):
    candidates = set()
    for line in description.splitlines():
        if EXCLUDED.search(line) or not re.search(r"recruit|hiring|talent|apply|applications?|send.{0,40}(?:cv|resume|résumé)", line, re.I):
            continue
        for address in ADDRESS.findall(line):
            address = address.lower()
            domain = address.rsplit("@", 1)[1]
            if not EXCLUDED.search(address) and (domain == company_domain or domain.endswith("." + company_domain)):
                candidates.add(address)
    return next(iter(candidates)) if len(candidates) == 1 else ""


def normalize(source, posting):
    title = posting.get("title") or posting.get("text") or ""
    track = next((name for name, pattern in TRACKS.items() if re.search(pattern, title, re.I)), None)
    if not track or re.search(r"\b(?:senior|staff|principal|manager|lead|director)\b", title, re.I):
        return None
    location = (posting.get("location") or {}).get("name") or (posting.get("categories") or {}).get("location") or ""
    if posting.get("workplaceType") == "remote" and "remote" not in location.lower():
        location = "Remote " + location
    city = city_of(location)
    description = text_of(posting.get("content") or posting.get("descriptionPlain"))
    evidence = required_experience(description)
    url = posting.get("absolute_url") or posting.get("hostedUrl") or ""
    if not city or not evidence or urlparse(url).scheme != "https":
        return None
    return {
        "id": source["type"] + ":" + source["board"] + ":" + str(posting["id"]),
        "title": title, "company": source["company"], "location": location, "city": city,
        "track": track, "url": url, "companyDomain": source["domain"], "experience": evidence[:240],
        "skills": list(dict.fromkeys(skill.lower() for skill in re.findall(SKILLS, description, re.I)))[:4],
        "contact": "" if city.startswith("Remote ·") else published_contact(description, source["domain"]),
    }


def scan(source):
    if source["type"] == "discover":
        return discover(source)
    board = source["board"]
    if not re.fullmatch(r"[a-z0-9_-]+", board):
        raise ValueError("Invalid board name")
    if source["type"] == "greenhouse":
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    elif source["type"] == "lever":
        url = f"https://api.lever.co/v0/postings/{board}?mode=json"
    else:
        raise ValueError("Unsupported job board")
    request = urllib.request.Request(url, headers={"User-Agent": "open-career-apply/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.load(response)
    postings = payload["jobs"] if source["type"] == "greenhouse" else payload
    return [job for posting in postings if (job := normalize(source, posting))]



DIRECTORY = "https://raw.githubusercontent.com/pushpank-dhruw/hr-contact-directory/main/data.json"
PERSONAL_MAIL = {"gmail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com", "aol.com", "icloud.com", "rediffmail.com", "live.com", "proton.me", "protonmail.com", "msn.com"}
BOARD_HOSTS = {"boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse", "jobs.lever.co": "lever"}


def company_key(name):
    return re.sub(r"[^\w]", "", name.casefold())


def directory_sources(rows, known):
    employers = {}
    for row in rows:
        company = str(row.get("Company") or "").strip(" ,")
        if not company:
            continue
        item = employers.setdefault(company_key(company), (company, Counter()))
        domain = str(row.get("Email") or "").strip().lower().rpartition("@")[2]
        if domain not in PERSONAL_MAIL and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", domain):
            item[1][domain] += 1
    occupied = {company_key(s["company"]) for s in known}
    return [{"type": "discover", "company": name, "domain": domains.most_common(1)[0][0] if domains else ""}
            for key, (name, domains) in employers.items() if key not in occupied]


class CareerPage(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        link = values.get("href" if tag == "a" else "src") if tag in {"a", "iframe"} else None
        if link:
            self.links.append(urljoin(self.url, link))


def check_public(url, domain):
    target = urlparse(url)
    host = target.hostname or ""
    if target.scheme != "https" or target.username or target.password or target.port not in {None, 443}:
        raise ValueError("Non-public career URL")
    if host != domain and not host.endswith("." + domain):
        raise ValueError("Career page redirected off the employer domain")
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("Employer hostname did not resolve to a public address")


def career_page(url, domain):
    class EmployerRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            check_public(newurl, domain)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    check_public(url, domain)
    request = urllib.request.Request(url, headers={"User-Agent": "open-career-apply/1.0", "Accept": "text/html"})
    with urllib.request.build_opener(EmployerRedirect()).open(request, timeout=5) as response:
        page = CareerPage(response.geturl())
        page.feed(response.read(768000).decode(response.headers.get_content_charset() or "utf-8", errors="replace"))
    return page.links


def board_from(url):
    parsed = urlparse(url)
    provider = BOARD_HOSTS.get(parsed.hostname)
    parts = parsed.path.strip("/").split("/")
    board = parse_qs(parsed.query).get("for", [""])[0] if parts[0] == "embed" and provider == "greenhouse" else parts[0]
    if parsed.scheme == "https" and provider and re.fullmatch(r"[a-z0-9_-]+", board):
        return provider, board
    return None


def discover(source):
    domain = source["domain"]
    if not domain:
        raise ValueError("No employer domain in directory")
    origin = "https://" + domain
    pages = [origin + "/", origin + "/careers"]
    boards = set()
    for url in pages:
        try:
            links = career_page(url, domain)
        except (OSError, ValueError, LookupError):
            continue
        boards.update(board for link in links if (board := board_from(link)))
        if len(pages) < 4:
            for link in links:
                parsed = urlparse(link)
                host = parsed.hostname or ""
                if (host == domain or host.endswith("." + domain)) and (host.startswith("careers.") or re.search(r"/careers?(?:/|$)|/jobs(?:/|$)|/join-us(?:/|$)", parsed.path, re.I)):
                    candidate = parsed._replace(query="", fragment="").geturl()
                    if candidate not in pages:
                        pages.append(candidate)
                    if len(pages) == 4:
                        break
    if not boards:
        raise ValueError("No supported public job feed found on the employer website")
    jobs, successful = [], 0
    for provider, board in sorted(boards)[:4]:
        try:
            jobs.extend(scan({**source, "type": provider, "board": board}))
            successful += 1
        except (OSError, ValueError, TypeError, KeyError):
            continue
    if not successful:
        raise ValueError("Linked public job feeds could not be read")
    return jobs



def json_feed(url):
    request = urllib.request.Request(url, headers={"User-Agent": "open-career-apply/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def external_job(provider, title, company, location, description, link, domain=""):
    if not company or not isinstance(link, str):
        return None
    parsed = urlparse(link)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    identifier = hashlib.sha256(link.encode()).hexdigest()[:24]
    source = {"type": "portal", "board": provider, "company": company, "domain": domain}
    posting = {"id": identifier, "title": title, "location": {"name": location},
               "descriptionPlain": description, "absolute_url": link}
    job = normalize(source, posting)
    if job:
        job["source"] = provider
    return job


def scan_remotive():
    payload = json_feed("https://remotive.com/api/remote-jobs?category=software-dev")
    jobs = []
    for row in payload.get("jobs", []):
        region = row.get("candidate_required_location") or ""
        if not re.search(r"\b(?:india|worldwide|anywhere|global)\b", region, re.I):
            continue
        link = row.get("url") or ""
        if urlparse(link).hostname != "remotive.com":
            continue
        if job := external_job("Remotive", row.get("title"), row.get("company_name"),
                               "Remote " + region, row.get("description"), link):
            jobs.append(job)
    return jobs


def scan_google_jobs(api_key, domains):
    jobs, reports = [], []
    for location in ("Noida, India", "Gurugram, India", "Bengaluru, India", "Remote India"):
        query = '("cloud engineer" OR "DevOps engineer" OR "applied AI engineer" OR "machine learning engineer") ' + location
        params = {"engine": "google_jobs", "q": query, "gl": "in", "hl": "en", "api_key": api_key}
        try:
            payload = json_feed("https://serpapi.com/search.json?" + urlencode(params))
        except (OSError, ValueError, TypeError):
            reports.append({"company": "Google Jobs · " + location, "error": "Provider request failed. Check the API key and quota."})
            continue
        if payload.get("error") and "jobs_results" not in payload:
            reports.append({"company": "Google Jobs · " + location, "error": "Provider returned no usable results. Check the provider dashboard."})
            continue
        count = 0
        for row in payload.get("jobs_results", []):
            company = row.get("company_name") or ""
            domain = domains.get(company_key(company), "")
            valid = []
            for option in row.get("apply_options") or []:
                link = option.get("link") or ""
                parsed = urlparse(link)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                    continue
                host = parsed.hostname
                priority = 0 if domain and (host == domain or host.endswith("." + domain)) else 1
                valid.append((priority, link, option.get("title") or row.get("via") or "Google Jobs"))
            for _, link, provider in sorted(valid, key=lambda item: item[0])[:1]:
                description = row.get("description") or ""
                region = row.get("location") or ""
                if re.search(r"\bwork from home\b|\bremote\b", region, re.I) and not re.search(r"\bremote\b", region, re.I):
                    region = "Remote " + region
                if job := external_job(provider, row.get("title"), company, region, description, link, domain):
                    jobs.append(job)
                    count += 1
        reports.append({"company": "Google Jobs · " + location, "matches": count})
    return jobs, reports


def main():
    parser = argparse.ArgumentParser(description="Refresh public job feeds without credentials")
    parser.add_argument("--sources", type=Path, default=ROOT / "sources.json")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/jobs.json")
    args = parser.parse_args()
    sources = json.loads(args.sources.read_text(encoding="utf-8"))
    jobs, reports = [], []
    if args.sources.resolve() == (ROOT / "sources.json").resolve():
        try:
            with urllib.request.urlopen(DIRECTORY, timeout=30) as response:
                directory = json.load(response)
            if not isinstance(directory, list) or not directory:
                raise ValueError("Directory contained no companies")
            sources.extend(directory_sources(directory, sources))
        except (OSError, ValueError, TypeError) as error:
            reports.append({"company": "HR directory import", "error": str(error)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as executor:
        futures = {executor.submit(scan, source): source for source in sources}
        for future in concurrent.futures.as_completed(futures):
            source = futures[future]
            try:
                found = future.result()
                jobs.extend(found)
                reports.append({"company": source["company"], "matches": len(found)})
            except (OSError, ValueError, KeyError, TypeError) as error:
                reports.append({"company": source["company"], "error": str(error)})
    if args.sources.resolve() == (ROOT / "sources.json").resolve():
        try:
            remote_jobs = scan_remotive()
            jobs.extend(remote_jobs)
            reports.append({"company": "Remotive · India-compatible remote", "matches": len(remote_jobs)})
        except (OSError, ValueError, TypeError):
            reports.append({"company": "Remotive", "error": "Public feed could not be read"})
        api_key = os.environ.get("SERPAPI_API_KEY", "")
        if api_key:
            domains = {company_key(s["company"]): s["domain"] for s in sources if s["domain"]}
            indexed_jobs, indexed_reports = scan_google_jobs(api_key, domains)
            jobs.extend(indexed_jobs)
            reports.extend(indexed_reports)
        else:
            reports.append({"company": "Google Jobs · portal listings", "error": "Optional SERPAPI_API_KEY is not configured"})
    if not reports or all("error" in report for report in reports):
        print(json.dumps(reports), file=sys.stderr)
        return 1
    payload = {"updated": dt.datetime.now(dt.timezone.utc).isoformat(),
               "jobs": sorted({job["id"]: job for job in jobs}.values(), key=lambda j: (j["city"], j["company"], j["title"])), "sources": reports}
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    print(f"{len(jobs)} matches across {len(reports)} feeds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
