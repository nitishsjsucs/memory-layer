"""memoryd command line.

Daemon:   serve, dev, demo, try, fixture-capture
Agents:   connect, revoke
Memory:   ingest, search, lens, compact
User:     consent, pause, resume, forget, workflows, team
Audit:    receipts, doctor, stats, eval
Install:  service (start at login), bridge (stdio MCP for Claude Desktop), capture-args
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .config import load_settings


def _rt(settings=None, **kw):
    from .runtime import build_runtime

    return build_runtime(settings or load_settings(), notify=False, **kw)


LOG_LEVELS = ("critical", "error", "warning", "info", "debug")


def configure_logging(level: str) -> None:
    """One level for every logger in the process: memoryd's own, uvicorn's, the HTTP client's, the MCP library's.

    Set before anything else configures logging (the MCP library calls basicConfig at INFO when its server is built,
    which is then a no-op), so `--log-level warning` leaves only warnings and errors, plus the lines memoryd prints
    itself (the start line, an index upgrade). uvicorn gets the same level for its own loggers."""
    import logging

    logging.basicConfig(level=level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr,
                        force=True)
    logging.getLogger().setLevel(level.upper())


def cmd_serve(args) -> int:
    import uvicorn

    from .runtime import build_runtime
    from .server import build_app, new_console_token

    configure_logging(args.log_level)
    s = load_settings()
    rt = build_runtime(s, locked_ok=True)  # an invalid policy file: start locked, so the console can say why
    token = new_console_token()
    s.console_token_path.parent.mkdir(parents=True, exist_ok=True)
    s.console_token_path.write_text(token)
    s.console_token_path.chmod(0o600)
    rt.start_background()
    print(f"memoryd on http://{s.host}:{s.port}  (MCP at /mcp, console API at /v1)  retrieval={s.retrieval}  "
          f"policy={s.policy_path}  capture={s.capture_url}  data={s.home}", flush=True)
    state = rt.policy_state()
    if not state["valid"]:
        print(f"memoryd: started LOCKED: the policy file {state['path']} has an error: {state['error']}. Nothing is shared "
              "with agents and nothing new is stored until it is fixed; memoryd picks the fix up by itself.",
              file=sys.stderr, flush=True)
    try:
        uvicorn.run(build_app(rt, token, s.host), host=s.host, port=s.port, log_level=args.log_level, log_config=None)
    finally:
        rt.stop()
    return 0


def cmd_connect(args) -> int:
    from .clients import ClientRegistry
    from .connect import connect_text, install

    s = load_settings()
    token = ClientRegistry(s.clients_path).mint(args.client_id, args.name)
    if args.install:
        try:
            print(install(args.install, token, s.host, s.port, claude_scope=args.scope))
        except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as e:
            print(f"Could not write the {args.install} config: {e}. Paste it yourself:", file=sys.stderr)
            print(connect_text(args.client_id, token, s.host, s.port))
            return 1
        print(f"Agent '{args.client_id}' is registered; its token is stored only as a hash in {s.clients_path}.")
        return 0
    print(connect_text(args.client_id, token, s.host, s.port))
    return 0


def cmd_service(args) -> int:
    import plistlib

    from . import service

    s = load_settings()
    which = [args.only] if args.only else ["memoryd", "capture"]
    if args.action == "install":
        if args.dry_run:
            for name in which:
                print(f"# {service.LABELS[name]}.plist")
                print(plistlib.dumps(service.plists(s.home)[name]).decode())
            return 0
        if "capture" in which and not (s.home.parent.exists() and (service.REPO_ROOT / "capture" / "bin" / "capture-service").exists()):
            print("Build the capture service first: capture/build.sh", file=sys.stderr)
            return 2
        for line in service.install(s.home, which):
            print(line)
        if "capture" in which:
            print("macOS will ask for Screen Recording, Microphone and Accessibility for capture-service the first time.")
        return 0
    if args.action == "uninstall":
        for line in service.uninstall(which):
            print(line)
        return 0
    for line in service.status(which):
        print(line)
    return 0


def cmd_eval(args) -> int:
    from pathlib import Path

    if args.verifier:
        from .verifier_eval import run_verifier_eval

        run_verifier_eval(Path(args.out) if args.out else None, seed=args.seed)
        if args.out:
            print(f"Wrote {args.out}/verifier.md and verifier.json")
        return 0

    from .embed import load_embedder
    from .evaluation import run_eval

    embedder = None if args.keyword_only else load_embedder("hybrid")
    run_eval(Path(args.out) if args.out else None, seed=args.seed, embedder=embedder)
    if args.out:
        print(f"Wrote {args.out}/report.md, results.json and per_query.json")
    return 0


def cmd_bridge(args) -> int:
    from .bridge import run_bridge

    return run_bridge()


def cmd_revoke(args) -> int:
    from .clients import ClientRegistry

    ok = ClientRegistry(load_settings().clients_path).revoke(args.client_id)
    print(f"Revoked '{args.client_id}'. Its next request will be denied." if ok else f"No agent called '{args.client_id}'.")
    return 0 if ok else 1


def format_receipt(r: dict) -> str:
    rel = len(r.get("released", []))
    wh = (r.get("withheld") or {}).get("count", 0)
    masked = ", ".join(f"{k} {v}" for k, v in (r.get("masked") or {}).items()) or "none"
    if r.get("tool") == "my_access":
        tail = "listed its access" if r.get("decision") == "allow" else r.get("reason", "")
    elif r.get("decision") == "allow":
        via = f" · via {r['grant']}" if str(r.get("grant", "")).startswith("consent:") else ""
        tail = f"shared {rel} · masked {masked} · withheld {wh}{via}"
    elif r.get("decision") == "pending":
        tail = f"asked the user ({r.get('consent_id')})"
    else:
        tail = r.get("reason", "")
    return (f"#{r['seq']:<4} {r.get('ts', '')[:19]}  {r.get('client_id', ''):<15} {r.get('tool', ''):<14} {r.get('purpose', '-'):<14} "
            f"{r.get('decision', ''):<8} {tail}  ({r.get('latency_ms', 0)} ms)")


def cmd_receipts(args) -> int:
    from .ledger import Ledger
    from pathlib import Path

    store = Ledger(load_settings().ledger_path).receipts
    if args.verify:
        v = store.verify()
        print(f"Receipt chain verified: {v.count} receipts. Head {v.head[:16]}…" if v.ok else f"Receipt chain BROKEN at #{v.first_bad_seq}: {v.detail}")
        return 0 if v.ok else 1
    if args.export:
        n = store.export_jsonl(Path(args.export))
        print(f"Wrote {n} receipts to {args.export}")
        return 0
    for r in store.read(args.tail):
        print(format_receipt(r))
    return 0


def cmd_doctor(args) -> int:
    from .doctor import run_doctor

    return run_doctor(load_settings())


def cmd_fixture_capture(args) -> int:
    import uvicorn

    from .fixture_capture import WEEK_FIXTURE, build_fixture_app

    key = args.key or os.environ.get("MEMORYLAYER_CAPTURE_KEY")
    if not key:
        print("Set --key or MEMORYLAYER_CAPTURE_KEY (the fixture requires a bearer key, like the real API).", file=sys.stderr)
        return 2
    app = build_fixture_app(key, extra=(WEEK_FIXTURE,) if args.week else ())
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def cmd_demo(args) -> int:
    from .demo import run_demo

    return run_demo(keep=args.keep, retrieval=args.retrieval)


def cmd_dev(args) -> int:
    from .demo import run_dev

    return run_dev(home=args.home, port=args.port, keep=args.keep, console=args.console or args.open, open_browser=args.open)


def cmd_try(args) -> int:
    """Make a sandbox agent call memoryd over MCP, as the real agent would (for live demos)."""
    import asyncio
    from pathlib import Path

    from .demo import _call, _show

    home = Path(args.home).expanduser()
    tok_file = home / "run" / "dev-agent-tokens.json"
    if not tok_file.exists():
        print(f"No sandbox agent tokens in {tok_file}. Start `memoryd dev` first.", file=sys.stderr)
        return 2
    tokens = json.loads(tok_file.read_text())
    token = tokens.get(args.agent, "ml_not-a-real-token")
    names = {"cursor": "Cursor", "claude_desktop": "Claude Desktop"}
    url = f"http://127.0.0.1:{args.port}/mcp"
    who = names.get(args.agent, args.agent)
    if args.purpose == "access" or args.tool == "access":
        print(json.dumps(asyncio.run(_call(url, token, "my_access", {})), indent=2))
        return 0
    if args.tool == "request":
        out = asyncio.run(_call(url, token, "request_access", {"purpose": args.purpose, "reason": args.query}))
        _show(f"{who} requests access", who, args.purpose, args.query, out)
        return 0
    call = {"purpose": args.purpose}
    if args.time_range:
        call["time_range"] = args.time_range
    if args.tool == "recent":
        out = asyncio.run(_call(url, token, "recent_activity", call))
        _show(f"{who} asks what you were just doing", who, args.purpose, "(recent activity)", out)
        return 0
    out = asyncio.run(_call(url, token, "search_memory", {**call, "query": args.query}))
    _show(f"{who} asks", who, args.purpose, args.query, out)
    return 0


def cmd_capture_args(args) -> int:
    """One flag or value per line, for capture/run.sh: the policy's exclusions as the capture service's ignore flags."""
    from .capture import capture_args
    from .policy import load_policy

    s = load_settings()
    for a in capture_args(load_policy(s.policy_path).ingest.exclude):
        print(a)
    return 0


def cmd_ingest(args) -> int:
    rt = _rt()
    rep = rt.ingest_now()
    print(json.dumps(rep, indent=2))
    return 1 if rep["errors"] else 0


def cmd_compact(args) -> int:
    from .index import MemoryIndex

    s = load_settings()
    sim = args.similarity
    if sim is None:
        from .policy import load_policy

        sim = load_policy(s.policy_path).ingest.merge_similarity or 0.9
    out = MemoryIndex(s.index_path).compact(sim)
    print(f"Merged {out['merged']} near-duplicate moments: {out['moments_before']} → {out['moments_after']} moments, "
          f"{out['chunks_before']} → {out['chunks_after']} chunks. New lines were kept; vectors for them are added on the next ingest.")
    return 0


def cmd_search(args) -> int:
    from .db import iso

    rt = _rt()
    total, rows = rt.index.owner_search(args.query, source=args.source, limit=args.limit)
    print(f"{total} moment(s)")
    for r in rows:
        m = r.moment
        who = m.app or m.speaker or ""
        print(f"  #{r.id:<5} {iso(m.ts)}  {m.source:<6} {who[:18]:<18} {m.text[:110]}")
    return 0


def cmd_lens(args) -> int:
    rt = _rt()
    out = rt.gate.lens(args.agent, args.purpose, q=args.query, time_range=args.time_range)
    out.pop("moments", None)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def cmd_consent(args) -> int:
    from .consent import ConsentError
    from .policy import scope_lines

    rt = _rt()
    q, now = rt.ledger.consent, rt.clock()
    try:
        if args.action == "list":
            rows = q.list(args.status, now)
            if not rows:
                print(f"No {args.status} consent requests." if args.status != "all" else "No consent requests.")
            for c in rows:
                print(f"{c['id']}  {c['status']:<8} {c['client_id']:<15} {c['purpose']:<14} asked {c['requested_at']} ×{c['requests']}"
                      + (f"  until {c['expires_at']}" if c["expires_at"] else ""))
                for line in scope_lines(q.grant_of(c)):
                    print(f"      {line}")
            return 0
        if not args.id:
            print("Give a consent id (see `memoryd consent list`).", file=sys.stderr)
            return 2
        if args.action == "approve":
            c = q.approve(args.id, args.duration, now)
        elif args.action == "deny":
            c = q.deny(args.id, now)
        else:
            c = q.revoke(args.id, now)
    except KeyError:
        print(f"No consent request {args.id}.", file=sys.stderr)
        return 1
    except ConsentError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(f"{c['id']} is now {c['status']}" + (f" until {c['expires_at']}" if c["status"] == "approved" else ""))
    return 0


def _forget_via_daemon(s, start, end) -> tuple[str, dict | str | None]:
    """Ask the memoryd that serves this data folder to forget, through its Control API.

    The daemon must do it when it runs: it stops its workflow agents first, its in-memory state cannot write the range
    back afterwards, and its locks are the ones that matter. Returns ("daemon", result) when it did, ("none", None)
    when nothing answers on its port, and ("refused", message) when something answered but did not do it (then this
    command must not forget on its own either, or the two would race).
    """
    import httpx

    url = f"http://{s.host}:{s.port}/v1/forget"
    tok = s.console_token_path
    token = tok.read_text(encoding="utf-8").strip() if tok.exists() else ""
    try:
        r = httpx.post(url, json={"from": start.isoformat(), "to": end.isoformat()},
                       headers={"Authorization": f"Bearer {token}"}, timeout=httpx.Timeout(600.0, connect=3.0))
    except httpx.ConnectError:
        return "none", None
    except httpx.TimeoutException:
        return "refused", (f"memoryd at {url} did not answer in time; it may still be forgetting. "
                           "Check the receipts (`memoryd receipts`) before running this again.")
    except httpx.HTTPError as e:
        return "refused", f"could not reach memoryd at {url}: {e}"
    if r.status_code == 200:
        return "daemon", r.json()
    if r.status_code == 401:
        return "refused", (f"a memoryd answers on {s.host}:{s.port} but does not accept the console token in {tok}, so it "
                           "serves another data folder (the sandbox?). Stop it, or set MEMORYLAYER_PORT to the port of "
                           f"the memoryd that uses {s.home}.")
    try:
        err = r.json().get("error")
    except ValueError:
        err = r.text[:200]
    return "refused", f"memoryd refused the forget ({r.status_code}): {err}"


def cmd_forget(args) -> int:
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone

    from .capture import parse_ts

    s = load_settings()
    now = datetime.now(timezone.utc)
    if args.last:
        unit = args.last[-1]
        n = int(args.last[:-1])
        delta = {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}.get(unit)
        if delta is None:
            print("--last takes a number and m, h or d, e.g. 15m, 2h, 1d", file=sys.stderr)
            return 2
        start, end = now - delta, now
    elif args.start and args.end:
        start, end = parse_ts(args.start), parse_ts(args.end)
    else:
        print("Give --last (15m, 2h, 1d) or --from and --to.", file=sys.stderr)
        return 2
    if not args.yes:
        answer = input(f"Permanently delete everything from {start.astimezone():%Y-%m-%d %H:%M} to {end.astimezone():%H:%M} "
                       "in Memory Layer and the capture service? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return 1
    how, out = _forget_via_daemon(s, start, end)
    if how == "refused":
        print(f"Nothing deleted: {out}", file=sys.stderr)
        return 1
    if how == "none":  # no memoryd running: nothing else holds the data, so this process does it
        out = _rt(replace(s, search="keyword")).forget(start, end)  # keyword: Forget needs no embedding model
    cap = out["capture"] if out["capture"] is not None else f"not deleted ({out['capture_error']}); ingest will skip this range"
    print(f"Forgot {out['index']['moments']} moments from the index; capture service: {cap}. Receipt #{out['receipt_id']}.")
    if out["index"].get("scrubbed") is False:
        print("The deleted text is still in the index's write-ahead log; memoryd removes it on its next ingest pass.")
    print(f"Done by the running memoryd at {s.host}:{s.port}." if how == "daemon"
          else "No memoryd was running, so this command did it itself.")
    return 0


def cmd_pause(args) -> int:
    rt = _rt()
    st = rt.ledger.pause.pause(rt.clock(), args.minutes)
    print(("Paused until you resume." if st["paused_until"] is None else f"Paused until {st['paused_until']}.")
          + " Agents are refused now; a running memoryd stops the capture service's recording within 5 seconds.")
    return 0


def cmd_resume(args) -> int:
    _rt().ledger.pause.resume()
    print("Resumed.")
    return 0


def cmd_stats(args) -> int:
    import threading
    import time

    from .sampler import Sampler, pid_listening_on

    s = load_settings()
    ml_pid = pid_listening_on(s.port)
    smp = Sampler.for_settings(s.capture_url)
    smp.targets["memoryd"] = lambda: ml_pid
    smp.sample()
    stop = threading.Event()
    print(f"Sampling memoryd (pid {ml_pid or 'not running'}) and the capture service for {args.seconds} s…", flush=True)
    end = time.time() + args.seconds
    while time.time() < end and not stop.wait(args.interval):
        smp.sample()
    for name, summ in smp.summary().items():
        if summ is None:
            print(f"  {name:<8} not running")
        else:
            print(f"  {name:<8} CPU mean {summ['cpu_pct_mean']}% of a core (p95 {summ['cpu_pct_p95']}%, {summ['cpu_pct_machine_mean']}% of the machine)"
                  f" · memory max {summ['rss_mb_max']} MB · {summ['samples']} samples")
    return 0


def _console(args):
    """(base URL, headers) for a running memoryd's console API, from its data folder's console token."""
    from pathlib import Path

    s = load_settings()
    home = Path(args.home).expanduser() if args.home else s.home
    port = args.port or s.port
    tok = home / "run" / "console.token"
    if not tok.exists():
        raise SystemExit(f"No console token in {tok}. Is memoryd running (memoryd serve, or memoryd dev for the sandbox)?")
    return f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {tok.read_text().strip()}"}


def _follow(base, headers, http) -> dict:
    """Print the agents' activity until the run ends; returns the final run state."""
    import time

    seen = 0
    while True:
        st = http.get(f"{base}/v1/workflows/agents", headers=headers, timeout=10).json()
        run = st.get("run") or {}
        for ev in (run.get("activity") or [])[seen:]:
            mark = {"complete": "✓", "error": "!", "running": "·"}.get(ev.get("status"), "·")
            print(f"  {mark} {ev['task']:<8} {ev['label']}" + (f" — {ev['detail'][:160]}" if ev.get("detail") else ""), flush=True)
        seen = len(run.get("activity") or [])
        if not st.get("running") and run.get("state") not in ("queued", "processing"):
            return run
        time.sleep(1.0)


