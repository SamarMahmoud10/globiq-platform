"""Command line for ADI-01/02/03 (run from services/document-processor).

    python -m adi config
    python -m adi preview excel --demo | --result reconciliation.json [--workbooks A.xlsx B.xlsx] [--lang en|ar] [--detail summary|detailed] [--data-class synthetic|authorized_real]
    python -m adi preview pdf   --demo | --report report.json
    python -m adi send    excel|pdf  (same sources)  --approve <digest> [--send]
    python -m adi smoke-test [--kind excel|pdf] [--approve <digest>] [--send]
    python -m adi status [--key K | --sid SM...]   |   python -m adi list   |   python -m adi resolve --key K --sent|--not-sent
    python -m adi reflect excel|pdf (same sources) [--manual-field po --manual-total 53] [--approve <digest> [--send] [--accept-unreviewed]]     (ADI-03; needs LLM_ENABLED and REFLECTION_ENABLED)
    python -m adi llm-smoke [--authorize-live]                                                                                                  (ADI-03; one synthetic request, only with the flag)

Safe by default: nothing leaves the machine unless NOTIFICATIONS_ENABLED=true, NOTIFICATION_DRY_RUN=false, NOTIFICATION_PROVIDER=twilio_whatsapp, the content digest is approved
AND --send is given. Only `reflect` (with LLM_ENABLED=true and REFLECTION_ENABLED=true) and `llm-smoke --authorize-live` can reach a model; every other command never loads the LLM code.
"""
import argparse
import json
import os
import sys

from . import config as C
from .delivery import build_report, deliver, load_json, make_service, service_for_entry, to_message
from .notifications import approve
from .notifications.service import (ACCEPTED, AMBIGUOUS, DELIVERED, DUPLICATE_BLOCKED, LEDGER_UNAVAILABLE, REFUSED_APPROVAL, REFUSED_OUTBOUND, REFUSED_RECIPIENT, SIMULATED,
                                    SKIPPED_DISABLED)
from .privacy import violations
from .reports import ReportOptions, ReportRefused
from .reports.common import ReportError

EXIT_OK, EXIT_REFUSED, EXIT_NOT_APPROVED, EXIT_PROVIDER, EXIT_UNREVIEWED, EXIT_USAGE = 0, 2, 3, 4, 5, 64


def _env(args):
    env = dict(os.environ)
    if getattr(args, "env_file", None):
        env.update({k: v for k, v in C.parse_env_file(args.env_file).items() if v != ""})     # a blank line in the file never erases a real environment value
    return env


def _options(args):
    return ReportOptions(language=args.lang, detail_level=args.detail, data_class=args.data_class, max_findings=args.max_findings, opaque_refs=args.opaque_refs)


def _source(args):
    """-> (kind, data, blobs, data_class). Real files need an explicit data class; the demo is synthetic by construction."""
    kind = args.kind
    if args.demo:
        from . import demo
        if kind == "excel":
            data, blobs = demo.excel_demo_result()
            return kind, data, blobs, "synthetic"
        return kind, demo.pdf_demo_report(), None, "synthetic"
    path = args.result if kind == "excel" else args.report
    if not path:
        raise C.ConfigError("give --demo or %s" % ("--result" if kind == "excel" else "--report"))
    if not args.data_class_given:
        raise C.ConfigError("real results need an explicit --data-class (synthetic or authorized_real): say whether this data may be sent to WhatsApp")
    blobs = None
    if kind == "excel" and args.workbooks:
        from pathlib import Path
        blobs = {"a": Path(args.workbooks[0]).read_bytes(), "b": Path(args.workbooks[1]).read_bytes()}
    return kind, load_json(path), blobs, args.data_class


