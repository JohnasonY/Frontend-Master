"""Grade final boxed answers; can regrade a saved batch without API calls."""
import argparse
import json
from pathlib import Path

from math_verify import LatexExtractionConfig, parse, verify


def boxed_answer(text):
    """Read the last balanced box, including nested LaTeX braces."""
    start = text.rfind(r"\boxed{")
    if start < 0:
        return None
    start += len(r"\boxed{")
    depth = 1
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i].strip() or None
    return None


def grade(response, reference):
    answer = boxed_answer(response or "")
    result = {"extracted_answer": answer, "correct": None, "grading_status": "parse_error"}
    if answer is None:
        return result
    # Exact equality also handles textual answers that symbolic parsing cannot.
    if answer.strip() == reference.strip():
        return dict(result, correct=True, grading_status="graded")
    try:
        options = {"extraction_config": [LatexExtractionConfig()], "fallback_mode": "no_fallback"}
        gold = parse("$" + reference + "$", **options)
        prediction = parse("$" + answer + "$", **options)
        if gold and prediction:
            return dict(result, correct=bool(verify(gold, prediction)), grading_status="graded")
    except Exception:
        result["grading_status"] = "grading_error"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.results.read_text().splitlines() if line.strip()]
    for row in rows:
        if row["status"] == "ok":
            row.update(grade(row["answer"], row["reference_answer"]))
    output = args.results.with_name("regraded.jsonl")
    if output == args.results or output.exists():
        parser.error("Choose an original results file; regraded.jsonl must not already exist.")
    output.write_text("".join(json.dumps(row) + "\n" for row in rows))
    print(f"Wrote {output}. Original results and MLflow scores are unchanged.")
