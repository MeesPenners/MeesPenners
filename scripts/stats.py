"""Build the profile stats card (light + dark SVG) from the GitHub GraphQL API.

Privacy by design: this script only ever asks GitHub for *counts* and
*language byte totals*. It never requests repository names, descriptions,
commit messages, file contents or organisation names, so nothing private can
end up in the SVG or in the (public) Actions log. The log prints totals only.

Usage:  STATS_TOKEN=... python3 scripts/stats.py <login> <out_dir>
No third-party packages: standard library only.
"""
import datetime as dt
import json
import os
import sys
import urllib.request
from xml.sax.saxutils import escape

API = "https://api.github.com/graphql"


def gql(token, query, variables):
    req = urllib.request.Request(
        API,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-stats"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    if data.get("errors"):
        # Error messages can mention repository names, so never print them.
        raise SystemExit(f"GitHub API returned {len(data['errors'])} error(s); check the token permissions.")
    return data["data"]


def collect(token, login):
    years = gql(token, """query($l:String!){user(login:$l){
        contributionsCollection{contributionYears}}}""", {"l": login})
    years = years["user"]["contributionsCollection"]["contributionYears"]
    totals = dict(commits=0, prs=0, issues=0, reviews=0, private=0)
    for y in years:
        c = gql(token, """query($l:String!,$f:DateTime!,$t:DateTime!){user(login:$l){
            contributionsCollection(from:$f,to:$t){
              totalCommitContributions totalPullRequestContributions
              totalIssueContributions totalPullRequestReviewContributions
              restrictedContributionsCount}}}""",
                {"l": login, "f": f"{y}-01-01T00:00:00Z", "t": f"{y}-12-31T23:59:59Z"})
        c = c["user"]["contributionsCollection"]
        totals["commits"] += c["totalCommitContributions"]
        totals["prs"] += c["totalPullRequestContributions"]
        totals["issues"] += c["totalIssueContributions"]
        totals["reviews"] += c["totalPullRequestReviewContributions"]
        totals["private"] += c["restrictedContributionsCount"]

    langs, cursor = {}, None
    while True:
        d = gql(token, """query($l:String!,$c:String){user(login:$l){
            repositories(first:50,after:$c,isFork:false,ownerAffiliations:[OWNER,COLLABORATOR]){
              pageInfo{hasNextPage endCursor}
              nodes{languages(first:10,orderBy:{field:SIZE,direction:DESC}){edges{size node{name}}}}}}}""",
                {"l": login, "c": cursor})
        repos = d["user"]["repositories"]
        for n in repos["nodes"]:
            for e in n["languages"]["edges"]:
                langs[e["node"]["name"]] = langs.get(e["node"]["name"], 0) + e["size"]
        if not repos["pageInfo"]["hasNextPage"]:
            break
        cursor = repos["pageInfo"]["endCursor"]
    return totals, len(years), langs


# ------------------------------------------------------------------ drawing
SERIF = "'Instrument Serif', Georgia, 'Songti SC', serif"
SANS = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif"
MONO = "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace"
THEMES = {
    "light": dict(text="#202220", muted="#686b64", rule="#d9dbd5"),
    "dark": dict(text="#ededea", muted="#9a9d96", rule="#30332f"),
}


def t(x, y, s, fam, size, fill, anchor="start", ls=0, weight=400):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}" letter-spacing="{ls}em">{escape(s)}</text>')


def fmt(n):
    return f"{n:,}".replace(",", " ")


def draw(theme, totals, years, langs):
    c = THEMES[theme]
    W, H = 1200, 360
    out = []
    contributions = (totals["commits"] + totals["prs"] + totals["issues"]
                     + totals["reviews"] + totals["private"])
    metrics = [("Contributions", contributions), ("Commits", totals["commits"]),
               ("Pull requests", totals["prs"]), ("Years active", years)]
    col = (W - 48) / 4
    for i, (label, val) in enumerate(metrics):
        x = 24 + i * col
        if i:
            out.append(f'<line x1="{x - 16:.1f}" y1="20" x2="{x - 16:.1f}" y2="118" stroke="{c["rule"]}"/>')
        out.append(t(x, 36, label.upper(), SANS, 12, c["muted"], ls=0.08, weight=500))
        out.append(t(x, 104, fmt(val), SERIF, 60, c["text"], ls=-0.02))

    # language strip: columns of vertical lines, weight by rank (four levels only)
    total = sum(langs.values()) or 1
    top = sorted(langs.items(), key=lambda kv: -kv[1])[:6]
    shown = sum(v for _, v in top) or 1
    x0, x1, y0, h, pitch = 24, W - 24, 160, 110, 7
    cols = int((x1 - x0) / pitch)
    out.append(t(24, 146, "LANGUAGES — SHARE OF CODE", SANS, 12, c["muted"], ls=0.08, weight=500))
    weights = [4, 3, 2, 1, 1, 1]
    col_i, legend_x = 0, 24
    for rank, (name, size) in enumerate(top):
        avail = cols - 2 * (len(top) - 1)  # two empty columns between languages
        n = round(avail * size / shown) if rank < len(top) - 1 else cols - col_i
        w = weights[rank]
        for k in range(n):
            cx = x0 + (col_i + k) * pitch + pitch / 2
            out.append(f'<rect x="{cx - w / 2:.1f}" y="{y0}" width="{w}" height="{h}" fill="{c["text"]}"/>')
        col_i += n + 2
        label = f"{name} {100 * size / total:.1f}%"
        out.append(f'<rect x="{legend_x}" y="{y0 + h + 20}" width="{w}" height="14" fill="{c["text"]}"/>')
        out.append(t(legend_x + 12, y0 + h + 32, label, MONO, 12, c["text"]))
        legend_x += 12 + len(label) * 7.2 + 28
    out.append(f'<line x1="0" y1="{H - 32}" x2="{W}" y2="{H - 32}" stroke="{c["rule"]}"/>')
    note = "all years · contributions include private work, as a count only"
    out.append(t(24, H - 10, note, SANS, 12, c["muted"]))
    out.append(t(W - 24, H - 10, f"updated {dt.date.today().isoformat()}", MONO, 12, c["muted"], anchor="end"))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
            + "".join(out) + "</svg>")


def main():
    login, out_dir = sys.argv[1], sys.argv[2]
    token = os.environ.get("STATS_TOKEN")
    if not token:
        raise SystemExit("STATS_TOKEN is not set.")
    totals, years, langs = collect(token, login)
    os.makedirs(out_dir, exist_ok=True)
    for theme in THEMES:
        with open(os.path.join(out_dir, f"stats-{theme}.svg"), "w") as f:
            f.write(draw(theme, totals, years, langs))
    print(f"commits={totals['commits']} prs={totals['prs']} issues={totals['issues']} "
          f"reviews={totals['reviews']} private={totals['private']} years={years} "
          f"languages={len(langs)}")


if __name__ == "__main__":
    main()
