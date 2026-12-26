# Deployment and service operations

Current host: lilspark, ARM64, /home/ehm_eckx/pineSpeak. The runtime environment is .venv. No Whisper model or SDK environment was reinstalled.

## Service controls

```sh
sudo systemctl status pinespeak.service
sudo systemctl start pinespeak.service
sudo systemctl stop pinespeak.service
sudo systemctl restart pinespeak.service
journalctl -u pinespeak.service -n 100 --no-pager
/home/ehm_eckx/pineSpeak/.venv/bin/pinespeak diagnose
```

PineSpeak is enabled at boot. ReSpeaker and Whisper remain separate existing providers. The legacy respeaker-sync service is disabled; pinespeak.service declares a conflict to prevent both schedulers from running simultaneously. Do not manually enable the old scheduler while PineSpeak owns synchronization.

The service runs as ehm_eckx, with a private temporary directory, no new privileges, read-only system/home protection and write access to PineSpeak data. Runtime credentials are read-only to the daemon. The service restarts on failure. The database process lock rejects duplicate instances using the same repository.

## Installation and upgrade

```sh
cd /home/ehm_eckx/pineSpeak
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install -e . --no-deps
.venv/bin/pytest -q
.venv/bin/python scripts/prepare_sdk.py
/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests/.venv/bin/python scripts/test_sdk_patch.py
.venv/bin/python scripts/install.py
```

The migration installer verifies prerequisites and the existing services, checks the port, verifies Clip IDLE before and after stopping the legacy scheduler, imports existing data, backs up every modified integration/SDK/unit file, installs the service, restricts Clip Control to loopback, and health-checks startup. It has no forced-recovery option and never reuses another application's master key.

It writes runtime/last-deployment.json and a dated runtime/deployments directory. The latter is an immutable rollback reference for that deployment. It does not delete original recordings.

If the Clip is unavailable, scripts/install_retained.py can initially deploy the repository service while leaving every existing service unchanged. That mode imports the established worker's completed output, disables device operations and reports respeaker-sync as scheduler. It is an alternative initial deployment, not the current migrated state.

## Configuration

runtime/config.json accepts data_dir, recordings_dir, legacy_transcripts_dir, clients_file, clip_url, whisper_url, public_url, interval (minimum 10 seconds), scheduler, legacy_scheduler, device_operations, model, language, max_attempts. Configuration changes require restarting PineSpeak. Provider URLs are server-owned.

Current migrated settings: scheduler=true, legacy_scheduler=false, device_operations=true. Never enable both scheduling systems. Runtime/clients/*.token files have mode 0600; runtime is mode 0700. The CLI grants new clients read-only by default. Revoke a client with pinespeak client NAME --revoke.

## Rollback and backups

```sh
cd /home/ehm_eckx/pineSpeak
.venv/bin/python scripts/rollback.py runtime/last-deployment.json
```

Rollback checks that deployed files have not since been edited, restores backed-up files and prior service enable/running states, and retains the database and all audio/transcripts. Run while the Clip is idle because reloading restored SDK source requires restarting its control process. The most recent full-migration rollback returns to the retained-scheduler PineSpeak deployment, not an empty project.

For data backups, use SQLite's online backup API while live, or stop PineSpeak and copy the database with its WAL files consistently. Separately back up the existing recording and transcript roots. Do not copy only a live main SQLite file or put the database on a client-side SMB filesystem.

Source upgrades should be backed up before editing the project. The installer backs up external SDK/UI/unit changes, not every prior version of PineSpeak source.
