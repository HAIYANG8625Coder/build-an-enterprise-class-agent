"""Episode 12: the first run. Makes a tenant's first policy, its people and their sample project, once.

    docker compose run --rm agentd python3 service/provision.py acme root:admin lin:user

Prints each person's token once. It is not kept anywhere else (the database holds only its SHA-256).
Running it again for a person who exists gives them a NEW token (the old one stops working)."""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth                      # noqa: E402
from store import Store          # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAP_USD = float(os.environ.get("PROVISION_CAP_USD", "1"))


BASE = int(os.environ.get("AGENTD_RUN_AS") or 0)


def next_user(tenants):
    """A new person's own Linux user: the next free number above the base (episode 12). Without AGENTD_RUN_AS (the Mac,
    Seatbelt) nothing is changed."""
    if not BASE:
        return None
    used = [os.stat(os.path.join(tenants, t, name)).st_uid for t in os.listdir(tenants)
            for name in os.listdir(os.path.join(tenants, t))]
    return max([BASE] + used) + 1


def give(folder, uid):
    """The person's user owns everything in their folder, and nobody else may open it. The service gets in through the
    capability DAC_OVERRIDE, not through a group."""
    for where, folders, files in os.walk(folder):
        os.chown(where, uid, uid)
        os.chmod(where, 0o700)
        for name in files:
            os.chown(os.path.join(where, name), uid, uid)
            os.chmod(os.path.join(where, name), 0o600)


def main(argv):
    if len(argv) < 3:
        raise SystemExit("usage: provision.py <tenant> <name:role> [<name:role> ...]")
    tenant, home = auth.check_name(argv[1]), os.environ["AGENTD_HOME"]
    store = Store(os.path.join(home, "data", "agentd.db"))
    if store.policy(tenant) is None:
        with open(os.environ.get("PROVISION_POLICY") or os.path.join(HERE, "config", "policy.example.json"), encoding="utf-8") as f:
            store.publish_policy(tenant, 0, json.dumps(json.load(f)), "setup")
    tenants = os.path.join(home, "tenants")
    os.makedirs(os.path.join(tenants, tenant), exist_ok=True)
    os.chmod(os.path.join(tenants, tenant), 0o711)          # others may pass through but not list the names (episode 12)
    for item in argv[2:]:
        name, _, role = item.partition(":")
        role = role or "user"
        token = auth.create_user(store, "%s@%s" % (name, tenant), role)
        store.set_cap("%s@%s" % (name, tenant), int(CAP_USD * 1_000_000))
        project = os.path.join(home, "tenants", tenant, name, "shop")
        if not os.path.isdir(project):
            shutil.copytree(os.path.join(HERE, "engine", "project"), project,
                            ignore=shutil.ignore_patterns(".agent", "__pycache__"))
        folder = os.path.join(tenants, tenant, name)
        uid = os.stat(folder).st_uid if BASE and os.stat(folder).st_uid > BASE else next_user(tenants)
        if uid:
            give(folder, uid)
        print("%s@%s (%s) token: %s" % (name, tenant, role, token))


if __name__ == "__main__":
    main(sys.argv)
