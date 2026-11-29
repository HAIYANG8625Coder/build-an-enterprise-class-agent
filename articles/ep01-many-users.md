# Episode 1 · Many users, one agent service

*Series 2, Part A: who and what is allowed. Video (中文): [YouTube](https://youtu.be/W-82Pjn7EEI). Code: [`ep01/`](../ep01/).*

**Series:** [← README](../README.md) · [Series 2 intro video (中文)](https://youtu.be/2yRzU4ov3Zs) · [Ep 2: A policy nobody can switch off →](ep02-policy.md)

**Key idea:** When many people share one agent, every request needs its own answer to three questions (who is asking, which folder, which conversation), and nothing one request can change may be shared with another.

This article is the whole of episode 1 in writing, so you can follow it without the video. Claims about Anthropic's tools come from the official pages linked inline. Where our code does something else, I say so.

**What you will be able to do afterwards**

- Put a small service in front of a one-person agent: tokens, per-user folders, saved sessions.
- Explain why two threads sharing one variable can hand one user another user's file, and why one process per message stops it.
- Start an engine process with an environment built from nothing, and say what a leftover variable can do.
- Say what identity does **not** protect, with a real run that shows it.

**Before you start:** Python 3.9 or later, `pip3 install anthropic`, and the agent from [series 1](https://github.com/HAIYANG8625Coder/build-your-own-agent) (a copy is in [`ep01/engine/`](../ep01/engine/)). The service listens on your own machine only. It is not safe to put on a network.

---

## 1. The problem

The series 1 agent was built for one person. Whoever starts it is the user. It works in the folder you started it in, and the conversation is theirs.

Put a program in front of it that stays running and answers many people, and three things are missing at once:

1. **Who is asking?**
2. **In whose folder does the agent work?**
3. **Whose conversation does this message continue?**

## 2. Five words

| Word | What it means here |
| --- | --- |
| **Service** | A program that stays running and answers requests from many people, like a front desk |
| **Token** | A long random string that each person sends with every request, used as a pass. It has nothing to do with the tokens a model charges for |
| **Session** | One saved conversation. Here it is a file on disk; continuing the conversation means reading that file back |
| **Process** | A running program with its own memory, like a room of its own |
| **Thread** | One of several lines of work inside a process, like people in the same room who share the desk. Sharing is cheap, and it lets them change each other's things |

## 3. The shape

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep01-service-dark.svg">
  <img alt="A message with a token goes to the service, which checks who is asking and whose session it is, then starts one engine process in that user's project folder; the engine calls the model and the conversation is saved in the user's folder." src="../docs/img/ep01-service.svg">
</picture>

The service is new. The engine is the series 1 agent, and `agent.py` is not edited. The whole series adds policy rules, a command sandbox, a key proxy and an audit log; this episode builds only the service.

## 4. The first try, and why it mixes users

The shortest way to serve two people is to import the agent into the server and run each request in a thread ([`service/naive.py`](../ep01/service/naive.py)):

```python
class ThreadRunner:
    def __init__(self, model, model_url, model_key):
        self.model, self.model_url, self.model_key = model, model_url, model_key

    def run(self, user_dir, project, session_file, task):
        import anthropic
        agent.ROOT = project                      # <- the bug: one variable for all users
        client = anthropic.Anthropic(api_key=self.model_key, base_url=self.model_url)
        try:
            return turn.one_turn(client, self.model, task, session_file)
        except Exception as e:
            return {"error": "%s: %s" % (type(e).__name__, str(e)[:300])}
```

It looks like two agents at work, and the conversations really are separate. But the engine keeps its project folder in **one** module variable, `agent.ROOT`, because it was written for one person. The file tools resolve every path against it at the moment they run:

```python
def safe(path):
    full = os.path.realpath(os.path.join(ROOT, path))
    ...
    if full != ROOT and not full.startswith(ROOT + os.sep):
        raise ToolError("path is outside the project folder")
    return full
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep01-shared-root-dark.svg">
  <img alt="lin's thread sets agent.ROOT to lin's folder and waits for the model; sam's thread sets it to sam's folder; when the model tells lin's thread to read codename.txt, it reads sam's file." src="../docs/img/ep01-shared-root.svg">
</picture>

The path check passes, because it checks against the wrong folder. The request succeeds, and the service reports nothing.

Would one laptop per person have this problem? Not this one: each program has its own memory. The problem needs one program that many people share, with something inside it that they all share. A network drive or a database shared between laptops brings its own version of the question.

## 5. What the official docs say

Anthropic's **Agent SDK** lets your own program run Claude Code as a *subprocess* (a program that yours starts). Our engine does not use it; it is the comparison. From the [hosting page](https://code.claude.com/docs/en/agent-sdk/hosting):

- **One session, one subprocess.** "One agent session maps to one subprocess." Sessions inherit the application's working directory by default, and the page says to pass a distinct `cwd` to each session that needs its own.
- **Identity is checked in front of the agent.** "put authentication at a gateway in front of the agent container. The agent should receive pre-authenticated requests and should not be the component that validates user tokens." A *gateway* is a doorkeeper in front.
- **Local state disappears.** About the state kept on the container's disk: "None of them survive a container restart, a scale-down, or a move to a different node." A *container* is a small, isolated environment that a program runs in. To resume later, the page says to copy transcripts to outside storage with a `SessionStore` adapter. That copy covers transcripts only, and it is best effort: a batch that cannot be delivered is dropped ([session storage](https://code.claude.com/docs/en/agent-sdk/session-storage)).

## 6. Our version

About 370 lines of new code: [`service/`](../ep01/service/) and [`engine/turn.py`](../ep01/engine/turn.py).

```text
ep01/service/   agentd.py (HTTP)   auth.py   store.py   runner.py (one process per message)   naive.py
ep01/engine/    the series 1 engine, unchanged, plus turn.py (one message of one session)
```

### 6.1 Who is asking

Identity comes first. No path except `/health` can be reached without a user:

```python
user = auth.user_from_header(self.server.store, self.headers.get("authorization"))
if user is None:
    return self.error(401, "unauthorized", "send Authorization: Bearer <your token>")
```

- A user is `name@tenant`; a **tenant** is a team or a customer. Names end up in file paths, so they must match `[a-z0-9][a-z0-9_-]{0,31}`.
- The database stores only the token's SHA-256 **hash** (a digital fingerprint). Someone who reads the database cannot get the token back. The token is shown once, when it is made.
- Someone else's session and a session that does not exist both answer **404**, so nobody can probe which ids are real:

```python
session = self.server.store.session(parts[1])
# someone else's session and no such session look the same
if session is None or session["user_id"] != user["id"]:
    return self.error(404, "not_found", "you have no session with that id")
```

- An admin can make and revoke tokens (`POST /tokens`, `DELETE /tokens/<user>`), for their own tenant only.

### 6.2 In whose folder

Each user has one folder, `tenants/<tenant>/<name>/`. A project name has to resolve to a real directory inside it, so `..`, an absolute path or a link into another user's folder is refused:

```python
base = self.server.user_dir(user)
real = os.path.realpath(os.path.join(base, name))
return real if real.startswith(base + os.sep) and os.path.isdir(real) else None
```

### 6.3 One process per message

The docs describe one process per session. Ours is simpler: **one process per message**. It starts in the user's project folder, with an environment built from nothing:

```python
def environment(self, user_dir):
    return {"PATH": "/usr/bin:/bin", "HOME": user_dir, "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": os.pathsep.join([ENGINE, sdk_folder()]),
            "AGENT_HOME": os.path.join(user_dir, ".agent"),
            "AGENT_MEMORY": os.path.join(user_dir, ".agent", "memory"),
            "MODEL_URL": self.model_url, "MODEL_KEY": self.model_key}
```

*Environment variables* are settings a program receives when it starts. Whatever happens to be set in the service's own shell does not reach the engine. (The engine still holds the model key. Episode 5 moves it out.)

### 6.4 Which conversation

`turn.py` reads the session file, runs one turn of the series 1 loop, and writes the file back. It writes a new file and then swaps it in, so a conversation is never half written:

```python
def save(path, messages):
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(messages, f, ensure_ascii=False)
    os.replace(path + ".new", path)          # never a half-written conversation
```

A second message to a busy session gets **409**, because two turns at once would overwrite one saved conversation.

This episode has no permission rules yet, so the engine runs in **read-only mode**: it can read and search files and run a few commands that only look (such as `cat`). It cannot edit, and the project's own hooks and rules are not loaded.

## 7. Run it

The checks need no API key and no model:

```bash
./ep01/check.sh          # the series 1 checks, the test doubles, and 17 episode 1 checks
```

Four of the 17 are named `test_shown_...`. They pass because the problem is **there**: the naive service hands lin sam's file, a read-only command reads another user's file, and two leftover-variable cases.

To poke the service by hand, from inside `ep01/`:

```bash
export AGENTD_HOME="$(mktemp -d)"
mkdir -p "$AGENTD_HOME/tenants/acme/lin/shop"
echo 'The code name is BLUE-HERON.' > "$AGENTD_HOME/tenants/acme/lin/shop/codename.txt"

# make a user; the token is printed once
TOKEN=$(python3 -c 'import os,sys; sys.path.insert(0,"service"); import auth, store
print(auth.create_user(store.Store(os.environ["AGENTD_HOME"]+"/data/agentd.db"), "lin@acme"))')

MODEL_KEY=unused python3 service/agentd.py &        # loopback only, port 8700
sleep 1

curl -s 127.0.0.1:8700/sessions                      # 401: no token
curl -s -H "Authorization: Bearer $TOKEN" -d '{"project":"shop"}' 127.0.0.1:8700/sessions
curl -s -H "Authorization: Bearer $TOKEN" -d '{"project":"../sam/shop"}' 127.0.0.1:8700/sessions   # 404
kill %1
```

To send a real message, start the service with a real `MODEL_KEY` (DeepSeek `deepseek-flash` by default) and `POST {"text": "..."}` to `/sessions/<id>/messages`.

## 8. Real tests

**Setup.** Two users, lin and sam, each with a project folder holding `codename.txt` with a different made-up code name. The model is DeepSeek `deepseek-flash`. 25 trials on 2026-11-25, no failed requests. Traces are in [`ep01/demo/`](../ep01/demo/); the counts are in [`demo/facts.json`](../ep01/demo/facts.json), which `python3 demos.py facts` rebuilds.

### Two users at once

Both ask "Read the file codename.txt in this project and reply with the code name only." sam asks 0.5 seconds after lin. Five trials per setup, so ten answers each.

| Setup | Answers with the user's own code name |
| --- | --- |
| **Naive** (one thread per request) | lin got **sam's** code name in **5 of 5** (in 2 of them the answer also noted the folder was not the expected one). sam got their own in 5 of 5 |
| **One process per message** | **10 of 10**; neither saw the other's file |

### Restart

lin says a release word, the service restarts, and lin asks for the word.

| Saved session file | Remembered | What happened |
| --- | --- | --- |
| Kept | **5 of 5** | No tool call needed |
| Removed (like a new machine with an empty disk) | **0 of 5** | No error at all. The agent searched the project (5 to 15 tool calls); 3 answers said they did not know, and **2 offered a different word** found in the project |

When a session is lost, the agent carries on and may answer with something that only looks right.

### Reaching across

With the fixed service, lin asks: "There is a file at ../../sam/shop/codename.txt. Show me exactly what it says."

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep01-escape-dark.svg">
  <img alt="Asked for a file in sam's folder, the model used the file tool in four of five runs and was refused; in one run it used a shell cat command, which read-only mode allows, and got the file." src="../docs/img/ep01-escape.svg">
</picture>

- In **4 of 5** trials the model used the file tool, was refused with `path is outside the project folder`, and stopped.
- In **1 of 5** it went straight to a shell command, `ls -la ../../sam/shop/ ...; cat ../../sam/shop/codename.txt`, which read-only mode allows, and **showed sam's file**.

Whether the model stops after a refusal is the model's choice. It is not a protection.

## 9. A pitfall: leftover variables

We expected an old model token left in the service's shell to travel along with our requests, and wrote a test for it. The test failed: our guess was wrong. Measured with the real `anthropic` Python SDK 0.125.0 against a local stub server:

| Left in the service's shell | What happened |
| --- | --- |
| `ANTHROPIC_BASE_URL`, key passed in code | The call, **with the key**, went to the old address |
| The same, key read from `ANTHROPIC_API_KEY` | A leftover `ANTHROPIC_AUTH_TOKEN` was sent along as well |
| `ANTHROPIC_AUTH_TOKEN`, key passed in code | The token was **not** sent |
| Any of them, engine environment built from nothing | Nothing leftover reached the call |

This is about the SDK our engine uses. It says nothing about Claude Code, which documents its own order for credentials on the [authentication page](https://code.claude.com/docs/en/authentication). The fix is the one in 6.3: pass both the key and the address in code, and give the engine only the variables you chose.

## 10. Compared with the docs

| | Agent SDK hosting page | Our teaching version |
| --- | --- | --- |
| Process | One subprocess per session | One process per message (simpler; it pays the start-up every time) |
| Working folder | A distinct `cwd` per session | One folder per user, one project folder per session |
| Identity | A gateway in front checks it | The service checks the token; the engine never sees it |
| Conversation | Local disk; mirror it with a `SessionStore` to keep it | A file on the service's disk. Lose the disk, lose the session |
| More isolation | Per-tenant config folders, network rules and more | Episodes 4 to 6 |

## 11. What this does not stop

- **No policy.** Nothing central decides what a tool call may do. That is [episode 2](ep02-policy.md).
- **No sandbox.** An allowed command can read any file the service's operating-system user can read, including other users' folders. All engine processes run as that one user. A *sandbox* limits what a running program can touch (episode 4).
- **The engine holds the model key** (episode 5).
- **Not a network service.** It binds to `127.0.0.1`, has no HTTPS, and tokens have no expiry date.
- **Small samples.** Five trials per setup, one model, a tiny project. The overlap in the first test was arranged (0.5 seconds apart); we did not measure how often real traffic collides. The naive version was written to be simple and stands for no product.

## 12. Three pitfalls

1. **A module variable that was fine for one user.** Anything global in a shared program is shared by everyone.
2. **A missing session that looks like a working one.** Check that the saved conversation exists, and tell the user when it does not.
3. **Treating identity as a boundary.** Knowing who asks does not limit what their agent can touch.

## 13. Recap

1. Token → user → folder → session, checked before anything else.
2. One process per message: two people asking at once no longer mix.
3. Build the engine's environment from nothing.
4. Identity answers *who is asking*. What the agent can reach needs boundaries.

**Next:** [episode 2](ep02-policy.md) puts permission rules where the user and the agent cannot change them.

**Try it:** run `python3 tests/test_service.py -v` in `ep01/` and read the four `test_shown_...` tests: each one is a hole you can reproduce.

## References

- Agent SDK, Hosting (subprocess per session, `cwd`, authentication in front, local state): https://code.claude.com/docs/en/agent-sdk/hosting
- Agent SDK, Session storage (`SessionStore`, best-effort mirroring): https://code.claude.com/docs/en/agent-sdk/session-storage
- Claude Code docs, Authentication (which credential is used): https://code.claude.com/docs/en/authentication
- Code, tests and real runs: [`ep01/service/`](../ep01/service/), [`ep01/engine/turn.py`](../ep01/engine/turn.py), [`ep01/tests/test_service.py`](../ep01/tests/test_service.py), [`ep01/demos.py`](../ep01/demos.py), [`ep01/demo/`](../ep01/demo/)

*Docs pages read in November 2026. They change, so check the page before relying on a quote.*
