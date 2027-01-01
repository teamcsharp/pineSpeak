"""Scoped Bearer authentication shared by REST, audio, events and MCP."""
import hmac
import json
from http.cookies import CookieError, SimpleCookie
from starlette.responses import JSONResponse
from urllib.parse import urlsplit

PAIR_PATH="/api/v1/pinespeak/pinelink/pair"
ASK_PATHS=("/api/v1/pinespeak/notebook/share/ask","/api/v1/pinespeak/notebook/share/asked")  # a device on this network asks to be let in
JOIN_PATH="/api/v1/pinespeak/notebook/share/join"  # checks the code shown on the computer

class AuthMiddleware:
    def __init__(self,app,config,store,share=None):
        self.app,self.config,self.store,self.share=app,config,store,share

    def device(self,headers):
        """A device in the house that was let in with a code, known by its cookie."""
        if not self.share or "cookie" not in headers:
            return None
        try:
            kept=SimpleCookie(headers["cookie"]).get("pinenote")
        except CookieError:
            return None
        return self.share.known(kept.value) if kept else None

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":
            return await self.app(scope,receive,send)
        path=scope.get("path","")
        if path in (PAIR_PATH,JOIN_PATH,*ASK_PATHS):
            # Checks its own credential: the Pine Box sign-in, not a PineSpeak token.
            return await self.app(scope,receive,send)
        if scope["method"] == "GET" and path.startswith("/api/v1/pinespeak/notebook/static/models/"):
            # Versioned viewer code is public, like notebook.html. User assets
            # stay behind the scoped /notebook/files routes.
            return await self.app(scope,receive,send)
        if path in ("/","/notebook","/notebook/icon.png","/notebook/report","/install","/install/mac.zip","/install/windows","/install/windows.zip","/install/mac.sha256","/install/version","/install/report","/healthz","/docs","/openapi.json","/docs/oauth2-redirect","/.well-known/pinespeak.json"):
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
        if not matched and not auth and path.startswith("/api/"):
            matched=self.device(headers)
        if not matched:
            return await JSONResponse({"detail":"Unauthorized"},401,
                headers={"WWW-Authenticate":"Bearer"})(scope,receive,send)
        scope.setdefault("state",{})["client"]=matched
        if path.startswith("/mcp"):
            self.store.audit(matched["name"],"mcp."+scope["method"],path)
        await self.app(scope,receive,send)
