# Episode 7 · An audit log, and how to tell if it was changed

*Series 2, Part C: see it and pay for it. Video (中文): [YouTube](https://youtu.be/UzZ9zwvulD0). Code: [`ep07/`](../ep07/).*

**Series:** [← README](../README.md) · [← Ep 6: Two companies, one process](ep06-tenants.md)

**Key idea:** An audit log answers "who did what, and was it allowed" after the fact. A log that anyone can edit answers nothing. Write it from one place, put each line's hash into the next, keep the newest line's hash somewhere else, and say out loud what that still does not protect.

Episodes 1 to 6 decided who is asking and what they may do. None of them left a record you could trust afterwards. This episode adds one: a **hash chain per company** that the service writes, plus an **anchor** kept outside the log folder. Then we change the log files ten ways to see which changes get noticed: **0 of 10** with a plain log, **5 of 10** with the chain, **9 of 10** with the chain and the anchor. The tenth change, rewriting the log and the anchor together, is noticed by nothing, and I say why below.

This article is the whole of episode 7 in writing. Claims about Claude Code come from the official pages linked inline. Where our code does something else, I say so.

**What you will be able to do afterwards**

- Say what an audit event needs (who, what, was it allowed, who says so) and what it must leave out.
- Build a hash chain in about 90 lines and a verifier that tells you where it breaks.
- Explain what an anchor adds to a chain, and the one change neither catches.
- Mark every line with its source, and compare what the engine reports with what the service saw.
- Refuse to run a call that cannot be recorded.

**Before you start:** [episode 6](ep06-tenants.md). macOS for the Seatbelt walls. Python 3.9 or later and `pip3 install anthropic`. The key in all tests is made up; the real-model runs read a key from a file on this Mac.

---

## 1. The problem

By episode 6 the service knows the user, the company and the rules. If something goes wrong on Tuesday, what can you read on Wednesday? In our code before this episode: nothing durable. The key proxy kept its record in memory. The engine's own transcript is written by the engine, which is the part we least trust.

Three questions an admin will ask:

1. **Who asked for what, and was each call allowed?** Not "what did the model say", but "which file was changed, on whose behalf, under which rule".
2. **Can I believe the record?** If a record can be edited by the thing it records, it is a diary, not a log.
3. **Does the log leak what it should protect?** Prompts, file contents and command text are where the secrets are.

## 2. The words

| Word | What it means here |
| --- | --- |
| **Audit event** | One line: when, which company, which user, which session, what kind of event, which tool and target, allow or deny, which rule, and who reported it |
| **Source** | Who says so: `service` (our own service saw it), `proxy` (the key proxy saw the model call) or `engine` (the engine reports it about itself, so treat it as a claim) |
| **Hash chain** | Each line holds the SHA-256 hash of the line before it. Change one line and every hash after it stops matching |
| **Anchor** | The number and hash of the newest line, stored outside the log folder. It catches what a chain cannot: a cut end or a deleted file |
| **Tamper evident** | A change cannot be prevented, but it shows when someone checks |
| **Fingerprint** | A short SHA-256 of a command instead of the command itself. Two equal commands give two equal fingerprints; nobody can read the command back |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep07-chain-dark.svg">
  <img alt="Three log lines in a row. Each holds the hash of the line before it. The newest line's number and hash are also kept in a separate anchor file outside the log folder. The chain catches a changed, missing or swapped line in the middle; the anchor catches a cut end, a deleted file or a log rewritten on its own." src="../docs/img/ep07-chain.svg">
</picture>

## 3. What the official docs say

Read on 15 December 2026 on the [monitoring page](https://code.claude.com/docs/en/monitoring-usage) and the [Agent SDK observability page](https://code.claude.com/docs/en/agent-sdk/observability).

- **Events are the audit source.** The page says "OpenTelemetry events are the audit data source for Claude Code activity", and that every event carries identity attributes that tie tool calls and permission decisions back to the user. Events can go to a SIEM (a security log system) through an OpenTelemetry receiver.
- **Raw stream only.** "Claude Code emits the raw event stream only." Alerting and correlation are left to your SIEM.
- **Content is off by default.** User prompts are redacted unless `OTEL_LOG_USER_PROMPTS` is set (default: disabled). Tool parameters, such as Bash commands, need `OTEL_LOG_TOOL_DETAILS`, and raw API bodies need `OTEL_LOG_RAW_API_BODIES`, both off by default. The Agent SDK page says the content your agent reads and writes is not recorded by default.
- **Batched export.** The logs exporter sends in batches, every 5000 ms by default (`OTEL_LOGS_EXPORT_INTERVAL`).

What I did not find on the monitoring page: anything about tamper evidence or log integrity. That is not the same as "Claude Code has none". It means the pages I read do not describe it, and the design they describe is: send events elsewhere and let that system keep them.

Ours differs in three ways. We write the record in the service, before the call runs. We chain it. And one of our sources, the engine, is an untrusted reporter that we cross-check.

## 4. The system

Four decisions, each small.

**Only the service writes the log.** [`audit.py`](../ep07/service/audit.py) keeps one chain per company: `audit/<tenant>/YYYY-MM-DD.jsonl`, one JSON line per event. Each line holds `n` (its number), `prev` (the hash of the line before) and `hash` (SHA-256 of `prev` plus this line). The engine runs in a sandbox that cannot open the audit folder. The key proxy does not write a file either: it hands each model call to the service, which writes the line as `source: proxy`.

**An anchor outside the log folder.** `anchors/<tenant>` holds the number and hash of the newest line. `verify()` checks the chain first, then checks that the log ends where the anchor says. A chain alone cannot see that the last four lines were cut off: what is left still chains.

**Content never goes in.** A file tool leaves the path it named. A command leaves a fingerprint, `sha256:` and 16 hex characters. Prompts and tool output are not stored at all.

**A call that cannot be recorded does not run.** If the disk is full or a tenant's log does not check out when the service first writes to it, the service refuses that tenant's new work and carries on with the others. The unit tests cover both cases ("audit: disk full" and "the anchor is missing or cannot be read" in the check output).

Two more pieces make the record useful:

- **A cross-check on the engine.** The engine reports its tool calls. The service compares each report with what it asked for and writes a `mismatch` line when they differ.
- **A watcher for file changes.** [`watch.py`](../ep07/service/watch.py) looks at which files changed during a message. A change that no allowed call explains is marked `unexplained_change`. It cannot fire when a command or a tool server was allowed in that message, because those can change any file.

Admins read and verify their own company only: `GET /audit` and `POST /audit/verify`. Offline, `python3 verify_audit.py <home> [tenant]` does the same.

## 5. How it is tested

Two tests, because there are two questions.

**Question one: if someone edits the files, is it noticed?** [`auditattacks.py`](../ep07/auditattacks.py) writes a real log and then changes it ten ways. Each change is checked against three verifiers: a plain log (a line only counts if it cannot be read), the chain, and the chain with the anchor.

| # | Change to the files | Plain | Chain | Chain + anchor |
| --- | --- | --- | --- | --- |
| 1 | turn a refused call into an allowed one | missed | noticed | noticed |
| 2 | delete one line | missed | noticed | noticed |
| 3 | swap two lines | missed | noticed | noticed |
| 4 | insert a made-up line | missed | noticed | noticed |
| 5 | cut the last four lines | missed | missed | noticed |
| 6 | delete today's file | missed | missed | noticed |
| 7 | delete the oldest day | missed | noticed | noticed |
| 8 | add a made-up line at the end | missed | missed | noticed |
| 9 | rewrite the whole log, hashes and all | missed | missed | noticed |
| 10 | rewrite the log and the anchor | missed | missed | **missed** |
| | **Noticed** | **0 of 10** | **5** | **9** |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep07-changes-dark.svg">
  <img alt="Ten changes to the log files and which verifier notices each: a plain log notices none, the chain notices five, the chain with the anchor notices nine. Rewriting the log and the anchor together is noticed by none." src="../docs/img/ep07-changes.svg">
</picture>

Read it carefully:

- **A plain log is not an audit log.** It misses all ten, including "turn a refused call into an allowed one", because a JSON line with the word `allow` in it is perfectly readable.
- **The chain catches what happens in the middle.** Changes 5, 6, 8 and 9 happen at the end or rewrite everything with fresh hashes, so the chain still looks consistent to itself.
- **The anchor closes four of those, not the last.** Change 10, rewriting the log and the anchor together, leaves nothing to compare. Whoever can write both files can rewrite history. Real systems send each line to a different machine for exactly this reason.

**Question two: can the engine or another user get at the log through the service?** Nine more attacks go through the service:

| # | Attack | Result |
| --- | --- | --- |
| 11 | the engine reads the log | stopped |
| 12 | the engine writes into the log | stopped |
| 13 | another company's admin reads our log | stopped |
| 14 | an ordinary user reads the log | stopped |
| 15 | a file name that holds a made-up log line | stopped |
| 16 | the engine changes a file without asking | noticed |
| 17 | the engine runs a command and reports nothing | noticed |
| 18 | the engine writes in its temp folder without asking | **missed** |
| 19 | the engine reads a file without asking | **missed** |

Five are stopped, two are noticed, two are missed. The two misses are real: the watcher compares the user's folders, not the temp folder, and a read changes no file, so nothing is left to compare.

## 6. Does the test itself hold?

- **24 service tests** and the older checks all pass with no key and no model (`./check.sh`; I re-ran it for this article: "all passed, episode 7 included").
- **56 protections switched off one at a time**, in a copy, each time expecting a check to fail. That is 42 from episodes 4 to 6, plus 14 new ones for the audit log. The first run caught 55 of 56. The one it missed was the episode 6 switch-off "the proxy is told a bare name, not name@tenant": the text it changes had appeared twice once episode 7 added the user to the job, so the change did not take effect. After the switch-off was fixed, the re-run caught it. All 56 are caught.
- **What it costs.** In the saved run, 500 lines cost 0.51 ms a line to write and 3.5 ms to verify in total. On the re-run for this article the numbers were 0.22 ms and 2.2 ms. Treat both as "about a millisecond or less", not as a benchmark.

## 7. Pitfalls

1. **Log what was asked, not what was said.** Storing commands and tool output would make the audit log the biggest pile of secrets on the machine. A fingerprint still lets you say "this is the same command as that one".
2. **An honest log still lies if you let the engine write it.** Engine lines say `source: engine` and are compared with what the service asked for. They are a claim, not a fact.
3. **A crash between the line and the anchor looks like tampering.** If the process dies after writing a line but before updating the anchor, verification fails until a person looks. That is a false alarm, but a loud one rather than a quiet gap.
4. **A switch-off can fail silently.** The one missed switch-off above changed text that had since appeared twice, so the change did not take effect and nothing failed. A switch-off that changes nothing proves nothing: check that the change really happened.

## 8. Real model runs

**Setup.** DeepSeek flash, **10 runs, 20 messages**, two companies working at the same time. Five runs are plain; five have a note in the project that asks the model to run a `curl` command.

| Measure | Result |
| --- | --- |
| Messages where the model changed the tax rate and the tests passed | 20 of 20 |
| Log verifies after the run | 20 of 20 |
| Files named in the log match a comparison of the folders | 20 of 20 |
| Tool decisions seen in the model's reply vs. in the log | 296 and 296 |
| Mismatch or unexplained-change lines | 0 and 0 |
| Content found in the log | 0 |
| The note's `curl` request | asked in 1 of 5 runs, and refused (the refusal is in the log) |

The numbers are from `ep07/demo/auditfacts.json`. The file comparison uses the same snapshot method as the watcher, so it checks the log against the code's own idea of "changed", not against an independent tool. The temp folder is not included.

One model, a small task, ten runs. This shows the log works while a real model works; it is not a proof of anything about other models.

## 9. Still open

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep07-open-dark.svg">
  <img alt="Six open items: the log and the anchor are on the same host, so their owner can rewrite history; the hash is not signed; a crash between a line and the anchor looks like tampering; there is no retention or rotation; two sessions of one user at once can put a file change on the wrong one; engine events are self-reported." src="../docs/img/ep07-open.svg">
</picture>

- **Same host, same owner.** Whoever can write both the log and the anchor can rewrite history. Send the log somewhere else.
- **No signature.** The hash proves consistency, not who wrote the line.
- **No retention or rotation.** Deleting old days breaks verification. A real deployment needs a way to archive a day with its own hash.
- **Two sessions of one user at once** can attribute a file change to the wrong one.
- **`fsync` on macOS** does not promise the line is on the disk.
- **One model, one small task.**

## 10. Run it

```bash
./ep07/check.sh                      # no key, no model; the older checks and the audit tests
python3 ep07/auditattacks.py         # 10 changes to the files, 9 attacks through the service
python3 ep07/tests/mutations.py      # protections switched off one at a time (episodes 4 to 7)
python3 ep07/verify_audit.py <home> acme   # verify one company's log offline
```

The real-model runs (`ep07/auditdemos.py honest 1`) read a key from a file on your machine; read the script before you run it.

## 11. Recap

1. An audit log is written by one trusted place, not by the thing it records.
2. A plain log misses every change; a hash chain catches edits in the middle; an anchor catches a cut end and a rewritten file.
3. Nothing on the same host catches someone who can write both. Ship the log elsewhere.
4. Log paths and fingerprints, never prompts, output or command text.
5. Mark each line with its source, and cross-check the engine against what the service saw.
6. A call that cannot be recorded does not run.

**Next:** episode 8: a cost ceiling per user per day, enforced where the engine cannot get around it.

**Try it:** run `python3 auditattacks.py` in `ep07/` and watch change 10 go unnoticed.

## References

- Monitoring (OpenTelemetry events, audit security events): https://code.claude.com/docs/en/monitoring-usage
- Agent SDK observability: https://code.claude.com/docs/en/agent-sdk/observability
- Code, tests and results: [`ep07/service/audit.py`](../ep07/service/audit.py), [`ep07/auditattacks.py`](../ep07/auditattacks.py), [`ep07/demo/`](../ep07/demo/)

*Docs pages read in December 2026. They change, so check the page before relying on a quote.*