def cmd_workflows(args) -> int:
    import httpx

    base, headers = _console(args)
    http = httpx.Client()
    try:
        if args.action == "status":
            st = http.get(f"{base}/v1/workflows/agents", headers=headers, timeout=10).json()
            run = st.get("run") or {}
            print(f"automatic updates: {'on' if st['settings']['enabled'] else 'off'} · model {st['settings']['model']} · "
                  f"catalog revision {st['catalogRevision']} · checked through {st.get('checkedThrough') or 'never'}")
            print(f"last run: {run.get('state', 'none')} {run.get('error') or ''}".rstrip())
            for d in st["drafts"]:
                print(f"  draft {d['id'][:8]} {d['status']:<10} {d.get('assignee') or '':<9} {d.get('title') or ''}")
            wf = http.get(f"{base}/v1/workflows", headers=headers, timeout=10).json()
            for w in wf["workflows"]:
                print(f"  workflow {w['id'][3:11]} {(w.get('quality') or {}).get('grade', ''):<8} {w['title']}")
            return 0
        if args.action == "stop":
            print(http.post(f"{base}/v1/workflows/agents/stop", headers=headers, json={}, timeout=30).json().get("state"))
            return 0
        if args.model:
            http.post(f"{base}/v1/workflows/agents/settings", headers=headers, json={"model": args.model}, timeout=10).raise_for_status()
        if args.action == "run":
            r = http.post(f"{base}/v1/workflows/agents/run", headers=headers, json={"trigger": "manual"}, timeout=10)
        elif args.action == "replay":
            r = http.post(f"{base}/v1/demo/workflows/replay", headers=headers, json={"pace": args.pace}, timeout=10)
        else:  # record
            r = http.post(f"{base}/v1/demo/workflows/record", headers=headers, json={"model": args.model or "opus"}, timeout=10)
        if r.status_code == 404:
            print("That needs the sandbox: start it with `memoryd dev --week`.", file=sys.stderr)
            return 2
        r.raise_for_status()
        run = _follow(base, headers, http)
        print(f"{run.get('state')}: {run.get('error') or 'done'}  changes {json.dumps(run.get('changes') or {})}")
        if args.action == "record" and run.get("state") == "complete" and not args.no_drafts:
            _record_drafts(base, headers, http)
        return 0 if run.get("state") == "complete" else 1
    finally:
        http.close()


