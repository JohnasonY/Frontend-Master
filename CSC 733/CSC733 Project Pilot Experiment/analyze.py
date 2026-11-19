"""Summarize a saved batch, retaining failed trials in the denominator."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="?", type=Path, help="Defaults to latest non-smoke batch")
    args = parser.parse_args()
    path = args.results
    if path is None:
        candidates = sorted((Path(__file__).resolve().parent / "results").glob("*/results.jsonl"))
        candidates = [p for p in candidates if not json.loads((p.parent / "batch.json").read_text())["smoke"]]
        if not candidates:
            parser.error("No pilot results found. Pass a smoke results path explicitly.")
        path = candidates[-1]
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not rows:
        parser.error("Results are empty.")
    df = pd.DataFrame(rows)
    if df.trial_id.duplicated().any():
        parser.error("Duplicate trial IDs; inspect results before analysis.")
    for column in ("request_latency_s", "completion_tokens", "correct"):
        if column not in df:
            df[column] = None
    df["is_correct"] = df.correct.eq(True).astype(int)
    df["graded"] = df.grading_status.eq("graded")
    df["failed"] = df.status.ne("ok")
    df["needs_review"] = df.status.eq("ok") & ~df.graded
    summary = df.groupby("effort").agg(
        trials=("trial_id", "count"), correct=("is_correct", "sum"),
        accuracy_all_trials=("is_correct", "mean"), graded_trials=("graded", "sum"),
        failed_trials=("failed", "sum"), review_trials=("needs_review", "sum"),
        median_request_latency_s=("request_latency_s", "median"),
        mean_completion_tokens=("completion_tokens", "mean"))
    summary = summary.reindex([e for e in ("low", "medium", "high") if e in summary.index])
    prefix = "regraded_" if path.stem == "regraded" else ""
    summary.to_csv(path.parent / f"{prefix}summary.csv")
    paired = df.pivot(index=["question_id", "repetition"], columns="effort", values=["correct", "status", "completion_tokens", "request_latency_s"])
    paired.to_csv(path.parent / f"{prefix}paired.csv")
    df.groupby(["difficulty", "effort"]).agg(trials=("trial_id", "count"), accuracy=("is_correct", "mean")).to_csv(path.parent / f"{prefix}by_difficulty.csv")
    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    for ax, metric, label in zip(axes, ["accuracy_all_trials", "median_request_latency_s", "mean_completion_tokens"], ["Correct / all recorded trials", "Median request latency (s)", "Mean completion tokens"]):
        ax.bar(summary.index, summary[metric].astype(float))
        ax.set_title(label)
    axes[0].set_ylim(0, 1)
    fig.tight_layout()
    fig.savefig(path.parent / f"{prefix}comparison.png", dpi=160)
    plt.close(fig)
    print(summary.to_string())
    metadata = path.parent / "batch.json"
    if metadata.exists():
        planned = json.loads(metadata.read_text())["planned_trials"]
        print(f"Recorded {len(df)}/{planned} planned trials. Missing trials are not in the table denominator.")
    print("Accuracy counts ungraded/failed trials as unsuccessful; review them separately.")
    print(f"Reports saved in {path.parent}")


if __name__ == "__main__":
    main()