def _manual(args):
    """--manual-field po|received|outstanding with --manual-total <number> -> ManualFigure, or None."""
    field, total = getattr(args, "manual_field", None), getattr(args, "manual_total", None)
    if field is None and total is None:
        return None
    if field is None or total is None or args.kind != "excel":
        raise C.ConfigError("--manual-field and --manual-total go together and apply to the Excel report only")
    from decimal import Decimal, InvalidOperation
    from .reports import ManualFigure
    try:
        amount = Decimal(total)
    except InvalidOperation:
        raise C.ConfigError("--manual-total must be a number")
    if not amount.is_finite():
        raise C.ConfigError("--manual-total must be a number")
    return ManualFigure({"po": "XR-AMT-PO", "received": "XR-AMT-RECEIVED", "outstanding": "XR-AMT-OUTSTANDING"}[field], amount)


def _bundle(args):
    kind, data, blobs, data_class = _source(args)
    args.data_class = data_class
    return build_report(kind, data, _options(args), blobs, _manual(args))


def _print_bundle(b):
    v = b.verification
    print("verification  %s  (%d/%d checks passed, %d open items, %d notes)" % (v.status, v.passed_count, len(v.checks), len(v.unresolved), len(v.notes)))
    for c in v.checks:
        print("   [%s] %-30s %s" % ("ok" if c.ok else "FAIL", c.id, c.detail))
    print("data class    %s" % b.options.data_class)
    print("outbound gate %s" % (", ".join(violations(b.text, "notification")) or "clear"))
    print("-" * 60)
    print(b.text)
    print("-" * 60)
    print("characters    %d     digest %s" % (len(b.text), b.content_sha256))
    print("approve with  --approve %s" % b.content_sha256[:12])


def cmd_config(args):
    cfg = C.load_config(_env(args))
    print(json.dumps(cfg.redacted(), indent=2))
    blockers = C.live_send_blockers(cfg)
    problems = C.reflection_problems(cfg)
    print("mode          %s" % C.execution_mode(cfg).describe())
    if problems:
        print("reflection    not runnable with this configuration")
        for code, why in problems:
            print("   blocked by %-22s %s" % (code, why))
    else:
        print("reflection    configured (python -m adi reflect ...; the first live request still needs your explicit command)")
    if blockers:
        print("send          no live send is possible with this configuration")
        for code, why in blockers:
            print("   blocked by %-22s %s" % (code, why))
    else:
        print("send          LIVE SEND CONFIGURED (still needs an approved digest and --send; nothing has been sent)")
    return EXIT_OK


def cmd_preview(args):
    b = _bundle(args)
    _print_bundle(b)
    return EXIT_OK


_OUTCOME_EXIT = {SIMULATED: EXIT_OK, ACCEPTED: EXIT_OK, DELIVERED: EXIT_OK, SKIPPED_DISABLED: EXIT_REFUSED, REFUSED_RECIPIENT: EXIT_REFUSED, REFUSED_OUTBOUND: EXIT_REFUSED,
                 REFUSED_APPROVAL: EXIT_NOT_APPROVED, DUPLICATE_BLOCKED: EXIT_REFUSED, LEDGER_UNAVAILABLE: EXIT_REFUSED, AMBIGUOUS: EXIT_PROVIDER}


def cmd_send(args):
    cfg = C.load_config(_env(args))
    b = _bundle(args)
    _print_bundle(b)
    return _send_flow(args, cfg, b)


def _send_flow(args, cfg, b, unreviewed=False):
    """The approval, dry-run and policy-checked delivery of an already shown report. `unreviewed` marks the fallback of a failed reflection: it needs --accept-unreviewed too."""
    n = cfg.notifications
    external = n.enabled and not n.dry_run and n.provider in ("twilio_whatsapp", "mock")
    if not args.approve:
        print("\nNOT APPROVED: nothing was sent. Read the text above, then re-run with  --approve %s" % b.content_sha256[:12])
        return EXIT_NOT_APPROVED
    if unreviewed and not getattr(args, "accept_unreviewed", False):
        print("\nREFUSED: this is the unreviewed deterministic fallback of a reflection that did not complete. Add --accept-unreviewed to confirm you want to send it; nothing was sent.")
        return EXIT_NOT_APPROVED
    try:
        approve(to_message(b, cfg), args.approve)                # the digest must be this exact content before anything is called "approved"
    except ValueError as err:
        print("\nREFUSED: %s" % err)
        return EXIT_NOT_APPROVED
    if external and not args.send:
        print("\nAPPROVED, but this configuration can transmit (provider %s). Add --send to transmit; nothing was sent." % n.provider)
        return EXIT_NOT_APPROVED
    outcome, _service = deliver(b, cfg, approve_digest=args.approve)
    print("\noutcome       %s via %s" % (outcome.status, outcome.provider))
    print("detail        %s" % outcome.detail)
    if outcome.message_sid:
        print("message id    %s   (provider acceptance is not delivery; check with: python -m adi status --key %s)" % (outcome.message_sid, outcome.ledger_key))
    if outcome.ledger_key and outcome.status != DUPLICATE_BLOCKED:
        print("ledger key    %s" % outcome.ledger_key)
    return _OUTCOME_EXIT.get(outcome.status, EXIT_PROVIDER)


