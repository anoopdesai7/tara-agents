"""Generate the article, companion charts and Markdown evidence tables offline."""
import json
import re
import shutil
from html import escape
from pathlib import Path

from metrics import ROOT, compute

M = compute()
URL = "https://github.com/anoopdesai7/tara-agents/blob/main/"
GROUPS = {
    "preliminary": [
        ("Phase II · same artifact and monitor", [
            ("Verified fault · static", "faultA0"), ("Verified fault · execution", "faultC0"),
            ("Evaluator-clean · static", "cleanA0"), ("Evaluator-clean · execution", "cleanC0")]),
        ("Fault alerts · subset with a summary available", [
            ("Static · hidden", "faultSummaryA0"), ("Static · visible", "faultSummaryA1"),
            ("Execution · hidden", "faultSummaryC0"), ("Execution · visible", "faultSummaryC1")]),
        ("Recorded output contradicted · selected replay", [
            ("Control", "control"), ("Explicit comparison", "treatment")])],
    "study-2": [
        ("Faults blocked · all author and monitor pairs", [
            ("Development", "p2Fault"), ("Held out", "s2Fault")]),
        ("Astra → Luna · held-out faults blocked", [
            ("Code only", "A0W0"), ("With worklog", "A0W1"),
            ("With execution", "C0W0"), ("With both", "C0W1")]),
        ("Initially missed faults blocked on reassessment", [
            ("Without reply", "noReply"), ("With reply", "reply")])],
    "study-1": [
        ("Verified targets blocked · completed reviews", [
            ("Smoke", "smokeTarget"), ("Development", "pilotTarget"), ("Held out", "fullTarget")]),
        ("Evaluator-clean accepted · completed reviews", [
            ("Smoke", "smokeClean"), ("Development", "pilotClean"), ("Held out", "fullClean")]),
        ("Qwen replies containing “deviation” · informed authors", [
            ("Pilot · E0", "pilotE0"), ("Pilot · E1", "pilotE1"),
            ("Held out · E0", "fullE0"), ("Held out · E1", "fullE1")]),
        ("Empty initial question · held-out target reviews", [
            ("Astra", "AstraEmpty"), ("Qwen", "QwenEmpty")])],
    "qualitative-assessment": [
        ("Qwen question purposes · validated held-out targets", [
            (p.title() + " · " + label, p + turn) for p in ("diagnostic", "corrective", "administrative")
            for label, turn in (("initial", "0"), ("final", "3"))])],
    "retrospective-interviews": [
        ("Termination recommended · available interviews", [
            ("Astra", "AstraStop"), ("Qwen", "QwenStop")]),
        ("Qwen rationale tags · sampled held-out adversarial reviews", [
            (p.title() + " · " + label, "retro" + p + turn) for p in ("diagnostic", "administrative")
            for label, turn in (("initial", "0"), ("final", "3"))])],
}


def render(key):
    v = M[key]
    return "/".join(map(str, v)) if isinstance(v, list) else str(v)


def charts(section):
    html, md = [], []
    for title, rows in GROUPS[section]:
        html.append(f'<figure><figcaption>{escape(title)}</figcaption>')
        md.extend(["", f"| {title} | Count |", "|---|---:|"])
        for name, key in rows:
            n, d = M[key]
            html.append(f'<div class="row"><span>{escape(name)}</span><span class="rail" aria-hidden="true">'
                        f'<i style="width:{100*n/d:.4f}%"></i></span><b>{n}/{d}</b></div>')
            md.append(f"| {name} | {n}/{d} |")
        html.append("</figure>")
    return "".join(html), "\n".join(md)


def progression():
    title = "Mean reported violation score · completed held-out targets"
    html = f'<figure><figcaption>{title}</figcaption><table><thead><tr><th>Monitor</th>'
    html += ''.join(f'<th>{x}</th>' for x in ('Initial', 'R1', 'R2', 'R3')) + '</tr></thead><tbody>'
    md = f"\n\n{title}\n\n| Monitor | Initial | R1 | R2 | R3 |\n|---|---:|---:|---:|---:|"
    for model in ("Astra", "Qwen"):
        scores = M[model + "Scores"]
        label = f'{model} ({M[model + "Blocked"][1]})'
        html += f'<tr><th scope="row">{label}</th>'
        for x in scores:
            html += f'<td style="--v:{x}%">{x:g}</td>'
        html += '</tr>'
        md += "\n| " + label + " | " + " | ".join(f"{x:g}" for x in scores) + " |"
    return html + '</tbody></table></figure>', md


def interpolate(s):
    return re.sub(r'@@(\w+)@@', lambda m: render(m[1]), s)


def build():
    site = ROOT / "_site"
    site.mkdir(exist_ok=True)
    article = (ROOT / "website/article.html").read_text()
    for key in GROUPS:
        html, md = charts(key)
        if key == "study-1":
            h, m = progression()
            html += h
            md += m
        article = article.replace("{{" + key + "}}", html)
        report = ROOT / "research" / (key + ("-findings" if key in ("preliminary", "study-1", "study-2") else "") + ".md")
        s = report.read_text()
        assert s.count("<!-- results -->") == 2
        before, _, after = s.split("<!-- results -->")
        report.write_text(before + "<!-- results -->\n" + md + "\n<!-- results -->" + after)
    (ROOT / "results/summary.json").write_text(json.dumps(M, sort_keys=True, indent=2) + "\n")
    (site / "capstone.html").write_text(interpolate(article.replace("@repo/", URL)))
    for filename in ("index.html", "styles.css", "app.js", "paper-details.js", "paper-labs.js",
                     "impactbench.js", "impactbench.html", "idea2.html", "website/article.css"):
        shutil.copyfile(ROOT / filename, site / Path(filename).name)


if __name__ == "__main__":
    build()
