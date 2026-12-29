"""Routes for the notebook window: days, pages, voice commands and what they did."""
import json
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException, Path as RoutePath, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import archive, commands

_COMMAND_ID = r"^[A-Za-z0-9_-]{1,40}$"
View = Literal["all", "ideas", "projects", "requests", "commands", "removed"]


class NewPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str = Field(min_length=1, max_length=1_000_000)
    title: str | None = Field(default=None, max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=60)
    idea: bool = False


class PageChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str | None = Field(default=None, max_length=1_000_000)
    title: str | None = Field(default=None, max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=60)
    projects: list[str] | None = Field(default=None, max_length=30)
    idea: bool = False
    removed: bool = False


class VoiceCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    triggers: list[str] = Field(min_length=1, max_length=30)
    target: str = Field(min_length=1, max_length=40)
    template: str = Field(default="{all}", max_length=4000)
    tool: str | None = Field(default=None, max_length=120)
    arguments: dict[str, Any] | None = None
    by_name: bool = False
    station_check: str | None = None  # kept from the starter command; not editable
    max_age: float = Field(default=300, ge=0, le=604800, allow_inf_nan=False)
    enabled: bool = True


class Words(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)


def install(app, base, store, center, read, write):
    @app.get("/notebook", response_class=HTMLResponse)
    def notebook():
        return HTMLResponse((Path(__file__).parent / "static/notebook.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-cache"})

    @app.get(base + "/notebook/projects")
    def products(client=read):
        return {"items": [{k: p[k] for k in ("id", "name", "icon")} for p in archive.projects()]}

    @app.get(base + "/notebook/days")
    def days(view: View = "all", q: str = Query("", max_length=500), project: str | None = None, client=read):
        with store.connection() as db:
            return archive.days(db, view=view, q=q, project=project)

    @app.get(base + "/notebook/pages")
    def pages(view: View = "all", q: str = Query("", max_length=500), project: str | None = None,
              day: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), order: Literal["newest", "oldest"] = "newest",
              limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0), client=read):
        with store.connection() as db:
            return archive.listing(db, limit, offset, order, view=view, q=q, project=project, day=day)

    @app.get(base + "/notebook/export")
    def export(view: View = "all", q: str = Query("", max_length=500), project: str | None = None,
               format: Literal["md", "json"] = "md", client=read):
        with store.connection() as db:
            items = archive.listing(db, -1, 0, "oldest", view=view, q=q, project=project)["items"]
        body = archive.markdown(items) if format == "md" else json.dumps(items, ensure_ascii=False, indent=1)
        return Response(body, media_type="text/markdown" if format == "md" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="pinespeak-{view}.{format}"'})

    @app.post(base + "/notebook/pages")
    def create(req: NewPage, client=write):
        with store.connection() as db:
            return archive.create(db, req.page, req.title, req.tags, req.idea)

    @app.get(base + "/notebook/pages/{pid}")
    def page(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            row = archive.get(db, pid)
        if row is None:
            raise HTTPException(404, "Page not found")
        return row

    @app.post(base + "/notebook/pages/{pid}")
    def change(req: PageChange, pid: str = RoutePath(pattern=archive.ID), client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                return archive.update(db, pid, req.model_dump(exclude_unset=True), client["name"])
            except KeyError:
                raise HTTPException(404, "Page not found")

    @app.get(base + "/notebook/pages/{pid}/revisions")
    def revisions(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            return {"items": archive.revisions(db, pid)}

    @app.get(base + "/commands")
    def command_list(client=read):
        with store.connection() as db:
            return {"items": commands.listing(db), "targets": center.describe()}

    def save(req, cid=None):
        if req.target not in {t["id"] for t in center.describe()} | set(commands.BUILT_IN):
            raise HTTPException(422, "Unknown target")
        with store.connection() as db:
            try:
                return commands.save(db, req.model_dump(exclude={"station_check"}), cid)
            except KeyError:
                raise HTTPException(404, "Command not found")

    @app.post(base + "/commands")
    def command_create(req: VoiceCommand, client=write):
        return save(req)

    @app.post(base + "/commands/preview")
    async def command_preview(req: Words, client=read):
        """What these words would do; nothing is sent."""
        found = await center.preview(req.text)
        return {"command": found and found["command"]["name"], "target": found and found["command"]["target"], "sent": found and found["sent"]}

    @app.get(base + "/commands/runs")
    def command_runs(limit: int = Query(100, ge=1, le=500), client=read):
        return {"items": center.runs(limit)}

    @app.get(base + "/commands/targets/{target}/tools")
    async def target_tools(target: str = RoutePath(pattern=_COMMAND_ID), client=read):
        try:
            return {"items": await center.tools(target)}
        except KeyError:
            raise HTTPException(404, "Not an MCP target")
        except Exception as exc:
            raise HTTPException(503, "That system did not list its tools") from exc

    @app.post(base + "/commands/{cid}")
    def command_change(req: VoiceCommand, cid: str = RoutePath(pattern=_COMMAND_ID), client=write):
        return save(req, cid)

    @app.post(base + "/commands/{cid}/delete")
    def command_delete(cid: str = RoutePath(pattern=_COMMAND_ID), client=write):
        with store.connection() as db:
            if not db.execute("DELETE FROM voice_commands WHERE id=?", (cid,)).rowcount:
                raise HTTPException(404, "Command not found")
        return {"deleted": cid}
