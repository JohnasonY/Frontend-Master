# Reasoning-effort pilot

A minimal experiment comparing OpenRouter `openai/gpt-oss-20b` at low, medium,
and high reasoning effort, with MLflow runs and automatic API tracing.

## Setup

Python 3.12 and dependencies have been installed in `.venv`. Activate it with
`source .venv/bin/activate`. To recreate the environment later using uv:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
source .venv/bin/activate
cp -n .env.example .env
```

A `.env` file is already created. Set `OPENROUTER_API_KEY` there. Never commit it.
For `--sampleReponse`, no MLflow server is needed. For the nine-trial smoke test or full pilot, activate the environment and start MLflow from this directory:

```bash
mlflow server --host 127.0.0.1 --port 5000 --backend-store-uri sqlite:///mlflow.db
```

View runs and traces at http://127.0.0.1:5000. The default tracking URI is also
in `.env.example`. Local tracking data and artifacts are ignored by Git.

## Run

In a second terminal, activate `.venv` and run:

```bash
python run.py --sampleReponse       # One question, one low-effort request; prints full response
python run.py --dry-run         # Validate 270-trial schedule; no API calls
python run.py --smoke --dry-run # Validate nine-trial smoke schedule
python run.py --smoke           # Nine live requests; incurs OpenRouter usage
python run.py                   # 270 live trials, plus any retries
python analyze.py              # Latest non-smoke batch
```

Inspect smoke results in MLflow before running the pilot. Check extraction,
usage fields, latency, finish reasons, and truncation. Adjust the token limit
if needed, then freeze the configuration. No live calls are made during setup.

Each tracked smoke/pilot batch gets its own `results/<timestamp>/` directory with configuration,
dependency versions, frozen questions, and append-only `results.jsonl`.
One MLflow parent run contains a child run for each question/effort/repetition.
Only the system prompt and question are sent to OpenRouter, never the reference answer.

Resume an interrupted batch using the same configuration and mode:

```bash
python run.py --resume results/<timestamp>
python run.py --smoke --resume results/<smoke-timestamp>
```

Recorded trials, including failed trials, are skipped. A changed configuration
or dataset is rejected. An interruption during an in-flight request can require
repeating that request; exact-once remote execution is not guaranteed.
Transient API errors receive at most two retries with backoff. All attempts
are recorded; a timeout may still have incurred usage at the provider.

## Inspect a single response

```bash
python run.py --sampleReponse --dry-run  # Preview without network calls
python run.py --sampleReponse           # Exactly one API attempt, no retries
python run.py --sampleReponse --effort high
```

This selects the first question in `questions.jsonl` and makes one request,
without importing or connecting to MLflow and without grading the answer.
It prints the full JSON body and saves the actual response body to
`results/<timestamp>/response.json`. Request settings (without the API key or
reference answer) are saved alongside it in `request.json`. Inspect:

- `id`, `model`, and `provider` (if returned): generation and serving provider.
- `choices[0].message.content`: final answer.
- `choices[0].message.reasoning` / `reasoning_details`: reasoning, when returned.
- `choices[0].finish_reason`: completion or truncation.
- `usage`: input/output/total tokens, reasoning tokens, and cost when returned.

Optional fields may be absent or null. `response.json` contains the response
body, not HTTP headers or API credentials. This inspection mode creates no
MLflow runs or `results.jsonl`, and does not support resume. Each invocation
makes a new live request. The nine-trial smoke test and full pilot still
produce tracked, graded `results.jsonl` files as described above.

OpenRouter requests require support for supplied parameters and explicitly
request reasoning output. Routing is automatic; the returned serving provider
is recorded when available. Different providers can affect latency, so inspect
routing before interpreting timing comparisons. New runs use a separate
OpenRouter experiment; old Groq batches cannot resume with this configuration.

## Files

- `config.json`: model, effort levels, repetitions, prompt, and request settings.
- `questions.jsonl`: the frozen 30-question pilot sample.
- `run.py`: schedule, API requests, persistence, and MLflow logging.
- `evaluate.py`: final-answer extraction and mathematical equivalence checks.
- `analyze.py`: summary CSV, paired-question CSV, difficulty CSV, and chart.

## Dataset and protocol

Source: https://huggingface.co/datasets/HuggingFaceH4/MATH-500
Downloaded from `raw/main/test.jsonl` on 2026-11-18 (500 source rows).
Source-file SHA-256:
`35dc41080a3680858b27fa7e0533d2d547825316fc5dafe5d316f4ccc5a06132`.

Sampling: Python `random.Random(733)`; for levels 1 through 5, preserve source
order, exclude questions containing `[asy]`, shuffle each level's pool, and
take six questions. All seven subjects occur in the sample, but subjects are
not balanced. The exclusion avoids diagram-source interpretation in this
text-only pilot. This is a difficulty-balanced subset, not a full MATH-500
benchmark score. The committed JSONL freezes the actual selected questions.

Each question receives three effort levels and three repetitions. Question
order and effort order within each question/repetition block are randomized
with seed 733. The seed controls scheduling, not model generation. Temperature
zero does not guarantee deterministic or independent responses.

## Grading and interpretation

The prompt requests a final `\boxed{...}` answer. Only the last balanced box
is graded; intermediate calculations cannot accidentally count as the answer.
Exact matching handles identical answers; Math-Verify checks mathematical
equivalence otherwise. Missing/unparseable boxes remain ungraded for review.
Review ambiguous or unexpected grades manually; this is an automated grader,
not a proof checker. API failures, truncation, and grading failures remain distinct.

Regrade saved responses without calling OpenRouter:

```bash
python evaluate.py results/<timestamp>/results.jsonl
python analyze.py results/<timestamp>/regraded.jsonl
```

This writes a new `regraded.jsonl` and separate regraded reports; original
results and MLflow scores remain unchanged.

Analysis reports correct answers divided by **all recorded trials**, with
failure and review counts alongside it. Incomplete batches are labeled with
recorded/planned counts. Use paired question/repetition results to compare
efforts. Repetitions are not independent new questions. No best-of-three scoring
or significance claim is made. Completion tokens are not labeled reasoning
tokens; reasoning counts are recorded only when explicitly returned. Latency
and tokens are proxies, not GPU compute measurements. Latency summaries cover
successful API responses, including truncated responses; consult status fields.

## References

- OpenRouter reasoning: https://openrouter.ai/docs/guides/best-practices/reasoning-tokens
- MLflow OpenRouter tracing: https://mlflow.org/docs/latest/genai/tracing/integrations/listing/openrouter/
- Math-Verify: https://github.com/huggingface/Math-Verify
