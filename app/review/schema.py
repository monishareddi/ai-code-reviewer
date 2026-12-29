import json
import re
from typing import Literal

from pydantic import BaseModel, field_validator

Severity = Literal["security", "bug", "performance", "suggestion"]
SEVERITY_RANK = {"security": 0, "bug": 1, "performance": 2, "suggestion": 3}


class ReviewComment(BaseModel):
    file: str
    line: int
    severity: Severity
    message: str
    suggested_fix: str | None = None

    @field_validator("severity", mode="before")
    @classmethod
    def lower(cls, v):
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("message")
    @classmethod
    def not_empty(cls, v: str):
        if not v.strip():
            raise ValueError("empty message")
        return v.strip()


THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def parse_llm_json(text: str) -> dict:
    cleaned = THINK_RE.sub("", text)
    if "</think>" in cleaned.lower():
        cleaned = cleaned[cleaned.lower().rindex("</think>") + len("</think>"):]
    cleaned = cleaned.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else ""
        cleaned = cleaned.rsplit("```", 1)[0]

    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in model output")

    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("model output is not a JSON object")
    if not isinstance(data.get("comments", []), list):
        raise ValueError("'comments' is not a list")
    return data
