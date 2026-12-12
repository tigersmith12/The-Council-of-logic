# Running the live experiment on OpenRouter

## Why you have to run this part

The agent's sandbox can reach GitHub, npm, and PyPI. It **cannot** reach
`openrouter.ai` — DNS resolves, but every TLS connection is refused by the sandbox
egress allowlist. That was tested directly, not assumed. So the engine is complete and
tested, but the live model output has to come from your machine.

## 1. Store the key (once)

```bash
cp .env.example .env.local
# edit .env.local and replace the placeholder with your real key
```

`.env.local` is git-ignored. Never put the key in a tracked file, a test, a commit
message, or a screenshot. The engine also accepts the key from the environment:

```bash
export OPENROUTER_API_KEY="sk-or-v1-..."
```

The CLI prints `provider: openrouter (key loaded, value not shown)` and never echoes it.
`scrub_secrets()` removes any key-shaped text from stored model output and error bodies.

> The key pasted in chat should be treated as exposed. If this transcript is stored or
> shared anywhere, rotate it at openrouter.ai and use the new one here.

## 2. Run `doctor` before anything expensive

One request instead of forty-eight. If this fails, the full run will fail 48/48 in
exactly the same way.

```bash
python3 -m council_engine.cli doctor --model "deepseek/deepseek-chat-v3:free"
```

Expected on success:

```text
ok    key: loaded (value not shown)
ok    endpoint: https://openrouter.ai/api/v1/chat/completions
ok    model: replied 'ready' in 412 ms
READY. The experiment should run.
```

### If you see `401 Missing Authentication header`

This is **not** the same as `401 invalid api key`. The second means the server read
your key and rejected it. The first means the server received **no Authorization
header at all** — your key was never transmitted.

Two causes, in order of likelihood:

1. **The key value is malformed on disk.** Copying the whole `OPENROUTER_API_KEY=...`
   line, surrounding quotes, or a trailing `# comment` all produce this. `doctor` now
   cleans these automatically and validates the shape *before* sending, so it will
   tell you plainly instead of spending a request.
2. **Something stripped the header in transit.** TLS-inspecting proxies and some VPN
   clients drop custom headers. `doctor` prints
   `Authorization header prepared: 80 chars, starts 'Bearer sk-or-v1-', key length 73`
   — if that line appears and the server still says the header is missing, your network
   is removing it. Try another network, or set `HTTPS_PROXY` to reach the proxy directly.

### If you see 48/48 failures

That is the signature of the endpoint being unreachable, **not** a bad key. The
report now prints a "Why the failures happened" table with the cause and the fix,
and the terminal prints a one-line diagnosis at the end of the run.

The most common case is this error:

```text
URLError: <urlopen error TLS/SSL connection has been closed (EOF)>
```

TLS died before any HTTP exchange happened, so your key was never even sent. Causes,
in order of likelihood:

- a VPN or corporate proxy intercepting TLS;
- a firewall or DNS filter (Pi-hole, NextDNS, AdGuard) blocking `openrouter.ai`;
- no route to the host from that network.

Confirm with a direct check that bypasses Python entirely:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://openrouter.ai/api/v1/models
```

`200` means the network is fine and the problem is in the client — send me the output.
`000` means the network is the problem, and no amount of key-fixing will help.

Note: a run whose calls all failed still produces a **record**. That is deliberate —
replay reproduces the failures faithfully. Do not commit such a record as evidence;
re-record once `doctor` passes.

## 3. Probe cheaply first

Free endpoints rate-limit and occasionally vanish. Start with one query, one kind:

```bash
python3 -m council_engine.cli run \
  --provider openrouter \
  --models "deepseek/deepseek-chat-v3-0324:free" \
  --kinds logical --limit 1 \
  --name probe
```

Then read `reports/probe.md`. Check, in this order:

1. `failures` in the terminal warning line.
2. Whether the answers actually reason, or only restate the question.
3. Whether any member produced a `SCORES:` block (needed for ranking to mean anything).

## 4. Pick a pinned model, not a router

**Do not use `openrouter/free` or `openrouter/auto` for this experiment.**

`openrouter/free` is a **router**: it picks a different free model per request. Your
six members would each be answered by a different model, so any divergence you measure
would come from the model, not the mandate. That destroys the controlled comparison the
whole protocol depends on. `doctor` now warns and refuses unless you pass
`--allow-router`.

Use a pinned id ending in `:free`. **Do not guess an id from memory** — free
variants are withdrawn regularly, and a dead id fails every call identically:

```bash
# 1. Ask the API what is actually free right now
python3 -m council_engine.cli models

