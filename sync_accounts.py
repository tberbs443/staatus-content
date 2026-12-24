#!/usr/bin/env python3
"""Pulls all posts from tracked inspiration Instagram accounts (e.g. @downloaded)
using Meta Graph API business_discovery and the existing STAATUS HQ Keychain token.

Usage:
  python3 sync_accounts.py                     # pull default accounts (downloaded)
  python3 sync_accounts.py --account foo bar   # pull specific public Business/Creator accounts
  python3 sync_accounts.py --push              # commit & push data/inspo-*.js if changed
"""
import argparse
import base64
import io
import json
import os
import re
import shutil
import subprocess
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
DEFAULT_ACCOUNTS = ['downloaded']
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


def api_get(path, token, params=None):
    url = '%s/%s/%s' % (API_HOST, API_VERSION, path.lstrip('/'))
    if params:
        url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def clean_title(caption):
    if not caption:
        return 'Post'
    first = str(caption).strip().splitlines()[0].strip()
    line = re.sub(r'(?:\s+#\S+)+$', '', first)
    line = re.sub(r'\s+', ' ', line).strip()
    if not line:
        line = re.sub(r'\s+', ' ', str(caption)).strip()
    return (line[:87] + '...') if len(line) > 90 else (line or 'Post')


def resize_jpeg_b64(raw, max_side=280, quality=68):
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


def fetch_account(ig_user_id, username, token, max_posts=300):
    items = []
    meta = {'username': username, 'followers': 0, 'media_count': 0}
    after = None
    while len(items) < max_posts:
        media_clause = 'media.limit(50)'
        if after:
            media_clause = 'media.limit(50).after(%s)' % after
        fields = 'business_discovery.username(%s){id,username,followers_count,media_count,%s{id,caption,media_type,timestamp,permalink,media_url,thumbnail_url,like_count,comments_count}}' % (username, media_clause)
        res = api_get(ig_user_id, token, {'fields': fields})
        bd = res.get('business_discovery') or {}
        if not bd:
            break
        meta['username'] = bd.get('username') or username
        meta['followers'] = int(bd.get('followers_count') or 0)
        meta['media_count'] = int(bd.get('media_count') or 0)
        mobj = bd.get('media') or {}
        data = mobj.get('data') or []
        if not data:
            break
        items.extend(data)
        after = ((mobj.get('paging') or {}).get('cursors') or {}).get('after')
        if not after or len(data) < 50:
            break
    items.sort(key=lambda m: m.get('timestamp', ''), reverse=True)
    return meta, items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ig-id', default=DEFAULT_IG_USER_ID)
    ap.add_argument('--account', nargs='+', default=DEFAULT_ACCOUNTS)
    ap.add_argument('--refresh-thumbs', action='store_true')
    ap.add_argument('--push', action='store_true')
    a = ap.parse_args()

    tok = get_token()
    data_dir = os.path.join(HERE, 'data')
    os.makedirs(data_dir, exist_ok=True)
    cache_path = os.path.join(data_dir, 'inspo-thumbs.json')
    have = {}
    if not a.refresh_thumbs and os.path.exists(cache_path):
        try:
            have = json.load(open(cache_path, encoding='utf-8'))
        except Exception:
            have = {}

    out_accounts = {}
    out_thumbs = {}
    for acct in a.account:
        uname = acct.lstrip('@').strip().lower()
        if not uname:
            continue
        meta, media = fetch_account(a.ig_id, uname, tok)
        posts = []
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
            caption = (m.get('caption') or '').strip()
            title = clean_title(caption)
            likes = int(m.get('like_count') or 0)
            comments = int(m.get('comments_count') or 0)
            # [code, date, title, label, likes, comments, kind, caption]
            posts.append([code, date_str, title, label, likes, comments, kind, caption[:400]])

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
                out_thumbs[code] = img_b64

        out_accounts[uname] = {
            'username': meta['username'],
            'followers': meta['followers'],
            'mediaCount': meta['media_count'],
            'posts': posts,
        }
        print('@%s: %d posts pulled (%d followers) | thumbs: %d new, %d failed' % (meta['username'], len(posts), meta['followers'], ok, fail))

    with open(cache_path, 'w', encoding='utf-8') as f:
        json.dump(have, f, ensure_ascii=False)

    out_acct = os.path.join(data_dir, 'inspo-accounts.js')
    with open(out_acct, 'w', encoding='utf-8') as f:
        f.write('window.__INSPO_ACCOUNTS = ' + json.dumps(out_accounts, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/') + ';\n')

    out_th = os.path.join(data_dir, 'inspo-thumbs.js')
    with open(out_th, 'w', encoding='utf-8') as f:
        f.write('window.__INSPO_THUMBS = ' + json.dumps(out_thumbs, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/') + ';\n')

    if a.push:
        rels = [os.path.relpath(out_acct, HERE), os.path.relpath(out_th, HERE)]
        subprocess.run(['git', 'add'] + rels, cwd=HERE, check=True)
        if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=HERE).returncode == 0:
            print('No inspiration account changes to publish.')
            return
        subprocess.run(['git', 'commit', '-m', 'Update tracked Instagram accounts (@downloaded)'], cwd=HERE, check=True)
        subprocess.run(['git', 'pull', '--rebase', '--quiet'], cwd=HERE)
        helper = ['-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential'] if shutil.which('gh') else []
        subprocess.run(['git'] + helper + ['push'], cwd=HERE, check=True)
        print('Published inspiration accounts. The site updates in about a minute.')


if __name__ == '__main__':
    main()
