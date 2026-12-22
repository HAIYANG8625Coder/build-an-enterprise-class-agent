"""Checks the audit log of a service home. Run: python3 verify_audit.py <AGENTD_HOME> [tenant]   (exit 1 if broken)"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "service"))
from audit import Book  # noqa: E402

if len(sys.argv) not in (2, 3):
    sys.exit(__doc__)
book = Book(sys.argv[1])
tenants = sys.argv[2:] or sorted(set(os.listdir(book.logs)) | set(os.listdir(book.anchors)))
bad = 0
for tenant in (t for t in tenants if not t.endswith(".new")):
    r = book.verify(tenant)
    bad += not r["ok"]
    print("%-12s %s" % (tenant, "ok: %d lines, the chain ends at the anchor" % r["checked"] if r["ok"]
                        else "BROKEN at line %s: %s" % (r["broken_at"], r["why"])))
sys.exit(1 if bad else 0)
