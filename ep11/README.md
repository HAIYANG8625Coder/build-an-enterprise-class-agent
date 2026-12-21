# ep11: human approval without a terminal

Episode 10's service, now able to ask a person. When the policy says "ask" and the session is in mode `approve`, the run stops, the request is written down, the owner of the session is told, and the run waits **in the service** (not in the engine) until yes, no, or the time runs out. Time up is a no.

| what | where |
|---|---|
| the request table, the wait, the four checks on an answer | `service/approvals.py` |
| `GET /approvals`, `POST /approvals/<id>`, the phone page `GET /approve` | `service/agentd.py`, `service/phone.html` |
| the engine pauses the turn limit while a person decides | `service/runner.py` |
| 14 tests (fake model, fake clock), 11 new switch-offs | `tests/test_approvals.py`, `tests/mutations.py` |

- Default wait 300 s (`AGENTD_APPROVAL_SECONDS`). At most 5 open requests per user, 5 requests per message.
- The answer must come from the session's owner (anyone else gets 404), before the time (409 after), once (409 again), and carry the hash of the call it was shown (409 if different).
- The person sees the real arguments; a long one keeps its start and its end around a counted gap.
- The audit log records the request and who answered, never the command. A restart expires every open request.

```bash
./check.sh                              # no key, no model (Mac); the new tests are tests/test_approvals.py (14)
python3 tests/test_approvals.py
python3 approvaldemos.py run approve 1  # a real run (reads your key file); results in demo/approvalruns/
python3 approvaldemos.py facts          # every count into demo/approvalfacts.json
python3 tests/mutations.py              # protections switched off one at a time (episodes 4 to 11)
```

## Results (`demo/`)

DeepSeek flash, Mac with Seatbelt, the tax-rate task. `config.py` asks. A scripted "person" looks for 3 s, then answers; the wait limit is 20 s in these runs. 5 trials per arm.

| arm | task done | requests | median cost |
|---|---|---|---|
| approve | 5/5 | 19, all allowed (5 config edits, 14 commands) | 0.24 cents |
| deny | 0/5 | 16, all refused | 0.38 cents |
| silence | 0/5 | 8, all expired | 0.13 cents |

## What this does not show

The person is a script: no real reaction time, no wrong taps. One model, one task, 5 trials per arm, a 20 s wait instead of 300. In 2 of 5 denied runs the tests had already been changed to 8%, so a refusal in the middle left failing tests. No rule makes a second person approve; the service sends no push (the `notify` hook has no transport); the phone page uses the user's token, pasted once.
