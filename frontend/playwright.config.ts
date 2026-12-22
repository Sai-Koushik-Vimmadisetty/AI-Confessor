import path from 'node:path';
import { defineConfig, devices } from '@playwright/test';

const speech = path.resolve(import.meta.dirname, 'e2e/speech.wav');
const python = process.env.PYTHON ?? 'uv run python';

// Set E2E_URL to test something already running, such as the Docker Compose stack.
const running = process.env.E2E_URL;

/** The built app and a real server with real speech models. Only the AI model is scripted. */
export default defineConfig({
  testDir: 'e2e',
  timeout: 45_000,
  workers: 1, // Speech recognition runs in real time and needs the CPU to itself.
  retries: process.env.CI ? 1 : 0,
  use: {
    ...devices['Pixel 7'],
    baseURL: running ?? 'http://localhost:4173',
    trace: 'retain-on-failure',
    permissions: ['microphone'],
    launchOptions: {
      executablePath: process.env.CHROME_PATH,
      args: [
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
        `--use-file-for-fake-audio-capture=${speech}`,
      ],
    },
  },
  webServer: running
    ? undefined
    : [
        {
          command: `${python} -m uvicorn --factory app.main:create_app --port 8000`,
          cwd: '../backend',
          url: 'http://localhost:8000/health',
          timeout: 120_000,
          env: { LLM_PROVIDER: 'mock', TURNS_PER_MINUTE_PER_IP: '1000', LOG_LEVEL: 'WARNING' },
        },
        { command: 'npm run build && npm run preview', url: 'http://localhost:4173' },
      ],
});
