"""History remains available through MCP and the PineLink folder backup."""
import asyncio
import hashlib
from types import SimpleNamespace

import httpx

from pinespeak import archive
from pinespeak.api import create_app
from pinespeak.mcp_server import build_mcp
from test_service import config  # noqa: F401
from test_library_backup import setup, mod  # noqa: F401


def test_mcp_edit_metadata_and_activity_search_are_read_only(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    store = app.state.store
    with store.connection() as db:
        pid = archive.create(db, '<p>A retained paragraph.</p>', title='History fixture')['id']
        archive.update(db, pid, {'page': '<p>An edited paragraph.</p>'}, 'Fixture editor')
        before = dict(db.execute('SELECT * FROM prompts WHERE id=?', (pid,)).fetchone())

    async def run():
        server = build_mcp(config, stdio_token='read-test-token')
        tools = {tool.name: tool for tool in await server.list_tools()}
        assert tools['pinespeak_page_edit_info'].annotations.readOnlyHint is True
        assert {'edited', 'active'} <= set(tools['pinespeak_search_notebook'].inputSchema['properties']['order']['enum'])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture') as client:
            context = SimpleNamespace(request_context=SimpleNamespace(lifespan_context={'client': client}))
            info = await server._tool_manager.get_tool('pinespeak_page_edit_info').fn(page_id=pid, ctx=context)
            assert info['sections'][0]['text'] == 'An edited paragraph.'
            assert info['sections'][0]['by'] == 'Fixture editor'
            result = await server._tool_manager.get_tool('pinespeak_search_notebook').fn(
                ctx=context, query='edited:"last 24 hours"', order='edited')
            assert pid in {item['id'] for item in result['items']}
    asyncio.run(run())
    with store.connection() as db:
        after = dict(db.execute('SELECT * FROM prompts WHERE id=?', (pid,)).fetchone())
    assert after == before, 'Reading metadata/searching must not mark the page active or edited'


def test_page_edit_history_reaches_backup_and_rejects_unowned_paths(setup):
    spark, backup, root = setup
    pid, relative = 'note:example', 'Pages/note_example/history.json'
    raw = b'{"format":"pinenote-history","versions":[{"title":"Original"}]}'
    original_get = spark.get

    def get(route, timeout=8):
        if route == '/notebook/folders/shared?history=true':
            return 200, {'pages': [pid], 'items': [
                {'id': pid, 'path': relative, 'sha256': hashlib.sha256(raw).hexdigest()}]}
        return original_get(route, timeout)

    def download(route, target):
        assert route == '/notebook/folders/note%3Aexample/files/history.json'
        target.write_bytes(raw)
        return 200

    spark.get, spark.download = get, download
    assert backup.run_once()['state'] == 'ok'
    assert (root / 'share/PineSpeak' / relative).read_bytes() == raw
    for path in ('Pages/note_other/history.json', 'Pages/note_example/../history.json',
                 'Pages/note_example/history.json/secret', 'history.json'):
        assert not mod.safe_page_path(path, pid)