# 2. Probe the one you picked (1 request)
python3 -m council_engine.cli doctor --model "<id from step 1>"
```

`record` and `run` now **preflight every model with one request** and refuse to
continue if it fails. Without that guard, a retired id burns a whole day's free
allowance on identical 404s: `doctor` costs 1 request, a 36-call run costs 36, and
the free tier allows 50 per day.

If you see `This model is unavailable for free ... use this slug instead`, the paid
slug will **bill you**. Pick a different currently-free model instead.

The report shows a **"Which model actually answered"** section; if one requested id
produced several served models, it says so.

## 5. Budget: a full run exceeds the free daily limit

Free tier is **50 requests/day** below 10 purchased credits (20/minute). A full run is:

| Phase | Calls |
|---|---|
| Isolation (6 members x 10 queries) | 60 |
| Self-introduction | 6 |
| Peer introduction | 6 |
| Independent judging (6 x 10) | 60 |
| Collective (6 x 10) | 60 |
| **Total** | **192** |

That cannot fit in one day on the free tier. Options:

- **split across days** — run one kind at a time, or `--limit 2`;
- **buy 10 credits** — raises the cap to 1,000/day;
- **use a smaller protocol** for the first pass: `--kinds logical --limit 2 --no-collective`
  is 6x2 isolation + 6 self + 6 peers + 6x2 judging = 42 calls, which fits.

## 6. Choosing models

Model ids change. Rather than hard-code a list that goes stale, the CLI takes them:

```bash
# one model shared by all six members (isolates the effect of the mandate)
--models "model-a:free"

# rotate different models across members (tests whether the mandate or the model dominates)
--models "model-a:free,model-b:free,model-c:free"
```

With `--models a,b,c`, positions 1–6 receive a, b, c, a, b, c. That is deliberate and
deterministic, and it makes the confound visible instead of hidden.

To see what is currently free, check `https://openrouter.ai/models?max_price=0` in a
browser. Anything with a `:free` suffix is a free-tier variant.

## 7. Full run

```bash
python3 -m council_engine.cli run \
  --provider openrouter \
  --models "deepseek/deepseek-chat-v3-0324:free" \
  --kinds logical,political_nature \
  --name live
```

Cost and time: 10 queries × 6 members = 60 isolation calls, plus 6 self-introductions,
6 peer introductions, 60 judging calls, and 60 collective calls. That is ~192 requests.
On free tier this takes a while and may hit rate limits; the client retries twice with
backoff and counts what it loses.

Reduce load with `--limit 2`, `--no-collective`, or one kind at a time.

## 8. Reading the result honestly

- A high score means "conforms to the six stated criteria, as judged by a model". It
  does not mean "true".
- If one model is shared by all six members, agreement between members is partly the
  model agreeing with itself. Say so when reporting.
- Divergence is the interesting signal. If all six answer identically, the mandate
  prompts are not doing work, and the council is decorative.
- `POSITION:` and `MEMBER ...` blocks are parsed defensively. Unparseable output scores
  zero, which will look like a bad member. Check whether it was a bad answer or a bad
  format before drawing conclusions.

## 9. If it fails

| `404 This model is unavailable for free` | free variant withdrawn | `models`, then pick another | 
| Symptom | Cause | Fix |
|---|---|---|
| `no API key found` | key not in env or `.env.local` | recheck step 1 |
| `HTTP 401/403` | key invalid or revoked | rotate at openrouter.ai |
| `HTTP 404` | model id gone | pick another `:free` id |
| `HTTP 429` | free-tier rate limit | `--limit 1`, wait, or add credit |
| All answers empty | endpoint returns nothing | try another model before blaming the engine |
| `reports/*.md` full of "failed" | outages mid-run | rerun with fewer queries |

## 10. Using a different endpoint (LoreBary, Chutes, AI Studio, a local proxy)

The client speaks the OpenAI chat-completions shape, so any compatible host works.
Point it at the endpoint instead of OpenRouter's:

```bash
python3 -m council_engine.cli run --provider openrouter \
  --base-url "https://api.lorebary.com/openrouter" \
  --models "<model name exactly as that provider writes it>" \
  --kinds logical --limit 1 --name via-proxy
```

Or set it once: `export COUNCIL_BASE_URL="https://api.lorebary.com/openrouter"`.

Accepted forms: a full `.../chat/completions` URL, a base ending in `/api/v1` or `/v1`
(`/chat/completions` is appended), or a bare host (defaults to `/api/v1/chat/completions`).
Non-http schemes are rejected.

**Not recommended for this project.** Proxies like LoreBary are built for roleplay:
they inject lorebook and persona context, rewrite style, and apply formatting *after*
the model replies. Each of those alters the answers being scored, so the ranking would
measure the proxy's prompt layer, not the six mandates. It also puts an extra party in
the path of a run whose whole point is auditability. Use it only if you have no other
egress, and record the base URL in the report.

### Reasoning models and ranking token budgets

Reasoning can consume output tokens before any answer is returned. Since
v0.01.009, `--max-tokens` applies to ranking calls as well as the other phases;
the OpenRouter provider caps requests at 4096 tokens. A larger budget is not a
guarantee that a model will return usable or correctly formatted scores. Inspect
failures and the rankings before treating a run as complete. Existing recordings
without an explicit ranking budget replay using their original 500-token cap;
replay reproduces their failures rather than rerunning them.
