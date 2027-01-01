"""3D model API, page-owned resources and portable default views."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, board, models
from pinespeak.api import BASE, create_app
from test_service import auth, config  # noqa: F401

URL = BASE + "/notebook"
WRITER = auth("write-test-token")
TRIANGLE = b"o triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
VIEW = {"position": [3, 2, 4], "target": [0, 0, 0], "up": [0, 1, 0], "rotation": [0, .5, 0], "fov": 45, "zoom": 1}


def page(client, title="Models"):
    response = client.post(URL + "/pages", json={"page": "<p>Design notes</p>", "title": title}, headers=WRITER)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def upload(client, pid, name, data, folder="robot"):
    response = client.post(URL + "/board", params={"page": pid, "name": name, "folder": folder, "asset": "true"}, content=data, headers=WRITER)
    assert response.status_code == 200, response.text
    return response.json()["uploaded_file"]["id"]


def test_model_resources_default_view_and_portable_folder(config, monkeypatch):
    app = create_app(config, start_worker=False, mount_mcp=False)
    monkeypatch.setattr("pinespeak.pictures.fit", lambda *a: pytest.fail("Model textures must retain their original bytes"))
    with TestClient(app) as client:
        pid = page(client)
        mesh = upload(client, pid, "scene.obj", TRIANGLE)
        mtl = upload(client, pid, "scene.mtl", b"newmtl paint\nmap_Kd textures/paint.png\n")
        texture = upload(client, pid, "paint.png", b"original texture bytes", "robot/textures")
        response = client.post(URL + "/models/register", json={"file": mesh, "resources": [mtl, texture]}, headers=WRITER)
        assert response.status_code == 200, response.text
        assert {r["path"] for r in response.json()["resources"]} == {"robot/scene.obj", "robot/scene.mtl", "robot/textures/paint.png"}
        response = client.post(URL + "/files/" + mesh + "/model/view", json=VIEW, headers=WRITER)
        assert response.status_code == 200 and response.json()["view"] == VIEW
        assert client.get(URL + "/files/" + texture, headers=auth()).content == b"original texture bytes"
        contents = client.get(URL + "/pages/" + pid + "/contents", headers=auth()).json()["items"]
        assert next(f for f in contents if f["id"] == texture)["source_id"] == mesh
        folder = client.get(URL + "/pages/" + pid + "/folder", headers=auth()).json()
        assert {f["path"] for f in folder["files"]} >= {"page.md", "page.json", "assets/robot/scene.obj", "assets/robot/scene.mtl", "assets/robot/textures/paint.png"}
        disk = config.data_dir / "pages" / pid.replace(":", "_")
        assert (disk / "assets/robot/scene.obj").read_bytes() == TRIANGLE
        assert "assets/robot/scene.obj" in (disk / "page.md").read_text(encoding="utf-8")
        bundle = client.get(URL + "/pages/" + pid + "/bundle", headers=auth())
        assert bundle.status_code == 200
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as packed:
            metadata = json.loads(packed.read(pid.replace(":", "_") + "/page.json"))
        assert metadata["models"][0]["view"] == VIEW
        assert not any("/api/" in name for name in packed.namelist())
        restored = client.post(URL + "/pages/import", content=bundle.content, headers=WRITER)
        assert restored.status_code == 200, restored.text
        restored_models = client.get(URL + "/pages/" + restored.json()["id"] + "/models", headers=auth()).json()["items"]
        assert restored_models[0]["file"]["id"] != mesh
        assert restored_models[0]["view"] == VIEW
        assert client.get(URL + "/files/" + restored_models[0]["file"]["id"], headers=auth()).content == TRIANGLE
        assert client.post(URL + "/pages/" + pid, json={"page": "<p>Updated design</p>"}, headers=WRITER).status_code == 200
        assert "Updated design" in (disk / "page.md").read_text(encoding="utf-8")


def test_model_scope_invalid_view_and_cross_page_resources(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        first, second = page(client), page(client, "Other")
        one = upload(client, first, "scene.obj", TRIANGLE)
        two = upload(client, second, "other.obj", TRIANGLE)
        endpoint = URL + "/files/" + one + "/model"
        assert client.get(endpoint).status_code == 401
        assert client.post(endpoint + "/view", json=VIEW, headers=auth()).status_code == 403
        invalid = {**VIEW, "position": [0, 0, 0]}
        assert client.post(endpoint + "/view", json=invalid, headers=WRITER).status_code == 422
        assert client.post(endpoint + "/view", json={**VIEW, "up": [0, 0, 0]}, headers=WRITER).status_code == 422
        assert client.post(URL + "/models/register", json={"file": one, "resources": [two]}, headers=WRITER).status_code == 422
        assert client.get(endpoint, headers=auth()).json()["view"] is None
        assert client.post(URL + "/models/register", json={"file": one, "preview": one}, headers=WRITER).status_code == 422
        assert client.get(URL + "/folders/" + first + "/files/assets/%2e%2e/%2e%2e/page.json", headers=auth()).status_code == 404


def test_blender_preview_identity_copy_and_delete(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        pid = page(client)
        original = upload(client, pid, "Original.blend", b"BLENDER-original-clipboard")
        preview = upload(client, pid, "Preview.glb", b"preview-bytes")
        response = client.post(URL + "/models/register", json={"file": original, "preview": preview, "source": "blender"}, headers=WRITER)
        assert response.status_code == 200
        assert client.post(URL + "/files/" + original + "/model/view", json=VIEW, headers=WRITER).status_code == 200
        assert [m["file"]["id"] for m in client.get(URL + "/pages/" + pid + "/models", headers=auth()).json()["items"]] == [original]
        with app.state.store.connection() as db:
            other = archive.create(db, "<p>Copy</p>")["id"]
            mapping = board.copy(db, pid, other)
            model = models.describe(db, mapping[original])
            assert model["preview_id"] == mapping[preview]
            assert model["view"] == VIEW
            assert {f["id"] for f in model["resources"]} == set(mapping.values())
        # Removing the original grouped attachment does not delete another page's files.
        assert client.post(URL + "/files/" + original + "/delete", headers=WRITER).status_code == 200
        assert client.get(URL + "/files/" + original + "/model", headers=auth()).status_code == 404
        assert client.get(URL + "/files/" + mapping[original], headers=auth()).content == b"BLENDER-original-clipboard"
        assert client.get(URL + "/pages/" + pid + "/models", headers=auth()).json()["items"] == []


def test_viewer_code_is_public_but_assets_and_page_folders_are_not(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        script = client.get(URL + "/static/models/viewer.js")
        assert script.status_code == 200 and "createModelViewer" in script.text
        assert client.get(URL + "/static/models/missing.js").status_code == 404
        assert client.get(URL + "/static/models/%2e%2e/%2e%2e/notebook.py").status_code == 404
        assert client.get(URL + "/folders/shared").status_code == 401
        pid = page(client)
        assert client.get(URL + "/pages/" + pid + "/bundle").status_code == 401
        assert client.get(URL + "/pages/" + pid + "/folder").status_code == 401
        assert client.post(URL + "/pages/import", content=b"bad zip", headers=auth()).status_code == 403
        assert client.post(URL + "/pages/import", content=b"bad zip", headers=WRITER).status_code == 422


def test_mirror_failure_does_not_turn_a_saved_model_into_failed_upload(config, monkeypatch):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        pid = page(client)
        original_sync = app.state.page_folders.sync

        def unavailable(_):
            raise OSError("Temporary mirror disk failure")

        monkeypatch.setattr(app.state.page_folders, "sync", unavailable)
        response = client.post(URL + "/board", params={"page": pid, "name": "saved.obj", "asset": "true"}, content=TRIANGLE, headers=WRITER)
        assert response.status_code == 200 and response.json()["folder_pending"] is True
        fid = response.json()["uploaded_file"]["id"]
        assert client.get(URL + "/files/" + fid, headers=auth()).content == TRIANGLE
        saved = client.post(URL + "/files/" + fid + "/model/view", json=VIEW, headers=WRITER)
        assert saved.status_code == 200 and saved.json()["folder_pending"] is True
        monkeypatch.setattr(app.state.page_folders, "sync", original_sync)
        app.state.page_folders.sync_changed()
        assert client.get(URL + "/files/" + fid + "/model", headers=auth()).json()["view"] == VIEW
        assert (config.data_dir / "pages" / pid.replace(":", "_") / "assets/saved.obj").read_bytes() == TRIANGLE
