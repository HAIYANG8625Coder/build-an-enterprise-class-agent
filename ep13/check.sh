#!/bin/sh
# ./check.sh    checks with no key and no model (Python 3.9 and the anthropic package)
set -e
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
echo "== series 1 checks on the copied engine"
# not a pipe: "| tail" would hide a failure
out=$(python3 engine/test_repl.py </dev/null) || { echo "$out"; exit 1; }
echo "$out" | tail -1
echo "== fake model and fake clock"
python3 tests/test_fakes.py </dev/null
echo "== episode 3: the decision function"
python3 tests/test_policy.py </dev/null
echo "== episode 3: the policy through the service, tool servers, what is still open"
python3 tests/test_service.py </dev/null
echo "== episode 4: the sandbox, tried from inside (Seatbelt, a hijacked engine, Docker)"
python3 tests/test_sandbox.py </dev/null
echo "== episode 5: the key proxy and a hijacked engine"
python3 tests/test_keyproxy.py </dev/null
echo "== episode 6: tenants (paths, the tool server wall, one key per tenant, 16 attacks)"
python3 tests/test_tenants.py </dev/null
echo "== episode 7: the audit log"
python3 tests/test_audit.py </dev/null
echo "== episode 8: the cost ceiling"
python3 tests/test_budget.py </dev/null
echo "== episode 9: the release gate (maths, decision, traces; no model)"
python3 tests/test_gate.py </dev/null
echo "== episode 10: failures (provider errors, a turn that stops, resume, an idle session)"
python3 tests/test_failures.py </dev/null
echo "== episode 11: a person in the loop (waiting, answering, expiry, records)"
python3 tests/test_approvals.py </dev/null
echo "== episode 12: the deployed stack (Docker: starts its own stack with a dummy key and removes it)"
python3 tests/test_deploy.py </dev/null
echo "== episode 13: data (what is kept, the sweep, redaction, erasing a person, the audit base)"
python3 tests/test_data.py </dev/null
echo "all passed, episode 13 included"
