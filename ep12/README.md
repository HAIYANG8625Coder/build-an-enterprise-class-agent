# ep12: deploy it

Episode 11's service in containers: three of them, two networks, one file (`compose.yaml`) that describes the whole system. The point of the episode is what the move **does to the walls** built on the Mac with Seatbelt (episodes 4 to 6): which ones come along with the image, which ones quietly disappear, and how we found out.

| what | where |
|---|---|
| one image for all three programs, base and SDK pinned | `Dockerfile` |
| the whole system: `agentd` (service, key proxy, engine), `egress`, `gate`; the networks, the limits, the config | `compose.yaml` |
| the only way out: an allow-list for `CONNECT host:port` (stdlib, 82 lines) | `egress/proxy.py` |
| the front door: passes bytes from the Mac's `127.0.0.1:8700` to the service (a network with no way out cannot publish a port) | `egress/gate.py` |
| the first run: a tenant's policy, its people, one Linux user each, tokens printed once | `service/provision.py` |
| engine, commands and tool servers start as the person's own Linux user (the owner of their folder) | `service/sandbox.py` (`run_as`, `make_folder`) |
| the key from `MODEL_KEY` (or `MODEL_KEY_FILE`), the bind address from `AGENTD_HOST` | `service/agentd.py` |
| 26 tests of the deployed stack (run as the engine's user, from the inside), 13 new switch-offs | `tests/test_deploy.py`, `tests/mutations.py` |

```bash
cp /dev/null .env && echo "MODEL_KEY=<your key>" > .env     # .env is not in git
docker compose up -d --build                                # the stack; the service answers on 127.0.0.1:8700
docker compose exec agentd python3 service/provision.py acme root:admin lin:user      # prints a token for each, once
python3 tests/test_deploy.py            # needs Docker; starts its own stack (dummy key, free port) and removes it
python3 deploydemos.py run 5            # real runs of the tax task through the stack (needs the stack and a real key)
python3 restartdemos.py run 5           # kill the container mid-task, start it, resume
python3 tests/mutations.py "Docker deploy"
```

## What changed from episode 11, in one line each

- **Network:** `inner` has no way out; the service is only on it. Its model calls go through `egress`, which allows `api.deepseek.com:443` and nothing else.
- **Users:** the service is root with five capabilities (`SETUID`, `SETGID`, `CHOWN`, `FOWNER`, `DAC_OVERRIDE`); every child (engine, command, tool server) starts as the Linux user that owns the person's folder, with no capabilities. Each person is a different user.
- **Key:** from the environment of the service (`.env`, not in git). Not in a file: on Colima a mounted host file is readable by every user whatever its mode.
- **Containers:** read-only root, `cap_drop: ALL`, `no-new-privileges`, process and memory limits, a healthcheck.

## Results (`demo/`)

DeepSeek flash, Colima on a Mac, the tax-rate task through `docker compose` over HTTP, judged inside the container by the files.

| run | result |
|---|---|
| 5 fresh trials | 5/5 done (rate 0.08, tests pass), 4.4 to 6.0 s, 10 to 16 calls |
| 5 trials, container killed 2.5 s into the task, started again, `POST /resume` | 5/5 done, session found `interrupted` each time |

## What this does not show

Colima is Linux inside a VM on the Mac. On a real Linux host file modes on mounted files are enforced, and the Docker network sits behind a real firewall; neither was tested. Containers share the host's kernel (no gVisor). The proxy decides by the name in `CONNECT`; it does not look inside TLS, and a host on the list is also a way to send data out. The front door speaks plain HTTP on loopback. One host, no high availability. The sandbox for single commands in Docker mode (episode 4) is not used in the stack: the Linux user is the wall there.
