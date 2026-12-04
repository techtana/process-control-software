"""``mfg-service``: run the site service, check its configuration, create the first admins."""

from __future__ import annotations

import argparse
import logging
import sys

from .config import ConfigError, load


def _config(args):
    try:
        return load(args.config)
    except ConfigError as exc:
        sys.exit(f"error: {exc}")


def cmd_check(args) -> int:
    cfg = _config(args)
    problems = cfg.check()
    for p in problems:
        print(f"problem: {p}")
    if not problems:
        print(f"ok: site folder {cfg.site_folder}, sign-in {cfg.auth.mode}, "
              f"equipment {cfg.equipment}, {len(cfg.dispatch)} auto-dispatch entries")
    return 1 if problems else 0


def cmd_bootstrap(args) -> int:
    from .runner import open_site
    cfg = _config(args)
    admins = {}
    for item in args.admin:
        uid, _, name = item.partition("=")
        if not uid or not name:
            sys.exit(f"error: --admin takes USER_ID=Display Name, got {item!r}")
        admins[uid.strip()] = name.strip()
    site = open_site(cfg)
    try:
        for acct in site.access.bootstrap(admins):
            print(f"created administrator {acct.user_id}")
    except Exception as exc:          # noqa: BLE001 - report and exit
        sys.exit(f"error: {exc}")
    finally:
        site.close()
    return 0


def cmd_backup(args) -> int:
    """A consistent copy of the site database, safe while the service runs.

    It opens the database read-only and uses SQLite's online backup, which
    copies a consistent snapshot while the service keeps writing.
    """
    import sqlite3
    cfg = _config(args)
    src = cfg.site_folder / "site.db"
    if not src.exists():
        sys.exit(f"error: {src} does not exist")
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    target = sqlite3.connect(args.to)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    print(f"backed up {src} to {args.to}; copy the traces folder "
          f"{cfg.site_folder / 'traces'} separately")
    return 0


def cmd_migrate(args) -> int:
    from mfg_runtime import migrate_to_sqlite
    cfg = _config(args)
    try:
        counts = migrate_to_sqlite(cfg.site_folder)
    except Exception as exc:          # noqa: BLE001 - report and exit
        sys.exit(f"error: {exc}")
    for name, n in counts.items():
        print(f"{name}: {n} records")
    print("done; the old files were renamed to *.jsonl.migrated")
    return 0


def cmd_run(args) -> int:
    import uvicorn
    from .app import build
    cfg = _config(args)
    problems = cfg.check()
    if problems:
        sys.exit("cannot start:\n- " + "\n- ".join(problems))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = build(cfg)
    try:
        # One worker only: the site folder has a single writer.
        uvicorn.run(app, host=cfg.host, port=cfg.port, workers=1,
                    proxy_headers=True, forwarded_allow_ips=args.trusted_proxy)
    finally:
        app.state.runner.close()
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mfg-service", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for name, fn, text in [("run", cmd_run, "start the service"),
                           ("check-config", cmd_check, "check the configuration and secrets"),
                           ("bootstrap", cmd_bootstrap, "create the first administrators"),
                           ("backup", cmd_backup, "copy the site database, even while running"),
                           ("migrate-storage", cmd_migrate,
                            "move a site's JSON-lines logs into site.db")]:
        sp = sub.add_parser(name, help=text)
        sp.add_argument("--config", required=True, help="path to site.toml")
        sp.set_defaults(fn=fn)
        if name == "bootstrap":
            sp.add_argument("--admin", action="append", required=True,
                            help="USER_ID=Display Name; give at least two")
        if name == "backup":
            sp.add_argument("--to", required=True, help="path of the copy to write")
        if name == "run":
            sp.add_argument("--trusted-proxy", default="127.0.0.1",
                            help="address of the reverse proxy whose X-Forwarded headers "
                                 "are trusted")
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
