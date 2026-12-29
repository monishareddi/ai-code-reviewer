from dataclasses import dataclass, field

from app.review.schema import ReviewComment
from eval.cases import Case

LINE_TOLERANCE = 2
SERIOUS = {"bug", "security", "performance"}


@dataclass
class CaseResult:
    case_id: str
    kind: str
    needs_context: bool
    bug_line: int | None
    caught: bool
    true_positives: int
    false_positives: int
    comments: list[dict] = field(default_factory=list)
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Summary:
    cases: int
    buggy: int
    clean: int
    caught: int
    recall: float
    precision: float
    clean_false_alarms: int
    context_cases: int
    context_caught: int
    input_tokens: int = 0
    output_tokens: int = 0
    errors: int = 0


def score_case(case: Case, comments: list[ReviewComment]) -> CaseResult:
    bug = case.bug_line
    tp = fp = 0
    for c in comments:
        if bug is not None and abs(c.line - bug) <= LINE_TOLERANCE:
            tp += 1
        elif c.severity in SERIOUS:
            fp += 1
    return CaseResult(
        case_id=case.id,
        kind=case.kind,
        needs_context=case.needs_context,
        bug_line=bug,
        caught=tp > 0,
        true_positives=tp,
        false_positives=fp,
        comments=[c.model_dump() for c in comments],
    )


def summarise(results: list[CaseResult]) -> Summary:
    scored = [r for r in results if r.error is None]
    buggy = [r for r in scored if r.bug_line is not None]
    clean = [r for r in scored if r.bug_line is None]
    tp = sum(r.true_positives for r in scored)
    fp = sum(r.false_positives for r in scored)
    ctx = [r for r in buggy if r.needs_context]
    return Summary(
        cases=len(scored),
        buggy=len(buggy),
        clean=len(clean),
        caught=sum(r.caught for r in buggy),
        recall=sum(r.caught for r in buggy) / len(buggy) if buggy else 0.0,
        precision=tp / (tp + fp) if tp + fp else 0.0,
        clean_false_alarms=sum(r.false_positives > 0 for r in clean),
        context_cases=len(ctx),
        context_caught=sum(r.caught for r in ctx),
        input_tokens=sum(r.input_tokens for r in results),
        output_tokens=sum(r.output_tokens for r in results),
        errors=sum(r.error is not None for r in results),
    )
