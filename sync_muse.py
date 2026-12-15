#!/usr/bin/env python3
"""Pulls Muse-tagged content ideas from the private GitHub repo into data/ideas-muse.js.

Default source: tberbs443/staatus-content-ideas (via authenticated `gh` CLI).
Optional local folder: python3 sync_muse.py --dir /path/to/staatus-content-ideas
Add --push to commit and publish data/ideas-muse.js to the content site.
"""
import argparse
import base64
import hashlib
import html as htmllib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

try:
    from PIL import Image
except Exception:
    Image = None

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = 'tberbs443/staatus-content-ideas'

ALIASES = {
    'photoshoot content': "Photoshoot Content (When we're shooting for photoshoots)",
    'clever editing': 'Clever Editing (Steven Womback Style)',
    'on my phone or computer': 'On my PhoneORComputer',
    'phone / computer': 'On my PhoneORComputer',
    'on my phone/computer': 'On my PhoneORComputer',
    'a location we need to find': 'A Location We Need To Find',
    'ad ideas': 'Ad Ideas',
    'ad idea': 'Ad Ideas',
}

COLL_ALIASES = {
    'staatus content ideas': 'STAATUS Content Ideas',
    'for posts': 'For posts',
    'ugcs????': 'UGCs',
    'ugcs': 'UGCs',
    'ugc': 'UGCs',
    'ad ideas': 'Ad Ideas',
    'product shots': 'Product Shots',
    'a new raw hope for what we wanna do': 'New Raw Hope',
    'new raw hope': 'New Raw Hope',
    'inspo': 'Inspo',
}

COLL_MICRO = {
    'UGCs': 'UGC',
    'Ad Ideas': 'Ad Ideas',
    'Product Shots': 'Product Pictures',
}

FIELD_RE = re.compile(
    r'^(?:[-*]\s+)?(?:\*\*)?(TITLE|SOURCE|ACCOUNT|VISUAL\s*&\s*AUDIO\s*BREAKDOWN|'
    r'THEMES|MICRO-THEMES|NEW\s+MICRO-THEME\s+SUGGESTION|LOCATION|COLLECTION)(?:\*\*)?\s*:\s*(.*)$',
    re.I,
)


def ig_clean(u):
    m = re.match(r'(https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(p|reel|reels|tv)/([\w-]+))', u.strip())
    if not m:
        return u.strip()
    kind = 'reel' if m.group(2) in ('reel', 'reels') else m.group(2)
    return 'https://www.instagram.com/%s/%s/' % (kind, m.group(3))


def shortcode_of(u):
    m = re.search(r'instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/([\w-]+)', u or '')
    return m.group(1) if m else ''


def norm_tag(val, aliases=ALIASES):
    v = re.sub(r'[\[\]"\n\r|]', '', val).strip()
    if not v:
        return ''
    low = v.lower()
    if low == 'none' or low.startswith('none ') or low.startswith('none—') or low in ('n/a', '-', '—'):
        return ''
    return aliases.get(low, v)


def split_tags(raw, aliases=ALIASES):
    out = []
    for part in re.split(r'\s*,\s*', raw or ''):
        t = norm_tag(part, aliases=aliases)
        if t and t not in out:
            out.append(t)
    return out


