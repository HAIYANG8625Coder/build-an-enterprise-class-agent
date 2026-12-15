# Episode 10 · Failure handling: kill the engine, then go on

*Series 2, Part C: see it and pay for it. Video (中文): [YouTube](https://youtu.be/vmc4x8lSEPQ). Code: [`ep10/`](../ep10/).*

**Series:** [← README](../README.md) · [← Ep 9: A release gate that runs the agent many times](ep09-release-gate.md)

**Key idea:** Failures in a running agent service come in three sizes: one model call, one message, one whole session. Give each its own limit, retry only what is safe to retry, save the conversation after every finished step, and when a message does not finish, mark the session as interrupted and tell the user how to go on.

Episode 9 stops a change that makes the agent worse. It does nothing about failures that no change caused: a provider that is overloaded, a call that hangs, a process that is killed. Before this episode, a message that died halfway left no conversation on disk, because the service saved it only when the message ended.

This article is the whole of episode 10 in writing. Claims about Claude Code and the Agent SDK come from the official pages linked inline. Everything about our own service comes from code and runs in this repository.

**What you will be able to do afterwards**

- Name the three sizes of failure and set a limit for each.
- Explain retry with back-off, and why a retry after a timeout has to be charged again.
- Save a conversation after every finished step without ever leaving half a file.
- Resume a message that was cut off, without two user messages in a row.
- Say what a kill-and-resume test with a real model does and does not show.

**Before you start:** [episode 9](ep09-release-gate.md). Python 3.9 or later and `pip3 install anthropic`. The real-model runs read a key from a file on this Mac.

---

## 1. The problem

The engine is half way through "change the tax rate, update the tests, run them". It has read two files and edited one. Then its process is killed: an out-of-memory kill, a deploy, a laptop that went to sleep. What does the user see, and what happens when they send the same message again?

In episode 9 the answer was: an error, and a conversation file with nothing from this message in it.

## 2. The words

| Word | What it means here |
| --- | --- |
| **Timeout** | How long to wait before calling something failed. We have three, one per size of failure |
| **Retry with back-off** | Try again after a wait that grows: 0.5 s, 1 s, 2 s, up to 8 s, so a service that is already overloaded is not pushed harder |
| **Checkpoint** | The conversation saved after each finished step |
| **Resume** | Continue from the last checkpoint instead of starting over |
| **Interrupted** | The state of a session whose last message did not finish |
| **At least once or at most once** | When a step was cut off, it may have happened or not. Doing it again may do it twice; not doing it may skip it |

The last row has no complete fix here. Our answer is a prompt that asks the model to look at the project before it repeats anything. That is a request, not a guarantee.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep10-levels-dark.svg">
  <img alt="Three boxes: one model call (engine waits 90 seconds, proxy 60, up to 3 retries with back-off), one message (600 seconds), one session (24 hours idle, then HTTP 410). Below, a panel says the conversation is saved after every finished step and an interrupted session is resumed with a POST to the resume endpoint." src="../docs/img/ep10-levels.svg">
</picture>

## 3. What the official docs say

Read on 15 December 2026.

- The [Errors page](https://code.claude.com/docs/en/errors) of the Claude Code docs, section "Automatic retries": "Claude Code retries transient failures up to 10 times with exponential backoff before showing you an error."
- The same page says what it does not retry: a failure after a completed tool call. "Claude Code doesn't re-run the request, because that could execute the same tool calls twice." That is the at-least-once problem, and the docs choose not to retry.
- A spend-limit refusal from a gateway is a 429 too, but it is not a throttle, so it is not retried. Episode 8's proxy does the same: it answers with `x-should-retry: false`.
- The [Agent SDK hosting page](https://code.claude.com/docs/en/agent-sdk/hosting) says session transcripts live on the container's local disk and that "None of them survive a container restart, a scale-down, or a move to a different node." Keeping them needs a store you provide.

I did not find a page that says how to resume your own service after its process was killed. The design below is ours.

## 4. The system

**Engine** ([`engine/agent.py`](../ep10/engine/agent.py), [`engine/turn.py`](../ep10/engine/turn.py)). `run(...)` takes a `checkpoint` callback and calls it at the end of every round, that is, after the model's reply and all the tool results are in the conversation. `turn.py` saves there: it writes `<file>.new` and renames it over the real file, so a kill leaves either the old conversation or the new one, never half of one. The SDK client is built with `max_retries` (3) and a per-call timeout (90 s, 5 s to connect).

**Proxy** ([`service/keyproxy.py`](../ep10/service/keyproxy.py)). Waits at most 60 s for the provider, so the proxy answers before the engine gives up. A client that has already gone is ignored quietly.

**Runner** ([`service/runner.py`](../ep10/service/runner.py)). One message may take 600 s. After that the engine is killed and the error says how long it ran.

**Service** ([`service/agentd.py`](../ep10/service/agentd.py), [`service/store.py`](../ep10/service/store.py)). A session has a state: `idle`, `running` or `interrupted`.

- A message that fails returns 502 with `interrupted: true` and the line `POST /sessions/<id>/resume`, and the session becomes `interrupted`.
- When the service starts, any session still `running` is marked `interrupted` and an audit event `turn_interrupted` is written.
- `POST /sessions/<id>/resume` runs a message built from a fixed prompt: the last run was cut off, the last step may or may not have happened, look at the project first, then finish the task. It answers 409 if nothing is interrupted, and 404 for another user's session.
- A session nobody touched for 24 hours (`AGENTD_SESSION_IDLE_SECONDS`) answers 410 and is closed, with an audit event.

One detail in resume: the last saved message is a user message that holds tool results. The new instruction is added to that same message, so the roles keep alternating. Two user messages in a row are refused by the API.

## 5. How it is tested

**12 new tests** in [`ep10/tests/test_failures.py`](../ep10/tests/test_failures.py), with a fake model and a fake clock, so no key and no waiting. The engine is a real started process. They check:

- A provider that answers 529 twice and then works: the message finishes, four requests in all.
- A provider that never works, with one retry allowed: 502, a resume hint, session `interrupted`, two requests.
- A retry after a timeout is charged the worst case again, because the first try may have been billed: one retry shows as two calls in the spend table, both estimated.
- A turn that takes longer than its limit (3 s in the test): 502, the saved file ends with an assistant tool call and its tool result, and the file edit really happened.
- Resume keeps roles alternating and its last user message holds the tool result and the resume prompt.
- Resume with nothing interrupted: 409. Another user: 404.
- An idle session is closed after 3601 s and kept alive by messages every 3000 s.
- A restart turns `running` into `interrupted` and writes the audit event.

My first version of the file-change test failed, and the fault was in the test: the edit tool refuses to edit a file the model has not read in the same conversation. The test now reads, edits, then checks the file.

**Switch-offs.** As in earlier episodes, nine protections were turned off one at a time (no checkpoint, an extra user message on resume, no timeout, and so on) and the tests had to fail each time. Result: **9 of 9 caught**.

## 6. Real model runs: a real kill

**Setup.** DeepSeek flash through the whole service on the Mac with Seatbelt, the tax-rate task of episode 9. A watcher kills the engine with SIGKILL once three finished rounds are saved. Then either:

- **resume**: call the resume endpoint, or
- **resend**: delete the saved conversation (which is what episode 9 had after a kill: nothing) and send the same message again.

Five trials each. From `ep10/demo/failurefacts.json`.

| | Finished (rate 0.08 and tests pass) | Calls after the kill | Cents after the kill | Seconds |
| --- | --- | --- | --- | --- |
| resume | 5 of 5 | 6, 6, 8, 10, 6 (median 6) | median 0.21 | median 7.0 |
| resend | 5 of 5 | 10, 9, 6, 8, 7 (median 8) | median 0.24 | median 7.5 |

All ten first replies were 502 and all ten sessions were `interrupted`. An uninterrupted run of this task makes 7 to 8 calls (episode 8 runs).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep10-results-dark.svg">
  <img alt="Two rows. Resume: 5 of 5 finished, calls after the kill 6, 6, 8, 10, 6, median 0.21 cents. Send again: 5 of 5 finished, calls 10, 9, 6, 8, 7, median 0.24 cents. A note says the ranges overlap and five trials cannot show that resume saves anything." src="../docs/img/ep10-results.svg">
</picture>

What to read from it:

- **Both finished every time.** On this task the progress is in the project files: the rate is already changed, the tests already updated. A resent message lets the model see that too.
- **Resume used fewer calls in the median, but the ranges cross.** Five trials cannot show a saving. I expected a bigger one, and the data does not say so.
- **Resume should matter more when the progress lives only in the conversation**, for example a plan that was never written to a file. I did not test that.

## 7. Compared with the docs

- Same: no retry after a completed tool call is the docs' rule. Ours retries only the model call, which is the call that failed before anything ran.
- Same: a gateway or proxy refusal because of a spend cap is not a throttle and is not retried.
- Different: the docs allow up to 10 retries in Claude Code. Ours allows 3 and a 90 s call timeout. These are choices for a service with a turn limit, not a finding.
- Open: the docs say transcripts do not survive a node change. Ours is the same on purpose: the sessions are on the service's own disk, with no copy.

## 8. Pitfalls

1. **Test mistake:** the first checkpoint test failed because the edit tool needs a prior read (section 5).
2. **Noise from a killed engine:** the proxy was still sending a reply to a process that was gone and printed a long error. It now ignores a closed connection.
3. **I expected resume to save much more.** It did not show up in five trials. The article and the video say so.

## 9. Still open

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep10-open-dark.svg">
  <img alt="Four open items: a step may run twice, no real outage test, sessions live on one disk, one task and one model." src="../docs/img/ep10-open.svg">
</picture>

- **A step may run twice.** If the engine was killed in the middle of a command with side effects, resume can repeat it. The prompt asks the model to look first; that is not a guarantee.
- **No real outage test.** Retries and timeouts were tested with a fake model only. A real provider outage cannot be made on purpose.
- **Sessions live on one disk**, with no copy.
- **One task, one model, kill always after three saved rounds**, five trials per arm.
- **No migration** for an older database: the new state columns exist only in new ones.

## 10. Run it

```bash
./ep10/check.sh                          # no key, no model (Mac); includes the 12 new tests
python3 ep10/tests/test_failures.py      # the failure tests alone
python3 ep10/tests/mutations.py          # protections switched off one at a time (episodes 4 to 10)
```

Real runs (`python3 failuredemos.py run resume 1` in `ep10/`) read a key from a file on your machine and call a real model; read the script first.

## 11. Recap

1. Three sizes of failure, three limits: a call, a message, a session.
2. Retry the model call with back-off; do not retry after a tool call has completed.
3. A retry after a timeout is charged the worst case again.
4. Save after every step: write a temporary file, then rename.
5. A message that did not finish leaves the session interrupted and tells the user how to resume. A restart does the same for running sessions.
6. Resume the same user message, so roles still alternate.
7. In our real kill test, resume and resend both finished 5 of 5. Five trials could not show how much resume saves.

**Try it:** run `python3 ep10/tests/test_failures.py` and read the test that kills a turn after three seconds.

## References

- Claude Code errors, "Automatic retries": https://code.claude.com/docs/en/errors
- Agent SDK hosting: https://code.claude.com/docs/en/agent-sdk/hosting
- Code and results: [`ep10/service/agentd.py`](../ep10/service/agentd.py), [`ep10/engine/turn.py`](../ep10/engine/turn.py), [`ep10/tests/test_failures.py`](../ep10/tests/test_failures.py), [`ep10/demo/`](../ep10/demo/)

*Docs pages read in December 2026. They change, so check the page before relying on a quote.*
