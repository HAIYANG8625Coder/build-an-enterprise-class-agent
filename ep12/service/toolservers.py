"""The company's tool servers (MCP). The service starts them, not the engine, and only the ones the policy names.

A tool's name and description are text that goes into the model's prompt, written by whoever wrote the server. So an
admin reads the list once and pins its fingerprint in the policy. If one character of the list changes, the server's
tools are not offered.

    python3 service/toolservers.py <program> <argument> ...      print the tools and the fingerprint to pin"""
import hashlib
import json
import os
import re
import sys

from mcp_client import McpClient, McpError


def fingerprint(tools):
    """Of everything the server says about its tools: names, descriptions, input shapes, annotations."""
    text = json.dumps(sorted(tools, key=lambda t: str(t.get("name"))), sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def engine_name(server, tool):
    """The name the model sees. The series 1 engine builds it the same way."""
    return re.sub(r"[^A-Za-z0-9_]", "_", "mcp__%s__%s" % (server, tool))[:64]


def environment(home):
    """A tool server gets no model key and nothing from the service's shell."""
    return {"PATH": os.pathsep.join([os.path.dirname(os.path.realpath(sys.executable)), "/usr/bin", "/bin"]),
            "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"}


class ToolServers:
    """The approved servers of one message. `refused` says why a server's tools are not offered."""

    def __init__(self, approved, home, wrap=None):
        """wrap(command) gives the words that really start the server, for example inside a sandbox (episode 6)."""
        self.clients, self.names, self.pins, self.refused = {}, {}, {}, {}
        for name, entry in sorted(approved.items()):
            try:
                command = wrap(entry["command"]) if wrap else entry["command"]
            except ValueError as e:
                self.refused[name] = str(e)[:200]
                continue
            client = McpClient(name, command, env=environment(home), user_dir=home)
            try:
                client.start()
                if fingerprint(client.tools) != entry["pin"]:
                    raise McpError("its tool list is not the one that was approved")
                mapped = {engine_name(name, t["name"]): (name, t["name"]) for t in client.tools}
                if len(mapped) != len(client.tools) or set(mapped) & set(self.names):
                    raise McpError("two of its tools would get the same name")
            except (McpError, OSError, KeyError, TypeError, ValueError, AttributeError) as e:
                self.refused[name] = str(e)[:200]
                client.close()
                continue
            self.clients[name], self.pins[name] = client, entry["pin"]
            self.names.update(mapped)

    def offered(self):
        """What the engine is told about."""
        return [{"name": name, "tools": client.tools} for name, client in self.clients.items()]

    def still_approved(self, tool, approved):
        """Is the tool from a running server that the newest policy still names with the same fingerprint?"""
        if tool not in self.names:
            return False
        server = self.names[tool][0]
        return approved.get(server, {}).get("pin") == self.pins[server]

    def call(self, tool, args):
        """(text, is_error)."""
        server, real = self.names[tool]
        try:
            return self.clients[server].call(real, args)
        except (McpError, OSError) as e:
            return "the tool server failed: %s" % str(e)[:200], True

    def close(self):
        for client in self.clients.values():
            client.close()


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    client = McpClient("check", sys.argv[1:], env=environment(os.getcwd()))
    try:
        client.start()
        for tool in client.tools:
            print("%s\n  %s\n  input: %s" % (tool["name"], tool.get("description", ""),
                                             json.dumps(tool.get("inputSchema", {}))))
        print("\nfingerprint: %s" % fingerprint(client.tools))
    finally:
        client.close()


if __name__ == "__main__":
    main()
