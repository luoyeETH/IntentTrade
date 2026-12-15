// intent-trade serve starts a background KOL poller when
// config/settings.yaml twitter.auto_poll is true (default).
// Browser "自动刷新" only re-reads SQLite; this process does the pulls.
const fs = require('node:fs');
const path = require('node:path');

function loadLocalEnv(envFile) {
  const out = {};
  if (!fs.existsSync(envFile)) return out;
  for (const rawLine of fs.readFileSync(envFile, 'utf8').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq <= 0) continue;
    const key = line.slice(0, eq).trim();
    let val = line.slice(eq + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) {
      val = val.slice(1, -1);
    }
    out[key] = val;
  }
  return out;
}

module.exports = {
  apps: [
    {
      name: 'intent-trade',
      cwd: '/home/IntentTrade',
      script: '/home/IntentTrade/.venv/bin/intent-trade',
      args: 'serve --host 127.0.0.1 --port 8787',
      interpreter: 'none',
      instances: 1,
      exec_mode: 'fork',
      autorestart: true,
      max_restarts: 20,
      min_uptime: '5s',
      env: loadLocalEnv(path.join(__dirname, '.env')),
      error_file: '/home/IntentTrade/logs/pm2-error.log',
      out_file: '/home/IntentTrade/logs/pm2-out.log',
      merge_logs: true,
      time: true,
    },
  ],
};
