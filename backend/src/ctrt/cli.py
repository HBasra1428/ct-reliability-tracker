"""``ctrt`` command-line entry point: an argparse dispatcher with per-module registration.

Adding a subcommand needs no edit to this file's logic:

1. Give your module ``register(subparsers)``. It calls ``subparsers.add_parser(name, ...)`` and
   ``parser.set_defaults(func=handler)``, where ``handler(args) -> int | None`` is the exit code.
2. Make sure your module's dotted path is in ``MODULES`` below. Each worker has a reserved line, so
   the lines never conflict. A listed module that does not exist yet is skipped, and the commands
   in ``STUBS`` that nobody has registered print "not implemented (W<n>)".
"""

import argparse
import importlib
import sys

# One module per line, in worker order. Create the module and it is picked up.
MODULES = [
    "ctrt.migrations.runner",  # W1: migrate
    "ctrt.gtfs_static.cli",  # W2: import-schedule, prune-schedules
    "ctrt.collector.cli",  # W3: collect, report
    "ctrt.ops",  # W4: check-freshness
    "ctrt.rollup.cli",  # W5: rollup, prune
    "ctrt.export.cli",  # W6: export
    "ctrt.weather.cli",  # W9: import-weather
]

# command -> (owner worker, help). Replaced automatically once a module registers the command.
STUBS = {
    "import-schedule": ("W2", "import the static GTFS schedule"),
    "prune-schedules": ("W2", "delete unreferenced schedule versions"),
    "collect": ("W3", "run the realtime collector"),
    "report": ("W3", "print collector data-quality numbers"),
    "check-freshness": ("W4", "fail if the collector has gone quiet"),
    "rollup": ("W5", "compute the daily rollups"),
    "prune": ("W5", "apply the raw-data retention policy"),
    "export": ("W6", "write the static JSON API"),
    "import-weather": ("W9", "import hourly weather"),
}


def _stub(owner: str):
    def run(args: argparse.Namespace) -> int:
        print(f"ctrt {args.command}: not implemented ({owner})", file=sys.stderr)
        return 1

    return run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctrt", description="Edmonton Transit (ETS) reliability tracker"
    )
    subparsers = parser.add_subparsers(dest="command", metavar="<command>", required=True)
    for name in MODULES:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name is None or not (name == exc.name or name.startswith(exc.name + ".")):
                raise  # the module exists but one of its own imports is missing
            continue
        module.register(subparsers)
    for command, (owner, help_text) in STUBS.items():
        if command not in subparsers.choices:
            sub = subparsers.add_parser(command, help=f"{help_text} (not implemented, {owner})")
            sub.set_defaults(func=_stub(owner))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
