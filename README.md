<div align="center">

# Build an enterprise-class agent

**Series 2 of "Build your own agent": what changes when many people use one agent.**

Status: **design v1.2 (2026-11-25)**. **Episode 1** (many users, one agent service) is in [`ep01/`](ep01/), with its real test runs. **Episode 2** (a policy nobody can switch off) is in [`ep02/`](ep02/), with its real runs and what it does not stop yet. **Episode 3** (rules the model cannot argue with) is in [`ep03/`](ep03/), with twenty attacks, its real runs and the two attacks that still get through. **Episode 4** (one more wall beyond the rules) is in [`ep04/`](ep04/), with 26 attacks, a Seatbelt and a Docker sandbox, its real runs and what it does not stop yet. **Episode 5** (a key the engine never sees) is in [`ep05/`](ep05/), with a key proxy, session tokens, ten key attacks, its real runs and what it does not stop yet. **Episode 6** (two companies, one process) is in [`ep06/`](ep06/), with 16 cross-tenant attacks, a sandbox for tool servers, one model key per tenant, its real runs and what it does not stop yet. A first end-to-end path of the later design is in [`slice/`](slice/): token, policy, sandboxed engine, key proxy, audit chain. It is not a finished service.

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Status: first slice](https://img.shields.io/badge/status-first%20end--to--end%20slice-yellow)

</div>

[Series 1](https://github.com/HAIYANG8625Coder/build-your-own-agent) built a coding agent for **one person on one machine**: about 1,500 lines of plain Python, 13 episodes, with every test run for real. A company needs different things: many people at once, a clear answer to "who is asking", rules nobody can switch off, a record of what happened, a cost ceiling, and an agent that can run without anyone watching.

This series rebuilds the smallest honest version of each of those pieces on top of the finished series 1 agent, tests it with real runs, and compares it with what the official Claude Code docs say Claude Code does.

## Episodes so far

Each article is the whole episode in writing, with diagrams, code, real run results and limits. The articles are in English; the videos are in Chinese.

| # | You build | The idea | Read | Code | Watch (中文) |
|---|---|---|---|---|---|
| Intro | | What changes when many people use one agent | | | [YouTube](https://youtu.be/2yRzU4ov3Zs) |
| 1 | Many users, one agent service | Know who is asking, and share nothing one request can change | [article](articles/ep01-many-users.md) | [ep01](ep01/) | [YouTube](https://youtu.be/W-82Pjn7EEI) |
| 2 | A policy nobody can switch off (the goal; one hole is still open) | Keep company rules in the service and judge every tool call there | [article](articles/ep02-policy.md) | [ep02](ep02/) | [YouTube](https://youtu.be/ooUiiyRHx6w) |
| 3 | Rules the model cannot argue with (two of twenty attacks still get through) | Attack your own rules as if the model obeyed the attacker | [article](articles/ep03-rules-under-attack.md) | [ep03](ep03/) | [YouTube](https://youtu.be/40Sa2Lb7-Lg) |
| 4 | One more wall beyond the rules (one of 26 attacks still gets through, plus one Docker hole) | A rule decides whether a command starts; a sandbox decides what it can touch | [article](articles/ep04-sandbox.md) | [ep04](ep04/) | [YouTube](https://youtu.be/t20R_wEbNR4) |
| 5 | A key the engine never sees (ten key attacks: 8 get through with the key in the engine, 0 with the proxy) | Keep the model key in a proxy; the engine gets a token good for one message | [article](articles/ep05-keyproxy.md) | [ep05](ep05/) | [YouTube](https://youtu.be/q7lU0XIdEOM) |
| 6 | Two companies, one process (16 cross-tenant attacks: 3 get through on episode 5's code, 0 on this one) | A tenant is the layer above the user: find what tenants share, and wall it | [article](articles/ep06-tenants.md) | [ep06](ep06/) | [YouTube](https://youtu.be/7YBK6Cv2ea0) |
| 7 | An audit log, and how to tell if it was changed (file changes noticed: 0 of 10 plain, 5 chain, 9 chain plus anchor) | Chain every event per tenant and keep an anchor outside the service | [article](articles/ep07-audit-log.md) | [ep07](ep07/) | [YouTube](https://youtu.be/UzZ9zwvulD0) |
| 8 | A cost ceiling that holds (16 real runs, none over its cap) | Hold the worst case before each call, settle with the real usage, refuse past the daily cap | [article](articles/ep08-cost-ceiling.md) | [ep08](ep08/) | [YouTube](https://youtu.be/oFl6F9xF-to) |
| 9 | A release gate that runs the agent many times (3 of 5 versions blocked) | A task passes only if all k trials pass, judged by effects | [article](articles/ep09-release-gate.md) | [ep09](ep09/) | [YouTube](https://youtu.be/QGHPsMmW2-E) |
| 10 | Failure handling: kill the engine, then go on (resume 5 of 5, resend 5 of 5) | Three limits, a checkpoint after every step, an interrupted session that can be resumed | [article](articles/ep10-failure-handling.md) | [ep10](ep10/) | [YouTube](https://youtu.be/vmc4x8lSEPQ) |
| 11 | Human approval without a terminal (15 real runs: approve 5 of 5 done, refuse 0 of 5, silence 0 of 5) | Write the request down, ask the owner, wait; time up means no; the answer is tied to one request, one owner and one call | [article](articles/ep11-approvals.md) | [ep11](ep11/) | [YouTube](https://youtu.be/2NXTV025O0g) |
| 12 | Deploy: which walls survive the move into a container (4 findings; 10 real runs: 5 of 5 done, 5 of 5 resumed after a kill) | Three containers, two networks; test each wall again as the engine's own user; one Linux user per person | [article](articles/ep12-deploy.md) | [ep12](ep12/) | [YouTube](https://youtu.be/g0nWG0HzOxQ) |
| 13 | Data: what is stored, for how long, who can read it (5 findings; 5 real runs; one-page checklist: 11 of 15 done, 4 partly) | Inventory the six stores, sweep by retention, redact by shape, keep the audit chain with a base checkpoint, erase one person | [article](articles/ep13-data.md) | [ep13](ep13/) | [YouTube](https://youtu.be/T3jYBhxnJqk) |

The series ends with a one-page list of what to check before you let people use an agent service: [`CHECKLIST.md`](CHECKLIST.md).

## Design documents (v1.2)

| Document | What it holds |
| --- | --- |
| [PRD](docs/PRD.md) | The product: problem, users, the 8 requirements with acceptance tests, product screens, success metrics, release plan |
| [TRD](docs/TRD.md) | The build: processes and ports, the request flow, API, SQLite schema, audit format, security design, policy engine, budgets, reliability, tests |
| [Prototype](prototype/) | Five clickable screens: developer session, phone approvals, admin dashboard, admin console, audit log. **[Try it live](https://haiyang8625coder.github.io/build-an-enterprise-class-agent/prototype/)** |

![Product architecture: the engine runs sandboxed; the key, budget and log stay outside](docs/images/prd-architecture.png)

## How it will work

- **Same method as series 1.** Plain Python, no framework. Keys only in environment variables. One folder and one commit per episode. Every run on screen is real, including the ones that show nothing.
- **Claude Code facts come from its official documentation**, never from its source code. Where the docs are silent, the article says "our version does it this way".
- **Teaching versions, not products.** We build small versions of managed settings, sandboxing, audit logs and so on, and say where they stop. This is not legal advice, a compliance certification, or something to sell as is.

## The plan (5 parts, 13 episodes)

### A · Who and what is allowed
1. **Many users, one agent service.** Know who is asking: a user id on every request, a working folder and a session store for each user.
2. **Policy nobody can switch off.** Central settings that load before user and project settings; rules checked deny, then ask, then allow; enforced by the program, not by the prompt.
3. **Rules the model cannot argue with.** Test the policy against an agent that is told to break it (prompt injection in a file or a tool description, a command that reaches outside its folder).

### B · Isolation
4. **A sandbox for commands.** Limit what a command can touch, not only whether it runs: writes only in the working folder, network only to an allow-list.
5. **Secrets the agent never sees.** Keep keys outside the boundary, with a small proxy that adds them on the way out.
6. **Many tenants in one process.** One customer cannot read another's memory or files, and a test that tries to cross.

### C · See it and pay for it
7. **An audit log.** Answer "who did what, and was it allowed" afterwards: one structured event per prompt, tool call and permission decision, with content off by default.
8. **Cost control.** A ceiling per user and per day, with a clear stop, and a measurement of how far a run overshoots it.
9. **Evals as a gate.** The series 1 test harness runs on every change, and nothing ships when it fails.

### D · Reliability
10. **When things fail.** Timeouts, retries with back-off, and a saved session so a run resumes after a crash.
11. **A person in the loop, without a terminal.** Approvals sent to a chat or a web page, with a timeout that denies.

### E · Ship it
12. **Deploy it.** One container, one egress proxy, a pinned model version, an optional gateway.
13. **Data and the checklist.** What is stored, for how long, and who can read it; a one-page checklist; what Claude Code has that ours does not.

The plan is based on the enterprise pages of the Claude Code documentation (settings and managed settings, permissions, monitoring, costs, data usage, sandboxing, hosting and secure deployment, LLM gateways). The pages not yet read (admin setup, server-managed settings, network configuration, zero data retention, HIPAA setup, and the Claude apps gateway pages) are read before the episodes that depend on them.

## What this is not promised to be

- Compliance certification, legal advice, or a finished product.
- Anything the docs did not say.
- The exact list of episodes. It may change after the first real tests (series 1 changed twice).

## Follow along

Star or watch this repo for updates. Tell us what you want first by opening an issue.

## License

MIT, see [LICENSE](LICENSE).
