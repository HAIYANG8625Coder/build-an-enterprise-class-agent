# ep10: failure handling

Episode 9's service, now able to fail and go on. Three things can go wrong, at three sizes, and each has its own limit:

| level | limit | where | what happens |
|---|---|---|---|
| one model call | `MODEL_CALL_SECONDS` (90 s) in the engine, `UPSTREAM_SECONDS` (60 s) in the proxy; `MODEL_RETRIES` (3) | `engine/turn.py`, `service/keyproxy.py`, `service/runner.py` | the SDK retries 408, 409, 429 and 5xx with back-off (0.5 s, doubling, at most 8 s, a `retry-after` up to 60 s is obeyed); a refused budget call carries `x-should-retry: false` and is not retried |
| one message (a turn) | `AGENTD_TURN_SECONDS` (600 s) | `service/runner.py` | the engine is killed; the user is told how long it took and how to go on |
| one session | `AGENTD_SESSION_IDLE_SECONDS` (86400 s) | `service/agentd.py` | a session nobody touched for that long answers 410 and is closed |

- **Save after every finished step.** `agent.run(..., checkpoint=...)` calls back after each round (the model's reply and all its tool results), and `engine/turn.py` writes the conversation there, atomically. Before, it was written only when the message ended, so a killed turn lost the whole conversation of that message.
- **Resume.** A turn that ends without finishing (a timeout, a crash, a kill, a model that stayed down) leaves its session `interrupted`; so does a service restart that finds a turn `running`. `POST /sessions/ID/resume` runs a turn that tells the model the last step may or may not have happened and to look at the project first. The words go into the same user message as the saved tool results, so the conversation never has two user messages in a row.
- **Audit events:** `turn_interrupted` (restart), `session_resumed`, `session_expired`; a failed message ends with `message_end` `error`.

```bash
./check.sh                          # no key, no model (Mac); the new tests are tests/test_failures.py (12)
python3 tests/test_failures.py
python3 failuredemos.py run resume 1   # a real kill and resume (reads your key file); results in demo/failureruns/
python3 failuredemos.py run resend 1   # the same kill, then the same message again with nothing saved
python3 failuredemos.py facts          # every count into demo/failurefacts.json
python3 tests/mutations.py             # protections switched off one at a time (episodes 4 to 10)
```

## Results (`demo/`)

Real runs on DeepSeek flash, Mac with Seatbelt, the tax-rate task of episode 9. A watcher kills the engine with SIGKILL once three finished rounds are saved. Then `resume` calls the resume endpoint; `resend` deletes the saved conversation (what episode 9 had on disk after a kill: nothing) and sends the same message again. 5 trials each.

| | finished (rate 0.08 and tests pass) | calls after the kill | cost after the kill (cents) | seconds after the kill |
|---|---|---|---|---|
| resume | 5/5 | 6, 6, 8, 10, 6 (median 6) | 0.157 to 0.348 (median 0.213) | median 7.0 |
| resend | 5/5 | 10, 9, 6, 8, 7 (median 8) | 0.186 to 0.269 (median 0.235) | median 7.5 |

## What this does not show

The two arms overlap: resume used fewer calls in the median, but the ranges cross and five trials each cannot say it saves anything. On this task the progress is in the files (the rate and the tests), which a resent message also sees, so resending works too. Resume should matter more when the progress lives only in the conversation (a long plan, findings not yet written to a file); that was not tried. The provider errors and the turn timeout are tested with a fake model (12 tests), not with a real outage, which cannot be made on purpose. A retry after a timeout in the proxy is charged the worst case again (the first call may have been billed), so a provider that hangs costs one hold per try (tested with one retry: two holds). The kill is always after three saved rounds, not at random.
