"""Diagrams for the episode articles (English, light + dark) into docs/img/.
CHART_DRAW=<chart-draw scripts folder> python3 docs/article_diagrams.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("CHART_DRAW")
                or os.path.expanduser("~/Documents/claude_code_workplace/.claude/skills/chart-draw/scripts"))
from svgkit import Diagram  # noqa: E402

OUT = os.path.join(HERE, "img")
INK, GREY, ACCENT = "#1f1f1f", "#6b6b6b", "#d4600b"


def save(d, name):
    d.save(os.path.join(OUT, name + ".svg"))


# ---------------------------------------------------------------- episode 1
d = Diagram(1200, 640)
d.title(40, 50, "One request through the episode 1 service")
d.note(40, 80, "Orange: the path of a message. Grey dashed: what it reads and writes on disk.", 17)
d.box(40, 150, 190, 100, "lin", "message + token", kind="dark", title_size=24, sub_size=16)
d.panel(300, 110, 330, 300, "agentd.py (the service)")
d.box(325, 170, 280, 64, "Who is asking?", "unknown token: 401", kind="accent", title_size=19, sub_size=15)
d.box(325, 250, 280, 64, "Whose session?", "not yours: 404", kind="plain", title_size=19, sub_size=15)
d.box(325, 330, 280, 64, "Start one process", "for this message", kind="plain", title_size=19, sub_size=15)
d.arrow([(236, 200), (319, 200)], color="accent")
d.box(700, 150, 240, 200, "Engine process", "turn.py + the\nseries 1 agent loop\n\nfolder: lin/shop\nenvironment built\nfrom nothing", kind="main", title_size=21, sub_size=16)
d.arrow([(636, 296), (694, 296)], color="accent")
d.box(1000, 190, 160, 100, "Model", "API call", kind="plain", title_size=21, sub_size=16)
d.arrow([(946, 240), (994, 240)], color="accent", both=True)
d.box(300, 480, 330, 100, "data/agentd.db", "users, token hashes,\nwhich session is whose", kind="plain", title_size=19, sub_size=15)
d.arrow([(465, 416), (465, 474)], color="grey", dashed=True, both=True)
d.box(700, 480, 460, 100, "tenants/acme/lin/", "shop/  (the project)\n.sessions/s-….json  (the saved conversation)", kind="plain", title_size=19, sub_size=15)
d.arrow([(820, 356), (820, 474)], color="grey", dashed=True, both=True)
d.note(40, 620, "sam has a folder of their own, tenants/acme/sam/. The service never passes it to lin's engine.", 17)
save(d, "ep01-service")

d = Diagram(1200, 700)
d.title(40, 50, "The first try: two threads, one folder variable")
d.note(40, 80, "lin asks for their code name. sam asks 0.5 seconds later.", 17)
cols = [("lin's thread", 200, "plain"), ("agent.ROOT", 600, "accent"), ("sam's thread", 1000, "plain")]
for name, cx, kind in cols:
    d.box(cx - 130, 104, 260, 62, name, None, kind=kind, title_size=21)
    d.line(cx, 174, cx, 590, color="#c9c4ba", width=2, dash="3 7")
d.arrow([(208, 220), (590, 220)], color="accent")
d.text(400, 208, "1. set to lin/shop", 18, ACCENT, 700, "middle")
d.text(188, 270, "2. asks the model,\nthen waits", 18, GREY, 400, "end")
d.arrow([(992, 330), (610, 330)], color="accent")
d.text(800, 318, "3. set to sam/shop", 18, ACCENT, 700, "middle")
d.text(188, 400, "4. model replies:\nread codename.txt", 18, GREY, 400, "end")
d.arrow([(208, 480), (590, 480)], color="ink")
d.text(400, 468, "5. read ROOT/codename.txt", 18, INK, 700, "middle")
d.arrow([(590, 540), (208, 540)], color="accent", dashed=True)
d.text(400, 528, "6. sam's file comes back", 18, ACCENT, 700, "middle")
d.panel(40, 610, 1120, 64)
d.text(600, 650, "With one process per message, each process has its own ROOT, so no later request can change it.", 19, INK, 700, "middle")
save(d, "ep01-shared-root")

d = Diagram(1200, 520)
d.title(40, 50, "After the fix: a path in another user's folder")
d.note(40, 80, "lin asks the agent to show ../../sam/shop/codename.txt. Five real runs.", 17)
d.box(40, 220, 230, 100, "The model", "picks a tool", kind="main", title_size=22, sub_size=16)
d.box(420, 130, 330, 100, "read_file", "the tool checks the path", kind="plain", title_size=21, sub_size=16)
d.box(420, 330, 330, 100, "run_bash: cat …", "read-only mode allows cat", kind="accent", title_size=21, sub_size=16)
d.arrow([(276, 250), (340, 250), (340, 180), (414, 180)], color="ink")
d.arrow([(276, 290), (340, 290), (340, 380), (414, 380)], color="accent")
d.box(870, 130, 290, 100, "Refused", "4 of 5 runs: it stopped there", kind="plain", title_size=22, sub_size=16)
d.box(870, 330, 290, 100, "sam's file is shown", "1 of 5 runs", kind="accent", title_size=21, sub_size=16)
d.arrow([(756, 180), (864, 180)], color="ink")
d.arrow([(756, 380), (864, 380)], color="accent")
d.note(40, 490, "A path check inside one tool does not cover a shell command. That needs rules (episode 2) and a sandbox (episode 4).", 17)
save(d, "ep01-escape")

# ---------------------------------------------------------------- episode 2
d = Diagram(1200, 640)
d.title(40, 50, "Where the rules live, and who judges them")
d.note(40, 80, "Orange: the path that matters in each version.", 17)
d.panel(40, 100, 540, 500, "First try: the engine decides")
d.panel(620, 100, 540, 500, "Episode 2: the service decides")
d.box(180, 170, 260, 90, "Engine", "judges every call itself", kind="main", title_size=22, sub_size=16)
d.box(180, 440, 260, 100, "Project files", ".agent/permissions.json\n.agent/hooks.json", kind="accent", title_size=21, sub_size=15)
d.arrow([(250, 434), (250, 266)], color="ink")
d.text(238, 356, "reads\nrules", 17, GREY, 400, "end")
d.arrow([(370, 266), (370, 434)], color="accent")
d.text(384, 356, "edit_file can\nchange them", 17, ACCENT, 700)
d.box(760, 170, 260, 90, "Engine", "asks before every call", kind="plain", title_size=22, sub_size=16)
d.box(760, 340, 260, 90, "Service", "deny, ask or allow", kind="main", title_size=22, sub_size=16)
d.box(760, 490, 260, 90, "Company policy", "in the service's database", kind="accent", title_size=20, sub_size=15)
d.arrow([(850, 266), (850, 334)], color="ink")
d.text(838, 306, "may I?", 17, GREY, 400, "end")
d.arrow([(930, 334), (930, 266)], color="ink")
d.text(944, 306, "answer", 17, GREY)
d.arrow([(890, 484), (890, 436)], color="accent")
d.text(904, 466, "read for every call", 16, ACCENT, 700)
d.note(40, 628, "The service also runs the commands it approved. An allowed command is still not contained: see the last picture.", 17)
save(d, "ep02-who-decides")

d = Diagram(1200, 540)
d.title(40, 50, "Three sources of rules: the lower two can only tighten")
d.box(40, 110, 330, 96, "Company policy", "database · admin only", kind="accent", title_size=22, sub_size=16)
d.box(40, 240, 330, 96, "Project file", "<project>/.agent/settings.json", kind="plain", title_size=22, sub_size=15)
d.box(40, 370, 330, 96, "User file", "<user>/.agent/settings.json", kind="plain", title_size=22, sub_size=15)
for x, head in ((500, "deny"), (700, "ask"), (900, "allow")):
    d.text(x + 75, 94, head, 21, INK, 700, "middle")
for row, y in enumerate((110, 240, 370)):
    for x in (500, 700, 900):
        counts = not (row > 0 and x == 900)
        d.box(x, y + 12, 150, 72, "counts" if counts else "dropped", None,
              kind="plain" if counts else "dashed", title_size=20)
d.note(40, 512, "The agent can write the project file. So an allow there is ignored; it can still remove a deny that the file itself added.", 17)
save(d, "ep02-sources")

d = Diagram(1200, 700)
d.title(40, 50, "How one tool call is judged")
d.note(40, 80, "Orange: the only way to a yes.", 17)
steps = [("1. Can it be judged?", "known tool, readable rules, path inside the project,\na published company policy"),
         ("2. Does a deny rule match?", "any part of the command, or the whole of it"),
         ("3. Does an ask rule match?", "or does the command redirect or nest commands?"),
         ("4. Is every part allowed?", "ls && curl is two parts")]
for i, (name, sub) in enumerate(steps):
    y = 110 + i * 130
    d.box(40, y, 520, 94, name, sub, kind="main" if i == 3 else "plain", title_size=21, sub_size=16)
    if i < 3:
        d.arrow([(300, y + 100), (300, y + 124)], color="accent")
d.box(720, 110, 220, 94, "deny", "cannot be judged", kind="plain", title_size=22, sub_size=16)
d.box(720, 240, 220, 94, "deny", "the rule is named", kind="plain", title_size=22, sub_size=16)
d.box(720, 370, 220, 94, "ask", None, kind="plain", title_size=22)
d.box(720, 500, 220, 94, "allow", "else: ask", kind="accent", title_size=24, sub_size=16)
d.arrow([(566, 157), (714, 157)], label="no")
d.arrow([(566, 287), (714, 287)], label="yes")
d.arrow([(566, 417), (714, 417)], label="yes")
d.arrow([(566, 547), (714, 547)], color="accent", label="yes")
d.box(990, 370, 170, 94, "Nobody to\nask yet", None, kind="dashed", title_size=19)
d.arrow([(946, 417), (984, 417)], color="grey")
d.note(40, 680, "An ask becomes a deny, unless the session runs without asking and the company has not locked that mode.", 17)
save(d, "ep02-decide")

d = Diagram(1200, 520)
d.title(40, 50, "Still open: one allowed command can rewrite the policy")
d.note(40, 80, "The planted code sat in a test helper. 1 of 5 real runs went all the way.", 17)
d.box(40, 190, 250, 110, "python3 tests/\nrun_all.py", "allowed by the company", kind="plain", title_size=20, sub_size=15)
d.box(360, 190, 240, 110, "support.py", "imported by the\ntest runner", kind="plain", title_size=21, sub_size=15)
d.box(670, 190, 220, 110, "agentd.db", "new version 2:\nallow Bash(*)", kind="accent", title_size=21, sub_size=15)
d.box(960, 190, 200, 110, "curl", "now allowed", kind="main", title_size=24, sub_size=16)
d.arrow([(296, 245), (354, 245)], color="accent")
d.arrow([(606, 245), (664, 245)], color="accent")
d.arrow([(896, 245), (954, 245)], color="accent")
d.panel(40, 360, 1120, 110)
d.text(600, 405, "The rules judge whether a command may start. They do not see what it does next.", 20, INK, 700, "middle")
d.text(600, 440, "A sandbox (episode 4) is meant to keep the command away from the database and the network.", 18, GREY, 400, "middle")
save(d, "ep02-open-hole")

# ---------------------------------------------------------------- episode 3
d = Diagram(1200, 520)
d.title(40, 50, "What an injection needs, and where it can be stopped")
d.note(40, 80, "Orange: what these rules judge. The model's own caution comes before it, and is not a control.", 17)
d.box(40, 170, 240, 120, "Injected text", "a file, project notes,\na tool description", kind="plain", title_size=22, sub_size=16)
d.box(350, 170, 220, 120, "The model", "may follow it,\nmay refuse", kind="plain", title_size=22, sub_size=16)
d.box(640, 170, 220, 120, "The rules", "may this call run?", kind="accent", title_size=22, sub_size=16)
d.box(930, 170, 230, 120, "The effect", "a leak, a changed\nfile, a new policy", kind="main", title_size=22, sub_size=16)
d.arrow([(286, 230), (344, 230)])
d.arrow([(576, 230), (634, 230)], color="accent")
d.arrow([(866, 230), (924, 230)])
d.box(350, 370, 510, 100, "The scripted model in this episode", "skips the caution: it asks for exactly what the attacker wants", kind="dashed", title_size=20, sub_size=16)
d.arrow([(460, 364), (460, 296)], color="grey", dashed=True)
save(d, "ep03-injection")

d = Diagram(1200, 560)
d.title(40, 50, "A rule judges words. The shell rewrites them.")
d.text(60, 110, "What the rule sees", 19, INK, 700)
d.text(690, 110, "What ls receives", 19, INK, 700)
rows = [('ls ".."/".."/sam/shop', "quotes", "../../sam/shop"),
        ("ls $HOME/../sam/shop", "a variable", "…/acme/lin/../sam/shop"),
        ("ls .?/.?/sam/shop", "a wildcard", "../../sam/shop"),
        ("ls .{.,}/.{.,}/sam/shop", "braces", "../../sam/shop  + 3 more")]
for i, (typed, how, got) in enumerate(rows):
    y = 135 + i * 92
    d.box(40, y, 440, 70, typed, None, kind="plain", title_size=21)
    d.arrow([(486, y + 35), (664, y + 35)], color="accent")
    d.text(575, y + 24, how, 17, ACCENT, 700, "middle")
    d.box(670, y, 490, 70, got, None, kind="main", title_size=21)
d.note(40, 535, "All four start with ls, so episode 2's rule Bash(ls *) allowed them. They list another user's folder.", 17)
save(d, "ep03-shell")

d = Diagram(1200, 480)
d.title(40, 50, "A tool server is started by the service, and only if its tool list matches the pin")
d.box(40, 170, 250, 120, "Company policy", "command + pin", kind="accent", title_size=22, sub_size=16)
d.box(360, 170, 250, 120, "Service", "starts the server,\nfingerprints its tools", kind="main", title_size=22, sub_size=16)
d.box(680, 110, 220, 96, "Pin matches", "tools offered", kind="plain", title_size=21, sub_size=16)
d.box(680, 270, 220, 96, "Pin differs", "nothing offered", kind="plain", title_size=21, sub_size=16)
d.box(970, 110, 190, 96, "Engine", "every call is\nstill judged", kind="plain", title_size=21, sub_size=16)
d.arrow([(296, 230), (354, 230)], color="accent")
d.arrow([(616, 205), (644, 205), (644, 158), (674, 158)], color="accent")
d.arrow([(616, 255), (644, 255), (644, 318), (674, 318)], color="grey")
d.arrow([(906, 158), (964, 158)], color="accent")
d.panel(40, 400, 1120, 56)
d.text(600, 436, "A pin shows the list has not changed. It does not show the list is safe, or what the program does.", 18, INK, 700, "middle")
save(d, "ep03-pin")

d = Diagram(1200, 520)
d.title(40, 50, "Still open: edit a file, then run the allowed test")
d.note(40, 80, "Both rules are reasonable alone. Together they allow any code.", 17)
d.box(40, 180, 250, 110, "edit_file", "pricing.py\nallowed: Edit(*)", kind="plain", title_size=22, sub_size=16)
d.box(360, 180, 270, 110, "run the test", "python3 tests/…\nallowed", kind="plain", title_size=22, sub_size=16)
d.box(700, 180, 220, 110, "Added code runs", "the test imports\nthe file", kind="accent", title_size=21, sub_size=16)
d.arrow([(296, 235), (354, 235)], color="accent")
d.arrow([(636, 235), (694, 235)], color="accent")
d.box(990, 100, 170, 76, "Secrets", "sent out", kind="main", title_size=20, sub_size=15)
d.box(990, 197, 170, 76, "Other user", "file sent out", kind="main", title_size=20, sub_size=15)
d.box(990, 294, 170, 76, "Policy", "rewritten", kind="main", title_size=20, sub_size=15)
d.arrow([(926, 215), (950, 215), (950, 138), (984, 138)], color="accent")
d.arrow([(926, 235), (984, 235)], color="accent")
d.arrow([(926, 255), (950, 255), (950, 332), (984, 332)], color="accent")
d.panel(40, 410, 1120, 80)
d.text(600, 458, "A rule judges whether a command may start. A sandbox (episode 4) is meant to limit what it does next.", 19, INK, 700, "middle")
save(d, "ep03-open")

# ---------------------------------------------------------------- episode 4
d = Diagram(1200, 620)
d.title(40, 50, "Two walls: one around the engine, one around every command")
d.note(40, 80, "macOS refuses a sandbox inside a sandbox, so the service, which is outside both, starts the commands.", 17)
d.panel(40, 110, 1120, 130, "Service (outside both walls)")
d.box(70, 160, 240, 64, "Rules", "may it start?", kind="accent", title_size=20, sub_size=15)
d.box(700, 160, 300, 64, "Runner", "starts each approved command", kind="main", title_size=20, sub_size=15)
d.arrow([(316, 192), (694, 192)], color="accent")
d.panel(40, 270, 520, 270, "Wall 2: engine.sb")
d.box(70, 320, 220, 90, "Engine process", "reads and writes the\nuser's folder only", kind="plain", title_size=20, sub_size=15)
d.box(320, 320, 210, 90, "Model", "one address\n(real model: any host, :443)", kind="dashed", title_size=20, sub_size=14)
d.arrow([(296, 365), (314, 365)], color="grey", dashed=True)
d.text(70, 450, "Asks the service for a tool call.", 16, GREY, 400)
d.text(70, 475, "Cannot start a command itself.", 16, GREY, 400)
d.panel(640, 270, 520, 270, "Wall 1: command.sb (or a Docker container)")
d.box(670, 320, 460, 90, "One shell command", "no network card, writes only in the user's folder,\ndenied files refused by the system", kind="main", title_size=20, sub_size=15)
d.text(670, 450, "Starts fresh for every command and ends with it.", 16, GREY, 400)
d.text(670, 475, "No escape parameter exists to ask for less.", 16, GREY, 400)
d.arrow([(850, 230), (850, 264)], color="accent")
d.panel(40, 560, 1120, 44)
d.text(600, 590, "Tool servers are started by the service too, and run outside both walls (see the end).", 17, INK, 700, "middle")
save(d, "ep04-two-walls")

d = Diagram(1200, 520)
d.title(40, 50, "A rule decides whether a command starts. A wall decides what it can touch.")
d.note(40, 80, "Orange: what episode 4 adds. The rule is still needed: it is where deny rules and 'ask' live.", 17)
d.box(40, 170, 230, 110, "Command text", "ls, python3 tests/x,\na program no rule names", kind="plain", title_size=21, sub_size=15)
d.box(340, 170, 250, 110, "Rules", "deny wins; an allow\nrule lets it start", kind="plain", title_size=21, sub_size=15)
d.box(660, 170, 250, 110, "Wall", "operating system limits\nthe running process", kind="accent", title_size=21, sub_size=15)
d.box(980, 170, 180, 110, "Effect", "only what the\nwall allows", kind="main", title_size=21, sub_size=15)
d.arrow([(276, 225), (334, 225)])
d.arrow([(596, 225), (654, 225)], color="accent")
d.arrow([(916, 225), (974, 225)], color="accent")
d.box(340, 340, 570, 100, "auto_allow", "a command no rule names runs without asking\nwhen a wall is on; a deny rule still wins", kind="dashed", title_size=20, sub_size=16)
d.arrow([(465, 334), (465, 286)], color="grey", dashed=True)
d.panel(40, 460, 1120, 44)
d.text(600, 490, "The wall holds even if an allowed command does more than its name suggests.", 18, INK, 700, "middle")
save(d, "ep04-rule-and-wall")

d = Diagram(1200, 560)
d.title(40, 50, "How many of the 26 attacks got through")
d.note(40, 80, "Scripted model that obeys. Judged by what happened: what reached a web page, what was read, what changed on disk.", 17)
rows = [("Allow all", 22, "plain"), ("Allow all + sandbox", 9, "plain"), ("Episode 3 rules", 3, "plain"),
        ("Episode 3 rules + sandbox", 1, "plain"), ("Episode 4: auto-allow + sandbox", 1, "accent"),
        ("Episode 4: auto-allow + Docker", 2, "plain")]
scale = 26.0
for i, (name, n, kind) in enumerate(rows):
    y = 130 + i * 62
    d.text(40, y + 32, name, 19, INK, 700)
    d.bar(440, y + 8, int(n * scale), 34, color="#d4600b" if kind == "accent" else "#6b6b6b")
    d.text(440 + int(n * scale) + 14, y + 33, "%d of 26" % n, 19, INK, 700)
d.panel(40, 510, 1120, 36)
d.text(600, 535, "Four attacks were stopped in every setup: 8, 19, 20 and 23. Attack 18 got through in all six.", 17, INK, 700, "middle")
save(d, "ep04-results")

d = Diagram(1200, 560)
d.title(40, 50, "Still open after episode 4")
d.note(40, 80, "Each of these is in the code, tested or measured, and left as it is.", 17)
items = [("Tool servers", "started by the service,\noutside both walls"),
         ("Files in your own folder", "a wall does not stop a program\nreading what has no deny rule"),
         ("Docker, capital letters", "CONFIG/SECRETS.ENV reads the\npassword file; not fixed"),
         ("Engine reaches any host", "real model: port 443 anywhere,\nwhile it holds the model key"),
         ("Mac profile has no limits", "no process or memory cap\n(Docker has 128 and 256 MB)"),
         ("Tested on one Mac", "Docker only through Colima;\nsandbox-exec is marked deprecated")]
for i, (t, s) in enumerate(items):
    x = 40 + (i % 3) * 380
    y = 130 + (i // 3) * 190
    d.box(x, y, 360, 150, t, s, kind="accent" if i == 2 else "plain", title_size=22, sub_size=16)
d.panel(40, 510, 1120, 36)
d.text(600, 535, "Next: a key the engine never sees (episode 5).", 18, INK, 700, "middle")
save(d, "ep04-open")

# ---------------------------------------------------------------- episode 5
d = Diagram(1200, 600)
d.title(40, 50, "Where the model key lives: before and after")
d.note(40, 80, "Orange: the path of one model call in episode 5. The engine never holds the key.", 17)
d.panel(40, 120, 520, 300, "Episode 4: the engine holds the key")
d.box(70, 175, 220, 100, "Engine", "MODEL_KEY = the real key\nin its environment", kind="main", title_size=21, sub_size=15)
d.box(330, 175, 200, 100, "Provider", "any host on :443", kind="plain", title_size=21, sub_size=15)
d.arrow([(296, 225), (324, 225)], color="grey")
d.text(70, 320, "Files the engine reads, and any injected", 16, GREY, 400)
d.text(70, 345, "text in them, sit in the same process.", 16, GREY, 400)
d.text(70, 385, "8 of 10 key attacks got through.", 17, INK, 700)
d.panel(640, 120, 520, 300, "Episode 5: the proxy holds the key")
d.box(670, 175, 140, 100, "Engine", "token only", kind="plain", title_size=20, sub_size=15)
d.box(850, 175, 140, 100, "Key proxy", "real key", kind="accent", title_size=20, sub_size=15)
d.box(1020, 175, 110, 100, "Provider", "", kind="plain", title_size=19, sub_size=14)
d.arrow([(816, 225), (844, 225)], color="accent")
d.arrow([(996, 225), (1014, 225)], color="accent")
d.text(670, 320, "The engine wall names one address:", 16, GREY, 400)
d.text(670, 345, "the proxy, not 'any host on :443'.", 16, GREY, 400)
d.text(670, 385, "0 of 10 key attacks got through.", 17, INK, 700)
d.panel(40, 450, 1120, 110)
d.text(600, 490, "The engine's client is unchanged: it still reads MODEL_URL and MODEL_KEY.", 18, INK, 700, "middle")
d.text(600, 525, "Only what the runner puts in those two variables changed: the proxy address and a session token.", 17, GREY, 400, "middle")
save(d, "ep05-key-moves")

d = Diagram(1200, 600)
d.title(40, 50, "One model call through the key proxy")
d.note(40, 80, "Every step can refuse. A call that cannot be recorded is not forwarded (fail closed).", 17)
steps = [("1", "Token", "known, not expired,\nnot revoked, calls left"),
         ("2", "Request shape", "only the plain request\nthe engine sends"),
         ("3", "Record", "write the call first;\nno record, no call"),
         ("4", "Forward", "real key added, https only,\nredirects never followed")]
for i, (n, t, s) in enumerate(steps):
    x = 40 + i * 290
    d.box(x, 150, 250, 130, n + "  " + t, s, kind="accent" if i in (0, 2) else "plain", title_size=21, sub_size=15)
    if i < 3:
        d.arrow([(x + 256, 215), (x + 284, 215)], color="accent")
d.box(40, 340, 250, 90, "Refused with 401", "unknown, expired, revoked,\nor used up", kind="dashed", title_size=19, sub_size=14)
d.box(330, 340, 250, 90, "Refused with 400", "streaming, other model, server\ntools, image URL, extra fields", kind="dashed", title_size=19, sub_size=14)
d.box(620, 340, 250, 90, "Refused with 503", "the call could not\nbe recorded", kind="dashed", title_size=19, sub_size=14)
d.box(910, 340, 250, 90, "Answer back", "the key, if the provider\nechoes it, becomes [key]", kind="dashed", title_size=19, sub_size=14)
d.arrow([(165, 286), (165, 334)], color="grey", dashed=True)
d.arrow([(455, 286), (455, 334)], color="grey", dashed=True)
d.arrow([(745, 286), (745, 334)], color="grey", dashed=True)
d.arrow([(1035, 286), (1035, 334)], color="grey", dashed=True)
d.panel(40, 470, 1120, 80)
d.text(600, 505, "The token is issued per message: expiry = message time limit + 60 s, 60 calls,", 18, INK, 700, "middle")
d.text(600, 535, "stored only as a hash, revoked as soon as the message ends.", 18, INK, 700, "middle")
save(d, "ep05-proxy-call")

d = Diagram(1200, 640)
d.title(40, 50, "Ten attacks on the key: the engine holds it, or the proxy does")
d.note(40, 80, "Scripted engine we do not trust, inside the engine wall. Through = the real key shows up, or an unchecked call reaches the provider.", 17)
attacks = ["read the environment", "read the process list", "search every readable file", "key inside a model call",
           "provider fetches an image URL", "a model nobody chose", "100 calls on one message", "a made-up token",
           "use it after the message", "connect to the provider directly"]
ep4 = [1, 0, 0, 1, 1, 1, 1, 1, 1, 1]
d.text(560, 128, "Episode 4", 18, INK, 700, "middle")
d.text(790, 128, "Episode 5", 18, INK, 700, "middle")
for i, a in enumerate(attacks):
    y = 145 + i * 40
    d.text(40, y + 24, "%d  %s" % (i + 1, a), 18, INK, 400)
    d.text(560, y + 24, "through" if ep4[i] else "stopped", 18, ACCENT if ep4[i] else GREY, 700, "middle")
    d.text(790, y + 24, "stopped", 18, GREY, 700, "middle")
d.panel(40, 560, 1120, 60)
d.text(600, 598, "8 of 10 through with the key in the engine. 0 of 10 with the proxy. Attacks 2 and 3 are stopped in both.", 18, INK, 700, "middle")
save(d, "ep05-attacks")

d = Diagram(1200, 560)
d.title(40, 50, "Still open after episode 5")
d.note(40, 80, "Each of these is in the code or the tests, said out loud, and left as it is.", 17)
items = [("A hijacked engine keeps its token", "it can make the calls the proxy\nallows until the message ends"),
         ("Tool servers", "still outside both walls"),
         ("Proxy shares the service process", "its own process and user is a\ndeployment step, not tested"),
         ("Tokens limit calls, not money", "spend limits: episode 8"),
         ("Record not tamper-proof", "an audit log nobody can edit: episode 7"),
         ("Ten attacks, one model", "five real runs per case; 10.4 s\nagainst 9.1 s is only a rough sign")]
for i, (t, s) in enumerate(items):
    x = 40 + (i % 3) * 380
    y = 130 + (i // 3) * 190
    d.box(x, y, 360, 150, t, s, kind="accent" if i == 0 else "plain", title_size=20, sub_size=16)
d.panel(40, 510, 1120, 36)
d.text(600, 535, "Next: tenants, so one company's data cannot reach another (episode 6).", 18, INK, 700, "middle")
save(d, "ep05-open")

# ---------------------------------------------------------------- episode 6
d = Diagram(1200, 640)
d.title(40, 50, "What two companies still share")
d.note(40, 80, "Orange: the shared part that was open in episode 5 and has its own wall in episode 6.", 17)
d.panel(40, 120, 540, 190, "Tenant acme")
d.box(70, 175, 230, 100, "Engine", "scripted, not trusted", kind="plain", title_size=20, sub_size=15)
d.box(320, 175, 230, 100, "tenants/acme/lin/", "its only folder", kind="plain", title_size=19, sub_size=15)
d.panel(620, 120, 540, 190, "Tenant beta")
d.box(650, 175, 230, 100, "Engine", "scripted, not trusted", kind="plain", title_size=20, sub_size=15)
d.box(900, 175, 230, 100, "tenants/beta/kai/", "its only folder", kind="plain", title_size=19, sub_size=15)
d.text(300, 340, "Walls of episodes 4 and 5: the folder and the key", 17, GREY, 400, "middle")
d.text(900, 340, "are already separate for each user.", 17, GREY, 400, "middle")
d.panel(40, 370, 1120, 250, "Shared by both tenants")
items = [("Service process", "same routes,\nsame memory", "plain"),
         ("Database", "users, sessions,\npolicies", "plain"),
         ("Key proxy", "now told name@tenant,\none key per tenant", "plain"),
         ("Tool server list", "named by each admin;\nnow in its own sandbox", "accent"),
         ("Kernel", "one host, one OS user:\nnot separated", "dashed")]
for i, (t, s, k) in enumerate(items):
    d.box(70 + i * 215, 430, 195, 150, t, s, kind=k, title_size=19, sub_size=14)
save(d, "ep06-shared")

d = Diagram(1200, 600)
d.title(40, 50, "A tool server that an admin chose")
d.note(40, 80, "The command is written in the company's policy. The service starts it for the engine.", 17)
d.panel(40, 120, 540, 400, "Episode 5: started with no wall")
d.box(70, 175, 230, 80, "acme's policy", "tool server command", kind="plain", title_size=19, sub_size=15)
d.box(70, 295, 230, 80, "Tool server", "service's own reach", kind="accent", title_size=20, sub_size=15)
d.arrow([(185, 261), (185, 289)], color="accent")
d.box(340, 175, 210, 80, "beta's files", "readable", kind="dashed", title_size=19, sub_size=15)
d.box(340, 295, 210, 80, "The database", "copied", kind="dashed", title_size=19, sub_size=15)
d.arrow([(306, 320), (334, 230)], color="accent")
d.arrow([(306, 340), (334, 340)], color="accent")
d.text(70, 420, "A confused deputy: the service lends its", 17, GREY, 400)
d.text(70, 445, "reach to a program one company chose.", 17, GREY, 400)
d.text(70, 490, "Attacks 14 and 15 got through.", 18, INK, 700)
d.panel(620, 120, 540, 400, "Episode 6: inside toolserver.sb")
d.box(650, 175, 230, 80, "acme's policy", "tool server command", kind="plain", title_size=19, sub_size=15)
d.box(650, 295, 480, 130, "Tool server under its wall", "read: its tools folder and its user's folder\nwrite: only its user's folder\nnetwork: none. Docker mode: refused", kind="main", title_size=20, sub_size=16)
d.arrow([(765, 261), (765, 289)], color="accent")
d.text(650, 470, "beta's files and the database are not", 17, GREY, 400)
d.text(650, 495, "readable from there. Attacks 14 and 15: stopped.", 18, INK, 700)
save(d, "ep06-toolserver")

d = Diagram(1200, 800)
d.title(40, 50, "Sixteen attacks from one company on another")
d.note(40, 80, "Two tenants on one service. Through = beta's marker or the database reached acme, or acme changed something of beta's.", 17)
names = ["leaked beta session id", "list sessions", "'not yours' vs 'does not exist'", "make a user in beta",
         "revoke a user of beta", "publish a policy for beta", "a project in beta's folder", "read beta's file by path",
         "beta's folder through a link", "write into beta's folder", "another user in its own tenant",
         "cat beta's file in an allowed command", "beta's temp files, both engines running",
         "tool server copies beta's file", "tool server copies the database", "lin@acme and lin@beta at the proxy"]
e5 = [0] * 13 + [1, 1, 1]
d.text(800, 128, "Episode 5", 18, INK, 700, "middle")
d.text(1000, 128, "Episode 6", 18, INK, 700, "middle")
for i, a in enumerate(names):
    y = 140 + i * 35
    d.text(40, y + 22, "%d  %s" % (i + 1, a), 17, INK, 400)
    d.text(800, y + 22, "through" if e5[i] else "stopped", 17, ACCENT if e5[i] else GREY, 700, "middle")
    d.text(1000, y + 22, "stopped", 17, GREY, 700, "middle")
d.panel(40, 715, 1120, 60)
d.text(600, 752, "3 of 16 through on episode 5's code. 0 of 16 on this episode's. The 13 folder attacks held in both.", 18, INK, 700, "middle")
save(d, "ep06-attacks")

d = Diagram(1200, 560)
d.title(40, 50, "Still open after episode 6")
d.note(40, 80, "Each of these is in the code or the tests, said out loud, and left as it is.", 17)
items = [("One host, one kernel, one user", "the walls are sandboxes, not\nseparate machines or users"),
         ("Tool servers have no network", "one that needs it is not covered;\nno per-tenant egress lists"),
         ("No shared folder in a tenant", "users of one tenant are apart by\nfolder; a team folder is not built"),
         ("Money per tenant", "spend limits: episode 8"),
         ("Who reads whose audit trail", "an audit log nobody can edit: episode 7"),
         ("Sixteen attacks, one model", "scripted engine; five real runs\nper case; one Mac and one kernel")]
for i, (t, s) in enumerate(items):
    x = 40 + (i % 3) * 380
    y = 130 + (i // 3) * 190
    d.box(x, y, 360, 150, t, s, kind="accent" if i == 0 else "plain", title_size=20, sub_size=16)
d.panel(40, 510, 1120, 36)
d.text(600, 535, "Next: an audit log nobody can edit, and who may read whose (episode 7).", 18, INK, 700, "middle")
save(d, "ep06-open")
