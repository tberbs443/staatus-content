#!/usr/bin/env python3
"""Pulls @staatusstudios feed posts and thumbnails into data/posts.js and data/thumbs-posts.js.

Usage:
  python3 sync_posts.py          # pull via STAATUS HQ Instagram Keychain token & cache thumbs
  python3 sync_posts.py --push   # commit and push data/posts.js + data/thumbs-posts.js if changed
"""
import argparse
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

try:
    from PIL import Image
except ImportError:
    Image = None

HERE = os.path.dirname(os.path.abspath(__file__))
API_VERSION = 'v26.0'
API_HOST = 'https://graph.facebook.com'
KEYCHAIN_SERVICE = 'STAATUS HQ Instagram token'
DEFAULT_IG_USER_ID = '17841469419300352'
TYPE_LABELS = {
    'CAROUSEL_ALBUM': ('Carousel', 'p'),
    'VIDEO': ('Reel', 'reel'),
    'IMAGE': ('Image', 'p'),
}
CODE_RE = re.compile(r'https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(p|reel|tv)/([\w-]+)')


def get_token():
    r = subprocess.run(
        ['security', 'find-generic-password', '-s', KEYCHAIN_SERVICE, '-w'],
        capture_output=True, text=True, timeout=30,
    )
    tok = (r.stdout or '').strip() if r.returncode == 0 else ''
    if not tok:
        raise RuntimeError('Keychain item "%s" not found or inaccessible' % KEYCHAIN_SERVICE)
    return tok


def api_get(path_or_url, token, params=None):
    if path_or_url.startswith('https://'):
        url = path_or_url
    else:
        url = '%s/%s/%s' % (API_HOST, API_VERSION, path_or_url.lstrip('/'))
        if params:
            url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def fetch_media(user_id, token):
    res = api_get('%s/media' % user_id, token, {
        'fields': 'id,caption,media_type,timestamp,permalink,media_url,thumbnail_url,like_count,comments_count',
        'limit': '100',
    })
    items = list(res.get('data', []))
    nxt = (res.get('paging') or {}).get('next')
    while nxt:
        page = api_get(nxt, token)
        items += page.get('data', [])
        nxt = (page.get('paging') or {}).get('next')
    items.sort(key=lambda m: m.get('timestamp', ''), reverse=True)
    return items


def clean_title(caption):
    if not caption:
        return 'Post'
    line = re.sub(r'(?:\s+#\S+)+$', '', str(caption).strip())
    line = re.sub(r'[•\s]+', ' ', line).strip()
    if not line:
        line = re.sub(r'\s+', ' ', str(caption)).strip()
    return (line[:87] + '...') if len(line) > 90 else (line or 'Post')


def resize_jpeg_b64(raw, max_side=320, quality=74):
    if Image is not None:
        im = Image.open(io.BytesIO(raw))
        if im.mode != 'RGB':
            im = im.convert('RGB')
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format='JPEG', quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode('ascii')
    return base64.b64encode(raw).decode('ascii')


def fetch_thumb_b64(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read()
    return 'data:image/jpeg;base64,' + resize_jpeg_b64(raw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ig-id', default=DEFAULT_IG_USER_ID, help='Instagram business/creator user ID')
    ap.add_argument('--refresh-thumbs', action='store_true', help='Re-download all thumbnails')
    ap.add_argument('--push', action='store_true', help='Commit and push updated post files if changed')
    a = ap.parse_args()

    tok = get_token()
    media = fetch_media(a.ig_id, tok)

    cache_path = os.path.join(HERE, 'data', 'thumbs-posts.json')
    have = {}
    if not a.refresh_thumbs and os.path.exists(cache_path):
        try:
            have = json.load(open(cache_path, encoding='utf-8'))
        except Exception:
            have = {}

    posts = []
    thumbs = {}
    ok = fail = 0
    for m in media:
        link = m.get('permalink') or ''
        mm = CODE_RE.match(link)
        if not mm:
            continue
        code = mm.group(2)
        mtype = m.get('media_type') or 'IMAGE'
        label, kind = TYPE_LABELS.get(mtype, ('Post', 'reel' if mm.group(1) in ('reel', 'reels', 'tv') else 'p'))
        date_str = (m.get('timestamp') or '')[:10]
        title = clean_title(m.get('caption') or '')
        likes = int(m.get('like_count') or 0)
        comments = int(m.get('comments_count') or 0)
        posts.append([code, date_str, title, label, likes, comments, kind])

        img_b64 = '' if a.refresh_thumbs else (have.get(code) or '')
        if not img_b64:
            src_url = m.get('thumbnail_url') if mtype == 'VIDEO' else m.get('media_url')
            if src_url:
                try:
                    img_b64 = fetch_thumb_b64(src_url)
                    ok += 1
                except Exception:
                    fail += 1
            else:
                fail += 1
        if img_b64:
            have[code] = img_b64
            thumbs[code] = img_b64

    os.makedirs(os.path.join(HERE, 'data'), exist_ok=True)
    with open(cache_path, 'w', encoding='utf-8') as f:
        json.dump(have, f, ensure_ascii=False)

    out_posts = os.path.join(HERE, 'data', 'posts.js')
    posts_blob = json.dumps(posts, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    with open(out_posts, 'w', encoding='utf-8') as f:
        f.write('window.__POSTS = ' + posts_blob + ';\n')

    out_thumbs = os.path.join(HERE, 'data', 'thumbs-posts.js')
    thumbs_blob = json.dumps(thumbs, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    with open(out_thumbs, 'w', encoding='utf-8') as f:
        f.write('window.__POST_THUMBS = ' + thumbs_blob + ';\n')

    print('%d IG posts -> %s' % (len(posts), out_posts))
    print('post thumbs: %d new, %d failed, %d ready -> %s' % (ok, fail, len(thumbs), out_thumbs))

    if a.push:
        rels = [os.path.relpath(out_posts, HERE), os.path.relpath(out_thumbs, HERE)]
        subprocess.run(['git', 'add'] + rels, cwd=HERE, check=True)
        if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=HERE).returncode == 0:
            print('No Instagram post changes to publish.')
            return
        subprocess.run(['git', 'commit', '-m', 'Update Instagram posts'], cwd=HERE, check=True)
        subprocess.run(['git', 'pull', '--rebase', '--quiet'], cwd=HERE)
        helper = ['-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential'] if shutil.which('gh') else []
        subprocess.run(['git'] + helper + ['push'], cwd=HERE, check=True)
        print('Published Instagram posts. The site updates in about a minute.')


if __name__ == '__main__':
    main()
