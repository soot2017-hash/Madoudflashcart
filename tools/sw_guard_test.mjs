#!/usr/bin/env node
/**
 * Service worker guard test — keeps the offline cache from silently regressing.
 *
 * Background: on 2026-12-05 a merge left main's app/sw.js as a 20-byte stub
 * (`const VER='fc-v52';`), so the live PWA served no offline cache for ~2 days
 * until PR #33 restored the full worker (fc-v55) on 2026-12-07.
 *
 * This test fails (exit 1) unless app/sw.js:
 *   1. is at least SW_MIN_BYTES (a real worker, not a stub),
 *   2. defines a cache name constant (const VER='fc-vNN'),
 *   3. defines a SHELL list that includes the vendored ts-fsrs file,
 *   4. pre-caches SHELL on install (cache.addAll),
 *   5. has an offline fetch fallback for same-origin GETs,
 *   6. references only SHELL files that actually exist next to sw.js.
 *
 * Run: node tools/sw_guard_test.mjs
 */
import { readFileSync, existsSync } from 'node:fs';
import { dirname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = process.env.APP_PATH || join(HERE, '..', 'app');
const SW_PATH = process.env.SW_PATH || join(APP, 'sw.js');

const SW_MIN_BYTES = 800; // full fc-v55 worker = 1182 B; stub was 20 B
const VENDOR_SHELL_ENTRY = './vendor/ts-fsrs-5.4.1.umd.js';

const FAILS = [];
const check = (name, cond, actual = '') => {
  console.log((cond ? 'PASS' : 'FAIL'), name, actual ? ('| ' + actual) : '');
  if (!cond) FAILS.push(name);
};

let src = '';
try {
  src = readFileSync(SW_PATH, 'utf8');
} catch (e) {
  console.log('FAIL', 'sw.js readable', '| ' + e.message);
  process.exit(1);
}

check('sw.js size >= ' + SW_MIN_BYTES + ' B', src.length >= SW_MIN_BYTES, src.length + ' B');

const ver = src.match(/const\s+VER\s*=\s*['"]([^'"]+)['"]/);
check('cache name defined (const VER=...)', !!ver, ver ? ver[1] : 'not found');

check('SHELL list defined', /SHELL\s*=\s*\[/.test(src));

check('SHELL includes vendored ts-fsrs', src.includes(VENDOR_SHELL_ENTRY), VENDOR_SHELL_ENTRY);

check('install pre-caches SHELL (addAll)', /addEventListener\(\s*['"]install['"]/.test(src) && /addAll\s*\(\s*SHELL\s*\)/.test(src));

check('fetch handler registered', /addEventListener\(\s*['"]fetch['"]/.test(src));

check('offline fallback for same-origin GET',
  /location\.origin/.test(src) && /caches\.match\s*\(\s*['"]\.\/index\.html['"]/.test(src));

// Every relative SHELL entry must exist on disk, else install's addAll rejects.
if (/SHELL\s*=\s*\[([^\]]*)\]/.test(src)) {
  const list = src.match(/SHELL\s*=\s*\[([^\]]*)\]/)[1];
  const entries = [...list.matchAll(/['"]([^'"]+)['"]/g)].map(m => m[1]);
  const missing = [];
  for (const e of entries) {
    if (!e.startsWith('./')) continue;          // only relative paths are addAll'd from disk
    if (e === './') continue;                   // directory entry
    const p = normalize(join(APP, e));
    if (!existsSync(p)) missing.push(e);
  }
  check('all relative SHELL files exist in app/ (' + entries.length + ' entries)',
    missing.length === 0, missing.length ? 'missing: ' + missing.join(', ') : 'all present');
} else {
  check('all relative SHELL files exist in app/', false, 'SHELL list not parseable');
}

console.log(FAILS.length ? 'GUARD FAIL (' + FAILS.length + ')' : 'GUARD OK');
process.exit(FAILS.length ? 1 : 0);
