import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import html
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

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


def published_contact(description):
    candidates = set()
    for line in description.splitlines():
        if EXCLUDED.search(line) or not re.search(r"(?:apply|applications?|résumé|resume|\bcv\b).{0,75}(?:@|e-?mail|contact|send)|(?:e-?mail|contact|send).{0,50}(?:recruit|talent|\bhr\b|résumé|resume|\bcv\b)", line, re.I):
            continue
        for address in ADDRESS.findall(line):
            address = address.lower()
            if not EXCLUDED.search(address):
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
        "track": track, "url": url, "experience": evidence[:240],
        "skills": list(dict.fromkeys(skill.lower() for skill in re.findall(SKILLS, description, re.I)))[:4],
        "contact": "" if city.startswith("Remote ·") else published_contact(description),
    }


PORTALS = {
    "linkedin.com": "LinkedIn", "naukri.com": "Naukri", "indeed.com": "Indeed",
    "glassdoor.com": "Glassdoor", "glassdoor.co.in": "Glassdoor", "foundit.in": "foundit",
    "shine.com": "Shine", "timesjobs.com": "TimesJobs", "cutshort.io": "Cutshort",
    "instahyre.com": "Instahyre", "wellfound.com": "Wellfound", "hirist.tech": "hirist",
    "hirist.com": "hirist", "iimjobs.com": "iimjobs", "internshala.com": "Internshala",
    "jooble.org": "Jooble", "talent.com": "Talent.com", "simplyhired.co.in": "SimplyHired",
    "ziprecruiter.com": "ZipRecruiter", "remotive.com": "Remotive", "jobicy.com": "Jobicy",
}
MAX_AGE = dt.timedelta(days=30)
UTC = dt.timezone.utc


def posting_date(value, now):
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().lower()
    if value in {"just posted", "today", "just now"}:
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if value == "yesterday":
        return now.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=1)
    match = re.fullmatch(r"(\d+)\s+(minutes?|hours?|days?|weeks?)\s+ago", value)
    if match:
        amount, unit = match.groups()
        return now - dt.timedelta(**{unit.rstrip("s") + "s": int(amount)})
    try:
        parsed = dt.datetime.fromisoformat(value.upper())
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def fresh_date(value, now):
    posted = posting_date(value, now)
    return posted if posted is not None and dt.timedelta(0) <= now - posted <= MAX_AGE else None


