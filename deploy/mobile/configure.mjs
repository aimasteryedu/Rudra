import { writeFile } from 'node:fs/promises';

const target = process.argv[2] || process.env.RUDRA_PUBLIC_URL;
if (!target || !URL.canParse(target)) {
  throw new Error('Provide your RUDRA-AI hub HTTPS origin.');
}
const hub = new URL(target);
if (hub.protocol !== 'https:' || hub.username || hub.password || hub.pathname !== '/' || hub.search || hub.hash) {
  throw new Error('Configure the app with the HTTPS origin of your RUDRA-AI hub.');
}
const config = {
  appId: 'ai.rudra.command',
  appName: 'RUDRA-AI',
  webDir: '../../ui',
  server: { url: hub.origin, cleartext: false },
};
await writeFile(new URL('./capacitor.config.json', import.meta.url), JSON.stringify(config, null, 2) + '\n');
