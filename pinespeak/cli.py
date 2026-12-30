"""Administrative CLI. Tokens are written to private files and never printed."""
import argparse
import json
import os
import secrets
import sys
from pathlib import Path
from .config import Config
from .store import Store
from .media import Media,atomic_json

def main():
    # Service diagnostics must remain usable if configuration or the daemon is down.
    if len(sys.argv) > 1 and sys.argv[1] == "service":
        from .service_control import main as service_main
        raise SystemExit(service_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "dictate":
        from .dictation_client import main as dictation_main
        raise SystemExit(dictation_main(sys.argv[2:]))
    parser=argparse.ArgumentParser(prog="pinespeak")
    sub=parser.add_subparsers(dest="command",required=True)
    serve=sub.add_parser("serve")
    serve.add_argument("--host",default="127.0.0.1")
    serve.add_argument("--port",type=int,default=8179)
    sub.add_parser("import")
    sub.add_parser("diagnose")
    sub.add_parser("mcp")
    sub.add_parser("service",help="Start, stop, inspect or repair the Spark service")
    sub.add_parser("dictate",help="Explicit MCP dictation client; emit text or events for another application")
    grant=sub.add_parser("client")
    grant.add_argument("name")
    grant.add_argument("--scopes",default="read")
    grant.add_argument("--revoke",action="store_true")
    args=parser.parse_args()
    config=Config.load()
    if args.command=="serve":
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(config),host=args.host,port=args.port,log_level="info",timeout_graceful_shutdown=5)  # a live camera picture never ends by itself
    elif args.command=="mcp":
        from .mcp_server import build_mcp
        token=os.getenv("PINESPEAK_TOKEN")
        path=os.getenv("PINESPEAK_TOKEN_FILE")
        if path:
            token=Path(path).read_text().strip()
        if not token:
            parser.error("Set PINESPEAK_TOKEN_FILE or PINESPEAK_TOKEN for this client")
        build_mcp(config,stdio_token=token).run(transport="stdio")
    elif args.command=="client":
        scopes=args.scopes.split(",")
        if not set(scopes)<= {"read","write","device"}:
            parser.error("Scopes: read,write,device")
        if not args.name.replace("-","").replace("_","").isalnum():
            parser.error("Client name must be alphanumeric with hyphens or underscores")
        clients=json.loads(config.clients_file.read_text()) if config.clients_file.exists() else {}
        path=config.clients_file.parent/"clients"/(args.name+".token")
        if args.revoke:
            clients.pop(args.name,None)
            path.unlink(missing_ok=True)
        else:
            if args.name in clients:
                parser.error("Client already exists; revoke it before replacing credentials")
            token=secrets.token_urlsafe(32)
            clients[args.name]={"token":token,"scopes":scopes}
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            with os.fdopen(fd,"w") as f:
                f.write(token+"\n")
        atomic_json(config.clients_file,clients)
        config.clients_file.chmod(0o600)
        print("Client revoked" if args.revoke else "Client credential saved to "+str(path))
    else:
        store=Store(config.data_dir/"pinespeak.sqlite3")
        if args.command=="import":
            print(json.dumps(Media(config,store).import_legacy(),indent=2))
        else:
            print(json.dumps({"counts":store.counts(),"recordings_present":config.recordings_dir.exists(),
                              "clients_configured":config.clients_file.exists()},indent=2))

if __name__=="__main__":
    main()
