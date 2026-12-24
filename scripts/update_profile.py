"""Static analysis only. Never extract, import or run project files."""
import ast
import io
import json
import os
import re
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener, HTTPRedirectHandler

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
C = yaml.safe_load((ROOT / "config.yml").read_text(encoding="utf8"))
START, END = "<!-- profile:start -->", "<!-- profile:end -->"
LANG = dict(py="Python", js="JavaScript", jsx="JavaScript", mjs="JavaScript",
            ts="TypeScript", tsx="TypeScript", cpp="C++", cc="C++", hpp="C++",
            c="C", cs="C#", java="Java", go="Go", rs="Rust", rb="Ruby",
            php="PHP", kt="Kotlin", swift="Swift", sh="Bash", dart="Dart",
            scala="Scala", r="R", lua="Lua", ipynb="Python", sql="SQL")
GROUPS = {
    "Programming Languages": sorted(set(LANG.values())),
    "Artificial Intelligence & Machine Learning": "PyTorch TensorFlow scikit-learn Keras OpenCV Transformers XGBoost".split(),
    "Data Science & Analytics": "NumPy pandas Matplotlib Seaborn SciPy Plotly Spark".split(),
    "Software Engineering": ["pytest", "Jest", "JUnit", "Vitest"],
    "Backend & APIs": ["FastAPI", "Flask", "Django", "Express", "Spring", "Node.js"],
    "Databases": ["SQLite", "PostgreSQL", "MySQL", "Redis", "MongoDB"],
    "DevOps & Cloud": ["Docker", "GitHub Actions", "AWS", "Kubernetes"],
    "Developer Tools & Frameworks": ["React", "Vue", "Angular", "Next.js", "Flutter", "Vite", "CMake"],
}
ICONS = {"C++":"cplusplus", "C#":"csharp", "Node.js":"nodejs", "Next.js":"nextjs",
         "GitHub Actions":"githubactions", "AWS":"amazonwebservices", "Spark":"apachespark",
         "Vite":"vitejs", "scikit-learn":"scikitlearn"}


def icon(label):
    generic = {"SQL":"database", "Transformers":"brain", "XGBoost":"graph",
               "Seaborn":"chart-line", "SciPy":"math-function"}
    if label in generic:
        return f"https://cdn.jsdelivr.net/npm/@tabler/icons@3.31.0/icons/outline/{generic[label]}.svg"
    slug = ICONS.get(label, label.lower())
    return f"https://cdn.jsdelivr.net/gh/devicons/devicon@v2.17.0/icons/{slug}/{slug}-original.svg"
MODULES = dict(torch="PyTorch", sklearn="scikit-learn", cv2="OpenCV", sqlite3="SQLite",
               psycopg="PostgreSQL", psycopg2="PostgreSQL", asyncpg="PostgreSQL",
               pg="PostgreSQL", pymongo="MongoDB", mongoose="MongoDB", mysql2="MySQL",
               pymysql="MySQL", boto3="AWS", pyspark="Spark", next="Next.js",
               springframework="Spring", node="Node.js", junit="JUnit")
