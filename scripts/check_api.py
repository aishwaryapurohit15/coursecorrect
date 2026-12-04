"""Check the API key with ONE real labeling call before starting a long evaluation.

Usage (from the coursecorrect folder, in the same terminal where you set the key):
    .venv\\Scripts\\python scripts\\check_api.py            # Claude
    .venv\\Scripts\\python scripts\\check_api.py openai     # OpenAI

It never prints the key. It makes exactly the same call the evaluation makes, on one short
simulated reflection, and prints the exact error if it fails.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cc import llm  # noqa: E402
from cc.config import API_KEY_ENV  # noqa: E402
from cc.course_model import concepts_taught_by, module_for_week  # noqa: E402

backend = sys.argv[1] if len(sys.argv) > 1 else "claude"
env = API_KEY_ENV[backend]
key = os.getenv(env)

print(f"Checking {backend} ({env})")
if not key:
    sys.exit(f"  FAIL: {env} is not set in this terminal. Set it again, then rerun this check.")
problems = []
if key[0] in "\"'" or key[-1] in "\"'":
    problems.append("it includes quote marks (in cmd, write: set NAME=value with no quotes)")
if key != key.strip():
    problems.append("it starts or ends with a space")
if backend == "claude" and not key.strip().strip("\"'").startswith("sk-ant-"):
    problems.append("it doesn't start with sk-ant- (is this an Anthropic API key?)")
print(f"  Key found: {len(key)} characters" + ("" if not problems else "; problem: " + "; ".join(problems)))

week = 7
fields = {"explain": "Rogers has five adopter categories.",
          "unclear": "I thought the chasm is between the early majority and the late majority.",
          "apply": "Our new CRM is stuck with early adopters."}
try:
    fn = llm.label_claude if backend == "claude" else llm.label_openai
    out = fn(fields, week, module_for_week(week), concepts_taught_by(week))
except Exception as e:  # show the exact error the evaluation would have swallowed
    status = getattr(e, "status_code", None)
    print(f"  FAIL: {type(e).__name__}" + (f" (HTTP {status})" if status else "") + f": {getattr(e, 'message', e)}")
    hints = {401: "the key was rejected: copy it again from the console, with no quotes or spaces",
             403: "the key lacks permission for this model or feature",
             404: "model not found: check CC_CLAUDE_MODEL if you set it",
             429: "rate limit or no credit: check Billing in the console",
             400: "request rejected: if it mentions credit balance, add credit under Billing"}
    if status in hints:
        print(f"  Likely cause: {hints[status]}")
    sys.exit(1)
print(f"  OK: the model answered with {len(out.get('findings', []))} findings. You can run the evaluation.")