def parse_entries(text, filename):
    m_fn = re.match(r'^(\d{4}-\d{2}-\d{2})-([a-z0-9-]+)\.md$', filename, re.I)
    date_str = m_fn.group(1) if m_fn else ''
    author = m_fn.group(2).lower() if m_fn else 'muse'

    blocks = []
    cur = None
    cur_key = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        fm = FIELD_RE.match(line.strip())
        if fm:
            key = re.sub(r'\s+', ' ', fm.group(1).upper())
            val = fm.group(2).strip()
            if key == 'TITLE':
                if cur and cur.get('TITLE'):
                    blocks.append(cur)
                cur = {'TITLE': val}
                cur_key = 'TITLE'
            elif cur is not None:
                cur[key] = val
                cur_key = key
            continue
        if cur is not None and cur_key:
            s = line.strip()
            if not s or s.startswith('#') or re.match(r'^[-_=*]{3,}$', s):
                cur_key = None
            else:
                cur[cur_key] = (cur.get(cur_key, '') + ' ' + s).strip()

    if cur and cur.get('TITLE'):
        blocks.append(cur)

    out = []
    for b in blocks:
        src = b.get('SOURCE', '').strip()
        urls = re.findall(r'https?://[^\s)>\]"]+', src)
        links = [ig_clean(u) for u in urls if 'instagram.com' in u]
        other = [u for u in urls if 'instagram.com' not in u]
        sc = shortcode_of(links[0]) if links else ''
        key_seed = sc or ('%s|%s' % (b['TITLE'], date_str))
        hid = 'muse-' + hashlib.md5(key_seed.encode()).hexdigest()[:10]
        themes = split_tags(b.get('THEMES', ''))
        micro = split_tags(b.get('MICRO-THEMES', ''))
        loc = split_tags(b.get('LOCATION', ''))
        colls = split_tags(b.get('COLLECTION', ''), aliases=COLL_ALIASES)
        if not colls:
            colls = ['STAATUS Content Ideas'] if filename == '2026-12-14-teo.md' else ['Any']
        for cname in colls:
            mapped = COLL_MICRO.get(cname)
            if mapped and mapped not in micro:
                micro.append(mapped)
        sugg_raw = norm_tag(b.get('NEW MICRO-THEME SUGGESTION', ''))
        sugg, sugg_note = ('', '')
        if sugg_raw:
            parts = re.split(r'\s+[—–-]{1,2}\s+', sugg_raw, maxsplit=1)
            sugg = parts[0].strip()
            sugg_note = parts[1].strip() if len(parts) > 1 else ''
        acct = b.get('ACCOUNT', '').strip()
        if acct and not acct.startswith('@') and not acct.lower().startswith('none'):
            acct = '@' + acct
        breakdown = b.get('VISUAL & AUDIO BREAKDOWN', '').strip()
        item = {
            'id': hid,
            'name': b['TITLE'],
            'path': 'muse:entries/%s#%s' % (filename, sc or hid),
            'folder': 'Muse',
            'source': 'muse',
            'author': author,
            'date': date_str,
            'account': acct,
            'themes': themes,
            'micro': micro,
            'status': 'Idea',
            'location': loc,
            'collection': colls,
            'refs': links[:4],
            'other': other[:2],
            'text': breakdown[:1200],
            'tagged': bool(themes),
        }
        if sugg:
            item['microSuggested'] = sugg
        if sugg_note:
            item['microSuggestedNote'] = sugg_note
        out.append((sc or hid, item))
    return out


def fetch_github(repo):
    if not shutil.which('gh'):
        sys.exit('GitHub CLI (gh) is required to read ' + repo)
    res = subprocess.run(
        ['gh', 'api', 'repos/%s/contents/entries' % repo],
        capture_output=True, text=True, check=True,
    )
    items = json.loads(res.stdout)
    files = sorted(
        [x['name'] for x in items if x.get('type') == 'file' and x['name'].endswith('.md')],
        reverse=True,
    )
    out = []
    for fn in files:
        raw = subprocess.run(
            ['gh', 'api', 'repos/%s/contents/entries/%s' % (repo, fn), '-H', 'Accept: application/vnd.github.raw'],
            capture_output=True, text=True, check=True,
        )
        out.append((fn, raw.stdout))
    return out


def fetch_local(directory):
    entries_dir = os.path.join(os.path.abspath(os.path.expanduser(directory)), 'entries')
    if not os.path.isdir(entries_dir):
        sys.exit('Entries folder not found: ' + entries_dir)
    files = sorted([f for f in os.listdir(entries_dir) if f.endswith('.md')], reverse=True)
    return [(fn, open(os.path.join(entries_dir, fn), errors='ignore').read()) for fn in files]


