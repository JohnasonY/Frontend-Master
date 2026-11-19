"""Run the fixed reasoning-effort pilot with OpenRouter and MLflow."""
import argparse
import hashlib
import json
import os
import random
import time
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_inputs(smoke=False, sampleReponse=False, effort="low"):
    config = json.loads((ROOT / "config.json").read_text())
    questions = [json.loads(line) for line in (ROOT / "questions.jsonl").read_text().splitlines() if line.strip()]
    ids = [q["question_id"] for q in questions]
    if not questions or len(ids) != len(set(ids)):
        raise ValueError("Questions must have unique IDs and must not be empty.")
    for q in questions:
        for field in ("question", "reference_answer", "difficulty", "subject"):
            if field not in q:
                raise ValueError(f"Missing {field} in {q['question_id']}")
    efforts = config["reasoning_efforts"]
    if not efforts or len(set(efforts)) != len(efforts) or not set(efforts) <= {"low", "medium", "high"}:
        raise ValueError("Use unique low/medium/high reasoning efforts.")
    if config["repetitions"] < 1 or config["max_retries"] < 0 or config["max_completion_tokens"] < 1:
        raise ValueError("Invalid repetition, retry, or token limit.")
    if sampleReponse:
        questions = questions[:1]
        efforts = [effort]
    elif smoke:
        questions = [next(q for q in questions if q["difficulty"] == level) for level in (1, 3, 5)]
    rng = random.Random(config["seed"])
    rng.shuffle(questions)
    schedule = []
    for q in questions:
        for repetition in range(1, (1 if smoke or sampleReponse else config["repetitions"]) + 1):
            order = list(efforts)
            rng.shuffle(order)
            for effort in order:
                schedule.append({"question": q, "effort": effort, "repetition": repetition,
                                 "trial_id": f"{q['question_id']}:{effort}:{repetition}"})
    return config, questions, schedule


def request_options(config, trial):
    return {
        "model": config["model"],
        "extra_body": {"reasoning": {"effort": trial["effort"], "exclude": False},
                       "provider": {"require_parameters": True}},
        "temperature": config["temperature"],
        "max_tokens": config["max_completion_tokens"],
        "messages": [{"role": "system", "content": config["system_prompt"]},
                     {"role": "user", "content": trial["question"]["question"]}],
    }


