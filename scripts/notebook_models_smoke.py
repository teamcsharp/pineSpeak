"""Real-browser 3D asset smoke. Uses only generated geometry and a temporary DB."""
import json
import math
import socket
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import urlparse

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pinespeak import archive
from pinespeak.api import create_app
from pinespeak.config import Config


OBJ = b"mtllib triangle.mtl\no Triangle\nv -1 0 0\nv 1 0 0\nv 0 2 0\nvt 0 0\nvt 1 0\nvt .5 1\nusemtl paint\nf 1/1 2/2 3/3\n"
MTL = b"newmtl paint\nKd 1 1 1\nmap_Kd paint.png\n"


def texture_png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress((b"\0" + bytes([130, 210, 160]) * 4) * 4)) + chunk(b"IEND", b"")


PNG = texture_png()
FBX = '''; FBX 7.4.0 project file
FBXHeaderExtension:  {
\tFBXHeaderVersion: 1003
\tFBXVersion: 7400
}
Objects:  {
\tGeometry: 1, "Geometry::Triangle", "Mesh" {
\t\tVertices: *9 {
\t\t\ta: -1,0,0,1,0,0,0,2,0
\t\t}
\t\tPolygonVertexIndex: *3 {
\t\t\ta: 0,1,-3
\t\t}
\t}
\tModel: 2, "Model::Triangle", "Mesh" {
\t\tVersion: 232
\t\tProperties70:  {
\t\t\tP: "Lcl Translation", "Lcl Translation", "", "A",0,0,0
\t\t\tP: "Lcl Rotation", "Lcl Rotation", "", "A",0,0,0
\t\t\tP: "Lcl Scaling", "Lcl Scaling", "", "A",1,1,1
\t\t}
\t\tShading: T
\t\tCulling: "CullingOff"
\t}
}
Connections:  {
\tC: "OO",1,2
}
'''.encode()


def glb():
    positions = struct.pack("<9f", -1, 0, 0, 1, 0, 0, 0, 2, 0)
    document = {"asset": {"version": "2.0", "generator": "PineNote generated smoke triangle"},
                "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}],
                "materials": [{"doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": [.4, .8, .5, 1], "metallicFactor": 0}}],
                "buffers": [{"byteLength": len(positions)}], "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(positions)}],
                "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [-1, 0, 0], "max": [1, 2, 0]}]}
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    return struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(encoded) + 8 + len(positions)) + struct.pack("<II", len(encoded), 0x4E4F534A) + encoded + struct.pack("<II", len(positions), 0x004E4942) + positions


