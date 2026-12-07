#!/usr/bin/env python3
"""Build the "Tapir Fork Status" page: what Ben's fork got into upstream, and what the build Ben runs
still carries on top of the upstream release.

    python3 -I artifacts/fork-upstream-status/build.py [--tag 2.2.0]

Reads git (tag, ben/stable, ben/next) and GitHub (`gh`: Ben's PRs and issues on ENZYME-APD), joins them
with the hand-kept `curated.json` beside this file, and writes `facts.json` (everything read) and
`index.html` (the page). Run it from anywhere; it only reads git and GitHub.
"""
import argparse
import datetime
import html
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
# The main checkout, which holds the untracked .claude/test-bench (this page lives in a worktree on ben/artifacts).
MAIN_CHECKOUT = Path(subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=HERE,
                                    capture_output=True, text=True, check=True).stdout.strip()).parent
UPSTREAM = "ENZYME-APD/tapir-archicad-automation"
AUTHOR = "BenTristem"
GITHUB = f"https://github.com/{UPSTREAM}"


def run(*args):
    return subprocess.run(args, cwd=REPO, check=True, capture_output=True, text=True).stdout.strip()


def gh_json(*args):
    return json.loads(run("gh", *args))


def git_commits(range_):
    lines = run("git", "log", "--no-merges", "--format=%h\t%ad\t%s", "--date=short", range_).splitlines()
    return [dict(zip(("sha", "date", "subject"), line.split("\t", 2))) for line in lines if line]


def installed_commits():
    """The commit in each installed bundle's net.tristem.tapir.commit attribute, by Archicad version."""
    sys.path.insert(0, str(MAIN_CHECKOUT / ".claude" / "test-bench"))
    try:
        import archicad_installs
    except ImportError:
        return {}
    found = {}
    for version, install in archicad_installs.INSTALLS.items():
        result = subprocess.run(["xattr", "-p", "net.tristem.tapir.commit", str(install.installed_add_on)],
                                capture_output=True, text=True)
        if result.returncode == 0:
            found[str(version)] = result.stdout.strip()[:9]
    return found


