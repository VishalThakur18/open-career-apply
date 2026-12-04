import argparse
import concurrent.futures
import datetime as dt
import html
import json
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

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


def main():
    parser = argparse.ArgumentParser(description="Refresh public job feeds without credentials")
    parser.add_argument("--sources", type=Path, default=ROOT / "sources.json")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/jobs.json")
    args = parser.parse_args()
    sources = json.loads(args.sources.read_text(encoding="utf-8"))
    jobs, reports = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(scan, source): source for source in sources}
        for future in concurrent.futures.as_completed(futures):
            source = futures[future]
            try:
                found = future.result()
                jobs.extend(found)
                reports.append({"company": source["company"], "matches": len(found)})
            except (OSError, ValueError, KeyError, TypeError) as error:
                reports.append({"company": source["company"], "error": str(error)})
    if not reports or all("error" in report for report in reports):
        print(json.dumps(reports), file=sys.stderr)
        return 1
    payload = {"updated": dt.datetime.now(dt.timezone.utc).isoformat(),
               "jobs": sorted(jobs, key=lambda j: (j["city"], j["company"], j["title"])), "sources": reports}
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    print(f"{len(jobs)} matches across {len(reports)} feeds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
