# Pine ecosystem integration

The audit found Pine Box's FastAPI service in the spark-agent Docker container, host networking, with /home/ehm_eckx/pinevoice-stack/spark-agent mounted at /app. Its source counterpart is /home/ehm_eckx/PineStack. Existing conventions are bearer-authenticated REST and SSE. No general service registry was found.

PineSpeak reuses those transport conventions and supplies /.well-known/pinespeak.json as a self-description. No alternate Pine discovery bus or command-execution architecture was introduced. PineSpeak has its own scoped credentials; Pine Box's master key was not copied or reused.

A dedicated PineSpeak button opens the central management UI inside Pine Client/Pine Box. The deployment adds a bounded integration block to desktop/renderer/index.html and frontend/pages/control_panel.html in both source and live trees. Refresh the web panel or reopen the desktop shell to load it. The central URL is configured in integrations/pine-client.html; change it when moving hosts.

All clients reference the same database and audio library. Native clipboard operations occur on the computer displaying the UI and only after a button click. Automatic clipboard replacement, cross-device clipboard delivery and transcript execution are absent.

## Connect a service

Provision one token per consumer:
```sh
cd /home/ehm_eckx/pineSpeak
.venv/bin/pinespeak client my-consumer
# Private credential: runtime/clients/my-consumer.token
# Add --scopes read,write only when that consumer needs mutation.
# Device control additionally requires the device scope.
```

Use integrations/client.py for dependency-free Python access. Discover endpoints from /.well-known/pinespeak.json; use /events or /events/stream for transcript notification. Store the cursor with the consumer's own state. No pushes into editors, agents, public inboxes or command runners occur automatically.

Example stdio MCP configuration:
```json
{
  "mcpServers": {
    "pinespeak": {
      "command": "/home/ehm_eckx/pineSpeak/.venv/bin/pinespeak",
      "args": ["mcp"],
      "env": {
        "PINESPEAK_TOKEN_FILE": "/home/ehm_eckx/pineSpeak/runtime/clients/my-consumer.token"
      }
    }
  }
}
```

For HTTP-capable MCP clients, use http://10.89.1.246:8179/mcp and the same client's Authorization header. Transport handling is supplied by the [official Python MCP SDK](https://github.com/modelcontextprotocol/python-sdk), pinned in requirements.lock.

The server forwards caller authorization to the REST interface. Stdio processes do not start a scheduler or connect to Bluetooth. Neither transport inherits an operator credential when the caller lacks one. Existing Hermes/BTOK/LLM configuration files were not overwritten; they can consume the shared interface using a provisioned token.

## MCP dictation and terminal control

See [Applications and MCP dictation](docs/MCP_APPLICATIONS.md) for RTC/physical-button leases, event consumers, and the reusable client helper. The destination application owns its text field; PineBox provides the Windows adapter for typing across other applications. See [Spark terminal controls](docs/TERMINAL_COMMANDS.md) for the installed up/down/status/restart commands.
