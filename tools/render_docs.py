"""Render the demo page and the README strip from docs/runs/latest.json.

Both outputs are a pure function of that JSON, so tests/test_docs.py can rebuild them
and compare bytes: a screenshot that no longer matches the run it claims to show fails
the suite instead of quietly becoming a lie.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RUN = os.path.join(ROOT, "docs", "runs", "latest.json")
OUT_PAGE = os.path.join(ROOT, "docs", "index.html")
OUT_STRIP = os.path.join(ROOT, "docs", "strip.svg")

BG, PANEL, LINE = "#0b0d10", "#12151a", "#232a33"
INK, DIM, PASS, BAD, ACCENT = "#e8ecf1", "#9aa4b2", "#5cb588", "#e0655f", "#6b9bd8"
MONO = ("ui-monospace, SFMono-Regular, &quot;SF Mono&quot;, Consolas, "
        "&quot;Liberation Mono&quot;, Menlo, monospace")


def load(path=RUN):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def check_lines(run):
    lines = [run["summary"]]
    for c in run["checks"]:
        detail = (" (%s)" % c["detail"]) if c["detail"] else ""
        lines.append("  [%s] %s%s" % ("PASS" if c["passed"] else "FAIL", c["name"], detail))
    return lines


def strip_svg(run, width=900, line_h=23, pad=26):
    lines = check_lines(run)
    head = 52
    height = head + pad * 2 + line_h * len(lines) - 6
    mono = ('ui-monospace, SFMono-Regular, SF Mono, Consolas, Liberation Mono, '
            'Menlo, monospace')
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
           'role="img" aria-label="restore-drill drill output: %d of %d checks pass">'
           % (width, height, width, height, run["passed"], run["total"]),
           '  <rect x="1" y="1" width="%d" height="%d" rx="10" fill="%s" stroke="%s"/>'
           % (width - 2, height - 2, BG, LINE),
           '  <path d="M1 11a10 10 0 0 1 10-10h%d a10 10 0 0 1 10 10v%d h-%d z" fill="%s"/>'
           % (width - 22, head - 11, width - 2, PANEL),
           '  <line x1="1" y1="%d" x2="%d" y2="%d" stroke="%s"/>'
           % (head, width - 1, head, LINE)]
    for i, colour in enumerate((BAD, "#d8a24a", PASS)):
        out.append('  <circle cx="%d" cy="26" r="5" fill="%s"/>' % (24 + i * 18, colour))
    out.append('  <text x="88" y="31" font-family="%s" font-size="13" fill="%s">'
               'restore-drill run --config restore-drill.json</text>' % (mono, DIM))
    y = head + pad
    for line in lines:
        colour = INK
        if "[PASS]" in line or line.startswith("DRILL-PASS"):
            colour = PASS
        elif "[FAIL]" in line or line.startswith("DRILL-FAIL"):
            colour = BAD
        out.append('  <text x="%d" y="%d" font-family="%s" font-size="13.5" fill="%s" '
                   'xml:space="preserve">%s</text>' % (pad, y, mono, colour, esc(line)))
        y += line_h
    out.append("</svg>")
    return "\n".join(out) + "\n"


def page_html(run):
    man = run["manifest"]
    rows = []
    for i, c in enumerate(run["checks"], 1):
        rows.append(
            '    <tr><td class="n">%d</td><td class="t">%s</td><td class="p %s">%s</td>'
            '<td class="d">%s</td></tr>'
            % (i, esc(c["name"]), "ok" if c["passed"] else "bad",
               "PASS" if c["passed"] else "FAIL", esc(c["detail"])))
    facts = [
        ("tables", str(len(man["tables"])), "%d rows, counted on the restored copy"
         % sum(man["tables"].values())),
        ("archive", "%d B" % man["bytes"], man["cipher"]),
        ("capture", man["capture"]["verdict"], "live identical before and after the copy"),
        ("fingerprint", man["hash_format"], man["content_sha256"][:16] + ".."),
        ("files", str(man["files"]), "attachments in the same archive"),
        ("archive digest", man["sha256"][:16] + "..", "of the encrypted file"),
    ]
    fact_html = "\n".join(
        '    <div class="fact"><div class="k">%s</div><div class="v">%s</div>'
        '<div class="n">%s</div></div>' % (esc(k), esc(v), esc(n)) for k, v, n in facts)
    body = "\n".join(rows)
    return PAGE.format(
        bg=BG, panel=PANEL, line=LINE, ink=INK, dim=DIM, passc=PASS, bad=BAD,
        accent=ACCENT, mono=MONO, passed=run["passed"], total=run["total"],
        summary=esc(run["summary"]), rows=body, facts=fact_html,
        captured=esc(run["captured_at"]), note=esc(run["note"]),
        snapshot=esc(run["snapshot_line"]))


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>restore-drill - one real drill, every check</title>
<meta name="description" content="A backup you have never restored is a hope, not a backup. One real drill run: eight checks, the capture verdict, and the manifest they were written from.">
<style>
  :root{{--bg:{bg};--panel:{panel};--line:{line};--ink:{ink};--dim:{dim};
    --pass:{passc};--bad:{bad};--accent:{accent};--mono:{mono}}}
  *{{box-sizing:border-box}}
  body{{margin:0;background:var(--bg);color:var(--ink);padding:0 20px 80px;
    font:16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
  .wrap{{max-width:900px;margin:0 auto}}
  .kicker{{margin:56px 0 10px;font:600 12px/1 var(--mono);letter-spacing:.22em;
    text-transform:uppercase;color:var(--accent)}}
  h1{{margin:0 0 16px;font-size:clamp(26px,4.6vw,40px);line-height:1.1;letter-spacing:-.02em}}
  .lede{{color:var(--dim);max-width:64ch;margin:0 0 32px}}
  .lede b{{color:var(--ink);font-weight:600}}
  .verdict{{display:flex;flex-wrap:wrap;gap:8px 22px;align-items:baseline;
    background:rgba(92,181,136,.07);border:1px solid var(--line);border-radius:12px;
    padding:16px 20px;margin-bottom:20px}}
  .verdict .big{{font:700 22px/1 var(--mono);color:var(--pass)}}
  .verdict .sub{{color:var(--dim);font:13.5px/1.5 var(--mono);word-break:break-all}}
  table{{width:100%;border-collapse:collapse;background:var(--panel);
    border:1px solid var(--line);border-radius:12px;overflow:hidden}}
  td{{padding:11px 16px;border-top:1px solid var(--line);vertical-align:top;font-size:15px}}
  tr:first-child td{{border-top:0}}
  td.n{{color:var(--dim);font:600 13px/1.6 var(--mono);width:30px}}
  td.p{{font:700 11px/1.8 var(--mono);letter-spacing:.08em;text-align:right;width:62px}}
  td.p.ok{{color:var(--pass)}} td.p.bad{{color:var(--bad)}}
  td.d{{color:var(--dim);font:13px/1.6 var(--mono);word-break:break-word}}
  h2{{font:600 12px/1 var(--mono);letter-spacing:.2em;text-transform:uppercase;
    color:var(--dim);margin:44px 0 14px;padding-bottom:10px;border-bottom:1px solid var(--line)}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}}
  .fact{{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px}}
  .fact .k{{font:600 10.5px/1 var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--dim)}}
  .fact .v{{font:600 18px/1.3 var(--mono);margin-top:9px;word-break:break-all}}
  .fact .n{{color:var(--dim);font-size:13px;margin-top:6px}}
  pre{{background:var(--panel);border:1px solid var(--line);border-radius:10px;
    padding:16px 18px;overflow:auto;font:13px/1.7 var(--mono)}}
  .cap{{color:var(--dim);font-size:13px;margin-top:12px}}
  footer{{margin-top:48px;color:var(--dim);font:12.5px/1.75 var(--mono);
    border-top:1px solid var(--line);padding-top:16px}}
  a{{color:var(--accent)}}
</style>
</head>
<body><div class="wrap">
  <div class="kicker">restore-drill - one real run</div>
  <h1>A backup you have never restored is a hope, not a backup.</h1>
  <p class="lede">This is one drill, unedited: a generated SQLite database and twelve
    attachment files, snapshotted to two destinations, restored into a throwaway directory,
    and checked <b>eight</b> ways. Five checks read the container and its records; three
    read the data. Every number below came out of that run.</p>

  <div class="verdict">
    <span class="big">{passed} / {total} PASS</span>
    <span class="sub">{summary}</span>
  </div>

  <table>
{rows}
  </table>

  <h2>What the manifest recorded</h2>
  <div class="grid">
{facts}
  </div>

  <h2>Run it yourself</h2>
  <pre>git clone https://github.com/mcarterlab/restore-drill
cd restore-drill
python -m restore_drill.demo</pre>
  <p class="cap">No install, no database of your own, no network. The demo breaks four
    things on purpose afterwards, and asserts that each one is caught.</p>

  <footer>
    Captured {captured} on synthetic data. {note}<br>
    Source, tests and the manifest format:
    <a href="https://github.com/mcarterlab/restore-drill">github.com/mcarterlab/restore-drill</a>
    &middot; questions it gets asked:
    <a href="https://github.com/mcarterlab/restore-drill/blob/main/docs/FAQ.md">docs/FAQ.md</a>
    &middot; every claim and its soft spots:
    <a href="https://github.com/mcarterlab/restore-drill/blob/main/docs/REVIEW.md">docs/REVIEW.md</a>
  </footer>
</div></body>
</html>
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main():
    run = load()
    write(OUT_PAGE, page_html(run))
    write(OUT_STRIP, strip_svg(run))
    print("wrote", OUT_PAGE, os.path.getsize(OUT_PAGE), "b")
    print("wrote", OUT_STRIP, os.path.getsize(OUT_STRIP), "b")


if __name__ == "__main__":
    main()