def inspect_response(client, config, trial):
    """One raw API response, without importing MLflow or the evaluator."""
    batch = ROOT / "results" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    batch.mkdir(parents=True, exist_ok=False)
    options = request_options(config, trial)
    (batch / "request.json").write_text(json.dumps(options, indent=2, ensure_ascii=False) + "\n")
    response = client.chat.completions.with_raw_response.create(**options)
    # Save the actual response body, preserving fields unknown to the SDK.
    body = response.text
    output = batch / "response.json"
    output.write_text(body)
    try:
        print(json.dumps(json.loads(body), indent=2, ensure_ascii=False))
    except json.JSONDecodeError:
        print(body)
    print(f"\nFull response saved to: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--smoke", action="store_true", help="Nine live trials")
    modes.add_argument("--sampleReponse", action="store_true", help="One question, one request; print and save response")
    parser.add_argument("--effort", choices=["low", "medium", "high"], default=None, help="Effort for --sampleReponse (default: low)")
    parser.add_argument("--dry-run", action="store_true", help="Validate schedule; no API or MLflow calls")
    parser.add_argument("--resume", type=Path, help="Resume an existing batch directory")
    args = parser.parse_args()
    if args.sampleReponse and args.resume:
        parser.error("--sampleReponse is a single inspection request and does not support --resume")
    if args.effort and not args.sampleReponse:
        parser.error("--effort is only used with --sampleReponse")
    config, questions, schedule = load_inputs(args.smoke, args.sampleReponse, args.effort or "low")
    is_smoke = args.smoke or args.sampleReponse
    if args.sampleReponse:
        config["max_retries"] = 0
    print(f"{'sampleReponse' if args.sampleReponse else ('Smoke' if args.smoke else 'Pilot')}: {len(questions)} questions, {len(schedule)} trials")
    if args.dry_run:
        print(json.dumps({"config": config, "first_trials": [t["trial_id"] for t in schedule[:9]]}, indent=2))
        return

    from dotenv import load_dotenv
    import openai

    load_dotenv(ROOT / ".env")
    if not os.getenv("OPENROUTER_API_KEY"):
        parser.error("Set OPENROUTER_API_KEY in .env before making live requests.")
    client = openai.OpenAI(api_key=os.environ["OPENROUTER_API_KEY"], base_url=config["base_url"],
                           max_retries=0, timeout=config["timeout_seconds"])
    if args.sampleReponse:
        try:
            inspect_response(client, config, schedule[0])
        except openai.APIStatusError as exc:
            print(f"OpenRouter HTTP {exc.status_code}: {exc.response.text}")
            raise SystemExit(1) from None
        except openai.APIConnectionError:
            raise SystemExit("Could not connect to OpenRouter. Check your network and try again.") from None
        finally:
            client.close()
        return

    import mlflow
    import mlflow.openai
    from evaluate import grade

    mlflow.set_tracking_uri(os.getenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000"))
    mlflow.set_experiment(config["experiment_name"] + ("-smoke" if is_smoke else ""))
    mlflow.openai.autolog()
    fingerprint = hashlib.sha256(json.dumps({"config": config, "schedule": schedule}, sort_keys=True).encode()).hexdigest()
    batch = args.resume.resolve() if args.resume else ROOT / "results" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    if args.resume:
        metadata = json.loads((batch / "batch.json").read_text())
        if metadata["fingerprint"] != fingerprint:
            parser.error("Configuration/dataset/mode changed. Restore it or start a new batch.")
        parent = mlflow.start_run(run_id=metadata["run_id"])
    else:
        batch.mkdir(parents=True, exist_ok=False)
        parent = mlflow.start_run(run_name=batch.name)
        metadata = {"fingerprint": fingerprint, "run_id": parent.info.run_id,
                    "smoke": is_smoke, "sampleReponse": args.sampleReponse, "planned_trials": len(schedule), "config": config,
                    "versions": {p: version(p) for p in ("openai", "mlflow", "math-verify")}}
        (batch / "batch.json").write_text(json.dumps(metadata, indent=2))
        (batch / "questions.jsonl").write_text("".join(json.dumps(q) + "\n" for q in questions))
    output = batch / "results.jsonl"
    completed = {json.loads(line)["trial_id"] for line in output.read_text().splitlines() if line.strip()} if output.exists() else set()
    print(f"Batch: {batch}")
    with parent:
        mlflow.log_dict(metadata, "batch.json")
        mlflow.log_artifact(str(batch / "questions.jsonl"))
        for trial in schedule:
            if trial["trial_id"] in completed:
                continue
            q = trial["question"]
            row = {**q, **{k: v for k, v in trial.items() if k != "question"},
                   "model": config["model"], "api_provider": "openrouter", "status": "api_error", "correct": None,
                   "grading_status": "not_graded", "attempts": []}
            with mlflow.start_run(run_name=trial["trial_id"], nested=True) as child:
                row["mlflow_run_id"] = child.info.run_id
                mlflow.log_params({"question_id": q["question_id"], "effort": trial["effort"],
                                   "repetition": trial["repetition"], "model": config["model"],
                                   "temperature": config["temperature"], "max_completion_tokens": config["max_completion_tokens"]})
                started = time.perf_counter()
                for attempt in range(config["max_retries"] + 1):
                    request_started = time.perf_counter()
                    try:
                        response = client.chat.completions.create(**request_options(config, trial))
                        row["request_latency_s"] = time.perf_counter() - request_started
                        row["attempts"].append({"status": "ok", "latency_s": row["request_latency_s"]})
                        row["response"] = response.model_dump(mode="json", exclude_unset=True)
                        if not response.choices:
                            row["status"] = "response_error"
                            break
                        row["routed_provider"] = row["response"].get("provider")
                        row["answer"] = response.choices[0].message.content or ""
                        row["finish_reason"] = response.choices[0].finish_reason
                        row["status"] = "ok" if row["finish_reason"] == "stop" else ("truncated" if row["finish_reason"] == "length" else "incomplete")
                        usage = row["response"].get("usage") or {}
                        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                            row[key] = usage.get(key)
                        row["reasoning_tokens"] = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
                        if row["status"] == "ok":
                            row.update(grade(row["answer"], q["reference_answer"]))
                        break
                    except (openai.APIConnectionError, openai.APIStatusError) as exc:
                        code = getattr(exc, "status_code", None)
                        row["attempts"].append({"status": "error", "error_type": type(exc).__name__,
                                                "http_status": code, "latency_s": time.perf_counter() - request_started})
                        retryable = code is None or code in (408, 409, 429) or code >= 500
                        if not retryable or attempt == config["max_retries"]:
                            break
                        time.sleep(min(2 ** (attempt + 1), 30))
                row["total_time_s"] = time.perf_counter() - started
                row["attempt_count"] = len(row["attempts"])
                # Persist the paid response before final tracking operations.
                with output.open("a") as file:
                    file.write(json.dumps(row) + "\n")
                    file.flush()
                    os.fsync(file.fileno())
                mlflow.set_tags({"status": row["status"], "grading_status": row["grading_status"],
                                 "difficulty": q["difficulty"], "subject": q["subject"],
                                 "api_provider": "openrouter", "routed_provider": row.get("routed_provider") or "unknown"})
                metrics = {k: row[k] for k in ("request_latency_s", "total_time_s", "attempt_count", "prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens", "correct") if row.get(k) is not None}
                mlflow.log_metrics({k: float(v) for k, v in metrics.items()})
                mlflow.log_dict(row, "result.json")
                print(f"{trial['trial_id']}: {row['status']}, correct={row['correct']}")
        mlflow.log_artifact(str(output))
        if (batch / "response.json").exists():
            mlflow.log_artifact(str(batch / "response.json"))
    print(f"Analyze: python analyze.py {output}")


if __name__ == "__main__":
    main()
