"""PineNote as a program of its own for a Mac, built on Spark and downloaded from the menu "Export".

`net` joins this PineNet: it shows PineNote from Spark, and types what the pendant and Nabu hear. It holds only Spark's address;
a Mac is let in with the code, like any other device. `own` is for somebody else: it carries PineNote itself, with an empty notebook
that stays on that Mac, and nothing about this house. Both are official builds of Electron (and Python) with our files in them,
checked against known fingerprints, and signed without a certificate, as macOS asks of every program on Apple silicon.
"""
import ast
import hashlib
import io
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KINDS = {"net": "PineNote for Mac", "own": "PineNote for Mac, own notebook"}
ELECTRON = ("https://github.com/electron/electron/releases/download/v45.8.3/electron-v45.8.3-darwin-arm64.zip",
            "84f1ec67f762bcdefc201c230cbbf289259e9e095ff7327094f6a3c9776a9cb2")
PYTHON = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz",
          "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255")
SIGNER = ("https://github.com/indygreg/apple-platform-rs/releases/download/apple-codesign/0.29.0/apple-codesign-0.29.0-aarch64-unknown-linux-musl.tar.gz",
          "4af92c87ddf52f5f2d1258a3b4e56c7dcb8f1b2468df744976c5f139e031961f")
NEEDS = ("annotated-doc", "annotated-types", "anyio", "certifi", "click", "fastapi", "h11", "httpcore", "httpx", "idna", "pydantic", "pydantic_core",
         "starlette", "typing-inspection", "typing_extensions", "uvicorn")
WIDGET = ("pinespeak-widget.html", "pinespeak-widget-preload.cjs")
# What must not be found in a copy for somebody else.
PRIVATE = re.compile(rb"10\.89\.\d+\.\d+|ehm_eckx|QuickSwap|pinevoice-stack", re.I)


def ours(folder):
    """PineSpeak's own files for a copy that belongs to somebody else: without addresses, names and products of this house."""
    files = {}
    for path in sorted((ROOT / "pinespeak").rglob("*")):
        name = path.relative_to(ROOT).as_posix()
        if not path.is_file() or "__pycache__" in name or path.name in ("service_control.py", "cli.py", "mcp_server.py", "dictation_client.py"):
            continue
        data = path.read_bytes()
        if path.suffix in (".py", ".html", ".json"):
            for old, new in ((rb"10\.89\.\d+\.\d+", b"127.0.0.1"), (rb"ehm_eckx", b"user"), (rb"QuickSwap", b"backup"), (rb"pinevoice-stack", b"none")):
                data = re.sub(old, new, data, flags=re.I)
        if path.name == "projects.json":
            data = b"[]\n"
        files[name] = data
    for name, data in files.items():
        if PRIVATE.search(data):
            raise RuntimeError(f"{name} still holds something private")
        if name.endswith(".py"):
            ast.parse(data)
        to = folder / name
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(data)


def name_programs(app):
    """Electron's helpers do not say which program is theirs, and the signer leaves such a helper out of the seal without an error."""
    for plist in Path(app).glob("Contents/Frameworks/*.app/Contents/Info.plist"):
        about = plistlib.loads(plist.read_bytes())
        if not about.get("CFBundleExecutable"):
            about["CFBundleExecutable"] = plist.parent.parent.stem
            plist.write_bytes(plistlib.dumps(about))


def unsealed(app):
    """What macOS would object to: everything in a signed program that its seal does not name, or names with another content."""
    root, wrong = Path(app) / "Contents", []
    try:
        about, seal = plistlib.loads((root / "Info.plist").read_bytes()), plistlib.loads((root / "_CodeSignature/CodeResources").read_bytes())["files2"]
    except (OSError, KeyError, ValueError):
        return [Path(app).name]
    own = {"Info.plist", "PkgInfo", "MacOS/" + str(about.get("CFBundleExecutable"))}

    def look(folder):
        for at in sorted(folder.iterdir()):
            name = at.relative_to(root).as_posix()
            entry = seal.get(name)
            if at.is_dir() and not at.is_symlink():
                if at.suffix in (".app", ".framework"):  # signed by itself; the seal holds its fingerprint
                    if not isinstance(entry, dict) or not entry.get("cdhash"):
                        wrong.append(name)
                    if at.suffix == ".app":
                        wrong.extend(f"{name}/{n}" for n in unsealed(at))
                elif name != "_CodeSignature":
                    look(at)
            elif name in own or at.name in (".DS_Store", "locversion.plist"):
                continue
            elif at.is_symlink():
                if not isinstance(entry, dict) or entry.get("symlink") != os.readlink(at):
                    wrong.append(name)
            elif not isinstance(entry, dict) or not (entry.get("cdhash") or entry.get("hash2") == hashlib.sha256(at.read_bytes()).digest()):
                wrong.append(name)
    look(root)
    return wrong + [name for name, entry in seal.items() if not (root / name).exists() and not (root / name).is_symlink() and not (isinstance(entry, dict) and entry.get("optional"))]


