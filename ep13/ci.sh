#!/bin/sh
# ./ci.sh    the checks that need no key, no model and no Seatbelt: what the Linux runner in CI can do (Python 3.9 and the anthropic package)
# The Mac runs ./check.sh, which also runs the Seatbelt walls, the tenants, the audit log and the whole service.
set -e
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
echo "== series 1 checks on the copied engine"
out=$(python3 engine/test_repl.py </dev/null) || { echo "$out"; exit 1; }
echo "$out" | tail -1
echo "== fake model and fake clock"
python3 tests/test_fakes.py </dev/null
echo "== episode 3: the decision function"
python3 tests/test_policy.py </dev/null
echo "== episode 4: the sandbox (Seatbelt classes skip off macOS; Docker classes run when Docker is up)"
python3 tests/test_sandbox.py </dev/null
echo "== episode 8: the cost ceiling"
python3 tests/test_budget.py </dev/null
echo "== episode 9: the release gate"
python3 tests/test_gate.py </dev/null
echo "== episode 13: data (retention sweep, redaction, erase a person, audit base)"
python3 tests/test_data.py </dev/null
echo "== episode 12: the deployed stack (needs Docker; the Linux runner has it)"
python3 tests/test_deploy.py </dev/null
echo "all passed, with the variant the machine can run"
