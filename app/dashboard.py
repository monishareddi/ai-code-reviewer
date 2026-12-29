import hmac
from dataclasses import asdict
from html import escape

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import HTMLResponse

from app.config import Settings, get_settings
from app.store import Store, get_store

router = APIRouter()

SEVERITIES = ["security", "bug", "performance", "suggestion"]

STYLE = """
body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#0d1117;color:#e6edf3}
main{max-width:1100px;margin:0 auto;padding:32px 20px}
h1{font-size:24px;margin:0 0 4px}p.sub{color:#8b949e;margin:0 0 24px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:28px}
.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:16px}
.card .n{font-size:26px;font-weight:600}.card .l{color:#8b949e;font-size:13px;margin-top:4px}
h2{font-size:17px;margin:28px 0 10px}
.bars div{display:flex;align-items:center;gap:10px;margin:6px 0;font-size:14px}
.bars span.name{width:110px;color:#8b949e}.bars span.bar{height:12px;background:#2f81f7;border-radius:3px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #30363d}th{color:#8b949e;font-weight:500}
.s-completed{color:#3fb950}.s-failed{color:#f85149}.s-skipped,.s-running{color:#d29922}
code{font-size:12px;color:#8b949e}
"""


def check_token(
    token: str | None = Query(None),
    x_dashboard_token: str | None = Header(None),
    settings: Settings = Depends(get_settings),
):
    if not settings.dashboard_token:
        return
    given = token or x_dashboard_token or ""
    if not hmac.compare_digest(given, settings.dashboard_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "dashboard token required")


@router.get("/api/stats", dependencies=[Depends(check_token)])
def api_stats(store: Store = Depends(get_store)):
    return {"stats": asdict(store.stats()), "recent": store.recent_reviews(20)}


def _fmt_ms(ms) -> str:
    if ms is None:
        return "–"
    return f"{ms / 1000:.1f}s"


@router.get("/dashboard", response_class=HTMLResponse, dependencies=[Depends(check_token)])
def dashboard(store: Store = Depends(get_store)):
    s = store.stats()
    recent = store.recent_reviews(20)
    cost = f"${s.cost_usd:.4f}" if s.cost_usd else "–"
    per_review = f"${s.cost_usd / s.completed:.4f}" if s.completed and s.cost_usd else "–"

    cards = [
        (s.completed, "reviews completed"),
        (s.comments, "comments posted"),
        (_fmt_ms(s.avg_duration_ms), "average review time"),
        (f"{s.input_tokens + s.output_tokens:,}", "tokens used"),
        (cost, "total cost"),
        (per_review, "cost per review"),
        (s.failed, "failed reviews"),
        (s.installations, "installations"),
    ]
    card_html = "".join(f'<div class="card"><div class="n">{escape(str(n))}</div><div class="l">{l}</div></div>' for n, l in cards)

    top = max([s.by_severity.get(k, 0) for k in SEVERITIES] + [1])
    bars = "".join(
        f'<div><span class="name">{k}</span><span class="bar" style="width:{max(2, 300 * s.by_severity.get(k, 0) // top)}px"></span>'
        f"<span>{s.by_severity.get(k, 0)}</span></div>"
        for k in SEVERITIES
    )

    rows = "".join(
        "<tr>"
        f"<td>{escape(r['repo'])} #{r['pr_number']}</td>"
        f"<td><code>{escape(r['head_sha'][:7])}</code></td>"
        f"<td class=\"s-{escape(r['status'])}\">{escape(r['status'])}</td>"
        f"<td>{r.get('comment_count', 0)}</td>"
        f"<td>{_fmt_ms(r.get('duration_ms'))}</td>"
        f"<td>{(r.get('input_tokens') or 0) + (r.get('output_tokens') or 0):,}</td>"
        f"<td>{escape(str(r['started_at'])[:19])}</td>"
        "</tr>"
        for r in recent
    ) or '<tr><td colspan="7">No reviews yet.</td></tr>'

    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>AI Code Reviewer</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>{STYLE}</style></head>
<body><main><h1>AI Code Reviewer</h1><p class="sub">Review activity across all installations</p>
<div class="cards">{card_html}</div>
<h2>Comments by severity</h2><div class="bars">{bars}</div>
<h2>Recent reviews</h2><table><thead><tr><th>Pull request</th><th>Commit</th><th>Status</th>
<th>Comments</th><th>Time</th><th>Tokens</th><th>Started (UTC)</th></tr></thead><tbody>{rows}</tbody></table>
</main></body></html>"""
    return HTMLResponse(html)