def gather(tag):
    curated = json.loads((HERE / "curated.json").read_text())
    pr_fields = "number,title,mergedAt,closedAt,isDraft,headRefName,url,state"
    prs = {state: gh_json("pr", "list", "-R", UPSTREAM, "--author", AUTHOR, "--state", state, "--limit", "300",
                          "--json", pr_fields)
           for state in ("merged", "open", "closed")}
    merged_numbers = {p["number"] for p in prs["merged"]}
    for extra in curated["accepted_through_others"]:
        p = gh_json("pr", "view", str(extra["number"]), "-R", UPSTREAM, "--json", pr_fields + ",author")
        p["through"] = f'{p["author"]["login"]}, replacing our #{extra["replaces"]}: {extra["note"]}'
        prs["merged"].append(p)

    issues = gh_json("api", "graphql", "-f", "query=" + """
      query { repository(owner:"ENZYME-APD", name:"tapir-archicad-automation") {
        issues(first:100, filterBy:{createdBy:"%s"}, orderBy:{field:CREATED_AT, direction:DESC}) { nodes {
          number title state url closedAt
          closedByPullRequestsReferences(first:5, includeClosedPrs:true) { nodes { number merged } } } } } }"""
                     % AUTHOR)["data"]["repository"]["issues"]["nodes"]
    waiting_numbers = [w["issue"] for w in curated["waiting"]]
    query = " ".join(f'i{n}: issue(number:{n}) {{ number title state url '
                     f'closedByPullRequestsReferences(first:3, includeClosedPrs:true) {{ nodes {{ number merged state isDraft }} }} }}'
                     for n in waiting_numbers)
    waiting_states = gh_json("api", "graphql", "-f",
                             f'query=query {{ repository(owner:"ENZYME-APD", name:"tapir-archicad-automation") {{ {query} }} }}'
                             )["data"]["repository"]

    release = gh_json("release", "view", tag, "-R", UPSTREAM, "--json", "tagName,publishedAt,url")
    refs = {name: run("git", "rev-parse", "--short=9", name) for name in (f"{tag}^{{commit}}", "ben/stable", "ben/next")}
    refs["tag"] = refs.pop(f"{tag}^{{commit}}")
    stable_commits = git_commits(f"{tag}..ben/stable")
    next_commits = git_commits("ben/stable..ben/next")
    carried_files = run("git", "diff", "--name-only", tag, "ben/stable").splitlines()
    next_files = run("git", "diff", "--name-only", "ben/stable", "ben/next").splitlines()

    # Each carried change: its commits must be in its layer, and together they must account for the diff.
    layer_commits = {"ben/stable": {c["sha"] for c in stable_commits}, "ben/next": {c["sha"] for c in next_commits}}
    problems = []
    covered = {"ben/stable": set(), "ben/next": set()}
    by_branch = {p["headRefName"]: p for p in prs["closed"] + prs["open"]}
    for item in curated["carried"]:
        missing = [c for c in item["commits"] if c not in layer_commits[item["layer"]]]
        if missing:
            problems.append(f'{item["item"]}: {", ".join(missing)} not in {item["layer"]}')
        for c in item["commits"]:
            covered[item["layer"]].update(run("git", "show", "--name-only", "--format=", c).splitlines())
        pr = next((p for p in prs["open"] + prs["closed"] if p["number"] == item["pr"]), None) or by_branch.get(item["branch"])
        item["upstream"] = pr and {k: pr.get(k) for k in ("number", "url", "isDraft", "state", "mergedAt")}
    uncovered = (set(carried_files) - covered["ben/stable"]) | (set(next_files) - covered["ben/next"])
    unlisted = (layer_commits["ben/next"] - {c for i in curated["carried"] if i["layer"] == "ben/next" for c in i["commits"]})
    if uncovered:
        problems.append("files changed on top of the release that no carried change lists: " + ", ".join(sorted(uncovered)))
    if unlisted:
        problems.append("ben/next commits no carried change lists: " + ", ".join(sorted(unlisted)))

    return {
        "generated": datetime.date.today().isoformat(),
        "tag": tag, "release": release, "refs": refs, "installed": installed_commits(),
        "prs": prs, "issues": issues, "waiting_states": waiting_states,
        "stable_commits": stable_commits, "next_commits": next_commits,
        "carried_files": carried_files, "next_files": next_files,
        "curated": curated, "problems": problems,
        "merged_numbers": sorted(merged_numbers),
    }


def e(text):
    return html.escape(str(text), quote=True)


def day(iso):
    d = datetime.date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b %Y}"


def pr_link(n):
    return f'<a href="{GITHUB}/pull/{n}">#{n}</a>'


def issue_link(n):
    return f'<a href="{GITHUB}/issues/{n}">#{n}</a>'


def upstream_status(item):
    pr = item["upstream"]
    if not pr:
        return '<span class="pill out">Not yet proposed</span>', "not yet proposed"
    if pr.get("mergedAt"):
        return f'<span class="pill">Merged {pr_link(pr["number"])}</span>', "merged"
    kind = "Draft PR" if pr["isDraft"] else "Open PR"
    return f'<span class="pill draft">{kind} {pr_link(pr["number"])}</span>', kind.lower()


