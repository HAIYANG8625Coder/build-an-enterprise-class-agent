"""Where a tenant's things live. This is the only code that builds these paths, so there is one place to read when
someone asks "can this name reach another tenant's folder?".

    tenants/<tenant>/<name>/            one user's folder: the whole of what that user's engine may touch
        <project>/                      projects
        tmp/                            temp files of that user's engine and commands (never a shared /tmp)
        .sessions/                      saved conversations
        .agent/                         that user's settings, memory"""
import os

import auth


def user_id(tenant, name):
    """The id used everywhere a person is named: name@tenant. A bare name is never enough (lin@acme, lin@beta)."""
    return "%s@%s" % (auth.check_name(name), auth.check_name(tenant))


def user_dir(home, tenant, name):
    """The folder of one user. Both names are checked here, so no caller can pass '..' or a slash."""
    return os.path.join(home, "tenants", auth.check_name(tenant), auth.check_name(name))


def layout(folder):
    """The folders inside a user's folder, by what they hold."""
    return {"tmp": os.path.join(folder, "tmp"), "sessions": os.path.join(folder, ".sessions"),
            "agent": os.path.join(folder, ".agent"), "memory": os.path.join(folder, ".agent", "memory")}


def owner_of(folder):
    """(tenant, name) of a user's folder, read from its path: .../tenants/<tenant>/<name>."""
    parts = os.path.normpath(folder).split(os.sep)
    return parts[-2], parts[-1]
