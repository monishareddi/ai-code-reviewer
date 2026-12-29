import argparse
import json
import re
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import get_settings
from app.llm import LLMError, make_llm
from app.review.core import review_files
from eval.cases import CASES, Case
from eval.scoring import CaseResult, Summary, score_case, summarise

RESULTS_DIR = Path(__file__).parent / "results"

RETRY_WAITS = [10, 30, 60, 120]
RETRYABLE = (" 429", " 500", " 502", " 503", " 504")


def is_retryable(e: Exception) -> bool:
    if isinstance(e, httpx.TransportError):
        return True
    if isinstance(e, LLMError):
        text = str(e)
        return any(code in text for code in RETRYABLE) or "status 5" in text
    return False


def run_case(case: Case, llm, use_context: bool) -> CaseResult:
    context = case.context_chunks() if use_context else []
    error: Exception | None = None
    timeouts = 0
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            result = review_files([case.file_patch()], context, llm, max_comments=10)
            r = score_case(case, result.comments)
            r.input_tokens, r.output_tokens = result.input_tokens, result.output_tokens
            return r
        except Exception as e:
            error = e
            if isinstance(e, httpx.TimeoutException):
                timeouts += 1
                if timeouts > 1:
                    break
            if attempt < len(RETRY_WAITS) and is_retryable(e):
                wait = RETRY_WAITS[attempt]
                reason = " ".join(str(e).split())[:120]
                print(f"  {case.id}: {type(e).__name__} ({reason}), retrying in {wait}s", file=sys.stderr)
                time.sleep(wait)
                continue
            break
    r = score_case(case, [])
    r.error = f"{type(error).__name__}: {error}"[:500]
    return r


def label(r: CaseResult) -> str:
    if r.error:
        return "ERROR: " + " ".join(r.error.split())[:200]
    if r.bug_line is None:
        return "clean ok" if not r.false_positives else "false alarm"
    return "caught" if r.caught else "missed"


def load_previous(path: Path) -> dict[bool, dict[str, CaseResult]]:
    data = json.loads(path.read_text())
    done: dict[bool, dict[str, CaseResult]] = {}
    for run in data.get("runs", []):
        done[run["context"]] = {
            c["case_id"]: CaseResult(**c) for c in run["cases"] if c.get("error") is None
        }
    return done


def run(
    cases: list[Case],
    llm,
    use_context: bool,
    previous: dict[str, CaseResult] | None = None,
    delay: float = 0,
    on_progress=None,
):
    previous = previous or {}
    results = []
    for case in cases:
        if case.id in previous:
            r = previous[case.id]
            print(f"  {case.id:<28} {label(r)} (from previous run)", file=sys.stderr)
        else:
            r = run_case(case, llm, use_context)
            print(f"  {case.id:<28} {label(r)}", file=sys.stderr)
            if delay:
                time.sleep(delay)
        results.append(r)
        if on_progress:
            on_progress(results)
    return results, summarise(results)


def report(s: Summary, title: str) -> str:
    lines = [
        f"### {title}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Planted bugs caught (recall) | {s.caught}/{s.buggy} ({s.recall:.0%}) |",
        f"| Comments that were real problems (precision) | {s.precision:.0%} |",
        f"| Clean changes with a false alarm | {s.clean_false_alarms}/{s.clean} |",
        f"| Bugs needing repo context caught | {s.context_caught}/{s.context_cases} |",
        f"| Tokens | {s.input_tokens:,} in / {s.output_tokens:,} out |",
    ]
    if s.errors:
        lines.append(f"| Not scored (errors) | {s.errors}; rerun with --resume |")
    return "\n".join(lines)


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "model"


def latest_result() -> Path | None:
    files = sorted(RESULTS_DIR.glob("*.json"))
    return files[-1] if files else None


def main(argv=None):
    p = argparse.ArgumentParser(description="Run the reviewer on planted-bug cases and score it.")
    p.add_argument("--no-context", action="store_true", help="review without repo context")
    p.add_argument("--compare", action="store_true", help="run with and without context and compare")
    p.add_argument("--only", nargs="*", help="case ids to run")
    p.add_argument("--delay", type=float, default=0, help="seconds to wait between requests")
    p.add_argument("--resume", nargs="?", const="latest", help="reuse successful cases from a results file (default: latest)")
    args = p.parse_args(argv)

    settings = get_settings()
    llm = make_llm(settings)
    cases = [c for c in CASES if not args.only or c.id in args.only]

    previous: dict[bool, dict[str, CaseResult]] = {}
    if args.resume:
        path = latest_result() if args.resume == "latest" else Path(args.resume)
        if path and path.exists():
            previous = load_previous(path)
            print(f"Resuming from {path}", file=sys.stderr)
        else:
            print("No previous results found, running everything", file=sys.stderr)

    modes = [True, False] if args.compare else [not args.no_context]
    out = {"model": llm.model, "provider": settings.llm_provider, "runs": []}
    reports = []

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = RESULTS_DIR / f"{stamp}-{safe_name(llm.model)}.json"

    def save(use_context, results, started):
        entry = {
            "context": use_context,
            "seconds": round(time.monotonic() - started, 1),
            "summary": asdict(summarise(results)),
            "cases": [asdict(r) for r in results],
        }
        runs = [r for r in out["runs"] if r["context"] != use_context] + [entry]
        path.write_text(json.dumps({**out, "runs": runs}, indent=2))

    for use_context in modes:
        title = "With repo context" if use_context else "Without repo context"
        print(f"{title}:", file=sys.stderr)
        started = time.monotonic()
        results, summary = run(
            cases, llm, use_context, previous.get(use_context), args.delay,
            on_progress=lambda rs, c=use_context, s=started: save(c, rs, s),
        )
        save(use_context, results, started)
        out["runs"] = json.loads(path.read_text())["runs"]
        reports.append(report(summary, f"{title} ({llm.model})"))

    print("\n\n".join(reports))
    print(f"\nFull results: {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