def render(f):
    c = f["curated"]
    merged = sorted(f["prs"]["merged"], key=lambda p: p["mergedAt"], reverse=True)
    by_number = {p["number"]: p for p in merged}
    themed = {n for t in c["themes"] for n in t["prs"]}
    themes = [dict(t, prs=[by_number[n] for n in t["prs"] if n in by_number]) for t in c["themes"]]
    other = [p for p in merged if p["number"] not in themed]
    if other:
        themes.append({"name": "Other", "prs": other})
    own_merged = [p for p in merged if not p.get("through")]
    open_prs = f["prs"]["open"]
    issues = f["issues"]
    fixed = [i for i in issues if i["state"] == "CLOSED" and any(p["merged"] for p in i["closedByPullRequestsReferences"]["nodes"])]
    stable_items = [i for i in c["carried"] if i["layer"] == "ben/stable"]
    next_items = [i for i in c["carried"] if i["layer"] == "ben/next"]
    stable_carried_commits = sum(len(i["commits"]) for i in stable_items)
    next_carried_commits = sum(len(i["commits"]) for i in next_items)
    refs, tag = f["refs"], f["tag"]
    installed = f["installed"]
    installed_line = ", ".join(f"Archicad {v}: {sha}" for v, sha in sorted(installed.items())) or "not read"

    def block(item):
        pill, _ = upstream_status(item)
        n = len(item["commits"])
        return (f'<div class="blk" style="flex-grow:{n}"><b>{e(item["item"])}</b>'
                f'<span class="sub">{n} commit{"s" if n != 1 else ""} · issue file {e(item["issue_file"])}</span>{pill}</div>')

    tiles = "".join(
        f'<div class="grp"><div class="sq">'
        + "".join(f'<a class="t{" via" if p.get("through") else ""}" href="{e(p["url"])}" '
                  f'title="#{p["number"]} {e(p["title"])}" aria-label="#{p["number"]}"></a>' for p in t["prs"])
        + f'</div><span>{e(t["name"])} <b>{len(t["prs"])}</b></span></div>'
        for t in themes)

    carried_rows = "".join(
        f'<tr><td data-l="Change"><b>{e(i["item"])}</b><span class="sub">{e(i["layer"])} · branch {e(i["branch"])}</span></td>'
        f'<td data-l="Why we need it">{e(i["why"])}</td>'
        f'<td data-l="Upstream">{upstream_status(i)[0]}'
        + (f'<span class="sub">issue {issue_link(i["issue"])}</span>' if i["issue"] else "")
        + f'</td><td data-l="Issue file">{e(i["issue_file"])}</td>'
        f'<td data-l="Commits" class="mono">{" ".join(e(s) for s in i["commits"])}</td></tr>'
        for i in c["carried"])

    waiting_rows = ""
    for w in c["waiting"]:
        s = f["waiting_states"][f'i{w["issue"]}']
        state = "Open" if s["state"] == "OPEN" else "Closed" + (", not fixed for us" if w.get("still_fails") else "")
        waiting_rows += (f'<tr><td data-l="Issue">{issue_link(w["issue"])}</td><td data-l="What">{e(w["what"])}</td>'
                         f'<td data-l="State">{e(state)}</td><td data-l="Note">{e(w["note"])}</td>'
                         f'<td data-l="Issue file">{e(w["issue_file"])}</td></tr>')

    accepted_rows = "".join(
        f'<tr class="th"><td colspan="3">{e(t["name"])} <span class="n">{len(t["prs"])}</span></td></tr>'
        + "".join(f'<tr><td>{pr_link(p["number"])}</td><td>{e(p["title"])}'
                  + (f'<span class="sub">Merged as {e(p["through"])}</span>' if p.get("through") else "")
                  + f'</td><td class="nw">{day(p["mergedAt"])}</td></tr>' for p in sorted(t["prs"], key=lambda p: p["mergedAt"], reverse=True))
        for t in themes)

    issue_rows = "".join(
        f'<tr><td>{issue_link(i["number"])}</td><td>{e(i["title"])}</td>'
        f'<td class="nw">{"Open" if i["state"] == "OPEN" else "Fixed " + day(i["closedAt"]) if i in fixed else "Closed"}</td>'
        f'<td class="nw">{" ".join(pr_link(p["number"]) for p in i["closedByPullRequestsReferences"]["nodes"])}</td></tr>'
        for i in issues)

    open_rows = "".join(
        f'<li>{pr_link(p["number"])} {e(p["title"])} <span class="sub">{"draft" if p["isDraft"] else "open"}'
        f'{", in ben/stable" if any(i["upstream"] and i["upstream"]["number"] == p["number"] for i in stable_items) else ", not in Ben&#39;s build"}</span></li>'
        for p in open_prs)
    superseded = ", ".join(f'{pr_link(int(n))} ({e(why)})' for n, why in c["superseded"].items())
    problems = "".join(f"<li>{e(p)}</li>" for p in f["problems"])
    gen = day(f["generated"])
    n_stable_raw = len(f["stable_commits"])

    return f"""<title>Tapir Fork Status</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@400;500;700&display=swap" rel="stylesheet">
<style>
/* VOICE work: a status sheet for Ben, read in a minute
   IDEA a planning office's ledger of what was accepted and what is still pending on top
   PICTURE the build as a stack: upstream 2.2.0 at the bottom holding one tile per accepted change, our carried changes above it
   COLOUR stone ground, black ink, brick for what is still ours, white panels
   TYPE Schibsted Grotesk 700 + Schibsted Grotesk
   LAYOUT title and figures across the top, the stack full width beneath, then ruled tables */
:root{{color-scheme:light dark;--bg:light-dark(#e7e4df,#171513);--panel:light-dark(#ffffff,#211e1b);--ink:light-dark(#151311,#ece8e2);--muted:light-dark(#5b564f,#a59f97);--rule:light-dark(#cbc5bc,#3b3631);--brick:light-dark(#c8371e,#ec6646);--brickbg:light-dark(#f6ddd6,#3a201a)}}
:root[data-theme=light]{{color-scheme:light}}
:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{background:var(--bg);color:var(--ink);font:16px/1.55 "Schibsted Grotesk",system-ui,sans-serif;overflow-x:clip;margin:0}}
a{{color:inherit;text-decoration-color:var(--brick);text-underline-offset:2px}}
.band{{padding-block:clamp(24px,3.5vw,48px);padding-left:max(5vw,16px,env(safe-area-inset-left,0px));padding-right:max(5vw,16px,env(safe-area-inset-right,0px))}}
.wrap{{max-width:1240px;margin:0 auto}}
h1{{font-size:clamp(30px,4.2vw,46px);line-height:1.08;letter-spacing:-.02em;margin:0 0 10px;font-weight:700;max-width:22em}}
h2{{font-size:24px;line-height:1.2;letter-spacing:-.01em;margin:0 0 6px}}
.lede{{color:var(--muted);margin:0 0 22px;max-width:62em}}
.figs{{display:grid;grid-template-columns:repeat(auto-fit,minmax(10.5em,1fr));gap:0;border-top:2px solid var(--ink);border-bottom:1px solid var(--rule)}}
.fig{{padding:12px 14px 12px 0}}
.fig b{{display:block;font-size:clamp(30px,3.6vw,42px);line-height:1;letter-spacing:-.02em}}
.fig.ours b{{color:var(--brick)}}
.fig span{{display:block;color:var(--muted);font-size:14px;margin-top:6px;line-height:1.35}}
.stack{{margin-top:26px;display:grid;gap:8px}}
.layer{{display:grid;grid-template-columns:200px minmax(0,1fr);gap:16px;align-items:stretch}}
.lab{{border-top:2px solid var(--ink);padding-top:8px}}
.lab b{{display:block;font-size:18px}}
.lab span{{display:block;color:var(--muted);font-size:14px;line-height:1.35}}
.blocks{{display:flex;flex-wrap:wrap;gap:8px}}
.blk{{flex:1 1 15em;background:var(--panel);border:1.5px solid var(--brick);padding:10px 12px;display:flex;flex-direction:column;gap:6px;align-items:flex-start}}
.layer.next .blk{{border-style:dashed}}
.blk b{{font-size:16px;line-height:1.3}}
.sub{{display:block;color:var(--muted);font-size:14px;line-height:1.35}}
.pill{{display:inline-block;font-size:14px;font-weight:500;padding:2px 9px;border:1.5px solid var(--brick);color:var(--brick);white-space:nowrap}}
.pill.draft{{background:var(--brickbg)}}
.pill a{{color:inherit}}
.base{{background:var(--panel);border:1.5px solid var(--ink);padding:14px;display:flex;flex-wrap:wrap;gap:14px 22px}}
.grp{{display:flex;flex-direction:column;gap:6px}}
.grp span{{font-size:14px;color:var(--muted)}}
.grp span b{{color:var(--ink)}}
.sq{{display:flex;flex-wrap:wrap;gap:3px;max-width:calc(5*25px)}}
.t{{width:22px;height:22px;background:var(--ink);display:block}}
.t.via{{background:transparent;border:2px solid var(--ink)}}
.t:hover,.t:focus-visible{{background:var(--brick);outline:none}}
.key{{font-size:14px;color:var(--muted);margin-top:10px}}
section{{border-top:1px solid var(--rule)}}
.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-size:15px;margin-top:12px}}
th{{text-align:left;font-weight:500;color:var(--muted);font-size:14px;border-bottom:2px solid var(--ink);padding:6px 10px 6px 0}}
td{{border-bottom:1px solid var(--rule);padding:8px 12px 8px 0;vertical-align:top}}
tr.th td{{border-bottom:1.5px solid var(--ink);padding-top:18px;font-weight:700}}
tr.th .n{{color:var(--muted);font-weight:400;margin-left:4px}}
.nw{{white-space:nowrap}}
.mono{{font-family:ui-monospace,Menlo,monospace;font-size:13px;overflow-wrap:anywhere}}
ul{{margin:8px 0 0;padding-left:20px}}
li{{margin:4px 0}}
details summary{{cursor:pointer;font-weight:700;font-size:18px;padding:6px 0}}
.note{{color:var(--muted);font-size:14px;max-width:62em}}
.warn{{border:1.5px solid var(--brick);background:var(--brickbg);padding:10px 14px;margin-top:16px}}
.cols{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:32px}}
@media(max-width:720px){{.layer{{grid-template-columns:minmax(0,1fr);gap:8px}}.cols{{grid-template-columns:minmax(0,1fr);gap:0}}}}
@media(max-width:600px){{table{{font-size:13px}}th,td{{padding:6px 6px 6px 0}}.stk thead{{display:none}}.stk tr{{display:grid;padding-block:10px;border-bottom:1px solid var(--rule)}}.stk td{{display:block;border:0;padding:3px 0}}.stk td::before{{content:attr(data-l);display:block;color:var(--muted);font-size:13px}}}}
</style>

<div class="band"><div class="wrap">
<h1>{len(merged)} of our changes are in upstream {e(tag)}. The build Ben runs carries {len(stable_items)} more on top.</h1>
<p class="lede">As of {gen}, built from tag {e(tag)} ({e(refs["tag"])}), ben/stable {e(refs["ben/stable"])} and ben/next {e(refs["ben/next"])}. Installed add-ons: {e(installed_line)}.</p>
<div class="figs">
<div class="fig"><b>{len(own_merged)}</b><span>our PRs merged upstream, plus {len(merged) - len(own_merged)} merged through a maintainer</span></div>
<div class="fig"><b>{len(fixed)}<small style="font-size:.5em;color:var(--muted)">/{len(issues)}</small></b><span>issues Ben filed upstream, fixed by a merged PR</span></div>
<div class="fig ours"><b>{len(open_prs)}</b><span>our PRs still open upstream ({sum(p["isDraft"] for p in open_prs)} draft)</span></div>
<div class="fig ours"><b>{len(stable_items)}</b><span>changes ({stable_carried_commits} commits) in ben/stable on top of {e(tag)}</span></div>
<div class="fig ours"><b>+{len(next_items)}</b><span>change{"s" if len(next_items) != 1 else ""} ({next_carried_commits} commits) in ben/next, under test</span></div>
</div>

<div class="stack" aria-label="The build as a stack">
<div class="layer next"><div class="lab"><b>ben/next</b><span>{e(refs["ben/next"])} · candidate, under test</span></div><div class="blocks">{"".join(block(i) for i in next_items)}</div></div>
<div class="layer"><div class="lab"><b>ben/stable</b><span>{e(refs["ben/stable"])} · the build Ben runs</span></div><div class="blocks">{"".join(block(i) for i in stable_items)}</div></div>
<div class="layer"><div class="lab"><b>Upstream {e(tag)}</b><span>{e(refs["tag"])} · released {day(f["release"]["publishedAt"])}</span></div>
<div><div class="base">{tiles}</div><div class="key">One square per change of ours now in upstream; hover for its title, click for the PR. An outlined square went in through a maintainer. Above it, block width follows the number of commits; a dashed block is still under test.</div></div></div>
</div>
{f'<div class="warn"><b>Checks that failed while building this page</b><ul>{problems}</ul></div>' if problems else ""}
</div></div>

<section class="band"><div class="wrap">
<h2>Still carried on top of {e(tag)}</h2>
<p class="note">Everything in the build Ben runs that upstream doesn't have yet. These commits account for the whole difference between {e(tag)} and ben/stable ({len(f["carried_files"])} files), and between ben/stable and ben/next.</p>
<div class="scroll"><table class="stk"><thead><tr><th>Change</th><th>Why we need it</th><th>Upstream</th><th>Issue file</th><th>Commits</th></tr></thead><tbody>{carried_rows}</tbody></table></div>
<div class="cols">
<div><h2 style="margin-top:28px">Our open PRs</h2><ul>{open_rows}</ul>
<p class="note">Closed without merging, because the change went in another way: {superseded}.</p></div>
<div><h2 style="margin-top:28px">Why ben/stable shows {n_stable_raw} commits</h2>
<p class="note"><code>git log {e(tag)}..ben/stable</code> lists {n_stable_raw} commits, but upstream squash-merges PRs, so most of ours reached {e(tag)} as different commits with the same content. Only the {stable_carried_commits} above still change anything.</p></div>
</div>
</div></section>

<section class="band"><div class="wrap">
<h2>Waiting on upstream</h2>
<p class="note">Upstream issues behind a workaround we still use.</p>
<div class="scroll"><table class="stk"><thead><tr><th>Issue</th><th>What</th><th>State</th><th>Note</th><th>Issue file</th></tr></thead><tbody>{waiting_rows}</tbody></table></div>
</div></section>

<section class="band"><div class="wrap">
<h2>Accepted upstream</h2>
<p class="note">Ben's merged PRs on {e(UPSTREAM)}, by theme, newest first. All of them are in {e(tag)}.</p>
<div class="scroll"><table><thead><tr><th>PR</th><th>Title</th><th>Merged</th></tr></thead><tbody>{accepted_rows}</tbody></table></div>
</div></section>

<section class="band"><div class="wrap">
<details><summary>Issues Ben filed upstream ({len(issues)})</summary>
<p class="note">Most were fixed by upstream's own bot or maintainers from our reproduction on macOS.</p>
<div class="scroll"><table><thead><tr><th>Issue</th><th>Title</th><th>State</th><th>Closing PR</th></tr></thead><tbody>{issue_rows}</tbody></table></div>
</details>
<p class="note" style="margin-top:20px">Built by <code>artifacts/fork-upstream-status/build.py</code> in Ben's fork from git, GitHub and <code>curated.json</code>, on {gen}.</p>
</div></section>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", default="2.2.0", help="the upstream release ben/stable is built on")
    args = parser.parse_args()
    facts = gather(args.tag)
    (HERE / "facts.json").write_text(json.dumps(facts, indent=1) + "\n")
    (HERE / "index.html").write_text(render(facts))
    for problem in facts["problems"]:
        print("check failed:", problem, file=sys.stderr)
    print(f'wrote {HERE / "index.html"}: {len(facts["prs"]["merged"])} accepted, '
          f'{len(facts["prs"]["open"])} open, refs {facts["refs"]}')


if __name__ == "__main__":
    main()