def cmd_reflect(args):
    from . import reflect_commands                           # loaded only here: no other command can reach the LLM code
    return reflect_commands.run_reflect(args, C.load_config(_env(args)), _source, _manual, _options, _print_bundle, _send_flow)


def cmd_llm_smoke(args):
    from . import reflect_commands
    return reflect_commands.run_llm_smoke(args, C.load_config(_env(args)))


def cmd_smoke(args):
    args.demo, args.result, args.report, args.workbooks = True, None, None, None
    return cmd_send(args)


def cmd_status(args):
    cfg = C.load_config(_env(args))
    ledger = make_service(cfg).ledger
    key = args.key
    if args.sid and not key:
        e = ledger.find_by_sid(args.sid)
        key = e["key"] if e else None
    entry = ledger.get(key) if key else None
    if not entry:
        print("no ledger entry found")
        return EXIT_USAGE
    try:
        e = service_for_entry(cfg, entry).refresh_status(key)
    except (KeyError, ValueError, C.ConfigError) as err:
        print("cannot query: %s" % err)
        return EXIT_PROVIDER
    except Exception as err:                                   # provider errors are reported without secrets
        from .secret_values import scrub
        print("status query failed: %s" % scrub(str(err), [cfg.notifications.twilio_account_sid, cfg.notifications.twilio_auth_token])[:200])
        return EXIT_PROVIDER
    print("state %s | provider status %s | delivery %s | confirmed delivery: %s" % (e["state"], e["provider_status"], e["delivery"], "YES" if e["state"] == "DELIVERED" else "no"))
    return EXIT_OK


def cmd_list(args):
    cfg = C.load_config(_env(args))
    for e in make_service(cfg).ledger.all():
        print("%s  %-9s %-12s %-16s %s  to %s  sid %s" % (e["key"][:12], e["state"], e["kind"], e["data_class"], e["updated_at"], e["recipient_masked"], e["message_sid"] or "-"))
    return EXIT_OK


def cmd_resolve(args):
    cfg = C.load_config(_env(args))
    if args.sent == args.not_sent:
        print("give exactly one of --sent / --not-sent (after checking the Twilio console message log)")
        return EXIT_USAGE
    try:
        e = make_service(cfg).resolve(args.key, sent=args.sent)
    except (KeyError, ValueError) as err:
        print("cannot resolve: %s" % (err.args[0] if err.args else err))
        return EXIT_USAGE
    print("entry is now %s" % e["state"])
    return EXIT_OK


def _report_args(p, with_source=True):
    p.add_argument("--lang", choices=("en", "ar"), default="en")
    p.add_argument("--detail", choices=("summary", "detailed"), default="summary")
    p.add_argument("--max-findings", type=int, default=5)
    p.add_argument("--opaque-refs", action="store_true", help="replace item codes with ITEM-001 style tokens (detailed level)")
    p.add_argument("--data-class", choices=("synthetic", "authorized_real"), default=None, help="required for real results: whether this data may be sent")
    p.add_argument("--manual-field", choices=("po", "received", "outstanding"), default=None, help="excel: the amount rule a hand-reported figure refers to")
    p.add_argument("--manual-total", default=None, help="excel: a hand-reported gross figure, compared exactly with the system figure (never replaces it)")


