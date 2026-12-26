# Terminal controls and MCP application deployment

Deployed 2026-12-25 on Spark. All four `/bin/pinespeak_*` commands are installed.
On this host `/bin` resolves to `/usr/bin`; command links point to the root-owned
`/usr/local/libexec/pinespeak-control` launcher. Repository wrappers remain in `bin/`.

- `pinespeak_status` passed as the operator and through sudo's privilege drop.
- `pinespeak_down` and `pinespeak_up` passed against idle services.
- `pinespeak_restart` initially protected in-progress automatic inventory, then
  passed when idle; canonical configuration/permissions and boot registration
  were checked. Shared Clip and Whisper processes were not restarted.
- All 15 existing recording rows compare exactly to the database backup.
- 215 Python tests passed, including real MCP HTTP/stdio with synthetic devices,
  deterministic client lifecycle, command guards and installer preservation.
- Deployed read-only HTTP and stdio checks each found 49 tools, four concrete
  resources, both dictation modes, a running worker and correctly denied
  unauthenticated access. Resource templates remain available as well.
- Final command installer dry run reports no changes.

No hardware capture, transcription insertion, clipboard write, recording deletion
or delivery to another session was initiated by validation. The service is ready;
applications must configure their own scoped MCP credential and consume text in
their own editor, or use PineBox's Windows field adapter.

Guides: [Terminal commands](TERMINAL_COMMANDS.md) and
[Applications and MCP](MCP_APPLICATIONS.md).

Database backup: `/home/ehm_eckx/pineSpeak/runtime/backups/commands-mcp-20261225T085753711538Z/pinespeak.sqlite3`

Command-install backup: `/usr/local/libexec/pinespeak-command-backups/1798188994515331044`

Machine-readable reports: `mcp-application-live-results.json`,
`../runtime/commands-mcp-deployment.json`, and `../runtime/commands-install.json`.