for labels in list(GROUPS.values())[1:]:
    for label in labels:
        MODULES.setdefault(label.lower(), label)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url, api=False):
    headers = {"User-Agent": "profile-source-reader"}
    if api and os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    for attempt in range(4):
        delay = 2 ** (attempt + 1)
        try:
            with build_opener(NoRedirect).open(Request(url, headers=headers), timeout=45) as r:
                data = r.read(100_000_001)
                if len(data) > 100_000_000:
                    raise ValueError("Download exceeds safety limit")
                return data
        except HTTPError as e:
            if e.code not in (403, 429, 500, 502, 503, 504) or attempt == 3:
                raise
            delay = max(delay, int(e.headers.get("Retry-After", 0)),
                        int(e.headers.get("X-RateLimit-Reset", 0)) - int(time.time()) + 1
                        if e.headers.get("X-RateLimit-Remaining") == "0" else 0)
            if delay > 90:
                raise
        except (URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(delay)


def blocked(name):
    return name.casefold() in {s.casefold() for s in [C["owner"], *C["exclude"]]}


SUMMARIES = {}


def discover():
    owner = C["owner"]
    seen = set()
    page = 1
    while True:
        url = f"https://api.github.com/users/{owner}/repos?type=owner&sort=full_name&per_page=100&page={page}"
        rows = json.loads(download(url, api=True))
        if not isinstance(rows, list):
            raise ValueError("Invalid inventory")
        for row in rows:
            name = row["name"]
            if blocked(name) or name in seen:
                continue
            if any(row[k] for k in ("private", "fork", "archived", "disabled")):
                continue
            if not row["size"] or not re.fullmatch(r"[\w.-]+", name) or name in (".", ".."):
                continue
            seen.add(name)
            summary = " ".join((row.get("description") or "").split())
            if summary and not any(x.lower() in summary.lower() for x in C["exclude"]):
                SUMMARIES[name] = re.sub(r"([^\w .,;:!?/+()-])", r"\\\1", summary[:200])
            yield name, row["default_branch"]
        if len(rows) < 100:
            return
        page += 1


def sources(name, branch):
    if blocked(name):
        raise ValueError("Forbidden repository")
    url = f"https://codeload.github.com/{C['owner']}/{name}/zip/refs/heads/{quote(branch, safe='/')}"
    with zipfile.ZipFile(io.BytesIO(download(url))) as archive:
        if sum(f.file_size for f in archive.infolist()) > 500_000_000:
            raise ValueError("Archive exceeds safety limit")
        for f in archive.infolist():
            if f.is_dir() or (f.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            p = PurePosixPath(*PurePosixPath(f.filename).parts[1:])
            if set(p.parts) & {"vendor", "node_modules", "dist", "build", ".venv", "venv",
                               "target", "third_party", "generated", "__pycache__", ".next"}:
                continue
            if p.name.endswith((".min.js", ".d.ts", "_pb2.py")):
                continue
            if p.suffix[1:].lower() in LANG or p.name in (
                "Dockerfile", "CMakeLists.txt", "requirements.txt", "pyproject.toml",
                "package.json", "pom.xml", "go.mod", "Cargo.toml", "Gemfile", "pubspec.yaml"
            ) or p.suffix in (".yaml", ".yml"):
                if f.file_size > 8_000_000:
                    raise ValueError("Source exceeds safety limit")
                yield str(p), archive.read(f).decode("utf8", "replace")


def imports(code, lang):
    if lang == "Python":
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return set()
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names.update(n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                     and not n.level and n.module)
        return {n.split(".")[0] for n in names}
    modules = re.findall(r"""(?:\bfrom\s+|\bimport\s*|\brequire\s*\(\s*|\bimport\s*\(\s*)['"]@?([\w-]+)""", code)
    modules += re.findall(r"(?m)^\s*import org\.(springframework|junit)\.", code)
    return set(modules)


def analyze(name, files):
    if blocked(name):
        raise ValueError("Forbidden repository")
    sizes, skills, mods, code, manifests = Counter(), set(), set(), [], []
    tests = lines = 0
    for path, body in files:
        p = PurePosixPath(path)
        ext = p.suffix[1:].lower()
        if ext not in LANG:
            if path.startswith(".github/workflows/") and re.search(r"(?m)^jobs:", body):
                skills.add("GitHub Actions")
            elif p.name == "Dockerfile" and re.search(r"(?im)^FROM\s+\S", body):
                skills.add("Docker")
            elif p.name == "CMakeLists.txt" and "add_" in body:
                skills.add("CMake")
            elif ext in ("yaml", "yml") and p.name != "pubspec.yaml":
                if "apiVersion:" in body and "kind: Deployment" in body:
                    skills.add("Kubernetes")
            else:
                manifests.append(body.lower())
            continue
        if ext == "ipynb":
            notebook = json.loads(body)
            if notebook.get("metadata", {}).get("kernelspec", {}).get("language") != "python":
                continue
            body = "\n".join("".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code")
            body = re.sub(r"(?m)^[!%].*$", "", body)
        if not body.strip():
            continue
        lang = LANG[ext]
        sizes[lang] += len(body.encode())
        mods.update(imports(body, lang))
        if re.search(r"(?i)(^|/)(tests?|spec)/|(^|/)test_|[._](test|spec)\.", path):
            tests += bool(re.search(r"\b(assert\w*|expect|test|it)\b", body))
            continue
        lines += sum(bool(s.strip()) and not s.lstrip().startswith(("#", "//")) for s in body.splitlines())
        code.append(body)
    src = "\n".join(code)
    deps = "\n".join(manifests)
    skills.update(sizes)
    skills.update(MODULES[m] for m in mods if m in MODULES)
    if re.search(r"\b(?:CREATE TABLE|SELECT .+ FROM|CREATE INDEX)\b", src, re.I):
        skills.add("SQL")
    if "pytest" in deps and tests and "[tool.pytest" in deps:
        skills.add("pytest")
    if "flutter:" in deps and "package:flutter/" in src:
        skills.add("Flutter")
    if '"react"' in deps and re.search(r"\buseState\(|\bReact\.createElement\(", src):
        skills.add("React")
    ai = skills.intersection(GROUPS["Artificial Intelligence & Machine Learning"])
    backend = skills.intersection(GROUPS["Backend & APIs"])
    db = skills.intersection(GROUPS["Databases"])
    features = []
    if "SQLite" in skills and "perf_counter" in src and "EXPLAIN QUERY PLAN" in src.upper():
        features.append("benchmarks SQLite workloads and inspects query plans")
        if all(x in src for x in ("max_write", "budget", "speedup", "feasible")):
            features.append("compares index choices against storage and write limits")
    if ai and re.search(r"\.(fit|backward|train_on_batch)\(", src):
        features.append("trains models")
    if ai and re.search(r"\.(predict|predict_proba)\(", src):
        features.append("runs predictions")
    if re.search(r"@\w+\.(get|post|route|put)\(|\bdef do_GET\(", src):
        features.append("serves HTTP requests")
    if "argparse" in mods and ".add_argument(" in src:
        features.append("accepts command-line options")
    if ".read_csv(" in src:
        features.append("loads CSV data")
    if ".to_csv(" in src:
        features.append("exports CSV results")
    if "document.getElementById(" in src and "addEventListener(" in src:
        features.append("handles browser interaction")
    domain = ("Machine learning" if ai else "Database engineering" if db else
              "Backend & APIs" if backend else "Data science" if skills.intersection(
                  GROUPS["Data Science & Analytics"]) else "Software engineering")
    units = len(re.findall(r"(?m)^\s*(?:async )?(?:def|class|function|func|fn|struct)\s+\w+", src))
    quality = min(tests, 3) + int("GitHub Actions" in skills) + int(bool(re.search(r"-> \w+", src)))
    weights = C["ranking"]
    score = (weights["depth"] * min(6, units / 5 + len(code) / 4)
             + weights["functionality"] * min(5, len(features))
             + weights["quality"] * quality
             + weights["relevance"] * (3 if ai else 2 if db or backend else 1))
    stack = sorted(sizes, key=lambda k: (-sizes[k], k))
    stack += sorted(skills.difference(stack), key=lambda k: (k not in db, k))
    if "sqlglot" in mods and "sqlglot" in deps:
        stack.insert(2, "SQLGlot")
    if features:
        desc = ". ".join(f[0].upper() + f[1:] for f in features[:2]) + "."
    else:
        desc = f"{stack[0]} project with {len(code)} source files." if stack else ""
        if units and stack:
            desc = f"Defines {units} functions or types across {len(code)} implementation file{'s' if len(code)!=1 else ''}."
    eligible = (lines >= C["minimum_lines"] and (features or units >= 3 or len(code) >= 3)
                and not re.search(C["practice"], name))
    return dict(name=name, sizes=sizes, skills=skills, stack=stack[:6], description=SUMMARIES.get(name, desc),
                score=score, domain=domain, eligible=bool(eligible))


def language_chart(sizes):
    palette = ["#3588df", "#f5bc42", "#2dc4a0", "#a68aff", "#ed748a", "#5ccde3"]
    rows, bars = [], []
    used = 0
    for i, (lang, count) in enumerate(sorted(sizes.items(), key=lambda pair: (-pair[1], pair[0]))):
        color = palette[i % len(palette)]
        left = round(used * 10000 / sizes.total())
        used += count
        width = round(used * 10000 / sizes.total()) - left
        bars.append(f'<rect x="{left}" width="{width}" height="16" fill="{color}"/>')
        rows.append((lang, f"{count/sizes.total():.1%}", color))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="720" height="16" '
           'viewBox="0 0 10000 16" preserveAspectRatio="none">\n'
           '<defs><clipPath id="bar"><rect width="10000" height="16" rx="110" ry="8"/></clipPath></defs>\n'
           '<g clip-path="url(#bar)">\n' + "\n".join(bars) + '\n</g>\n</svg>\n')
    return rows, svg


def dashboard(rows, count, skills):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="900" height="192" viewBox="0 0 900 192">',
             '<rect width="900" height="192" rx="18" fill="#101c30"/>',
             '<g font-family="Arial,sans-serif" fill="#f1f5ff">']
    for i, (label, value) in enumerate([("PROJECTS ANALYZED", count), ("LANGUAGES", len(rows)), ("TOOLS &amp; LANGUAGES", skills)]):
        x = 34 + 290*i
        parts.append(f'<text x="{x}" y="38" fill="#88decc" font-size="14" letter-spacing="1.5">{label}</text>')
        parts.append(f'<text x="{x}" y="84" font-size="38" font-weight="700">{value:02}</text>')
    x = 34
    for i, (label, share, color) in enumerate(rows):
        w = float(share[:-1])*8.32
        parts.append(f'<rect x="{x:.2f}" y="111" width="{w:.2f}" height="12" fill="{color}"/>')
        x += w
        if i < 4:
            left = 34 + 210*i
            parts.append(f'<circle cx="{left+6}" cy="156" r="6" fill="{color}"/>')
            parts.append(f'<text x="{left+20}" y="162" font-size="16">{label}  {share}</text>')
    return "\n".join(parts + ["</g></svg>"])


def render(records, chart=None):
    sizes, skills = Counter(), set()
    projects = defaultdict(list)
    ranked = sorted((r for r in records if not blocked(r["name"]) and r["sizes"]),
                    key=lambda r: (-r["score"], r["name"].lower()))
    for r in ranked:
        sizes.update(r["sizes"])
        skills.update(r["skills"])
    for r in [r for r in ranked if r["eligible"]][:C["featured"]]:
        art = "./database.svg" if r["domain"] == "Database engineering" else icon(r["stack"][0])
        projects["Selected"].append(dict(r, art=art))
    groups = {k: [(s, icon(s)) for s in labels if s in skills]
              for k, labels in GROUPS.items() if skills.intersection(labels)}
    distribution, svg = language_chart(sizes)
    svg = dashboard(distribution, len(ranked), len(skills))
    from xml.etree import ElementTree
    ElementTree.fromstring(svg)
    tpl = Environment(loader=FileSystemLoader(ROOT / "templates"), undefined=StrictUndefined)
    result = tpl.get_template("README.md.j2").render(c=C, projects=projects,
        groups=groups, distribution=distribution).strip()
    if any(x.lower() in result.lower() for x in C["exclude"]):
        raise ValueError("Excluded content detected")
    if chart is not None and (not chart.exists() or chart.read_bytes() != svg.encode()):
        tmp = chart.with_suffix(".svg.tmp")
        tmp.write_bytes(svg.encode())
        tmp.replace(chart)
    return START + "\n" + result + "\n" + END


def update(path=ROOT / "README.md"):
    old = path.read_bytes().decode() if path.exists() else ""
    if START in old or END in old:
        if old.count(START) != 1 or old.count(END) != 1 or old.index(START) > old.index(END):
            raise ValueError("Invalid README boundaries")
        prefix, suffix = old.split(START)[0], old.split(END)[1]
    else:
        prefix, suffix = old + ("\n\n" if old else ""), "\n"
    records = [analyze(n, sources(n,b)) for n,b in discover()]
    new = prefix + render(records, path.with_name("languages.svg")) + suffix
    if new != old:
        tmp = path.with_suffix(".md.tmp")
        tmp.write_bytes(new.encode())
        tmp.replace(path)


if __name__ == "__main__":
    update()

