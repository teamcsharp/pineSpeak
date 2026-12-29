"""Scoped Bearer authentication shared by REST, audio, events and MCP."""
import hmac
import json
from starlette.responses import JSONResponse
from urllib.parse import urlsplit

PAIR_PATH="/api/v1/pinespeak/pinelink/pair"

class AuthMiddleware:
    def __init__(self,app,config,store):
        self.app,self.config,self.store=app,config,store

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":
            return await self.app(scope,receive,send)
        path=scope.get("path","")
        if path==PAIR_PATH:
            # Checks its own credential: the Pine Box sign-in, not a PineSpeak token.
            return await self.app(scope,receive,send)
        if path in ("/","/notebook","/healthz","/docs","/openapi.json","/docs/oauth2-redirect","/.well-known/pinespeak.json"):
            return await self.app(scope,receive,send)
        headers={k.decode().lower():v.decode() for k,v in scope["headers"]}
        origin=headers.get("origin")
        if origin and urlsplit(origin).netloc not in (headers.get("host"),urlsplit(self.config.public_url).netloc):
            return await JSONResponse({"detail":"Origin not allowed"},403)(scope,receive,send)
        auth=headers.get("authorization","")
        token=auth[7:] if auth.startswith("Bearer ") else ""
        try:
            clients=json.loads(self.config.clients_file.read_text())
        except (OSError,ValueError):
            return await JSONResponse({"detail":"Authentication is not configured"},503)(scope,receive,send)
        matched=None
        for name,client in clients.items():
            expected=client.get("token","")
            if expected and token and hmac.compare_digest(token.encode(),expected.encode()):
                matched={"name":name,"scopes":client.get("scopes",["read"])}
                break
        if not matched:
            return await JSONResponse({"detail":"Unauthorized"},401,
                headers={"WWW-Authenticate":"Bearer"})(scope,receive,send)
        scope.setdefault("state",{})["client"]=matched
        if path.startswith("/mcp"):
            self.store.audit(matched["name"],"mcp."+scope["method"],path)
        await self.app(scope,receive,send)