def _record_drafts(base, headers, http) -> None:
    """Draft a skill and a guide for each workflow with the same model, and save them for the sandbox's replay."""
    from .runtime import Runtime

    out: dict = {}
    for w in http.get(f"{base}/v1/workflows", headers=headers, timeout=10).json()["workflows"]:
        for kind in ("skill", "sop"):
            print(f"  drafting {kind} for {w['title']}…", flush=True)
            r = http.post(f"{base}/v1/workflows/{w['id']}/draft", headers=headers, json={"kind": kind}, timeout=400)
            if r.status_code != 200:
                print(f"    skipped: {r.text[:200]}")
                continue
            d = {k: v for k, v in r.json().items() if k not in ("workflowId", "workflowRevision", "createdAt", "by", "installed")}
            if kind == "skill":  # the source note is added again on replay
                d["instructions"] = d["instructions"].split("\n\n## Memory Layer source")[0]
            out.setdefault(w["title"], {})[kind] = d
    Runtime.WORKFLOW_DRAFTS.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"saved {len(out)} workflows' drafts to {Runtime.WORKFLOW_DRAFTS}")


def _team_rt(args):
    """A runtime on the chosen data folder, without the embedding model (team commands never search memory)."""
    from dataclasses import replace
    from pathlib import Path

    s = load_settings()
    s = replace(s, home=Path(args.home).expanduser() if args.home else s.home, search="keyword", ingest_interval=0)
    return _rt(s)


