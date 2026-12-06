import argparse
from pathlib import Path

from .api import create_app, reseed
from .db import make_engine, make_factory


def main(argv=None):
    parser = argparse.ArgumentParser(prog="turnos")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--database-url", default=None)
    seed = sub.add_parser("reseed")
    seed.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)
    if args.command == "serve":
        import uvicorn

        uvicorn.run(create_app(args.database_url), host=args.host, port=args.port)
        return 0
    from . import config

    url = args.database_url or config.database_url()
    engine = make_engine(url)
    reseed(engine, make_factory(engine))
    Path("data").mkdir(exist_ok=True)
    print("Base de datos reiniciada con los datos de ejemplo.")
    return 0
