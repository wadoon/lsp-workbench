import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lspwb")
    subparsers = parser.add_subparsers(dest="command")

    servers = subparsers.add_parser("servers", help="List configured language servers")
    servers.set_defaults(handler=lambda _: 0)

    render = subparsers.add_parser("render", help="Render LSP reports")
    render.set_defaults(handler=lambda _: 0)

    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_usage(sys.stderr)
        return 2
    return handler(args)
