#!/usr/bin/env python3
"""Build the documentation site in docs/ from site.json and Markdown. Needs pandoc.

Run from anywhere: python3 docs/_src/build.py
A page part is a file in docs/_src, or "repo/file.md" (the whole file without its title),
or "repo/file.md#Heading" (that '## ' section).
"""
import html, json, pathlib, posixpath, re, subprocess

SRC = pathlib.Path(__file__).resolve().parent
OUT = SRC.parent
ROOT = OUT.parent
SITE = json.loads((SRC / "site.json").read_text(encoding="utf-8"))
REPO = SITE["repo"]


def slugify(heading):
    return re.sub(r"[^\w\- ]", "", heading.lower().replace("`", "")).replace(" ", "-")


def load(part):
    """Return (source path for link resolution, Markdown)."""
    path, _, heading = part.partition("#")
    if (SRC / path).is_file():
        return "docs/_src/" + path, (SRC / path).read_text(encoding="utf-8").strip()
    lines, keep, fence = [], not heading, False
    for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and heading and line.startswith("## "):
            keep = line[3:].strip() == heading
        if not fence and line.startswith("# "):
            continue
        if keep:
            lines.append(line)
    if not lines:
        raise SystemExit(f"no section {part}: was a heading renamed?")
    return path, re.sub(r"\A---\n.*?\n---\n", "", "\n".join(lines).strip(), flags=re.S).strip()


pages = SITE["pages"]
loaded = [[load(part) for part in page["parts"]] for page in pages]
files, anchors = {}, {}
for page, parts in zip(pages, loaded):
    for source, body in parts:
        files.setdefault(source, page["slug"])
        for h in re.findall(r"^#{2,4} (.+)$", body, re.M):
            anchors.setdefault((source, slugify(h)), page["slug"])


def rewrite(text, source, slug):
    """Point repo-relative links at site pages, or at GitHub when no page holds them."""
    def fix(m):
        url = m.group(1)
        if re.match(r"[a-z]+:", url):
            return m.group(0)
        path, _, frag = url.partition("#")
        if source.startswith("docs/_src/") and path.endswith(".html"):
            return m.group(0)
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), path)) if path else source
        if frag and (target, frag) in anchors:
            page = anchors[(target, frag)]
            return f"]({'' if page == slug else page + '.html'}#{frag})"
        if not frag and target in files:
            return f"]({files[target]}.html)"
        if not path:
            return m.group(0)
        kind = "tree" if (ROOT / target).is_dir() else "blob"
        return f"]({REPO}/{kind}/main/{target}{'#' + frag if frag else ''})"
    return re.sub(r"\]\(([^)\s]+)\)", fix, text)


HELP = subprocess.run(["pandoc", "--help"], capture_output=True, text=True).stdout
PLAIN = "--syntax-highlighting=none" if "--syntax-highlighting" in HELP else "--no-highlight"


def pandoc(text):
    return subprocess.run(["pandoc", "-f", "markdown-citations-smart+lists_without_preceding_blankline+gfm_auto_identifiers",
                           "-t", "html5", PLAIN], input=text, capture_output=True, text=True, check=True).stdout


search = []
template = (SRC / "template.html").read_text(encoding="utf-8")
for i, (page, parts) in enumerate(zip(pages, loaded)):
    slug = page["slug"]
    md = "\n\n".join([f"# {page['title']}"] + [rewrite(body, source, slug) for source, body in parts]) + "\n"
    body = pandoc(md).replace("<table", '<div class="scroll"><table').replace("</table>", "</table></div>")
    nav, last = [], None
    for p in pages:
        if p["group"] != last:
            last = p["group"]
            nav.append(f"<h2>{last}</h2>")
        current = ' aria-current="page"' if p is page else ""
        nav.append(f'<a href="{p["slug"]}.html"{current}>{p["nav"]}</a>')
    toc = "".join(f'<a href="#{a}">{re.sub("<[^>]+>", "", t)}</a>'
                  for a, t in re.findall(r'<h2 id="([^"]+)">(.*?)</h2>', body, re.S))
    pager = ""
    if i:
        pager += f'<a href="{pages[i-1]["slug"]}.html"><small>Previous</small>{pages[i-1]["nav"]}</a>'
    if i + 1 < len(pages):
        pager += f'<a class="next" href="{pages[i+1]["slug"]}.html"><small>Next</small>{pages[i+1]["nav"]}</a>'
    out = template
    for key, value in {"TITLE": page["nav"], "NAME": SITE["name"], "REPO": REPO, "DESC": html.escape(page["desc"]),
                       "SLUG": slug, "NAV": "".join(nav), "TOC": f"<h2>On this page</h2>{toc}" if toc else "",
                       "PAGER": pager, "BODY": body}.items():
        out = out.replace("{{" + key + "}}", value)
    (OUT / f"{slug}.html").write_text(out, encoding="utf-8")
    (OUT / f"{slug}.md").write_text(md, encoding="utf-8")
    search.append({"u": f"{slug}.html", "t": page["nav"], "x": " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())})

(OUT / "search.js").write_text("window.SEARCH=" + json.dumps(search) + ";\n", encoding="utf-8")
(OUT / "llms.txt").write_text(f"# {SITE['name']}\n\n" + "".join(
    f"- [{p['nav']}]({p['slug']}.md): {p['desc']}\n" for p in pages), encoding="utf-8")
base = "https://ezrover.github.io/T3SemanticSearch/"
(OUT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "".join(
    f"  <url><loc>{base}{'' if s == 'index' else s + '.html'}</loc></url>\n" for s in [p["slug"] for p in pages]) + "</urlset>\n", encoding="utf-8")
(OUT / ".nojekyll").write_text("")
print(f"built {len(pages)} pages")
