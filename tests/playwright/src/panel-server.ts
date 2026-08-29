/**
 * Starts the FastAPI panel app via uvicorn as a child process, configured to
 * point at the mock API server instead of a real HA instance.
 *
 * Environment variables injected:
 *   HA_BASE_URL        — points to the mock API server (http://127.0.0.1:MOCK_PORT)
 *   OPTIONS_FILE       — a temp JSON file with minimal addon options
 *   SUPERVISOR_TOKEN   — set to "mock-token" (no real auth needed)
 *   PANEL_PORT         — where uvicorn listens for Playwright
 *
 * The CSRF guard in routes.py checks client IP against _INGRESS_PROXY_IPS.
 * We patch it by adding 127.0.0.1 to the set (already there in the source).
 * For form POSTs, Playwright sends from 127.0.0.1 which is already allowed.
 */

import { spawn, ChildProcess } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import * as os from 'os';

const PANEL_PORT = parseInt(process.env.PANEL_PORT || '8765', 10);
const MOCK_API_PORT = parseInt(process.env.MOCK_API_PORT || '8766', 10);

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..'); // panel repo root
const PANEL_DIR = path.join(REPO_ROOT, 'panel');

let _panelProcess: ChildProcess | null = null;
let _optionsFile: string | null = null;

// Fabricated HA user id (32 hex, the shape HA uses) for the suite. The panel
// is fail-closed, so tests must be explicitly allow-listed — an empty list
// denies everyone and every page would 403.
export const TEST_USER_ID = '1111111111111111111111111111aaaa';

function writeOptionsFile(): string {
  const tmpFile = path.join(os.tmpdir(), 'panel_playwright_options.json');
  const options = {
    // api_key retired in v0.11.0 — the integration uses HA's own auth now.
    refresh_seconds: 2,
    allowed_user_ids: [TEST_USER_ID],
  };
  fs.writeFileSync(tmpFile, JSON.stringify(options));
  return tmpFile;
}

export async function startPanelServer(): Promise<void> {
  _optionsFile = writeOptionsFile();

  const env = {
    ...process.env,
    HA_BASE_URL: `http://127.0.0.1:${MOCK_API_PORT}`,
    OPTIONS_FILE: _optionsFile,
    SUPERVISOR_TOKEN: 'mock-token',
    PYTHONPATH: PANEL_DIR,
  };

  return new Promise((resolve, reject) => {
    // Use python3.12 -m uvicorn (avoids the system uvicorn on Python 3.9
    // which doesn't support `int | None` union syntax used in routes.py).
    // Falls back to plain `uvicorn` if python3.12 is not available.
    const uvicornCmd = process.platform === 'darwin' ? 'python3.12' : 'python3';
    const uvicornArgs = process.platform === 'darwin'
      ? ['-m', 'uvicorn', 'app.main:create_app', '--factory',
         '--host', '127.0.0.1', '--port', String(PANEL_PORT), '--log-level', 'info']
      : ['-m', 'uvicorn', 'app.main:create_app', '--factory',
         '--host', '127.0.0.1', '--port', String(PANEL_PORT), '--log-level', 'info'];

    _panelProcess = spawn(
      uvicornCmd,
      uvicornArgs,
      {
        cwd: PANEL_DIR,
        env,
        stdio: ['ignore', 'pipe', 'pipe'],
      }
    );

    let started = false;
    let lastErr = '';
    let lastOut = '';

    const STARTUP_SIGNALS = [
      'Application startup complete',
      'Uvicorn running on',
      'started server process',
    ];

    function checkStarted(txt: string): void {
      if (!started && STARTUP_SIGNALS.some((s) => txt.toLowerCase().includes(s.toLowerCase()))) {
        started = true;
        resolve();
      }
    }

    _panelProcess.stderr?.on('data', (data: Buffer) => {
      const txt = data.toString();
      lastErr += txt;
      checkStarted(txt);
    });

    _panelProcess.stdout?.on('data', (data: Buffer) => {
      const txt = data.toString();
      lastOut += txt;
      checkStarted(txt);
    });

    _panelProcess.on('error', (err) => {
      if (!started) reject(err);
    });

    _panelProcess.on('exit', (code) => {
      if (!started) {
        reject(new Error(`Panel process exited early (code ${code}). stderr: ${lastErr}`));
      }
    });

    // Safety timeout — 25s to allow for health check + slow startup
    setTimeout(() => {
      if (!started) {
        reject(new Error(`Panel server didn't start within 25s. stdout: ${lastOut} stderr: ${lastErr}`));
      }
    }, 25_000);
  });
}

export async function stopPanelServer(): Promise<void> {
  return new Promise((resolve) => {
    if (!_panelProcess) {
      resolve();
      return;
    }
    _panelProcess.once('exit', () => {
      _panelProcess = null;
      if (_optionsFile && fs.existsSync(_optionsFile)) {
        fs.unlinkSync(_optionsFile);
        _optionsFile = null;
      }
      resolve();
    });
    _panelProcess.kill('SIGTERM');
    // Force kill after 3s
    setTimeout(() => {
      _panelProcess?.kill('SIGKILL');
    }, 3000);
  });
}

export { PANEL_PORT };
