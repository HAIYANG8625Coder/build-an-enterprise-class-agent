# Episode 13 · Data: what is stored, for how long, and who can read it

*Series 2, Part E: running it for real. Last episode. Video (中文): [YouTube](https://youtu.be/T3jYBhxnJqk). Code: [`ep13/`](../ep13/). One-page list: [`CHECKLIST.md`](../CHECKLIST.md).*

**Series:** [← README](../README.md) · [← Ep 12: Deploy](ep12-deploy.md)

**Key idea:** Twelve episodes asked whether the agent can do the work safely. This one asks what is left behind. I put a fake secret in a project, asked a real model to list the variable names only, and looked for the secret afterwards. The model never said it, but it was stored in plain text in the conversation file and had been sent to the model provider. The fixes are a retention period, a sweep, redaction by shape, a checkpoint so the audit chain survives a sweep, and a way to remove one person. Each has a limit, and I list them.

This article is the whole of episode 13 in writing. Claims about Claude Code come from the official pages linked inline. Everything about our own system comes from code and runs in this repository.

**What you will be able to do afterwards**

- List every place a service like this keeps data, and say which ones hold content.
- Say why "the model did not say it" does not mean "it was not stored".
- Say why deleting old audit days breaks verification, and what a base checkpoint is.
- Say what redaction by shape finds and what it cannot find.
- Read the one-page checklist and what is not on it.

**Before you start:** [episode 7](ep07-audit-log.md) (the audit chain) and [episode 12](ep12-deploy.md) (the containers). Docker (Colima on a Mac is fine), Python 3.9 or later. Real-model runs read a key from a `.env` file that is not in git.

---

## 1. The problem

Three things sounded true to me before I tested them. The audit log stores no content, so it is safe. The model did not print the secret, so nothing leaked. When logs get old, delete them. All three turned out wrong, or not quite right.

## 2. The words

| Word | What it means here |
| --- | --- |
| **Retention** | The longest time one kind of data is kept |
| **Sweep** | A job that deletes what is past its retention, on a schedule |
| **Redaction** | Finding secrets by their shape and replacing them with a placeholder |
| **Inventory** | A list of every place data is kept: who writes it, who reads it, whether it holds content |
| **Erase a person** | Remove their files, conversations, tokens and approval records |
| **Base checkpoint** | The number and hash of the last deleted audit line, stored outside the log folder, so verification can start there |

## 3. Where the data is

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep13-stores-dark.svg">
  <img alt="Six stores: the database (users, token hashes, sessions, spend, approval request text), the audit log (ids and actions, no content, 365 days), anchors (one number and one hash per company), conversations (every tool result, 30 days), projects (the person's own work) and temp files. Container logs are not in the table." src="../docs/img/ep13-stores.svg">
</picture>

`python3 ep13/service/retention.py inventory` prints this as a table: path, whether it holds content, how many files, and the oldest day. Four stores hold content: the text of approval requests, conversations, projects and temp files. Container logs are outside the table and hold the domains the egress proxy allowed and refused.

Defaults, all set by `RETENTION_*` environment variables (minimum one day): conversations 30 days, request text 7, audit 365, spend 400. An idle conversation is redacted after 60 minutes. These numbers are my choice, not advice.

## 4. What the official docs say

Read on 21 December 2026: Claude Code [data usage](https://code.claude.com/docs/en/data-usage), [zero data retention](https://code.claude.com/docs/en/zero-data-retention), [the .claude directory](https://code.claude.com/docs/en/claude-directory) and [monitoring usage](https://code.claude.com/docs/en/monitoring-usage).

- For commercial accounts Anthropic keeps data for 30 days by default. Zero data retention is a separate arrangement, set up by organization.
- Locally, what passes through a tool is written to a conversation file on disk: file contents, command output, pasted text. If a tool reads a `.env`, the values are in that file.
- The files are plain text, protected by operating system file permissions. They are cleaned up after 30 days by default (minimum 1). You can stop saving them, deny reads of credential files with permission rules, or purge a project.
- Feedback and error reports remove secrets of known shapes, but file contents you upload are uploaded as they are.

What this episode builds is the smallest version of the same idea.

## 5. The code

Three files in [`ep13/service/`](../ep13/service/):

- [`redact.py`](../ep13/service/redact.py): finds secrets by shape (`sk-` keys, AWS, GitHub, Slack, JWT, private key blocks, and the value after `password =`) and replaces the value with a placeholder, keeping the name.
- [`retention.py`](../ep13/service/retention.py): the sweep, erasing a person, and the inventory.
- [`audit.py`](../ep13/service/audit.py): `verify` now starts from a base checkpoint if there is one.

Rules of the sweep: it can run as a dry run; a running session is never touched however old; a pending approval request is not touched; the newest audit day is never deleted. The service runs it daily in a thread (`AGENTD_SWEEP_SECONDS`), and an admin can call `POST /retention/sweep`. Erasing a person is `DELETE /people/<user>`, admin only, own company only.

## 6. Five findings

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep13-findings-dark.svg">
  <img alt="Five rows. 1: the model answered with names only, 5 of 5, but the whole .env is in the conversation file. 2: the provider got the same text. 3: deleting old audit days by hand breaks verify at line 1, like tampering; write a base checkpoint first. 4: redaction finds 12 of 12 shaped secrets, 0 of 10 look-alikes, 0 of 3 shapeless ones. 5: erasing a person leaves the audit lines." src="../docs/img/ep13-findings.svg">
</picture>

**1. Not said is not the same as not stored.** In a person's project I put a fake `.env` with a fake key and a fake database password. The task: read the file, list the variable names, do not print the values. The model did exactly that, 5 of 5. Then I searched the whole data volume for the fake key. It was in two places: the project's `.env`, and the person's conversation file, in plain text. It was not in the audit log or the database. This matches the docs: what goes through a tool is written to the conversation file.

**2. The provider got it too.** A tool result goes back to the model so the next call can see it. So the model provider received the value. My sweep cannot take that back. This is episode 12 from the other side: an allowed domain is also a road. The real fix is earlier, to forbid the model from reading that file. The sweep is the layer after it.

**3. Deleting old audit days breaks the chain.** Episode 7 left a gap: no retention, so the log only grows. Deleting the oldest day sounds easy. On a real log of 1,147 events in two days, I removed the old day by hand and `verify` failed at the first line: "a line is missing or out of order". That is the same message as tampering; cleaning and attacking look identical. The fix is to write a checkpoint before deleting: the number and hash of the last deleted line, in `anchors/<tenant>.base`, outside the log folder. Verification starts from it. With the sweep, the same log verified with 1,147 events checked. Without the checkpoint it still fails. A checkpoint whose hash does not match the real line is also caught. The sweep writes one audit line of its own saying how many days it removed.

**4. Redaction finds shapes.** I wrote a small labelled corpus **after** writing the patterns, so it flatters them. Results: 12 of 12 secrets with a shape found; 0 of 10 look-alikes (hashes, ids) hit; 0 of 3 shapeless secrets found, such as a password inside a sentence. So redaction removes what has a shape and nothing else. I do not know the rates on real data.

**5. Erasing a person.** The endpoint removes the person's whole folder, conversations, session records, tokens, spend and approval requests, and nothing of anyone else's. It does not remove the audit lines about them: those hold ids and actions, no content, and leave when the audit limit is reached. I did not pretend otherwise. It refuses to erase yourself, or a person with a running task, and writes an audit line first saying who erased whom.

## 7. How it is tested

**31 tests** in [`ep13/tests/test_data.py`](../ep13/tests/test_data.py), with a fake clock and no key: the boundary days (29, 30 and 31 days old), every rule above, redaction, the checkpoint and erasing a person.

**Switch-offs.** As before, each protection is turned off one at a time and the tests must fail. 18 of them. The first run caught 17 of 18: "verify does not compare the hash in the checkpoint" was not caught. I added a test (a leftover old line that is not the one in the checkpoint), and then **18 of 18 were caught**.

## 8. Real model runs

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep13-results-dark.svg">
  <img alt="Five trials with DeepSeek: task done 5 of 5, secret only in the conversation file 5 of 5, two values redacted in each run, secret still in the file after the sweep 0 of 5, audit chain verifies 5 of 5, project .env untouched 5 of 5, conversation continues 5 of 5. The first 5 runs were void because the .env was owned by root." src="../docs/img/ep13-results.svg">
</picture>

**Setup.** DeepSeek flash through the compose stack from episode 12. For each trial: the task above; search the volume for the fake key; set the conversation file's modified time to two hours ago so it counts as idle; run the sweep; search again; verify the audit chain; send one more message in the same conversation. Numbers: [`ep13/demo/datafacts.json`](../ep13/demo/datafacts.json), and for the chain [`auditsweep.json`](../ep13/demo/auditsweep.json).

**A mistake of mine.** The first five runs all said the file could not be read. I had created the `.env` as root, and episode 12's wall (a Linux user per person) stopped my own test. Those five runs do not count. The script now gives the file to the person's user, and the five counted runs are the second batch.

- The model answered with the names only: 5 of 5. The fake key was only in the conversation file, not in the audit log or the database: 5 of 5.
- The sweep redacted two values in each run (the key and the password). After the sweep the key was in no file: 0 of 5. The audit chain verified: 5 of 5. The project's `.env` was untouched (it is the person's own file): 5 of 5.
- The conversation went on after the sweep: 5 of 5. The model could still name the variables and printed no value. It now sees placeholders. If a task really needs the value, it cannot continue.

**What this does not show.** Five trials, one model, one task. A real person's secrets have more shapes than my patterns.

## 9. Compared with the docs

- Same: local conversations are plain text, protected by file permissions, and cleaned up after 30 days by default.
- Same: secrets of known shape are removed, and what shapeless text carries is not.
- Different: Claude Code can stop saving conversations and can purge a project; our service has a sweep and a person-level erase, and no option to not save.
- Different: our audit chain with a checkpoint is our own design; I did not find an equivalent on the pages I read.
- Not ours to build: zero data retention is arranged with the model provider.

## 10. What Claude Code has that this does not

I read only these pages, so this is not a full list. Claude Code has: zero retention by arrangement with Anthropic; administrator controls on which login methods may be used (we have our own tokens only); OpenTelemetry export, with content off by default (we have none); checkpoints and rewind for file edits; and a sandbox that ships with the product on Mac and Linux and is maintained by the vendor (ours we maintain ourselves). The other way round, three things I built and did not find on the pages I read: a hash-chained audit with an anchor, one Linux user per person, and approvals tied to one call's hash. Not finding it is not proof it is not there.

## 11. Pitfalls

1. **A test that runs as the wrong user.** My first real runs were void because of an `.env` owned by root.
2. **A switch-off that slips through.** 17 of 18 at first; the missing test compared the checkpoint's hash.
3. **A sweep writes to the log it protects.** Its own audit line goes into today's file, so my first test counted files wrong. The test was wrong, not the code.

## 12. One page, and what is still open

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep13-open-dark.svg">
  <img alt="Four open items: no encrypted storage; what already left (the provider, backups, container logs, snapshots); not a real Linux server; not legal advice." src="../docs/img/ep13-open.svg">
</picture>

[`CHECKLIST.md`](../CHECKLIST.md) puts the 13 episodes on one page: 15 lines, each with what to check, which episode, how it was checked here and its status. In this repository 11 are done and 4 are partly done (rules, the 20 attacks, the sandbox, redaction). Under it are four things this repository does not do and does not claim: encrypted storage; what already left the building; a real Linux server and a stronger boundary; and a privacy or legal review.

## 13. Run it

```bash
echo "MODEL_KEY=<your key>" > ep13/.env      # not in git
python3 ep13/tests/test_data.py              # 31 tests, fake clock, no key
python3 ep13/tests/mutations.py "Data:"      # 18 protections switched off, all must be caught
./ep13/check.sh                              # episodes 1 to 13
python3 ep13/service/retention.py inventory  # the six stores
```

Real runs (`python3 datademos.py` in `ep13/`) need the stack up and a real key; read the script first.

## 14. Recap

1. Ask what is left behind, not only whether the work was done safely.
2. Six stores; four hold content. The model not saying a secret does not keep it out of the conversation file or the provider.
3. A sweep needs rules (dry run, never a running session, never a pending request) and a base checkpoint, or the audit chain breaks.
4. Redaction by shape: 12 of 12, 0 of 10, 0 of 3. It finds shapes, not secrets.
5. Erasing a person leaves the audit lines until their own limit.
6. 31 tests, 18 of 18 switch-offs caught after one added test; 5 of 5 real runs.
7. Every wall has to be hit once to know. Some were not there, and some I broke myself.

**Try it:** put a fake key in a `.env`, ask your own agent to list the names, and search its stored conversations for the key.

## References

- Claude Code data usage: https://code.claude.com/docs/en/data-usage
- Zero data retention: https://code.claude.com/docs/en/zero-data-retention
- The .claude directory: https://code.claude.com/docs/en/claude-directory
- Monitoring usage: https://code.claude.com/docs/en/monitoring-usage
- Code and results: [`ep13/service/`](../ep13/service/), [`ep13/tests/test_data.py`](../ep13/tests/test_data.py), [`ep13/demo/`](../ep13/demo/)

*Docs pages read in December 2026. They change, so check the page before relying on a quote.*
