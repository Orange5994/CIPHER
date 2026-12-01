"""Fetch open reference texts as .md files. Stdlib only; never imports cipher
(CIPHER's airplane mode blocks sockets in-process). Usage: fetch_texts.py <out_dir>"""
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "CIPHER-library-builder/1.0 (personal offline study library)"}

WIKI = {
    "data-science": ["Data science", "Data analysis", "Exploratory data analysis",
                     "Descriptive statistics", "Statistical inference",
                     "Statistical hypothesis testing", "Regression analysis",
                     "Data cleansing", "Data wrangling", "Feature engineering",
                     "A/B testing", "Machine learning", "Cross-validation (statistics)",
                     "Overfitting", "Pandas (software)"],
    "deep-learning": ["Deep learning", "Neural network (machine learning)",
                      "Backpropagation", "Gradient descent",
                      "Convolutional neural network", "Recurrent neural network",
                      "Transformer (deep learning architecture)",
                      "Large language model"],
    "dashboards": ["Dashboard (computing)", "Data and information visualization",
                   "Key performance indicator", "Business intelligence",
                   "Chartjunk", "Small multiple", "Sparkline", "Data warehouse",
                   "Extract, transform, load", "Online analytical processing", "SQL"],
    "business-analysis": ["Business analysis", "Business analyst",
                          "Requirements analysis", "Stakeholder analysis",
                          "SWOT analysis", "Business process modeling",
                          "Use case", "User story"],
    "software-development": ["Software development", "Software development process",
                             "Agile software development", "Scrum (software development)",
                             "Code review", "Version control", "Software testing",
                             "Continuous integration", "DevOps", "Technical debt"],
}
# O*NET occupations: tasks, skills, work activities = what the job does daily.
ONET = {"Data Scientists": "15-2051.00",
        "Business Intelligence Analysts": "15-2051.01",
        "Management Analysts (business analysts)": "13-1111.00",
        "Software Developers": "15-1252.00",
        "Software Quality Assurance Analysts and Testers": "15-1253.00",
        "Database Architects": "15-1243.00"}


def get(url: str) -> bytes:
    for attempt in range(5):                    # 429 / timeouts: back off and retry
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA),
                                        timeout=60) as r:
                return r.read()
        except Exception as e:
            wait = 20 * (attempt + 1)
            if getattr(e, "code", None) == 429:
                wait = int(e.headers.get("Retry-After") or wait)
            if attempt == 4:
                raise
            time.sleep(wait)


def have(prefix: str) -> bool:
    return any(OUT.glob(prefix + "*"))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "header", "footer"):
            self.skip += 1
        if tag in ("li", "p", "h1", "h2", "h3", "tr", "br"):
            self.out.append("\n")
        if tag == "li":
            self.out.append("- ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "header", "footer") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


ok, failed = [], []
for group, titles in WIKI.items():
    for title in titles:
        if have(f"wiki-{group}-{slug(title)}"):
            continue
        q = urllib.parse.urlencode({"action": "query", "prop": "extracts", "explaintext": 1,
                                    "redirects": 1, "titles": title, "format": "json"})
        try:
            pages = json.loads(get(f"https://en.wikipedia.org/w/api.php?{q}"))["query"]["pages"]
            page = next(iter(pages.values()))
            text = page.get("extract", "")
            if len(text) < 500:
                raise ValueError("no article text")
            real = page["title"]
            url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(real.replace(" ", "_"))
            body = (f"# {real}\n\nTopic: {group}. Source: Wikipedia, \"{real}\", {url} "
                    f"- text under CC BY-SA 4.0.\n\n{text}\n")
            (OUT / f"wiki-{group}-{slug(real)}.md").write_text(body, encoding="utf-8")
            ok.append(f"wiki {real} ({len(text):,} chars)")
        except Exception as e:
            failed.append(f"wiki {title}: {e}")
        time.sleep(4)                          # be polite to the API

for job, code in ONET.items():
    if have(f"onet-{slug(job)}"):
        continue
    url = f"https://www.onetonline.org/link/details/{code}"
    try:
        p = _Text()
        p.feed(get(url).decode("utf-8", "replace"))
        text = re.sub(r"\n\s*\n+", "\n\n", html.unescape("".join(p.out))).strip()
        if len(text) < 1000:
            raise ValueError("page had no details")
        body = (f"# {job} - what the job involves day to day (O*NET {code})\n\n"
                f"Topic: job roles. Source: O*NET OnLine, {url}. O*NET is by the U.S. "
                f"Department of Labor, Employment and Training Administration "
                f"(USDOL/ETA), used under CC BY 4.0.\n\n{text}\n")
        (OUT / f"onet-{slug(job)}.md").write_text(body, encoding="utf-8")
        ok.append(f"onet {job} ({len(text):,} chars)")
    except Exception as e:
        failed.append(f"onet {job}: {e}")
    time.sleep(1.0)

print(f"fetched {len(ok)}, failed {len(failed)}")
for f in failed:
    print("  FAILED", f)
print("total size:", sum(p.stat().st_size for p in OUT.glob("*.md")) // 1024, "KB")