def _team_options(args) -> dict:
    from pathlib import Path

    blocks = {b: True for b in (args.with_blocks or "").split(",") if b}
    blocks.update({b: False for b in (args.without_blocks or "").split(",") if b})
    opts: dict = {"blocks": blocks} if blocks else {}
    if args.edits:
        opts["edits"] = json.loads(Path(args.edits).expanduser().read_text(encoding="utf-8"))
    if args.project:
        opts["project"] = args.project
    return opts


def _ask(question: str, yes: bool) -> bool:
    """A yes/no confirmation. No answer (end of input, or Ctrl-C) is a no."""
    if yes:
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print("\nNo answer: taken as no.", file=sys.stderr)
        return False


def cmd_team(args) -> int:
    from .team import NOTICE, TeamError

    rt = _team_rt(args)
    t = rt.team
    a = args.team_action
    out = None
    try:
        if a == "identity":
            ident = t.identity()
            if ident is None and args.name:
                ident = t.create_identity(args.name)
            if ident is None:
                print("No team identity yet. Create one with: memoryd team identity --name \"Your name\"", file=sys.stderr)
                return 1
            out = ident
            if not args.json:
                print(f"{ident['name']}  member {ident['member_id']}\nfingerprint  {ident['fingerprint']}\n"
                      "Read the fingerprint to a teammate (in person or on a call) before they pin you.")
        elif a in ("create", "join"):
            if t.identity() is None:
                if not args.as_name:
                    print("Create your team identity first (memoryd team identity --name ...), or pass --as NAME.", file=sys.stderr)
                    return 1
                t.create_identity(args.as_name)
            out = t.create_space(args.path, args.name) if a == "create" else t.join_space(args.path)
            if not args.json:
                print(f"{'Created' if a == 'create' else 'Joined'} space {out['name']} ({out['id']}) in {out['path']}.\n"
                      "Nobody can read your items, and you read nobody's, until you pin each other: memoryd team members")
        elif a == "spaces":
            out = t.spaces()
            if not args.json:
                for s in out:
                    print(f"{s['id'][:8]}  {s['name']:<24} pinned {s['pinned']}  shared {s['shared']}  "
                          f"{'' if s['reachable'] else '(not reachable) '}{s['path']}")
                if not out:
                    print("No spaces yet: memoryd team create PATH --name NAME, or memoryd team join PATH")
        elif a == "members":
            out = t.members(args.space)
            if not args.json:
                for m in out["members"]:
                    state = "you" if m["me"] else "card changed: pin again to accept" if m["card_changed"] else \
                        "pinned (card no longer in the folder)" if m["card_missing"] else "pinned" if m["pinned"] else "not pinned"
                    print(f"{m['member_id'][:8]}  {m['name']:<24} {m['fingerprint']}  {state}")
                for r in out["rejected"]:
                    print(f"  rejected {r['file']}: {r['reason']}")
        elif a == "pin":
            ms = {m["member_id"]: m for m in t.members(args.space)["members"]}
            hit = [m for k, m in ms.items() if k.startswith(args.member.replace(" ", "").lower())]
            if len(hit) != 1:
                print("No single member matches that id.", file=sys.stderr)
                return 1
            m = hit[0]
            n = sum(1 for s in t.shared() if not args.space or s["space"].startswith(args.space))
            print(f"{m['name']}\nfingerprint  {m['fingerprint']}\nCompare it with them before pinning. Once pinned, you read their "
                  f"items, and your items here ({n}) are sealed for them too.")
            if not _ask(f"Pin {m['name']}?", args.yes):
                print("Not pinned.")
                return 1
            out = t.pin(args.space, m["member_id"])
            if not args.json:
                print(f"Pinned {m['name']}. Re-wrapped {len(out['rewrapped'])} of your items for them"
                      + (f" (receipt #{out['receipt_id']})." if out["receipt_id"] else "."))
        elif a == "unpin":
            out = t.unpin(args.space, args.member)
            if not args.json:
                print(f"Unpinned {out['member']['name']}: {out['removed_from_library']} of their items left your library; your "
                      f"{len(out['rewrapped'])} items here are no longer sealed for them. What they already read stays with them.")
        elif a == "share":
            if args.what == "note":
                source = {"kind": "note", "type": args.type, "project": args.project, "text": args.text}
                if args.state:
                    source["state"] = args.state
                if args.to:
                    source["to"] = args.to
                opts = {}
            else:
                if not args.id:
                    print(f"Name the {args.what}'s workflow id.", file=sys.stderr)
                    return 2
                source = {"kind": args.what, "id": args.id}
                opts = _team_options(args)
            pv = t.preview(args.space, source, opts)
            if args.json and args.yes:
                pass
            else:
                print(pv["rendering"])
                print("—" * 60)
                for b in pv["blocks"]:
                    if b["available"]:
                        print(f"  [{'x' if b['included'] else ' '}] {b['id']:<18} {b['label']}{'  (edited)' if b['edited'] else ''}")
                masks = ", ".join(f"{k} {v}" for k, v in sorted(pv["mask_counts"].items())) or "nothing"
                names = ", ".join(r["name"] for r in pv["recipients"]) or "nobody yet (pin teammates first)"
                print(f"{pv['size']} bytes of {pv['limit']} · masked: {masks} · quotes included: {len(pv['quotes'])}\n"
                      f"{'Updates' if pv['update'] else 'New item'} in {pv['space_name']}, sealed for you and: {names}\n{NOTICE}")
            if pv["too_large"]:
                print("Too large to share: turn some blocks off.", file=sys.stderr)
                return 1
            if not _ask("Share exactly this?", args.yes):
                print("Nothing shared.")
                return 1
            out = t.share(args.space, source, opts, confirm=pv["confirm"])
            if not args.json:
                print(f"Shared {out['kind']} {out['item_id']} (version {out['version']}, {out['size']} bytes). Receipt #{out['receipt_id']}.")
        elif a == "withdraw":
            if not _ask("Withdraw this item? Every Memory Layer deletes its copy on its next scan.", args.yes):
                print("Nothing withdrawn.")
                return 1
            out = t.withdraw(args.item)
            if not args.json:
                print(f"Withdrew {out['item_id']}. Receipt #{out['receipt_id']}.")
        elif a == "shared":
            out = t.shared(args.space)
            if not args.json:
                for s in out:
                    print(f"{s['id'][:8]}  v{s['version']:<3} {s['kind']:<9} {s['size']:>7} B  {s['updated_at']}  {s['title'] or ''}")
                    if s["changed_since_shared"]:
                        print(f"          changed since you shared it ({s['change']['detail']}): teammates keep the version you "
                              "shared; review it and share it again to update them")
        elif a == "scan":
            out = t.scan(args.space)
            if not args.json:
                for r in out["spaces"]:
                    print(f"{r['name']}: {r.get('error') or ''}added {r['added']}, updated {r['updated']}, removed {r['removed']}, "
                          f"unchanged {r['unchanged']}, rejected {len(r['rejected'])}")
                    for m in r["new_members"]:
                        print(f"  new member, not pinned: {m['name']}  {m['fingerprint']}")
                    for mid in r["changed_cards"]:
                        print(f"  {mid[:8]} signed a new card: check it with them and pin again to accept it")
                    for x in r["rejected"]:
                        print(f"  rejected {x['file']}: [{x['code']}] {x['reason']}")
        elif a == "library":
            out = t.library_items(kind=args.kind, author=args.author, project=args.project, q=args.q, space_id=args.space, limit=args.limit)
            if not args.json:
                for e in out:
                    who = "you" if e["own"] else e["author_name"]
                    print(f"{e['id'][:8]}  {e['kind']:<9} v{e['version']:<3} {who:<16} {e['title']}")
        elif a == "show":
            out = t.item(args.item)
            if out is None:
                print("No item with that id in your team library.", file=sys.stderr)
                return 1
            if not args.json:
                print(out["rendering"])
        elif a == "compare":
            out = t.compare(args.left, args.right)
            if not args.json:
                L, R = out["labels"]["left"], out["labels"]["right"]
                print(f"{L[:38]:<40}| {R[:38]}")
                for row in out["rows"]:
                    left = f"{row['left']}. {row['left_name']}" if row["left"] else ""
                    right = f"{row['right']}. {row['right_name']}" if row["right"] else ""
                    tail = f"  {row['similarity']:.2f}" if row["status"] == "both" else f"  (only {L if row['left'] else R})"
                    if row.get("timing"):
                        tail += f"  {row['timing']['difference_minutes']:+} min"
                    print(f"{left[:38]:<40}| {right[:38]:<40}{tail}")
                print(out["summary"])
    except TeamError as e:
        print(str(e), file=sys.stderr)
        return 1
    if args.json and out is not None:
        print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="memoryd", description="Memory Layer daemon: the purpose-aware privacy gate.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="run the gate (MCP + console API) on 127.0.0.1, with background ingest")
    sp.add_argument("--log-level", default="info", choices=LOG_LEVELS, type=str.lower,
                    help="for every logger, the HTTP server's and the libraries' too (default info)")
    sp.set_defaults(fn=cmd_serve)
    sp = sub.add_parser("dev", help="sample capture day + memoryd on 7341 with seeded agents, receipts and a pending consent (for the console)")
    sp.add_argument("--home", default="~/.memorylayer-dev", help="data folder (default ~/.memorylayer-dev; never your real one)")
    sp.add_argument("--port", type=int, default=7341)
    sp.add_argument("--keep", action="store_true", help="keep the sandbox's previous index, receipts and agents")
    sp.add_argument("--console", action="store_true", help="also start the console (pnpm dev on :5173) with the guided demo")
    sp.add_argument("--open", action="store_true", help="--console, and open the guided demo in your browser")
    sp.set_defaults(fn=cmd_dev)
    sp = sub.add_parser("try", help="make a sandbox agent (from `memoryd dev`) ask memoryd over MCP, live")
    sp.add_argument("agent", help="cursor, claude_desktop, or anything else for an unregistered agent")
    sp.add_argument("purpose", help="e.g. coding_help or meeting_recap; `access` calls my_access instead")
    sp.add_argument("query", nargs="?", default="why did the webhook deploy fail? signature error")
    sp.add_argument("--time-range", choices=["last_hour", "today", "last_24h", "last_7d"])
    sp.add_argument("--tool", choices=["search", "recent", "request", "access"], default="search",
                    help="search_memory (default), recent_activity, request_access (the query is the reason) or my_access")
    sp.add_argument("--home", default="~/.memorylayer-dev")
    sp.add_argument("--port", type=int, default=7341)
    sp.set_defaults(fn=cmd_try)
    sp = sub.add_parser("demo", help="run the advisor demo end to end against the sample capture day")
    sp.add_argument("--keep", action="store_true", help="keep the demo's temporary data folder")
    sp.add_argument("--retrieval", choices=["index", "capture"], default="index", help="index (Phase 1) or capture (Phase 0 post-filter baseline)")
    sp.set_defaults(fn=cmd_demo)
    sp = sub.add_parser("fixture-capture", help="serve the sample capture day on the capture API contract")
    sp.add_argument("--port", type=int, default=3030)
    sp.add_argument("--key")
    sp.add_argument("--week", action="store_true", help="also serve four earlier days of sample work (for workflow discovery)")
    sp.set_defaults(fn=cmd_fixture_capture)

    sp = sub.add_parser("connect", help="register an agent and print its MCP config")
    sp.add_argument("client_id", help="agent id used in policy.yaml, e.g. cursor or claude_desktop")
    sp.add_argument("--name", help="display name")
    sp.add_argument("--install", choices=["claude-code", "cursor", "claude-desktop"],
                    help="write the config into that agent's settings (backs up the file first)")
    sp.add_argument("--scope", default="local", choices=["local", "user", "project"], help="Claude Code scope (default: this folder only)")
    sp.set_defaults(fn=cmd_connect)
    sp = sub.add_parser("service", help="start memoryd and the capture service at login (macOS LaunchAgents)")
    sp.add_argument("action", choices=["install", "uninstall", "status"])
    sp.add_argument("--only", choices=["memoryd", "capture"])
    sp.add_argument("--dry-run", action="store_true", help="print the LaunchAgent files instead of installing them")
    sp.set_defaults(fn=cmd_service)
    sp = sub.add_parser("eval", help="run the Phase 3 evaluation on a seeded synthetic corpus and print the report")
    sp.add_argument("--out", help="also write report.md and JSON results to this folder, e.g. docs/eval")
    sp.add_argument("--seed", type=int, default=295)
    sp.add_argument("--keyword-only", action="store_true", help="skip the hybrid (embedding) system")
    sp.add_argument("--verifier", action="store_true",
                    help="instead: the workflow verifier evaluation (mutated quotes and citations; writes verifier.md and verifier.json)")
    sp.set_defaults(fn=cmd_eval)
    sp = sub.add_parser("bridge", help="stdio MCP server that forwards to memoryd (for Claude Desktop); needs MEMORYLAYER_AGENT_TOKEN")
    sp.set_defaults(fn=cmd_bridge)
    sp = sub.add_parser("revoke", help="revoke an agent's token")
    sp.add_argument("client_id")
    sp.set_defaults(fn=cmd_revoke)

    sp = sub.add_parser("capture-args", help="print the capture service's ignore flags for the policy's exclusions (used by capture/run.sh)")
    sp.set_defaults(fn=cmd_capture_args)
    sp = sub.add_parser("ingest", help="pull new moments from the capture service into memory.sqlite once")
    sp.set_defaults(fn=cmd_ingest)
    sp = sub.add_parser("compact", help="merge near-duplicate moments already in the index (same rule as at ingest)")
    sp.add_argument("--similarity", type=float, help="word overlap needed to merge (default: policy's ingest.merge_similarity)")
    sp.set_defaults(fn=cmd_compact)
    sp = sub.add_parser("search", help="search your own memory (unscoped; you are the owner)")
    sp.add_argument("query", nargs="?")
    sp.add_argument("--source", choices=["screen", "audio", "input"])
    sp.add_argument("--limit", type=int, default=20)
    sp.set_defaults(fn=cmd_search)
    sp = sub.add_parser("lens", help="see what an agent would get for a purpose (dry run, no receipt)")
    sp.add_argument("agent")
    sp.add_argument("purpose")
    sp.add_argument("query", nargs="?")
    sp.add_argument("--time-range", choices=["last_hour", "today", "last_24h", "last_7d"])
    sp.set_defaults(fn=cmd_lens)

    sp = sub.add_parser("consent", help="list, approve, deny or revoke agents' consent requests")
    sp.add_argument("action", choices=["list", "approve", "deny", "revoke"])
    sp.add_argument("id", nargs="?")
    sp.add_argument("--for", dest="duration", choices=["once", "1h", "today", "7d"], default="1h")
    sp.add_argument("--status", default="pending", choices=["pending", "approved", "denied", "expired", "revoked", "used", "all"])
    sp.set_defaults(fn=cmd_consent)
    sp = sub.add_parser("forget", help="permanently delete a time range from the index and the capture service")
    sp.add_argument("--last", help="e.g. 15m, 2h, 1d")
    sp.add_argument("--from", dest="start", help="ISO time")
    sp.add_argument("--to", dest="end", help="ISO time")
    sp.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    sp.set_defaults(fn=cmd_forget)
    sp = sub.add_parser("pause", help="deny all agent requests and stop ingest")
    sp.add_argument("--minutes", type=int, help="resume automatically after this many minutes")
    sp.set_defaults(fn=cmd_pause)
    sp = sub.add_parser("resume", help="end a pause")
    sp.set_defaults(fn=cmd_resume)

    sp = sub.add_parser("workflows", help="run, follow, stop or record Memory Layer's workflow agents (on a running memoryd)")
    sp.add_argument("action", choices=["status", "run", "stop", "record", "replay"],
                    help="record and replay need the sandbox (memoryd dev --week)")
    sp.add_argument("--model", choices=["sonnet", "opus", "haiku"], help="Claude model for the agents (record defaults to opus)")
    sp.add_argument("--pace", type=float, default=0.0, help="replay: seconds between tool calls")
    sp.add_argument("--no-drafts", action="store_true", help="record: skip drafting skills and guides")
    sp.add_argument("--home", help="memoryd's data folder (default: your real one; the sandbox is ~/.memorylayer-dev)")
    sp.add_argument("--port", type=int)
    sp.set_defaults(fn=cmd_workflows)
    sp = sub.add_parser("team", help="team spaces: your identity, members and pins, share, withdraw, scan, library, compare")
    sp.add_argument("--home", help="memoryd's data folder (default: your real one)")
    sp.add_argument("--json", action="store_true", help="print the result as JSON")
    common = argparse.ArgumentParser(add_help=False)  # --home and --json also work after the action
    common.add_argument("--home", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    tsub = sp.add_subparsers(dest="team_action", required=True)

    def tparser(name: str, **kw):
        return tsub.add_parser(name, parents=[common], **kw)

    tp = tparser("identity", help="show your team identity and fingerprint (create it with --name)")
    tp.add_argument("--name")
    for action, text in (("create", "make a folder a new team space"), ("join", "join the team space in a folder")):
        tp = tparser(action, help=text)
        tp.add_argument("path")
        if action == "create":
            tp.add_argument("--name", required=True, help="the space's name (visible to anyone who can read the folder)")
        tp.add_argument("--as", dest="as_name", help="create your identity with this name first, if you have none")
    tparser("spaces", help="list joined spaces")
    for action, text in (("members", "list the space's members, pinned or not"), ("shared", "list what you shared"),
                         ("scan", "verify and open new items, apply withdrawals, report what was rejected")):
        tp = tparser(action, help=text)
        tp.add_argument("--space")
    for action, text in (("pin", "accept a member after comparing their fingerprint"), ("unpin", "stop trusting a member")):
        tp = tparser(action, help=text)
        tp.add_argument("member", help="member id or a unique prefix of it")
        tp.add_argument("--space")
        tp.add_argument("--yes", action="store_true")
    tp = tparser("share", help="preview, confirm and share a reviewed workflow, a skill draft or a note")
    tp.add_argument("what", choices=["workflow", "skill", "note"])
    tp.add_argument("id", nargs="?", help="the workflow's id (or a unique prefix); for a skill, the workflow it was drafted from")
    tp.add_argument("--space")
    tp.add_argument("--with", dest="with_blocks", help="blocks to turn on, e.g. quotes,timing,open_questions,variable_examples")
    tp.add_argument("--without", dest="without_blocks", help="blocks to turn off, e.g. variations,handoffs")
    tp.add_argument("--edits", help="a JSON file of {block: edited value}, in the shape the preview shows")
    tp.add_argument("--project", help="the project the item belongs to (required for a note)")
    tp.add_argument("--type", choices=["decision", "status", "handoff"], default="decision", help="note type")
    tp.add_argument("--text", help="the note")
    tp.add_argument("--state", choices=["done", "in_progress", "next", "blocked"], help="a status note's state")
    tp.add_argument("--to", help="a handoff note's teammate")
    tp.add_argument("--yes", action="store_true", help="share without asking (the preview is still printed)")
    tp = tparser("withdraw", help="withdraw one of your items; every Memory Layer deletes its copy")
    tp.add_argument("item")
    tp.add_argument("--yes", action="store_true")
    tp = tparser("library", help="list items in your team library")
    tp.add_argument("--kind", choices=["workflow", "skill", "note"])
    tp.add_argument("--author")
    tp.add_argument("--project")
    tp.add_argument("-q", help="words that must all appear")
    tp.add_argument("--space")
    tp.add_argument("--limit", type=int, default=50)
    tp = tparser("show", help="show one library item in full")
    tp.add_argument("item")
    tp = tparser("compare", help="align two workflows step by step (library item ids or your workflow ids)")
    tp.add_argument("left")
    tp.add_argument("right")
    sp.set_defaults(fn=cmd_team)
    sp = sub.add_parser("receipts", help="show, verify or export the receipt chain")
    sp.add_argument("--verify", action="store_true")
    sp.add_argument("--export", metavar="FILE.jsonl")
    sp.add_argument("--tail", type=int, default=20)
    sp.set_defaults(fn=cmd_receipts)
    sp = sub.add_parser("doctor", help="check capture, keys, policy, index, receipts and agent configs")
    sp.set_defaults(fn=cmd_doctor)
    sp = sub.add_parser("stats", help="sample CPU and memory of memoryd and the capture service")
    sp.add_argument("--seconds", type=int, default=20)
    sp.add_argument("--interval", type=float, default=1.0)
    sp.set_defaults(fn=cmd_stats)

    args = p.parse_args(argv)
    from .files import private_umask

    private_umask()  # before any command creates a file: nothing memoryd writes is readable by other accounts
    from .policy import PolicyError

    try:
        return args.fn(args)
    except PolicyError as e:  # a command that needs the policy file, which is missing or invalid: say so, no traceback
        print(f"memoryd: the policy file has an error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
