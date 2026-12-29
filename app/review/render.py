from collections import Counter

from app.review.core import ReviewResult
from app.review.schema import SEVERITY_RANK, ReviewComment

LABELS = {
    "security": "🔒 Security",
    "bug": "🐛 Bug",
    "performance": "⚡ Performance",
    "suggestion": "💡 Suggestion",
}

NOUNS = {
    "security": ("security issue", "security issues"),
    "bug": ("bug", "bugs"),
    "performance": ("performance issue", "performance issues"),
    "suggestion": ("suggestion", "suggestions"),
}


def comment_body(c: ReviewComment) -> str:
    body = f"**{LABELS[c.severity]}:** {c.message}"
    fix = (c.suggested_fix or "").strip("\n")
    if fix and "\n" not in fix:
        body += f"\n\n```suggestion\n{fix}\n```"
    return body


def count_line(comments: list[ReviewComment]) -> str:
    if not comments:
        return "No issues found."
    counts = Counter(c.severity for c in comments)
    parts = []
    for sev in sorted(counts, key=SEVERITY_RANK.get):
        one, many = NOUNS[sev]
        parts.append(f"{counts[sev]} {one if counts[sev] == 1 else many}")
    text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" and {parts[-1]}"
    return f"Found {text}."


def review_body(
    result: ReviewResult, reviewed: int, skipped: list[tuple[str, str]], model: str, context_chunks: int
) -> str:
    lines = ["### AI code review", "", f"**{count_line(result.comments)}**"]
    if result.summary:
        lines += ["", result.summary]

    details = [
        f"- Files reviewed: {reviewed}",
        f"- Related code used: {context_chunks} snippets",
        f"- Model: `{model}`",
        f"- Tokens: {result.input_tokens} in / {result.output_tokens} out",
    ]
    if result.dropped:
        reasons = Counter(r for _, r in result.dropped)
        details.append(
            f"- Comments removed by checks: {len(result.dropped)} ("
            + ", ".join(f"{n} {r}" for r, n in reasons.most_common())
            + ")"
        )
    if skipped:
        details.append("- Skipped: " + ", ".join(f"`{p}` ({r})" for p, r in skipped[:20]))
        if len(skipped) > 20:
            details.append(f"- ...and {len(skipped) - 20} more")

    lines += ["", "<details><summary>Review details</summary>", "", *details, "", "</details>"]
    return "\n".join(lines)