class Apps:
    def __init__(self, folder, address, name="pine.local", port=80):
        port = "" if port == 80 else f":{port}"
        self.folder, self.addresses = Path(folder).resolve(), [f"http://{address}{port}", f"http://{name}{port}"]
        self.lock, self.work = threading.Lock(), {}

    def mark(self, kind):
        """Changes with everything that goes into this program."""
        h = hashlib.sha256(json.dumps([kind, ELECTRON, PYTHON if kind == "own" else self.addresses, SIGNER, NEEDS]).encode())
        used = [*sorted((ROOT / "mac").rglob("*")), Path(__file__), ROOT / "requirements.lock"]
        used += [ROOT / "pinelink/window" / n for n in WIDGET] if kind == "net" else sorted((ROOT / "pinespeak").rglob("*"))
        for path in used:
            if path.is_file() and "__pycache__" not in path.parts:
                h.update(path.name.encode() + hashlib.sha256(path.read_bytes()).digest())
        return h.hexdigest()[:12]

    def file(self, kind):
        return self.folder / f"{kind}-{self.mark(kind)}.zip"

    def view(self):
        got = {}
        for kind, title in KINDS.items():
            path, job = self.file(kind), self.work.get(kind) or {}
            ready = path.is_file()
            got[kind] = {"title": title, "ready": ready, "size": path.stat().st_size if ready else 0, "busy": bool(job.get("busy")), "step": job.get("step", ""), "error": job.get("error", "")}
        return got

    def make(self, kind):
        with self.lock:
            if self.file(kind).is_file() or (self.work.get(kind) or {}).get("busy"):
                return
            job = self.work[kind] = {"busy": True, "step": "Getting ready", "error": ""}
        threading.Thread(target=self._run, args=(kind, job), name="app-" + kind, daemon=True).start()

    def _run(self, kind, job):
        try:
            self.build(kind, lambda step: job.update(step=step))
        except Exception as exc:
            job["error"] = (str(exc) or type(exc).__name__)[-400:]
        finally:
            job["busy"] = False

    def fetch(self, source):
        """An official file, kept for the next time, and only ever used when its fingerprint is right."""
        url, want = source
        kept = self.folder / "parts" / want
        if not kept.is_file():
            kept.parent.mkdir(parents=True, exist_ok=True)
            draft, h = kept.with_name(f"{want}.{threading.get_ident()}.new"), hashlib.sha256()
            try:
                with urllib.request.urlopen(url, timeout=60) as answer, draft.open("wb") as file:
                    while part := answer.read(1 << 20):
                        h.update(part)
                        file.write(part)
                if h.hexdigest() != want:
                    raise RuntimeError("A download was not what it should be: " + url.rsplit("/", 1)[1])
                draft.replace(kept)
            finally:
                draft.unlink(missing_ok=True)
        return kept

    def build(self, kind, step=lambda text: None):
        if sys.platform != "linux" or os.uname().machine != "aarch64":
            raise RuntimeError("This is built on Spark")
        done = self.file(kind)
        self.folder.mkdir(parents=True, exist_ok=True)
        work = self.folder / f"work-{kind}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir()
        try:
            step("Fetching the parts for the Mac")
            electron, signer = self.fetch(ELECTRON), self.fetch(SIGNER)
            step("Putting it together")
            subprocess.run([sys.executable, "-c", UNZIP, str(electron), str(work)], check=True)
            app = work / "PineNote.app"
            (work / "Electron.app").rename(app)
            resources = app / "Contents/Resources"
            for old in ("default_app.asar", "electron.icns"):
                (resources / old).unlink(missing_ok=True)
            shutil.copy(ROOT / "mac/icon.icns", resources / "pinenote.icns")
            inside = resources / "app"
            shutil.copytree(ROOT / "mac/app", inside)
            if kind == "net":
                for name in WIDGET:
                    shutil.copy(ROOT / "pinelink/window" / name, inside / name)
            else:
                (inside / "three.min.js").unlink()
            (inside / "pine.json").write_text(json.dumps({"mode": kind, "mark": self.mark(kind), **({"addresses": self.addresses} if kind == "net" else {})}))
            if kind == "own":
                step("Adding Python and the notebook")
                self._python(resources)
            self._describe(app, kind)
            name_programs(app)
            step("Signing it")
            with tarfile.open(signer) as tar:
                tar.extractall(work / "signer", filter="data")
            tool = next((work / "signer").rglob("rcodesign"))
            said = subprocess.run([str(tool), "sign", str(app)], capture_output=True, text=True, timeout=600)
            if said.returncode:
                raise RuntimeError("It could not be signed: " + said.stderr.strip()[-300:])
            if left := unsealed(app):
                raise RuntimeError("macOS would not accept its signature: " + ", ".join(left[:4]))
            step("Packing it")
            draft = work / "app.zip"
            subprocess.run(["zip", "-qry", "-6", str(draft), "PineNote.app"], cwd=work, check=True)
            for old in self.folder.glob(kind + "-*.zip"):
                old.unlink()
            draft.replace(done)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return done

    def _python(self, resources):
        with tarfile.open(self.fetch(PYTHON)) as tar:
            tar.extractall(resources, filter="data")
        lib = resources / "python/lib/python3.12"
        for name in ("test", "idlelib", "tkinter", "ensurepip", "turtledemo", "lib2to3", "site-packages/pip"):
            shutil.rmtree(lib / name, ignore_errors=True)
        locked = dict(line.split("==") for line in (ROOT / "requirements.lock").read_text().split() if "==" in line)
        said = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps", "--only-binary=:all:", "--no-cache-dir", "--no-compile", "--implementation", "cp", "--python-version", "3.12",
                               "--platform", "macosx_11_0_arm64", "--target", str(lib / "site-packages"), *(f"{n}=={locked[n]}" for n in NEEDS)], capture_output=True, text=True, timeout=300)
        if said.returncode:
            raise RuntimeError("Python's parts could not be fetched: " + said.stderr.strip()[-300:])
        notebook = resources / "notebook"
        ours(notebook)
        shutil.copy(ROOT / "mac/serve.py", notebook / "serve.py")
        # Compiled here: written on the Mac, these files would break the seal of the signature.
        subprocess.run([sys.executable, "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", str(notebook), str(lib)], check=False, stdout=subprocess.DEVNULL)

    @staticmethod
    def _describe(app, kind):
        path = app / "Contents/Info.plist"
        about = plistlib.loads(path.read_bytes())
        about.pop("ElectronAsarIntegrity", None)
        about |= {"CFBundleName": "PineNote", "CFBundleDisplayName": "PineNote", "CFBundleExecutable": "PineNote", "CFBundleIdentifier": "local.pinespeak.pinenote" + ("" if kind == "net" else ".own"),
                  "CFBundleIconFile": "pinenote.icns", "CFBundleShortVersionString": time.strftime("%Y.%m.%d"), "CFBundleVersion": time.strftime("%Y%m%d%H%M"),
                  "NSMicrophoneUsageDescription": "To write down what you say into a page.",
                  "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True, "NSAllowsArbitraryLoads": True}}
        if kind == "net":
            about["NSLocalNetworkUsageDescription"] = "PineNote is on Spark, in your own network."
        path.write_bytes(plistlib.dumps(about))
        (app / "Contents/MacOS/Electron").rename(app / "Contents/MacOS/PineNote")


# Links and permissions as they were packed; zipfile alone forgets both.
UNZIP = """
import os, stat, sys, zipfile
to = os.path.realpath(sys.argv[2])
with zipfile.ZipFile(sys.argv[1]) as z:
    for i in z.infolist():
        if not i.filename.startswith('Electron.app/'): continue
        mode, at = i.external_attr >> 16, os.path.join(to, i.filename)
        if os.path.commonpath([to, os.path.realpath(os.path.dirname(at.rstrip('/')))]) != to: raise SystemExit('A path leads outside')
        if stat.S_ISLNK(mode):
            os.makedirs(os.path.dirname(at), exist_ok=True); os.symlink(z.read(i).decode(), at)
        else:
            z.extract(i, to)
            if mode and not i.is_dir(): os.chmod(at, mode & 0o777)
"""


class Reports:
    """What the installer and the program on a Mac tell about how it went, so that a problem can be put right from here."""
    MOST, LONG = 60, 64_000

    def __init__(self, folder):
        self.file, self.lock, self.came = Path(folder) / "installs.json", threading.Lock(), []

    def all(self):
        try:
            return json.loads(self.file.read_text())
        except (OSError, ValueError):
            return []

    def add(self, address, name, step, ok, text):
        now = time.time()
        with self.lock:
            self.came[:] = [t for t in self.came if now - t < 60]
            if len(self.came) >= 30:
                return False
            self.came.append(now)
            kept = self.all()
            kept.append({"at": now, "address": address, "name": name[:60], "step": step[:30], "ok": bool(ok), "text": text[-self.LONG:]})
            self.file.parent.mkdir(parents=True, exist_ok=True)
            new = self.file.with_suffix(".new")
            new.touch(mode=0o600)
            new.write_text(json.dumps(kept[-self.MOST:]))
            new.replace(self.file)
        return True

    def view(self):
        """The last word of each computer, without its whole log."""
        last = {}
        for r in self.all():
            said = [line for line in r["text"].splitlines() if "PROBLEM: " in line]
            last[r["address"]] = {k: r[k] for k in ("at", "address", "name", "step", "ok")} | {"problem": "" if r["ok"] else said[-1].split("PROBLEM: ", 1)[1][:300] if said else "It stopped at: " + r["step"]}
        return sorted(last.values(), key=lambda r: -r["at"])


def install(app, base, read, write, folder, address):
    """The routes. Those under /install are open to the house: they give out the program, which holds nothing private, and take reports."""
    from fastapi import HTTPException, Path as RoutePath, Query, Request
    from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

    apps, reports = Apps(folder, address), Reports(folder)
    app.state.apps, app.state.reports = apps, reports
    kind_of = RoutePath(pattern="^(net|own)$")
    fresh = {"Cache-Control": "no-store"}

    @app.get(base + "/notebook/apps")
    def apps_view(client=read):
        return {"kinds": apps.view(), "installs": reports.view(), "address": apps.addresses[0]}

    @app.post(base + "/notebook/apps/{kind}")
    def apps_make(kind: str = kind_of, client=write):
        apps.make(kind)
        return apps.view()[kind]

    @app.get(base + "/notebook/apps/{kind}")
    def apps_get(kind: str = kind_of, client=read):
        path = apps.file(kind)
        if not path.is_file():
            raise HTTPException(409, "It has to be made first")
        return FileResponse(path, media_type="application/zip", filename=KINDS[kind] + ".zip")

    @app.get("/install")
    def script():
        return PlainTextResponse((ROOT / "mac/install.sh").read_text(encoding="utf-8").replace("@SPARK@", apps.addresses[0]), headers=fresh)

    @app.get("/install/windows")
    def windows_script():
        return PlainTextResponse((ROOT / "pinelink/windows/get-pinelink.ps1").read_text(encoding="utf-8").replace("@SPARK@", apps.addresses[0]), headers=fresh)

    @app.get("/install/windows.zip")
    def windows_parts():
        """What Pine Box's install button uses too: PineLink, the window and the widget. Nothing private is in it."""
        from .notebook import PARTS
        made = io.BytesIO()
        with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as z:
            for name, place in PARTS.items():
                z.writestr(name, (ROOT / place).read_bytes())
        return Response(made.getvalue(), media_type="application/zip", headers=fresh)

    @app.get("/install/mac.zip")
    def program():
        path = apps.file("net")
        if path.is_file():
            return FileResponse(path, media_type="application/zip", filename=KINDS["net"] + ".zip", headers=fresh)
        now = apps.view()["net"]
        if now["error"] and not now["busy"]:
            apps.work.pop("net", None)  # said once; asking again tries again
            return JSONResponse({"detail": now["error"]}, 500)
        apps.make("net")
        return JSONResponse({"detail": "Spark is making it"}, 503, headers=fresh | {"Retry-After": "4"})

    @app.get("/install/mac.sha256")
    def program_mark():
        path = apps.file("net")
        if not path.is_file():
            raise HTTPException(503, "Spark is making it")
        with path.open("rb") as file:
            return PlainTextResponse(hashlib.file_digest(file, "sha256").hexdigest(), headers=fresh)

    @app.get("/install/version")
    def program_version():
        return PlainTextResponse(apps.mark("net"), headers=fresh)

    @app.post("/install/report")
    async def report(request: Request, ok: int = Query(0, ge=0, le=1), step: str = Query("", max_length=30, pattern="^[a-z-]*$"), name: str = Query("", max_length=60, pattern="^[A-Za-z0-9 ._-]*$")):
        if request.headers.get("origin"):
            raise HTTPException(403, "Not available to web pages")
        body = bytearray()
        async for part in request.stream():
            body.extend(part)
            if len(body) > Reports.LONG:
                raise HTTPException(413, "That is too long")
        if not reports.add(request.client.host if request.client else "", name or "Mac", step, ok, body.decode("utf-8", "replace")):
            raise HTTPException(429, "Too many reports")
        return {"ok": True}
