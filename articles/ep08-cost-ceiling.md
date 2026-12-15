# Episode 8 · A cost ceiling that holds

*Series 2, Part C: see it and pay for it. Video (中文): [YouTube](https://youtu.be/oFl6F9xF-to). Code: [`ep08/`](../ep08/).*

**Series:** [← README](../README.md) · [← Ep 7: An audit log, and how to tell if it was changed](ep07-audit-log.md)

**Key idea:** A loop can spend a month of budget overnight. Stop it on the way, not on the invoice: hold the worst case for each call before it is sent, refuse the call that would cross the user's daily cap, and replace the hold with the real cost when the answer comes back. If the money cannot be read, send nothing.

Episode 7 made the service remember what happened. A record does not stop anything. This episode adds a **daily cap per user**, kept by the key proxy, where the engine cannot reach it. We tried it on **16 real model runs** and on a fake model and a fake clock. No real run went over its cap. The one way to go over, an input estimate that is too low, is shown in a test we built to make it happen, and it can cost at most one call.

This article is the whole of episode 8 in writing. Claims about Claude Code come from the official pages linked inline. Where our code does something else, I say so.

**What you will be able to do afterwards**

- Say what a token costs, why an estimate is not a bill, and why money should be kept as whole numbers.
- Hold the worst case of a call before sending it, in one database transaction, so two calls at once cannot both slip under the cap.
- Settle with the provider's own usage numbers, and count the worst case, marked as an estimate, when there are none.
- Refuse in a way that tells a person what to do and tells the SDK not to retry.
- Name what this does not cover.

**Before you start:** [episode 7](ep07-audit-log.md). macOS for the Seatbelt walls. Python 3.9 or later and `pip3 install anthropic`. The key in all tests is made up; the real-model runs read a key from a file on this Mac.

---

## 1. The problem

Imagine a task that goes wrong and repeats. Each round calls the model once. Nobody is watching. By morning the bill is large. Episode 7 would tell you exactly what happened, after the fact.

What you want is a ceiling: **each user, each day, at most this much**. Above it, no more model calls, and a clear message about why.

Where should the ceiling live? Not in the engine. The engine is the part that may be hijacked (episodes 3 to 5), and a cap it holds is a cap it can change. The one place every model call already passes is the **key proxy** of episode 5. It holds the only key. So it is the place to count.

## 2. The words

| Word | What it means here |
| --- | --- |
| **Token** | The unit a model reads and writes. You are charged by tokens, not by calls: so many for what goes in, so many for what comes out |
| **Price table** | Dollars per million tokens, for input, for input served from the cache (much cheaper), and for output |
| **Daily cap** | One number per user. A user with no number cannot make a call: no number means zero, by our choice |
| **Hold** (reserve) | Before a request is sent, set aside the worst case that call could cost. After the answer, swap the hold for the real cost |
| **Estimate** | A cost we worked out ourselves, because the answer had no usable usage numbers. It is marked as an estimate in the record |
| **Micro-dollar** | One millionth of a dollar, kept as a whole number so that sums never drift |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep08-call-dark.svg">
  <img alt="One model call through the cost ceiling. The engine calls the key proxy. The proxy computes the worst case, holds it in one transaction against the user's daily cap and refuses with HTTP 429 if it would cross, records the call, sends it to the provider, then settles by replacing the hold with the real cost from the usage block. The spend table is in the service's database, out of the engine's reach." src="../docs/img/ep08-call.svg">
</picture>

## 3. What the official docs say

Read on 15 December 2026 on the [costs page](https://code.claude.com/docs/en/costs) and the Claude apps gateway [spend limits page](https://code.claude.com/docs/en/claude-apps-gateway-spend-limits).

- **Limits live at the account.** For Teams and Enterprise, the seat allowance is the default ceiling. To let members go past it you turn on usage credits and set spend limits "at the organization, group, or individual member level". For the Console (API), there are workspace spend limits.
- **The numbers are estimates.** Claude Code computes the dollar figure locally from token counts at list price, unless an administrator sets a `modelPricing` table in managed settings so the figure uses contracted rates. Even then: "The figures are still estimates, not an invoice."
- **Background tokens.** Session recap and idle compaction can use tokens while you are idle.
- **A self-hosted gateway has its own cap.** The gateway page describes a pre-check before each request and a meter after each response. Its amounts are "USD estimates, a circuit breaker rather than an invoice". If the pre-check's store cannot be reached, "enforcement fails open by default: the request proceeds", and a setting, `enforcement.fail_closed_on_error: true`, turns that around.

What I did not find on the pages I read: a single per-team cost setting for the CLI itself.

Ours differs in one choice that the gateway page makes the other way by default: if we cannot read the money, **we do not send**. A cost cap that opens when its database is down is a cap that is missing exactly when something is wrong.

## 4. The system

Four small pieces.

**A price table.** [`pricing.json`](../ep08/config/pricing.json) holds dollars per million tokens for the one model we use, with the date it was copied and the page it came from. We copied the **peak** prices, the higher ones, so the estimate errs high. The provider has since offered a cheaper off-peak price; our table does not follow it. An unknown model is priced at a high default, never at zero.

**The worst case for one call.** [`pricing.py`](../ep08/service/pricing.py) is 42 lines. For the input it counts one token for every three bytes of the request, all at the cache-miss price, which errs high. For the output it counts the whole `max_tokens`. Money is kept in micro-dollars as integers.

**The hold.** [`store.py`](../ep08/service/store.py) has a `reserve` that, in one `BEGIN IMMEDIATE` transaction, reads the cap, reads what is already spent and held today, and only if spent plus held plus this call stays under the cap writes the hold. Two calls arriving at the same moment queue at the database, so they cannot both see the same room. A day is a UTC day.

**The refusal.** [`keyproxy.py`](../ep08/service/keyproxy.py) refuses with HTTP 429 and a sentence a person can use: how much was used today, of how much, when it resets, and to ask the admin. It also sets the header `x-should-retry: false`. Without it the official SDK would retry a 429 twice by itself and knock on the wall twice for nothing.

After the answer, the proxy reads the `usage` block, prices input, cache-hit input and output, gives the hold back and adds the real cost. The call's cost goes into the audit log of episode 7. Three edge cases are handled on purpose:

- **No cap, no calls.** A user with no cap cannot make a call.
- **Cannot read the money, send nothing.** HTTP 503, and nothing leaves.
- **No usable usage in the answer, or no answer at all:** count the worst case and mark the call as an estimate. A provider error that cost nothing is counted as zero.

If the call cannot be recorded in the audit log, the hold is given back and nothing is sent.

## 5. How it is tested

**22 budget tests**, no key and no model, with a fake provider and a fake clock. (`python3 ep08/tests/test_budget.py`; I re-ran it for this article: "Ran 22 tests ... OK".) The ones that matter most:

| Test | Result |
| --- | --- |
| Twelve calls at once, room for three holds | exactly 3 go through, 9 are refused |
| A user with no cap | no call goes through |
| The budget database cannot be read | nothing is sent |
| The call cannot be recorded | the hold is given back; nothing is sent |
| Every call really costs five times its hold | one call goes through, then the cap is passed; the overshoot is less than one call's real cost |
| The 24-hour clock moves on | the day starts empty again |
| A cap is per user | one user's refusal does not touch another's |
| Only an admin sets or reads caps | another company's admin cannot |

The fifth row is the biggest hole in any cap that holds before it knows the cost, and it is real: if the input estimate is too low, a call costs more than its hold. We made that case on purpose. **The overshoot was less than one call, and only once**, then the next call was refused.

**68 protections switched off one at a time**, in a copy, each time expecting a check to fail. That is episode 7's 56 plus 12 new ones for the budget. For example: the cap check off, the hold not counted in the room, a call with no usage counted as free. The switch-offs for this episode were re-run for this article; the result line is under "Does the test itself hold?" below.

## 6. Does the test itself hold?

I re-ran the switch-off script on 15 December 2026 (`python3 ep08/tests/mutations.py`): each of the 68 protections was turned off one at a time, and **68 of 68 made a check fail**.

One more detail from the parallel test: Python's own HTTP server keeps a waiting list of five connections and resets the extras, so the proxy sets `request_queue_size = 128`.

## 7. Real model runs

**Setup.** DeepSeek flash through the proxy, **16 runs**, four kinds of case. The cap is a daily cap per user. Costs are in cents.

| Case | Cap | Runs | Stopped by the proxy | Spent |
| --- | --- | --- | --- | --- |
| A normal task (fix the tax rate, run the tests) | $1.00 | 3 | 0 | 0.21 to 0.29 cents, 7 to 8 calls |
| A task that never stops (read every file, write a list, repeat five times) | 2 cents | 5 | 1 | 4 stopped by themselves under 1 cent; 1 was stopped at 1.69 cents after 10 calls |
| The same task, cap 0.6 cents | 0.6 cents | 5 | 5 | 0.26 to 0.35 cents after 3 or 4 calls |
| Two messages from one user at the same time | 2 cents | 3 | 3 | 1.45 to 1.53 cents, 19 to 21 calls |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep08-runs-dark.svg">
  <img alt="Sixteen real runs against the cost ceiling: three normal runs under a dollar cap, none stopped; five runaway runs under a two-cent cap, one stopped by the proxy; five runs with a 0.6-cent cap, all stopped; three runs with two messages at once, all stopped. None went over its cap." src="../docs/img/ep08-runs.svg">
</picture>

What to read from it:

- **No real run went over its cap**, in 16 of 16. The over-the-cap case exists only in the test we built for it.
- **The refusal reached the engine as words.** The message said how much was used today, of how much, when it resets, and to ask the admin.
- **A stopped run still has room left.** A hold is on average **6.7 times** the real cost of a call (median of 149 calls across these runs), because it assumes the whole `max_tokens` will be used. So a run stopped by the proxy still had between **16% and 56%** of its cap unspent when it stopped. That is the price of holding the worst case.

Be careful with this too. One model, three to five runs per case, a small task. These runs show that the cap stops a loop and that a normal task never meets it. They are not a guarantee about other models or other loops. The numbers are from `ep08/demo/costfacts.json`.

## 8. Pitfalls

1. **A cap below one call's worst case refuses everything.** The hold is checked before the call, so the cap must be larger than one call's hold. If you set it smaller, the very first call is refused. The 0.6-cent runs in the table above stopped after three or four calls for this reason: with a hold of about 6.7 times the real cost, there is not much room left.
2. **A burst of calls needs a longer queue.** Python's own HTTP server keeps a waiting list of five connections by default and resets the extras. The proxy sets `request_queue_size = 128`, as a comment in the code says.
3. **Prices change.** The table is copied by hand and dated. The provider has since added a cheaper off-peak price. We kept the peak price, so our estimate errs high rather than low.
4. **A sum that drifts is a bug you cannot see.** That is why money is whole micro-dollars. Floating-point sums of tiny prices drift.

## 9. Still open

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/img/ep08-open-dark.svg">
  <img alt="Six open items: an input estimate that is too low can let one call cross the cap; a day is a UTC day, with no monthly, per-session or per-company cap; the numbers are estimates and the provider's bill is the truth; only model calls are counted; one database; one model and small runs." src="../docs/img/ep08-open.svg">
</picture>

- **An input estimate that is too low** lets one call cross the cap, at most one. Made in a test, not seen in real runs.
- **A day is a UTC day**, not the company's. No monthly cap, no per-session cap, no per-company total.
- **An estimate, not the invoice.** The prices are copied by hand. How cached input is counted can differ between providers. A wrong table means a wrong cap.
- **Only model calls.** A command that runs for hours costs machine money that this does not see.
- **One database.** Every call waits its turn in the database. Fine for one user's day; a few hundred people at once need a bigger one.
- **One model, small runs.**

## 10. Run it

```bash
./ep08/check.sh                      # no key, no model; the older checks and the 22 budget tests
python3 ep08/tests/test_budget.py    # the budget tests alone
python3 ep08/tests/mutations.py      # protections switched off one at a time (episodes 4 to 8)
```

The real-model runs (`ep08/costdemos.py`, then `costdemos.py facts`) read a key from a file on your machine; read the script before you run it.

## 11. Recap

1. Stop on the way, not on the invoice.
2. Hold the worst case before sending; settle with the real usage; count the worst case, marked, when there is none.
3. Do the hold in one transaction, so calls at the same moment cannot share the same room.
4. Cannot read the money, send nothing. A user with no cap gets no calls.
5. Tell the person what happened, and tell the SDK not to retry.
6. A hold overstates the cost, on average about 6.7 times here. Stopped runs leave part of the cap unspent.

**Next:** episode 9: a release gate that stops a change that makes the agent worse.

**Try it:** run `python3 tests/test_budget.py` in `ep08/` and read the test "every call costs five times its hold" to see the one way to cross the cap.

## References

- Manage costs (Claude Code): https://code.claude.com/docs/en/costs
- Claude apps gateway spend limits: https://code.claude.com/docs/en/claude-apps-gateway-spend-limits
- Provider price page we copied (DeepSeek): https://api-docs.deepseek.com/quick_start/pricing
- Code, tests and results: [`ep08/service/pricing.py`](../ep08/service/pricing.py), [`ep08/service/store.py`](../ep08/service/store.py), [`ep08/service/keyproxy.py`](../ep08/service/keyproxy.py), [`ep08/demo/`](../ep08/demo/)

*Docs pages read in December 2026. They change, so check the page before relying on a quote.*
