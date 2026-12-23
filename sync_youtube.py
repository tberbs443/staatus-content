#!/usr/bin/env python3
"""Pulls videos from the STAATUS YouTube playlist into data/youtube.js.

Usage:
  python3 sync_youtube.py          # pull playlist via yt-dlp into data/youtube.js
  python3 sync_youtube.py --push   # commit and push data/youtube.js if changed
"""
import argparse
import json
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PLAYLIST = 'https://www.youtube.com/playlist?list=PLMvvxK1k0nB4'


def fetch_playlist(playlist_url):
    ytdlp = shutil.which('yt-dlp') or os.path.expanduser('~/.pyenv/shims/yt-dlp')
    r = subprocess.run(
        [ytdlp, '--flat-playlist', '--no-warnings', '-J', playlist_url],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or 'yt-dlp failed').strip())
    data = json.loads(r.stdout)
    out = []
    seen = set()
    for e in (data.get('entries') or []):
        vid = (e.get('id') or '').strip()
        if not vid or vid in seen:
            continue
        title = (e.get('title') or '').strip()
        if title in ('[Private video]', '[Deleted video]'):
            continue
        seen.add(vid)
        channel = (e.get('channel') or e.get('uploader') or '').strip()
        out.append({
            'id': 'yt-pl-' + vid,
            'ytId': vid,
            'url': 'https://www.youtube.com/watch?v=' + vid,
            'title': title or ('YouTube · ' + vid),
            'note': channel,
            'playlist': data.get('title') or 'staatus',
            'seed': True,
        })
    return data.get('title') or 'staatus', out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--playlist', default=DEFAULT_PLAYLIST, help='YouTube playlist URL (public or unlisted)')
    ap.add_argument('--push', action='store_true', help='Commit and push data/youtube.js if changed')
    a = ap.parse_args()

    pl_title, items = fetch_playlist(a.playlist)
    os.makedirs(os.path.join(HERE, 'data'), exist_ok=True)
    out_path = os.path.join(HERE, 'data', 'youtube.js')
    blob = json.dumps(items, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write('window.__YOUTUBE = ' + blob + ';\n')

    print('%d YouTube videos from "%s" -> %s' % (len(items), pl_title, out_path))

    if a.push:
        rel = os.path.relpath(out_path, HERE)
        subprocess.run(['git', 'add', rel], cwd=HERE, check=True)
        if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=HERE).returncode == 0:
            print('No YouTube playlist changes to publish.')
            return
        subprocess.run(['git', 'commit', '-m', 'Update YouTube playlist'], cwd=HERE, check=True)
        subprocess.run(['git', 'pull', '--rebase', '--quiet'], cwd=HERE)
        helper = ['-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential'] if shutil.which('gh') else []
        subprocess.run(['git'] + helper + ['push'], cwd=HERE, check=True)
        print('Published YouTube playlist. The site updates in about a minute.')


if __name__ == '__main__':
    main()
