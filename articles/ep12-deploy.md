# Episode 12 · Deploy: which walls survive the move into a container

*Series 2, Part E: running it for real. Video (中文): [YouTube](https://youtu.be/g0nWG0HzOxQ). Code: [`ep12/`](../ep12/).*

**Series:** [← README](../README.md) · [← Ep 11: Human approval without a terminal](ep11-approvals.md)

**Key idea:** Moving a service into containers does not carry its walls across by itself. The ones built on the Mac with Seatbelt (a file sandbox, a key the engine never sees, one company walled from another) each had to be tested again from the inside, as the engine's own user. Four of them broke or were missing. The fixes are a front door, two Linux users, the key in the service's environment, and one Linux user per person.

Episodes 1 to 11 ran on one Mac, and the walls of episodes 4 to 6 were built with Seatbelt, a macOS tool. A real deployment runs on Linux, usually in containers. This episode puts the whole system into three containers and then does one thing: try each wall again from inside.

This article is the whole of episode 12 in writing. Claims about Claude Code and the Agent SDK come from the official pages linked inline. Everything about our own system comes from code and runs in this repository.

**What you will be able to do afterwards**

- Draw the three containers and two networks, and say what each one is for.
- Say why an internal network needs a separate front door.
- Say why "the service and the engine run as the same user" breaks three walls at once.
- Say why a key file with mode 0600 may still be readable, and where the key goes instead.
- Name what was not tested: a real Linux server, a stronger kernel boundary, and the data an allowed domain can carry out.

**Before you start:** [episode 11](ep11-approvals.md), and for the walls [episode 4](ep04-sandbox.md), [5](ep05-keyproxy.md) and [6](ep06-tenants.md). Docker (Colima on a Mac is fine), Python 3.9 or later. Real-model runs read a key from a `.env` file that is not in git.

---

## 1. The problem

On the Mac, the engine and every command it ran were wrapped by Seatbelt: a profile said which files they could read and write. Inside a Docker container there is no Seatbelt. The container is the new boundary, and a boundary around everything is not the same as three walls inside it. The Docker image carries the code, not the protections.

So the question for this episode is concrete. For each earlier wall: does it still stand, and how do we find out? Reading the compose file does not answer it. Running a command as the engine, inside the container, does.

## 2. The words

| Word | What it means here |
| --- | --- |
| **Container** | A process with its own file system view and limits, sharing the host's kernel |
| **Image** | The files a container starts from. One image holds all three programs |
| **Compose** | One file (`compose.yaml`) that describes all the containers, networks and volumes |
| **Internal network** | A Docker network with no route out. Containers on it can talk only to each other |
| **Egress proxy** | The one program with a way out. It lets a connection through only to hosts on a list |
| **Capability** | One slice of root's power, such as changing a file's owner. A container can drop all of them |
| **Colima** | A Linux virtual machine on a Mac that runs Docker. It is Linux, but not a Linux server |

## 3. What the official docs say

Read on 21 December 2026, on the Agent SDK [secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment) and [hosting](https://code.claude.com/docs/en/agent-sdk/hosting) pages.

- A hardened container uses flags such as a read-only root file system, all capabilities dropped, no new privileges, and a non-root user.
- The page's idea of the key is that the agent never sees the real credential: a proxy outside the boundary adds it to the outgoing request, and the same proxy can hold a list of allowed domains and keep a log.
- The page is open about the limits. Inside the proxy's allow-list the agent can still send data to any allowed domain. The proxy does not inspect encrypted traffic. Containers share the host kernel, and for more isolation the page names gVisor or a virtual machine.
- For sizing, the hosting page gives about 1 GiB of memory and one CPU for each agent as a starting point, and says to do authentication at a gateway, not inside the agent.

Our design follows the same shape. Differences are in section 8.

## 4. The system

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep12-stack-dark.svg">
  <img alt="The Mac connects to 127.0.0.1:8700, which is the gate container. The gate passes bytes to agentd on the inner network, which has no route out. agentd holds the service, key proxy and engine, runs as root with five capabilities, and starts the engine and every command as a Linux user per person with no capabilities. agentd talks to the egress container, also on the inner network and on the outer network, which allows only api.deepseek.com port 443. Data lives on a volume." src="../docs/img/ep12-stack.svg">
</picture>

**One image, three programs** ([`Dockerfile`](../ep12/Dockerfile)). Python 3.12 slim, with the Anthropic SDK pinned to one version. The compose file chooses which program each container runs.

**`agentd`** ([`compose.yaml`](../ep12/compose.yaml)). The service, the key proxy and the engine. It is only on the `inner` network, which has no route out. Its root file system is read-only, it drops all capabilities, then adds back five, `SETUID`, `SETGID`, `CHOWN`, `FOWNER` and `DAC_OVERRIDE`, so that it can start the engine as another user and look after that user's folder. It has a memory limit, a process limit and a health check.

**`egress`** ([`egress/proxy.py`](../ep12/egress/proxy.py)). The only program with a way out, written with the standard library only, 82 lines. It accepts `CONNECT host:port` and allows exactly `api.deepseek.com:443`. Any other host gets 403. It does not look inside the encrypted stream.

**`gate`** ([`egress/gate.py`](../ep12/egress/gate.py)). The front door. It passes bytes from the Mac's `127.0.0.1:8700` to the service and does nothing else. The login check is still in the service, so a request with no token gets 401 through the gate as before.

**Users.** The service runs as root with those five capabilities. It starts the engine, every command and every tool server as the Linux user that owns the person's folder (`tenants/<company>/<person>`), with no capabilities and a `umask` of 077. [`service/provision.py`](../ep12/service/provision.py) gives each person the next free user id above 20000 on first setup, makes their folder mode 0700, and prints each token once. The service refuses to start a person's engine if their folder is owned by root or by a user at or below the base.

**The key.** The service reads `MODEL_KEY` from its own environment, which comes from a `.env` file that is not in git. Compose refuses to start without it.

## 5. Four findings

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep12-findings-dark.svg">
  <img alt="Four rows: 1, no way out and no port: an internal network cannot publish port 8700, so add a front door. 2, one user for everything: the engine read the service's environment, database, audit folder and key file, 4 of 4, so run the engine as another user. 3, key file readable by all: Colima ignores file modes on mounted files, so take the key from the environment. 4, tenant isolation went back: a command of company acme read the project of company zed and wrote a file into it, so use one Linux user per person." src="../docs/img/ep12-findings.svg">
</picture>

The order below is the order I met them.

**1. A network with no way out cannot publish a port.** My first plan was to put the service only on the `inner` network and publish port 8700 from it. I tested it before building on it: Docker does not publish a port from an internal network, so the Mac could not reach the service. The fix is the `gate` container, on both networks, that publishes the port and passes bytes to the service. The service stays off the outer network.

**2. The service and the engine were the same user.** In the first version everything in the container ran as one user. I wrote a command that the engine could run, and ran it as the engine: it read the service's environment (the key), the database, the audit folder and the key file. **4 reads out of 4 worked.** The read-only root file system, the dropped capabilities and the missing internet all held, but they had nothing to do with it: with one user, the engine can read whatever the service can. The fix was to run the service as root and start the engine and every command as another user. After that the same reads fail with `Permission denied`, `/proc/1/environ` included, and the engine has no capabilities.

**3. A key file with mode 0600 was readable by everybody.** I put the key in a file the service read, mode 0600, mounted into the container. On Colima, the mounted file is shared from the Mac through a virtual file system that ignores the mode: a command as any user could read it. I tried compose's own secrets next, but they cannot be used with a read-only root file system in this setup. So the key is now an environment variable of the service. The engine's own environment is built from nothing and holds a one-message token instead; a test calls the same function the service uses to start the engine and checks that the key is not in what the engine gets. On a real Linux host a mode 0600 file would work, and the code still supports a key file; I did not test that here.

**4. Tenant isolation went backwards.** Episode 6 walled company from company, partly with Seatbelt scopes. In the container, my second design used one Linux user per company. A test then ran a command as company `acme` and tried to read company `zed`'s project: Permission denied, good. But a colleague in the same company could still read it, and an earlier try with a shared user had let `acme` read and write `zed`'s project, including a new file. That is episode 6's promise, silently gone. The design that held is one Linux user per person: the user id is the owner of the person's folder, allocated at first setup. A command that tries another person's folder, in the same company or another, gets `Permission denied` for reading and writing.

Two smaller bugs came from the same change. The conversation folder was created by the service as 0700, so the engine could not write to it and the service returned 502; it is now created by the service and handed to the person's user. And the first judge of the real-model task ran as the wrong user and reported five false failures; it now reads the owner of the folder.

## 6. How it is tested

**26 tests** in [`ep12/tests/test_deploy.py`](../ep12/tests/test_deploy.py), in three groups: 4 for the user switch, 7 for the configuration, and 15 against a running stack. The last group starts its own stack (a dummy key, a free port) and removes it afterwards. They run the commands as the engine's user, from the inside. Among them:

- The root file system is read-only and the engine has no capabilities.
- The engine cannot read the service's environment, database, audit folder or key.
- No route to the internet; an allowed host reaches the proxy and any other gets 403.
- One person cannot read or write another's folder, in the same company or another, and a folder owned by root is refused.
- A request with no token gets 401 through the gate.
- The engine's environment holds a session token and not the key.
- After the container is killed, the service comes back and the gate waits for the health check.

**Switch-offs.** As in earlier episodes, each protection was turned off one at a time and the tests had to fail each time: a writable root, capabilities left on, the engine run as the service, a shared user for the company, a readable folder mode, the key given to a command, no internal network, an open allow-list, and others, 13 in all. The first run caught 12 of 13: "a command is given the service's key" was not caught, because my test checked the command's environment and the leak was in the engine's. I added the test above, which calls the function that builds the engine's environment, and then **13 of 13 were caught**.

## 7. Real model runs

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep12-results-dark.svg">
  <img alt="Two rows. 5 fresh trials: 5 of 5 done, 4.4 to 6.0 seconds, 10 to 16 calls, median 5.2 seconds. Container killed 2.5 seconds in: 5 of 5 done, the container came back 5 of 5, the session was interrupted each time, median resume 5.9 seconds. A note says cost per run was not measured and that Colima is a virtual machine, not a real Linux server." src="../docs/img/ep12-results.svg">
</picture>

**Setup.** DeepSeek flash through the whole stack, started with `docker compose` on Colima, over HTTP. The task is the tax-rate one from earlier episodes (change 7% to 8%, update the tests, run them). Success is judged inside the container, by the person's own Linux user: the rate is 0.08 and the tests pass. Numbers come from [`ep12/demo/deployfacts.json`](../ep12/demo/deployfacts.json) and [`restartfacts.json`](../ep12/demo/restartfacts.json).

- **Five fresh trials:** 5 of 5 done, 4.4 to 6.0 seconds each (median 5.2), 10 to 16 model calls.
- **Five trials with the container killed 2.5 seconds into the task:** the container was started again and came back 5 of 5. The session was found `interrupted` each time, `POST /resume` worked, and the task finished 5 of 5 (median resume 5.9 seconds). The audit chain from episode 7 verified afterwards.

**What this does not show.** The cost of a run was not measured. Five trials per row, one model, one task. Colima is a Linux virtual machine on a Mac, not a Linux server.

## 8. Compared with the docs

- Same: a read-only root, all capabilities dropped, no new privileges, a process and memory limit, and a non-root user for the children.
- Same: the key stays outside the agent's reach, and a proxy holds a domain allow-list.
- Different: our key proxy lives inside the service container, and the service container has no route out; only a small, separate `egress` program does. The docs put the proxy outside the boundary.
- Different: one Linux user per person is our own addition, because the container alone does not separate people from each other.
- Same limit, stated openly: an allowed domain can still carry data out, and the proxy does not inspect encrypted traffic. The docs say so as well.

## 9. Pitfalls

1. **A wall that tests as "on" in the config can be off in practice.** Finding 2 had a read-only file system, no capabilities and no internet. None of it stopped four reads.
2. **A platform detail can undo a mode.** Finding 3: a 0600 file on a mounted host path was open to every user on Colima. Test on the platform you ship to.
3. **A test that checks the wrong place.** The one switch-off that slipped through checked the command's environment, not the engine's.
4. **A restart race.** A test called the service right after a kill and got a dropped connection, because the front door was up before the service. The service now has a health check and the gate waits for it.

## 10. Still open

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep12-open-dark.svg">
  <img alt="Four open items: not tested on a real Linux server; containers share the host kernel, with no gVisor and no seccomp profile of our own; an allowed domain is still a way out; one machine, plain HTTP, local only." src="../docs/img/ep12-open.svg">
</picture>

- **Not tested on a real Linux server.** Colima only. I changed the CI job to run this episode's checks on Linux; I have not yet seen it pass there.
- **Shared kernel.** No gVisor, no seccomp profile of our own. A kernel bug in a container is a bug for all of them.
- **An allowed domain is a way out.** If the model's API host is allowed, data can go to it. The proxy sees host names, not content.
- **One machine, no TLS, no high availability,** and the service port is on the local machine only. A command inside the container can still reach the service port; it gets 401 without a token.

## 11. Run it

```bash
echo "MODEL_KEY=<your key>" > ep12/.env       # not in git
python3 ep12/tests/test_deploy.py             # needs Docker; starts its own stack and removes it
python3 ep12/tests/mutations.py "Docker deploy"
./ep12/check.sh                               # episodes 1 to 12; the Mac-only parts run with Seatbelt
```

Real runs (`python3 deploydemos.py run 5` and `python3 restartdemos.py run 5` in `ep12/`) need the stack up and a real key; read the scripts first.

## 12. Recap

1. A container is a new boundary, not a copy of the old walls. Test each wall again from inside, as the engine.
2. Three containers, two networks: the service on an internal network, one egress proxy with a domain list, one front door.
3. One user for service and engine broke three walls at once: 4 of 4 reads worked. The service now starts the engine as another user.
4. A key file mode can be ignored by the platform. The key goes in the service's environment.
5. One Linux user per person brought episode 6's promise back after it had silently gone.
6. 26 tests, and 13 of 13 switch-offs caught after one test fix. Real runs: 5 of 5 done, and 5 of 5 resumed after a kill.
7. Not tested: a real Linux server, a stronger kernel boundary, and what an allowed domain can carry out.

**Try it:** run `python3 ep12/tests/test_deploy.py` and read the test that tries to read another person's folder as the engine.

## References

- Agent SDK secure deployment: https://code.claude.com/docs/en/agent-sdk/secure-deployment
- Agent SDK hosting: https://code.claude.com/docs/en/agent-sdk/hosting
- Code and results: [`ep12/compose.yaml`](../ep12/compose.yaml), [`ep12/egress/`](../ep12/egress/), [`ep12/tests/test_deploy.py`](../ep12/tests/test_deploy.py), [`ep12/demo/`](../ep12/demo/)

*Docs pages read in December 2026. They change, so check the page before relying on a quote.*
