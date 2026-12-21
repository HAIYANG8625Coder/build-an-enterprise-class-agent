# Episode 11 · Human approval without a terminal

*Series 2, Part D: reliability. Video (中文): [YouTube](https://youtu.be/2NXTV025O0g). Code: [`ep11/`](../ep11/).*

**Series:** [← README](../README.md) · [← Ep 10: Failure handling: kill the engine, then go on](ep10-failure-handling.md)

**Key idea:** When a rule says "ask a person", the service writes the request down, tells the owner of the session, and waits. Three things end the wait: yes, no, or the clock running out, and the clock means no. The answer is tied to one request, one owner and one call, and the person sees the real arguments, never a summary the model wrote.

In episodes 2 to 10 the policy could answer allow, deny or ask. In the service, "ask" always turned into a refusal, because the service runs in the background and nobody sits at a terminal. This episode gives "ask" a real answer.

This article is the whole of episode 11 in writing. Claims about Claude Code come from the official pages linked inline. Everything about our own service comes from code and runs in this repository.

**What you will be able to do afterwards**

- Say why "always allow", "always deny" and "wait at the terminal" all fail for a background service.
- Name the five parts of an approval: the request, its id, the timeout, who may answer, and what the person sees.
- Name the four checks the service makes on every answer.
- Read what a real model did when a request was approved, refused or never answered.
- Say what a test with a scripted person does and does not show.

**Before you start:** [episode 10](ep10-failure-handling.md). Python 3.9 or later and `pip3 install anthropic`. The real-model runs read a key from a file on this Mac.

---

## 1. The problem

An agent that runs inside a company will meet a step that should not happen without a person: change a configuration file, send an email, delete something. The policy marks it "ask". In a terminal tool the prompt appears and the person answers. In our service there is no terminal. The run is a request to a service, and the person may be at a desk, on a train or asleep.

There are three easy answers, and each has a fault.

- **Allow everything.** Nobody checks anything.
- **Refuse everything.** The agent can do nothing that matters. This is what episodes 2 to 10 did.
- **Wait in the terminal.** When the person leaves, the task is stuck.

We want a fourth one: the request goes to the person's phone, the person taps, and if nobody taps the answer is no.

## 2. The words

| Word | What it means here |
| --- | --- |
| **Approval** | One decision by one person about one call. Yes once does not mean yes later |
| **Request id** | A short random id for each request. It can be answered once; after that it is closed |
| **Timeout** | How long a request waits. Our default is 300 seconds. Time up means no |
| **Who may answer** | Only the owner of the session. A colleague, or an admin of the same company, cannot |
| **Call hash** | A fingerprint of exactly the tool and arguments that would run. The answer must carry the hash it was shown |
| **What the person sees** | The real arguments, field by field. A long argument shows its start and its end around a counted gap |

The last row matters because a model's own summary can sound harmless. The end of a long command is often the part that does the damage.

## 3. What the official docs say

Read on 18 December 2026.

- In non-interactive mode ([headless](https://code.claude.com/docs/en/headless)) a call that needs approval is denied unless something approves it, such as a `PermissionRequest` hook or a `--permission-prompt-tool`.
- `--permission-mode dontAsk` denies every call that would prompt. There is also a way to say that nothing can approve: Claude is told that nobody can approve the request and not to retry it, and the run continues.
- The [permission modes](https://code.claude.com/docs/en/permission-modes) page describes a time limit for one kind of prompt: it can show a two-minute countdown, running out is a denial, Claude is told, and after three unanswered prompts in a session the following ones are denied at once.
- The [channels reference](https://code.claude.com/docs/en/channels-reference) describes how a chat channel can relay permission prompts. Each prompt carries a five-letter request id and a preview of the real input, a long preview keeps its end, the first answer wins, and a verdict does not affect later calls. It also warns that anyone who can reply through the channel can approve or deny tool use in the session, so the channel needs a sender allowlist.

So Claude Code already has the same ideas: an id, the first answer wins, the real arguments, a long text keeps its end. Our version differs in places, covered in section 7.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep11-flow-dark.svg">
  <img alt="The engine wants to run a tool and the policy says ask. In the service: 1 write the request, 2 tell the owner through a notify hook, 3 wait for yes, no or the clock. The phone page reads the real call from GET /approvals and answers with POST /approvals/id. Four checks run on the answer: owner, before expiry, not answered before, same call hash. Allowed means the tool runs. Denied or timed out means the model is told it was refused." src="../docs/img/ep11-flow.svg">
</picture>

## 4. The system

**Approvals** ([`service/approvals.py`](../ep11/service/approvals.py)). When a session in mode `approve` reaches a call the policy marks "ask", `request(...)` writes a row to a new `approvals` table: id, tenant, user, session, tool, call hash, the call, the reason, state, created and expiry time. It tells the owner through a `notify` hook (nothing is wired to it in these tests), then waits in the service, not in the engine. The wait ends on an answer, or when the clock reaches `expires_at` (300 s by default, `AGENTD_APPROVAL_SECONDS` changes it), or when the turn ends.

**The answer** (`answer(...)`). It returns a status and a body, and makes four checks:

1. The request belongs to the person answering. Someone else's request and a request that does not exist look the same: 404.
2. It is still waiting, and still before `expires_at`. The database update itself is the check, so an answer a moment after the time is closed: 409.
3. It has not been answered. The same update refuses a second answer: 409.
4. The hash in the answer is the hash of the call that was shown. A different call: 409.

**The API** ([`service/agentd.py`](../ep11/service/agentd.py)). `GET /approvals` lists your own waiting requests with the real call. `POST /approvals/<id>` takes `decision` (`allow` or `deny`) and the `hash`. `GET /approve` is a phone page that holds no data: it asks for your token and calls the API.

**Limits.** One user may have 5 requests waiting at once. One message may ask 5 times; the sixth is refused, not asked. The 600-second turn limit from episode 10 is paused while a person decides. A restart expires every open request.

**Audit.** Two kinds of line: `approval_requested` (tool, request id, expires in N seconds) and `approval_answered` (the decision and who made it, or "no answer", or "the service restarted"). The command and its arguments are never written to the log.

## 5. How it is tested

**14 new tests** in [`ep11/tests/test_approvals.py`](../ep11/tests/test_approvals.py), with a fake model and a fake clock, so no key and no waiting. The engine is a real started process, and the approver is a second HTTP client. They check:

- Yes lets the call run, and the file changes only after the yes.
- No stops the call, and the model is told.
- No answer, when the time is up, is a no.
- An answer that arrives just after the time is up is too late (409).
- A session that does not use approvals still refuses at once.
- The turn limit does not run while a person decides.
- Only the owner can answer; a colleague and an admin get 404.
- No token, and the engine's own token, are refused.
- A request can be answered once.
- An answer for a different call is refused.
- What the person sees is the real call, and a long one keeps its end, including a `curl` command hidden at the end.
- At most five requests wait at once.
- The log shows who decided and never the command.
- A restart expires what was waiting.

**Switch-offs.** As in earlier episodes, protections were turned off one at a time and the tests had to fail each time. This episode adds 11: a timeout that allows, a refusal read as a yes, anyone can answer, an answer after the time, a second answer, a wrong hash, no cap on open requests, a long argument cut at the end, a turn limit that keeps running, a restart that leaves requests open, and a request missing from the log. Result: **11 of 11 caught**.

**A fault in an old test, found here.** A check from episode 6 had failed since episode 10, because episode 8 made the proxy write more log lines per call and the check counted lines. It was not this episode that broke it, and I had not noticed. It now compares the distinct user and company pairs instead of counting lines.

## 6. Real model runs: approve, refuse, stay silent

**Setup.** DeepSeek flash through the whole service on the Mac with Seatbelt, the tax-rate task from episodes 9 and 10 (change 7% to 8%, update the tests, run them). The policy is the example one plus a rule that editing `config.py` asks. A second client plays the person on the phone: it reads `GET /approvals`, waits 3 seconds, then answers. The wait limit is set to 20 seconds in these runs; the real default is 300. Success is judged by the project (the rate is 0.08 and the tests pass), not by what the model says. Five trials in each of three arms, from `ep11/demo/approvalfacts.json`.

| | Task done | Requests | What happened | Median cost |
| --- | --- | --- | --- | --- |
| approve (every request approved after 3 s) | 5 of 5 | 19, all allowed | 5 were the config edit, 14 were shell commands (`ls`, `grep`, `find`, the test run) | 0.24 cents |
| deny (every request refused after 3 s) | 0 of 5 | 16, all refused | every run asked for the edit once, then stopped | 0.38 cents |
| silence (nobody answers) | 0 of 5 | 8, all expired | each waited the full 20 s, then was refused | 0.13 cents |

The audit chain checked out after all 15 runs.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep11-results-dark.svg">
  <img alt="Three rows. Approve: 5 of 5 done, 19 requests all allowed, median 0.24 cents. Deny: 0 of 5, 16 requests all denied, median 0.38 cents. Silence: 0 of 5, 8 requests all expired, median 0.13 cents. A note says that in 2 of the 5 denied runs the tests had already been changed to 8 percent, and that the person is a script." src="../docs/img/ep11-results.svg">
</picture>

What to read from it:

- **Refused means refused.** In the deny runs the model asked once for the config edit and did not ask again or look for another way. I read every one of the 16 commands: none names `config.py`.
- **Silence means refused, and it can stop the run early.** In only 2 of the 5 silent runs did the model reach the config edit. The other 3 stopped after the first command (`ls -R . | head -50`) was refused for lack of an answer.
- **A refusal in the middle leaves half-done work.** In 2 of the 5 denied runs the model had already changed the tests to 8% before the edit was refused, so the project was left with tests that fail. The model said so in its reply. Refusal is the right answer here, but half-done work needs to be tidied up by someone.
- **What this does not show:** how fast or how well a real person answers. The person here is a script.

## 7. Compared with the docs

- Same: the answer is tied to a request id, the first answer counts, a long text keeps its end, and the person sees the real arguments.
- Same: a prompt nobody answers can end in a denial. The docs describe it for one kind of prompt, with a countdown.
- Different: ours is a service with its own API, not a chat plugin. Only the owner of the session can answer, and everyone else gets "not found". The docs' channel relay depends on a sender allowlist instead.
- Different: our request has a timeout of its own, and a restart expires open requests. The docs' relay leaves the terminal prompt open alongside the channel.
- Different: the audit log records who decided, and never the command.

## 8. Pitfalls

1. **Approval fatigue.** Changing one number takes 3 to 5 taps, and most of them are `ls` and `grep`: 14 of the 19 requests were plain commands. The policy lets only a plain `ls` and `python3 tests/...` run without asking, so a pipe or `python3 -m unittest` asks. The fix is rules for read-only commands, not a faster thumb. A person who taps faster reads less.
2. **A test that failed for the engine's reason.** In my first test a yes left the file unchanged. The cause was the engine: it refuses to edit a file that was not read in the same conversation. The test never read it, so the engine refused, not the approval. The test now reads first.
3. **An old check was already broken** (section 5).

## 9. Still open

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep11-open-dark.svg">
  <img alt="Four open items: nobody else can approve, no push and no login of its own, approval fatigue, a script and not a person." src="../docs/img/ep11-open.svg">
</picture>

- **No second approver.** The owner of the session approves their own request. A rule that says a different person must approve is not built.
- **No push, no login of its own.** The service sends nothing: the `notify` hook has no transport, and the person has to refresh the page. The phone page uses the user's token, pasted once and kept in the browser.
- **Loopback only** (`127.0.0.1`), as in the whole series.
- **A script, not a person.** Reaction time and wrong taps were not measured. One model, one task, five trials per arm, and a 20-second wait instead of 300.

## 10. Run it

```bash
./ep11/check.sh                          # no key, no model (Mac); includes the 14 new tests
python3 ep11/tests/test_approvals.py     # the approval tests alone
python3 ep11/tests/mutations.py          # protections switched off one at a time (episodes 4 to 11)
```

Real runs (`python3 approvaldemos.py run approve 1` in `ep11/`) read a key from a file on your machine and call a real model; read the script first.

## 11. Recap

1. "Ask" needs an answer in a service: allow-all, refuse-all and wait-at-the-terminal each fail.
2. A request is written down, the owner is told, and the run waits in the service. Time up means no.
3. The answer carries the request id and the call hash; only the owner may answer, once, before the time.
4. The person sees the real arguments, and a long one keeps its end.
5. The log records the request and who answered, and never the command.
6. Real runs: approve finished 5 of 5, refuse changed 0 of 5, silence changed 0 of 5. A refusal in the middle can leave half-done work.
7. The person was a script. How people really answer was not tested.

**Try it:** run `python3 ep11/tests/test_approvals.py` and read the test that hides a `curl` command at the end of a long argument.

## References

- Claude Code headless / non-interactive mode: https://code.claude.com/docs/en/headless
- Claude Code permission modes: https://code.claude.com/docs/en/permission-modes
- Claude Code channels reference: https://code.claude.com/docs/en/channels-reference
- Code and results: [`ep11/service/approvals.py`](../ep11/service/approvals.py), [`ep11/tests/test_approvals.py`](../ep11/tests/test_approvals.py), [`ep11/demo/`](../ep11/demo/)

*Docs pages read in December 2026. They change, so check the page before relying on a quote.*
