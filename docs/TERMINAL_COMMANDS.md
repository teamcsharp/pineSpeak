# Spark terminal controls

These commands are installed in `/bin` on Spark and can be run from any working
directory as the PineSpeak operator. On Spark `/bin` resolves to `/usr/bin`.
The same launchers are available in this repository's `bin/` directory.

| Command | Action |
|---|---|
| `pinespeak_up` | Start missing Clip/Whisper dependencies and PineSpeak, then verify readiness. |
| `pinespeak_down` | Stop PineSpeak; keep the shared Clip owner and Whisper services running. |
| `pinespeak_status` | Show service, worker, Clip, transcription provider, MCP and capture readiness. |
| `pinespeak_restart` | Validate and repair supported local setup, reinitialize PineSpeak, then check readiness. |

All commands accept `--json` for a machine-readable report. `--timeout 60` sets
the readiness wait, from 1 to 120 seconds (default 45). The commands use bounded
HTTP and systemd calls; a failing service produces a nonzero exit code.

```sh
pinespeak_status
pinespeak_restart
pinespeak_status --json
```

From another computer with the existing Spark SSH connection:

```sh
ssh spark pinespeak_status
ssh spark pinespeak_restart
```

`up` is idempotent. `down` does not disable boot startup; the existing enabled
systemd unit starts PineSpeak again on the next host boot. The commands never
start a microphone recording. A Clip that is away is reported independently of
service readiness, so saved recordings and MCP remain available.

## Repair boundaries

Restart checks the existing virtual environment, credentials and configuration;
restores a missing standard configuration or canonical PineSpeak systemd unit;
restores private runtime/data permissions; reloads systemd; clears a failed
PineSpeak state and starts its dependencies when needed. Existing custom or
corrupt configuration is preserved and reported for review. It does not recreate
the database, rotate credentials, erase recordings, reinstall models, or replace
a custom service unit.

The controller runs as the service operator. The root-owned `/bin` launcher drops
root to that operator when invoked with sudo. Only fixed service operations and
installation of the validated canonical unit use elevated privileges.

Active capture, an armed physical-button watch or running jobs block `down` and
`restart` by default. `--force` explicitly permits PineSpeak downtime during that
work; it can interrupt ephemeral RTC speech or an in-progress job. It still does
not stop a physical SD recording or restart a shared dependency whose activity
cannot be shown idle. Normal background recovery retains existing local files.

Exit codes: `0` success/ready, `1` system operation failure, `2` configuration or
usage problem, `3` service not ready, `4` busy work protected from interruption.

Use `scripts/install_commands.py` for a dry run or add `--apply` to install the
reviewed launchers. The installer preserves unrelated existing command names,
records backups, and checks installed content. Equivalent Python entry points
are `.venv/bin/pinespeak service up|down|status|restart`.
