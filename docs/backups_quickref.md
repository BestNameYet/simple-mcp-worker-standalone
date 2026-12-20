# Backups & Clean Restore Quick Reference

Repo root (Windows): `C:\Users\samue\Documents\GitHub\simple-mcp-worker-standalone`  
Repo root (WSL2): `/mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone`  
Backups dir: `<repo>\backups\` (`<repo>/backups/` in WSL2)

## Archive Naming & Contents

Format: `simple-mcp-worker-standalone-build-YYYYMMDD-HHMMSS.zip`

Included in each point-in-time build backup:
- Source, configs, tests, docs, `bulletin.json`, `start_server.bat`, `restore_backup.bat`
- `requirements.lock.txt` — exact `pip freeze` captured from Windows Python at backup time
- `package-lock.json` — exact Node dependency lockfile at backup time
- `build_manifest.json` — timestamp, git commit, Python version, package count, and SHA-256 hashes of every archived file

Excluded: `.git`, `node_modules`, `backups`, `.venv`, `__pycache__`, `.pytest_cache`, `.wrangler`, `*.pyc`, `*.pyo`, `*.log`

*(Older `*-src-*.zip` archives may lack `requirements.lock.txt` and `build_manifest.json`; `restore_backup.bat` falls back to `requirements.txt`.)*

## List & Inspect Backups (Read-Only, `child` mode)

```bash
# List archives (newest first)
ls -lt /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone/backups/*.zip

# Inspect archive entries
python3 -m zipfile -l /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone/backups/<backup>.zip

# Read build manifest and pinned Python versions from an archive
python3 - <<'PY'
import zipfile
zp = "/mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone/backups/<backup>.zip"
with zipfile.ZipFile(zp) as zf:
    print(zf.read("build_manifest.json").decode())
    if "requirements.lock.txt" in zf.namelist():
        print("--- requirements.lock.txt ---")
        print(zf.read("requirements.lock.txt").decode())
PY
```

## Restore a Backup (`restore_backup.bat`)

Run directly on Windows (do **not** run in `child` mode—it kills port `8765` and `cloudflared.exe`):

```bat
REM Interactive picker (lists backups newest first)
C:\Users\samue\Documents\GitHub\simple-mcp-worker-standalone\restore_backup.bat

REM Direct path
C:\Users\samue\Documents\GitHub\simple-mcp-worker-standalone\restore_backup.bat "C:\path\to\backup.zip"

REM Non-interactive confirmation
C:\Users\samue\Documents\GitHub\simple-mcp-worker-standalone\restore_backup.bat "C:\path\to\backup.zip" /y
```

### What `restore_backup.bat` Does (Clean-Slate Rebuild)
1. Stops the port `8765` listener and `cloudflared.exe`.
2. Removes existing build files and old dependencies (`node_modules`, `.venv`, `__pycache__`, etc.), preserving only `.git`, `backups`, and `restore_backup.bat`.
3. Extracts the selected `.zip` cleanly into the repo directory.
4. Creates a fresh isolated `.venv` (no system site-packages) and installs with `--no-cache-dir` from `requirements.lock.txt` (falling back to `requirements.txt`), then runs `npm ci` (falling back to `npm install`).
5. Prepends `.venv\Scripts` to `PATH` and calls `start_server.bat`.

## Creating a New Point-in-Time Backup

1. Capture exact Windows Python packages:
   `/mnt/c/Users/samue/AppData/Local/Python/bin/python.exe -m pip freeze` -> write as `requirements.lock.txt` inside the zip.
2. Zip the repo excluding `.git`, `node_modules`, `backups`, `.venv`, `__pycache__`, `.pytest_cache`, `.wrangler`, `*.pyc`, `*.pyo`, `*.log`.
3. Include `build_manifest.json` (`created_at`, `git_commit`, `python_version`, `pinned_python_packages`, `has_package_lock_json`, `files_sha256`).
4. Verify archive integrity with `zipfile.ZipFile.testzip() == None`.

*(Current baseline backup: `simple-mcp-worker-standalone-build-20261219-192435.zip`, Python 3.14.7, 20 pinned packages.)*