def trim_letterbox(im):
    """Trim symmetric solid-black letterbox bars so 16:9 reels inside 9:16 frames aren't tiny."""
    w, h = im.size
    if w <= 0 or h <= 0 or h < w:
        return im
    gray = im.convert('L')
    px = gray.load()
    def is_black_row(y):
        step = max(1, w // 48)
        dark = 0
        total = 0
        for x in range(0, w, step):
            total += 1
            if px[x, y] <= 14:
                dark += 1
        return dark >= total * 0.98
    top = 0
    while top < h and is_black_row(top):
        top += 1
    bot = h - 1
    while bot > top and is_black_row(bot):
        bot -= 1
    bar_top = top / h
    bar_bot = (h - 1 - bot) / h
    kept_h = bot - top + 1
    if bar_top >= 0.10 and bar_bot >= 0.10 and kept_h >= h * 0.25:
        return im.crop((0, top, w, bot + 1))
    return im


def fetch_embed_thumb(url):
    m = re.search(r'instagram\.com/(?:[\w.]+/)?(p|reel|tv)/([\w-]+)', url or '')
    if not m:
        return None
    kind, code = m.group(1), m.group(2)
    embed_url = 'https://www.instagram.com/%s/%s/embed/' % (kind, code)
    req = urllib.request.Request(embed_url, headers={'User-Agent': 'Mozilla/5.0'})
    page = urllib.request.urlopen(req, timeout=20).read().decode('utf-8', 'ignore')
    playable = ('video_url' in page) or ('<video' in page)
    mm = re.search(r'<img[^>]*class="EmbeddedMediaImage"[^>]*src="([^"]+)"', page)
    if not mm:
        broken = ('may be broken' in page) or ('EmbedUnembeddable' in page)
        return {'playable': playable, 'broken': broken}
    img_url = htmllib.unescape(mm.group(1))
    raw = urllib.request.urlopen(urllib.request.Request(img_url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=20).read()
    if Image is not None:
        im = Image.open(io.BytesIO(raw)).convert('RGB')
        im = trim_letterbox(im)
        im.thumbnail((480, 640))
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=76, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode()
        return {'img': 'data:image/jpeg;base64,' + b64, 'w': im.width, 'h': im.height, 'playable': playable}
    b64 = base64.b64encode(raw).decode()
    return {'img': 'data:image/jpeg;base64,' + b64, 'playable': playable}


def sync_thumbs(ideas, refresh=False):
    cache_path = os.path.join(HERE, 'data', 'thumbs-muse.json')
    out_js = os.path.join(HERE, 'data', 'thumbs-muse.js')
    have = {}
    if not refresh and os.path.exists(cache_path):
        try:
            have = json.load(open(cache_path))
        except Exception:
            have = {}
    urls = []
    for i in ideas:
        for u in i.get('refs') or []:
            if u not in urls:
                urls.append(u)
    ok = fail = 0
    for u in urls:
        if u in have and (have[u].get('img') or have[u].get('broken')):
            continue
        try:
            info = fetch_embed_thumb(u)
            if info and (info.get('img') or info.get('broken')):
                have[u] = info
                if info.get('img'):
                    ok += 1
            else:
                fail += 1
        except Exception as e:
            fail += 1
            print('thumb fail', u, str(e)[:80])
        time.sleep(0.2)
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    json.dump(have, open(cache_path, 'w'), separators=(',', ':'))
    slim = {u: have[u] for u in urls if u in have and (have[u].get('img') or have[u].get('broken'))}
    blob = json.dumps(slim, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    open(out_js, 'w').write('window.__MUSE_THUMBS = ' + blob + ';\n')
    print('thumbs: %d new, %d failed, %d ready -> %s' % (ok, fail, len(slim), out_js))
    return out_js


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', default=DEFAULT_REPO, help='GitHub repo owner/name')
    ap.add_argument('--dir', default='', help='Optional local clone of staatus-content-ideas')
    ap.add_argument('--no-thumbs', action='store_true', help='Skip fetching Instagram preview covers')
    ap.add_argument('--refresh-thumbs', action='store_true', help='Re-fetch all Muse preview covers')
    ap.add_argument('--push', action='store_true', help='Commit and push data/ideas-muse.js if changed')
    a = ap.parse_args()

    sources = fetch_local(a.dir) if a.dir else fetch_github(a.repo)
    seen = {}
    ideas = []
    for fn, text in sources:
        for dedupe_key, item in parse_entries(text, fn):
            if dedupe_key in seen:
                continue
            seen[dedupe_key] = 1
            ideas.append(item)

    blob = json.dumps(ideas, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    out = os.path.join(HERE, 'data', 'ideas-muse.js')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, 'w').write('(window.__IDEAS = window.__IDEAS || []).push.apply(window.__IDEAS, ' + blob + ');\n')
    print('%d muse ideas (%d tagged) -> %s' % (len(ideas), sum(i['tagged'] for i in ideas), out))

    out_thumbs = None
    if not a.no_thumbs:
        out_thumbs = sync_thumbs(ideas, refresh=a.refresh_thumbs)

    if a.push:
        rels = [os.path.relpath(out, HERE)]
        if out_thumbs and os.path.exists(out_thumbs):
            rels.append(os.path.relpath(out_thumbs, HERE))
        subprocess.run(['git', 'add'] + rels, cwd=HERE, check=True)
        if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=HERE).returncode == 0:
            print('No Muse changes to publish.')
            return
        subprocess.run(['git', 'commit', '-m', 'Update muse ideas'], cwd=HERE, check=True)
        subprocess.run(['git', 'pull', '--rebase', '--quiet'], cwd=HERE)
        helper = ['-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential'] if shutil.which('gh') else []
        subprocess.run(['git'] + helper + ['push'], cwd=HERE, check=True)
        print('Published Muse ideas. The site updates in about a minute.')


if __name__ == '__main__':
    main()