def https_url(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlparse(value)
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            return parsed
    except ValueError:
        pass
    return None


def source_for(link):
    parsed = https_url(link)
    host = parsed.hostname if parsed else ""
    return next((name for domain, name in PORTALS.items() if host == domain or host.endswith("." + domain)), None)


def json_feed(url, timeout=20):
    request = urllib.request.Request(url, headers={"User-Agent": "open-career-apply/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def external_job(provider, title, company, location, description, link, posted):
    parsed = https_url(link)
    if not company or not parsed or not posted:
        return None
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if not key.lower().startswith("utm_")]
    canonical = parsed._replace(query=urlencode(sorted(query)), fragment="").geturl()
    identifier = hashlib.sha256(canonical.encode()).hexdigest()[:24]
    source = {"type": "portal", "board": provider, "company": company}
    posting = {"id": identifier, "title": title, "location": {"name": location},
               "descriptionPlain": description, "absolute_url": canonical}
    job = normalize(source, posting)
    if job:
        job.update(source=provider, posted=posted.isoformat(), id="portal:" + identifier)
    return job


def india_remote(region):
    return bool(re.search(r"\b(?:india|worldwide|anywhere|global)\b", region, re.I))


def remote_jobs(provider, url, fields, now):
    jobs = []
    for row in json_feed(url).get("jobs", []):
        title, company, region, description, link, date = (row.get(field) for field in fields)
        expiry = posting_date(row.get("expiryDate"), now)
        if expiry and expiry < now:
            continue
        if not india_remote(region or "") or source_for(link) != provider:
            continue
        if job := external_job(provider, title, company, "Remote " + region, description, link, fresh_date(date, now)):
            jobs.append(job)
    return jobs


def google_listing(row, now):
    posted = fresh_date((row.get("detected_extensions") or {}).get("posted_at"), now)
    if not posted:
        return None
    region = row.get("location") or ""
    if region.lower() == "work from home":
        region = "Remote"
    options = [(source_for(option.get("link")), option.get("link")) for option in row.get("apply_options") or []]
    portals = [(provider, link) for provider, link in options if provider]
    if not portals:
        return None
    provider, link = portals[0]
    return external_job(provider, row.get("title"), row.get("company_name"), region,
                        row.get("description"), link, posted)


def submit_serpapi(url):
    for attempt in range(3):
        try:
            return json_feed(url)
        except urllib.error.HTTPError as error:
            if error.code not in {502, 503, 504} or attempt == 2:
                raise
            retry_after = (error.headers.get("Retry-After") or "").strip()
            delay = min(30, int(retry_after)) if retry_after.isdigit() else (5 if attempt == 0 else 15)
            time.sleep(delay)


def serpapi_search(params):
    endpoint = "https://serpapi.com/search.json?"
    request = {**params, "async": "true"}
    try:
        submitted = submit_serpapi(endpoint + urlencode(request))
    except urllib.error.HTTPError as error:
        if error.code != 400:
            raise
        details = error.read(8192).decode("utf-8", errors="replace").casefold()
        if "ludicrous" not in details or "async" not in details:
            raise
        return json_feed(endpoint + urlencode(params), timeout=75)
    metadata = submitted.get("search_metadata") or {}
    if metadata.get("status") not in {"Queued", "Processing"}:
        return submitted
    search_id = metadata.get("id", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", search_id):
        raise ValueError("Missing or invalid SerpApi search ID")
    archive = f"https://serpapi.com/searches/{search_id}.json?" + urlencode({"api_key": params["api_key"]})
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        time.sleep(4)
        try:
            result = json_feed(archive, timeout=min(15, max(1, deadline - time.monotonic())))
        except urllib.error.HTTPError as error:
            if error.code in {404, 502, 503, 504}:
                continue
            raise
        except (TimeoutError, urllib.error.URLError):
            continue
        if (result.get("search_metadata") or {}).get("status") not in {"Queued", "Processing"}:
            return result
    raise TimeoutError("SerpApi result did not become ready within 100 seconds")


def google_jobs_for_city(api_key, now, city):
    reports, jobs = [], []
    query = '("cloud engineer" OR "DevOps engineer" OR "AI engineer" OR "machine learning engineer") ' + city
    params = {"engine": "google_jobs", "q": query, "gl": "in", "hl": "en", "api_key": api_key}
    search_location = {
        "Noida India": "Noida, Uttar Pradesh, India",
        "Gurugram India": "Gurgaon, Haryana, India",
        "Bengaluru India": "Bengaluru, Karnataka, India",
    }.get(city)
    if search_location:
        params["location"] = search_location
        params["q"] = 'cloud engineer OR devops engineer OR AI engineer OR machine learning engineer'
    found = []
    try:
        for _ in range(2):
            data = serpapi_search(params)
            if data.get("error") and not data.get("jobs_results"):
                provider_error = str(data["error"]).casefold()
                if any(phrase in provider_error for phrase in ("no jobs", "no results", "hasn't returned any results", "has not returned any results", "fully empty")):
                    break
                label = "SerpApi rejected the search"
                if "invalid api key" in provider_error or "unauthorized" in provider_error:
                    label = "SerpApi rejected the API key"
                elif any(word in provider_error for word in ("quota", "credits", "limit")):
                    label = "SerpApi quota or rate limit reached"
                reports.append({"company": "Google Jobs · " + city, "error": label})
                break
            found.extend(job for row in data.get("jobs_results", []) if (job := google_listing(row, now)))
            token = (data.get("serpapi_pagination") or {}).get("next_page_token")
            if not token:
                break
            params["next_page_token"] = token
    except urllib.error.HTTPError as error:
        reports.append({"company": "Google Jobs · " + city, "error": f"SerpApi returned HTTP {error.code}"})
    except (TimeoutError, urllib.error.URLError) as error:
        reason = getattr(error, "reason", error)
        issue = "request timed out" if isinstance(reason, TimeoutError) else "connection failed"
        reports.append({"company": "Google Jobs · " + city, "error": "SerpApi " + issue})
    except (OSError, ValueError, TypeError):
        reports.append({"company": "Google Jobs · " + city, "error": "SerpApi returned an unreadable response"})
    else:
        if not reports or reports[-1]["company"] != "Google Jobs · " + city:
            reports.append({"company": "Google Jobs · " + city, "matches": len(found)})
    jobs.extend(found)
    return jobs, reports


def google_jobs(api_key, now):
    cities = ("Noida India", "Gurugram India", "Bengaluru India", "Remote India")
    with ThreadPoolExecutor(max_workers=2) as executor:
        scans = list(executor.map(lambda city: google_jobs_for_city(api_key, now, city), cities))
    return [job for jobs, _ in scans for job in jobs], [report for _, reports in scans for report in reports]


def main():
    parser = argparse.ArgumentParser(description="Refresh recent job-portal listings")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/jobs.json")
    args = parser.parse_args()
    now = dt.datetime.now(UTC)
    jobs, reports = [], []
    feeds = [
        ("Remotive", "https://remotive.com/api/remote-jobs?category=software-dev",
         ("title", "company_name", "candidate_required_location", "description", "url", "publication_date")),
        ("Jobicy", "https://jobicy.com/api/v2/remote-jobs?count=20&industry=dev",
         ("jobTitle", "companyName", "jobGeo", "jobDescription", "url", "pubDate")),
    ]
    for provider, url, fields in feeds:
        try:
            found = remote_jobs(provider, url, fields, now)
            jobs.extend(found)
            reports.append({"company": provider, "matches": len(found)})
        except (OSError, ValueError, TypeError):
            reports.append({"company": provider, "error": "Public feed could not be read"})
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    indexed = sorted(set(PORTALS.values()) - {"Remotive", "Jobicy"})
    if key:
        found, provider_reports = google_jobs(key, now)
        jobs.extend(found)
        reports.extend(provider_reports)
    else:
        reports.append({"company": "Google Jobs index", "error": "SERPAPI_API_KEY is required for indexed portal imports"})
    unique = {job["id"]: job for job in jobs}
    payload = {"updated": now.isoformat(), "jobs": sorted(unique.values(), key=lambda job: job["posted"], reverse=True),
               "sources": reports, "indexedPortals": indexed, "indexedEnabled": bool(key)}
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    print(f"{len(unique)} recent matching jobs from {len(reports)} source checks")


if __name__ == "__main__":
    main()