def main():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("data", "audio", "legacy"):
            (root / name).mkdir()
        clients = root / "clients.json"
        clients.write_text(json.dumps({"test": {"token": "model-smoke-token", "scopes": ["read", "write", "device"]}}))
        app = create_app(Config(root / "data", root / "audio", root / "legacy", clients, scheduler=False), start_worker=False, mount_mcp=False)
        with app.state.store.connection() as db:
            book = archive.save_book(db, name="Design notebook")
            first = archive.create(db, "<p>Design notes before the model.</p>", "Mesh studies")
            archive.save_book(db, book["id"], add=[first["id"]])
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        api = base + "/api/v1/pinespeak/notebook"
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(.02)
        assert server.started
        try:
            with httpx.Client(headers={"authorization": "Bearer model-smoke-token"}, timeout=30) as client, sync_playwright() as playwright:
                def request(method, endpoint, **kwargs):
                    response = client.request(method, api + endpoint, **kwargs)
                    assert response.status_code == 200, response.text
                    return response.json()

                def upload(pid, name, data, folder=""):
                    return request("POST", "/board", params={"page": pid, "name": name, "folder": folder, "asset": "true"}, content=data)["uploaded_file"]["id"]

                browser = playwright.chromium.launch(headless=True, channel="msedge" if sys.platform == "win32" else None, args=["--enable-unsafe-swiftshader"])
                context = browser.new_context(viewport={"width": 1440, "height": 1050})
                page = context.new_page()
                errors, external, csp = [], [], []
                clipboard_state = {"supported": True, "prefer_blender": False}
                imports = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: csp.append(m.text) if "Content Security Policy" in m.text and m.type == "error" else None)

                def route(r):
                    if urlparse(r.request.url).hostname != "127.0.0.1":
                        external.append(r.request.url)
                        return r.abort()
                    if r.request.url.endswith("/notebook"):
                        response = r.fetch()
                        return r.fulfill(response=response, body=response.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
                    if r.request.url.endswith("/local/models"):
                        return r.fulfill(json=clipboard_state)
                    if r.request.url.endswith("/local/models/import"):
                        imports.append(r.request.post_data_json)
                        clipboard_state["prefer_blender"] = False
                        return r.fulfill(json={"page": r.request.post_data_json["page"]})
                    if "/local/" in r.request.url:
                        return r.fulfill(status=404, json={"detail": "not a native clipboard test"})
                    if "/static/models/" in r.request.url:
                        return r.continue_()
                    r.continue_(headers={**r.request.headers, "authorization": "Bearer model-smoke-token"})

                page.route("**/*", route)
                page.goto(base + "/notebook")
                page.locator("#notebooksMode").click()
                page.locator("#rows .row", has_text="Mesh studies").click()
                expect(page.locator("#doc .body")).to_contain_text("Design notes")
                # Exercise the actual grouped-upload path, not only the loader.
                files = []
                for name, data in (("triangle.obj", OBJ), ("triangle.mtl", MTL), ("paint.png", PNG)):
                    file = root / name
                    file.write_bytes(data)
                    files.append(str(file))
                with page.expect_file_chooser() as chooser:
                    page.evaluate("pickMedia('model')")
                chooser.value.set_files(files)
                viewer = page.locator('.pine-model[data-ready="true"]').first
                expect(viewer).to_be_visible(timeout=40000)
                expect(page.locator(".model-overlay .pine-model")).to_have_count(1)
                models = request("GET", "/pages/" + first["id"] + "/models")["items"]
                assert len(models) == 1 and len(models[0]["resources"]) == 3
                file_id = models[0]["file"]["id"]
                viewer.get_by_role("button", name="Save default view", exact=True).click()
                expect(viewer.get_by_role("button", name="Save default view", exact=True)).to_be_enabled()
                initial = request("GET", "/files/" + file_id + "/model")["view"]
                canvas = viewer.locator("canvas")
                bounds = canvas.bounding_box()
                page.mouse.move(bounds["x"] + bounds["width"] * .55, bounds["y"] + bounds["height"] * .5)
                page.mouse.down()
                page.mouse.move(bounds["x"] + bounds["width"] * .72, bounds["y"] + bounds["height"] * .64, steps=12)
                page.mouse.up()
                page.mouse.wheel(0, -120)
                viewer.get_by_role("button", name="Orientation", exact=True).click()
                viewer.get_by_role("spinbutton", name="Model rotation Y").fill("45")
                viewer.get_by_role("spinbutton", name="Model rotation Y").press("Tab")
                viewer.get_by_role("button", name="Save default view", exact=True).click()
                expect(viewer.get_by_role("button", name="Save default view", exact=True)).to_be_enabled()
                saved = request("GET", "/files/" + file_id + "/model")["view"]
                assert saved["position"] != initial["position"]
                assert abs(saved["rotation"][1] - math.pi / 4) < 1e-6
                page.reload()
                expect(page.locator('.pine-model[data-ready="true"]')).to_have_count(1, timeout=30000)
                page.locator('.pine-model').get_by_role("button", name="Save default view", exact=True).click()
                expect(page.locator('.pine-model').get_by_role("button", name="Save default view", exact=True)).to_be_enabled()
                restored = request("GET", "/files/" + file_id + "/model")["view"]
                assert max(abs(a-b) for a,b in zip(saved["position"], restored["position"])) < 1e-6
                assert restored["rotation"] == saved["rotation"]
                # Editing must keep the asset reference, never a canvas, toolbar or
                # Three.js markup in the serialized document/Markdown source.
                page.evaluate("() => {const b=document.querySelector('#doc .body');b.insertAdjacentHTML('beforeend','<p>Written after orbiting.</p>');edited(b);return flush();}")
                written = request("GET", "/pages/" + first["id"])["page"]
                assert "Written after orbiting" in written and 'data-file="' + file_id + '"' in written
                assert not any(value in written for value in ("<canvas", "pine-model", "Save default view"))
                # Cached Blender preference must not swallow a newer ordinary
                # OS clipboard copy. The actual event payload is snapshotted.
                page.evaluate("""() => {blenderClipboard={prefer_blender:true};const b=document.querySelector('#doc .body');b.focus();const r=document.createRange();r.selectNodeContents(b);r.collapse(false);getSelection().removeAllRanges();getSelection().addRange(r);const d=new DataTransfer();d.setData('text/plain','Normal clipboard still wins.');b.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}));}""")
                expect(page.locator('#doc .body')).to_contain_text('Normal clipboard still wins.')
                assert not imports
                clipboard_state.update(prefer_blender=True, prefer_token="observed-copy-token")
                page.evaluate("""() => {blenderClipboard={prefer_blender:true};const b=document.querySelector('#doc .body');b.focus();const d=new DataTransfer();d.setData('text/plain','Stale OS clipboard');b.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}));}""")
                page.wait_for_function("() => document.querySelector('#saved').textContent !== 'Editing'")
                deadline = time.time()+5
                while not imports and time.time()<deadline:
                    page.wait_for_timeout(50)
                assert imports and imports[-1]["prefer_token"] == "observed-copy-token"
                assert imports[-1]["page"] == first["id"]
                expect(page.locator('#doc .body')).not_to_contain_text('Stale OS clipboard')
                # Grouped folder assets use the deck even when the ordinary file
                # list shows just one folder card.
                second = request("POST", "/pages", json={"title": "Loader formats", "page": "<p>Generated format checks.</p>", "book": book["id"]})
                for name, data in (("generated.glb", glb()), ("generated.fbx", FBX), ("nested.obj", OBJ.replace(b"triangle.mtl", b"nested.mtl"))):
                    fid = upload(second["id"], name, data, "shape")
                    resources = [fid]
                    if name.endswith(".obj"):
                        resources += [upload(second["id"], "nested.mtl", MTL.replace(b"paint.png", b"textures/paint.png"), "shape"), upload(second["id"], "paint.png", PNG, "shape/textures")]
                    request("POST", "/models/register", json={"file": fid, "resources": resources})
                page.evaluate("id => goTo([id])", second["id"])
                expect(page.locator('.model-deck .pine-model[data-ready="true"]')).to_have_count(3, timeout=40000)
                assert page.locator('.pine-model[data-error="true"]').count() == 0
                # External buffers in glTF must fail locally without any request
                # to the URI embedded in the supplied document.
                third = request("POST", "/pages", json={"title": "Blocked remote resource", "page": "<p>Resource isolation.</p>", "book": book["id"]})
                malicious = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}], "buffers": [{"uri": "https://example.invalid/secret.bin", "byteLength": 36}], "bufferViews": [{"buffer": 0, "byteLength": 36}], "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]}]}
                upload(third["id"], "remote.gltf", json.dumps(malicious).encode())
                page.evaluate("id => goTo([id])", third["id"])
                expect(page.locator('.pine-model[data-error="true"]')).to_have_count(1, timeout=30000)
                expect(page.locator('.pine-model-status')).to_contain_text("External model resources are blocked")
                page.evaluate("id => goTo([id])", first["id"])
                expect(page.locator('.pine-model[data-ready="true"]')).to_have_count(1, timeout=30000)
                page.locator('.pine-model').get_by_role("button", name="Fit", exact=True).click()
                output = Path(sys.argv[1]) if len(sys.argv)>1 else Path("runtime/notebook-models.png")
                output.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(output))
                assert not external, external
                assert not csp, csp
                assert not errors, errors
                browser.close()
                print("Notebook 3D smoke passed: grouped paste/upload, OBJ/MTL/textures, GLB, FBX, folder assets, orbit/zoom/orientation, saved views, editor isolation, clipboard precedence/token, blocked external resource.")
        finally:
            server.should_exit = True
            thread.join(timeout=8)


if __name__ == "__main__":
    main()