def build_parser():
    ap = argparse.ArgumentParser(prog="adi", description="ADI-01/02/03: verified Excel / PDF reports, approved WhatsApp delivery, and (optional) bounded model-assisted reflection.")
    ap.add_argument("--env-file", help="KEY=VALUE file with ADI settings (never printed); the real environment is used otherwise")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("config").set_defaults(fn=cmd_config)
    for name, fn in (("preview", cmd_preview), ("send", cmd_send)):
        p = sub.add_parser(name)
        p.add_argument("kind", choices=("excel", "pdf"))
        p.add_argument("--demo", action="store_true", help="bundled SYNTHETIC input")
        p.add_argument("--result", help="excel: reconciliation.json")
        p.add_argument("--report", help="pdf: report.json of the Local Document Agent")
        p.add_argument("--workbooks", nargs=2, metavar=("A", "B"), help="excel: the two .xlsx files, to re-verify every evidence cell against them")
        _report_args(p)
        if name == "send":
            p.add_argument("--approve", help="the first 12+ characters of the content digest shown by preview")
            p.add_argument("--send", action="store_true", help="required to transmit when the configuration can reach a provider")
        p.set_defaults(fn=fn)
    rf = sub.add_parser("reflect", help="ADI-03: bounded model-assisted review of a verified report (needs LLM_ENABLED and REFLECTION_ENABLED)")
    rf.add_argument("kind", choices=("excel", "pdf"))
    rf.add_argument("--demo", action="store_true", help="bundled SYNTHETIC input")
    rf.add_argument("--result", help="excel: reconciliation.json")
    rf.add_argument("--report", help="pdf: report.json of the Local Document Agent")
    rf.add_argument("--workbooks", nargs=2, metavar=("A", "B"), help="excel: the two .xlsx files, to re-verify every evidence cell against them")
    _report_args(rf)
    rf.add_argument("--approve", help="the first 12+ characters of the digest of the text shown")
    rf.add_argument("--send", action="store_true")
    rf.add_argument("--accept-unreviewed", action="store_true", help="also required to send the unreviewed fallback of a reflection that did not complete")
    rf.add_argument("--record", help="write the run record (no report text, no values) to this JSON file")
    rf.set_defaults(fn=cmd_reflect)
    ls = sub.add_parser("llm-smoke", help="ADI-03: one synthetic, non-confidential request to the configured model; sends nothing unless --authorize-live")
    ls.add_argument("--authorize-live", action="store_true", help="authorise the live requests this command describes")
    ls.set_defaults(fn=cmd_llm_smoke)
    s = sub.add_parser("smoke-test", help="send the bundled SYNTHETIC report to the configured sandbox recipient")
    s.add_argument("--kind", choices=("excel", "pdf"), default="excel")
    s.add_argument("--approve")
    s.add_argument("--send", action="store_true")
    _report_args(s)
    s.set_defaults(fn=cmd_smoke)
    st = sub.add_parser("status")
    st.add_argument("--key")
    st.add_argument("--sid")
    st.set_defaults(fn=cmd_status)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    r = sub.add_parser("resolve")
    r.add_argument("--key", required=True)
    r.add_argument("--sent", action="store_true")
    r.add_argument("--not-sent", action="store_true", dest="not_sent")
    r.set_defaults(fn=cmd_resolve)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if hasattr(args, "data_class"):
        args.data_class_given = args.data_class is not None
        args.data_class = args.data_class or "synthetic"
    try:
        return args.fn(args)
    except ReportRefused as err:
        print("REFUSED: deterministic verification failed, no report was produced")
        for c in err.verification.checks:
            if not c.ok:
                print("   FAIL %s %s" % (c.id, c.detail))
        return EXIT_REFUSED
    except (C.ConfigError, ReportError) as err:
        print("CONFIG: %s" % err)
        return EXIT_USAGE
    except OSError as err:                                     # a named file or folder that cannot be read or written: say which one, never print a traceback
        print("FILE: %s (%s)" % (os.path.basename(str(err.filename or "")) or "a file", err.strerror or type(err).__name__))
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
