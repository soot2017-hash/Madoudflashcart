#!/usr/bin/env python3
"""Prepare an unsigned APK for signing with apksigner.

Takes a previously released APK as the base, drops all v1 JAR signature
files (the v2/v3 signing block is never copied because the zip is rebuilt
from entries), refreshes assets/www content from the repository's app/
directory, and patches versionCode/versionName in the binary
AndroidManifest.xml. Uncompressed entries (resources.arsc, launcher icons)
are rewritten with 4-byte data alignment so the output is zipalign-clean.

Secrets are never read or printed by this tool.
"""
import argparse
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from patch_manifest import patch_version

SIG_SUFFIXES = ('.SF', '.RSA', '.DSA', '.EC')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True, help='base APK (already zipaligned)')
    ap.add_argument('--app-dir', required=True, help='repo app/ directory for fresh assets/www')
    ap.add_argument('--out', required=True)
    ap.add_argument('--old-code', type=int, required=True)
    ap.add_argument('--new-code', type=int, required=True)
    ap.add_argument('--old-name', required=True)
    ap.add_argument('--new-name', required=True)
    args = ap.parse_args()

    replacements = {}
    app = args.app_dir
    replacements['assets/www/index.html'] = open(os.path.join(app, 'index.html'), 'rb').read()
    replacements['assets/www/sw.js'] = open(os.path.join(app, 'sw.js'), 'rb').read()
    packs = os.path.join(app, 'packs')
    for fn in os.listdir(packs):
        replacements['assets/www/packs/' + fn] = open(os.path.join(packs, fn), 'rb').read()

    src = zipfile.ZipFile(args.base)
    entries = []
    for info in src.infolist():
        name = info.filename
        if name.startswith('META-INF/') and (
                name == 'META-INF/MANIFEST.MF' or name.endswith(SIG_SUFFIXES)):
            continue
        if name == 'AndroidManifest.xml':
            continue
        data = replacements.pop(name, None)
        if data is None:
            data = src.read(name)
        entries.append((name, data, info.compress_type))
    if replacements:
        raise SystemExit('app/ content not present in base APK: ' + ', '.join(sorted(replacements)))

    manifest = patch_version(src.read('AndroidManifest.xml'),
                             args.old_code, args.new_code, args.old_name, args.new_name)

    with open(args.out, 'wb') as f:
        with zipfile.ZipFile(f, 'w') as z:
            for name, data, method in entries:
                write_entry(f, z, name, data, method)
            write_entry(f, z, 'AndroidManifest.xml', manifest, zipfile.ZIP_DEFLATED)

    with zipfile.ZipFile(args.out) as z:
        assert z.testzip() is None
        assert set(z.namelist()) == set(n for n, _, _ in entries) | {'AndroidManifest.xml'}
    print('unsigned APK written:', args.out, os.path.getsize(args.out), 'bytes')


def write_entry(raw, z, name, data, method):
    pad = 0
    if method == zipfile.ZIP_STORED:
        offset = raw.tell()
        pad = (4 - ((offset + 30 + len(name)) % 4)) % 4
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = method
    info.extra = b'\x00' * pad
    z.writestr(info, data)


if __name__ == '__main__':
    main()
