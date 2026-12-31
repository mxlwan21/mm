# 可可影视 (keke1.app) - 正则解析+内存缓存; 播放页 playSource.src 明文 m3u8 直出(parse:0), 探活失败回退播放页 parse:1
# 速度要点: home/homeVideo 共用一次抓取; 搜索 token 缓存复用; 分类/详情短时缓存;
# 封面须走图片域名 vres.crw279.com(主域名 /vod1/ 返回403, 旧版封面全挂且拖慢列表)
HOST = 'https://www.keke1.app'
PIC = 'https://vres.crw279.com'

import re, json, time
from urllib.parse import quote, urljoin
try:
    import requests as _rq
except Exception:
    _rq = None
try:
    from base.spider import Spider as _Base
except Exception:
    _Base = object

_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
CLASSES = [('1', '电影'), ('2', '连续剧'), ('3', '动漫'), ('4', '综艺纪录'), ('6', '短剧')]
_RE_ITEM = re.compile(r'<a href="/detail/(\d+)\.html" class="v-item">(.*?)</a>', re.S)
_RE_TITLE = re.compile(r'class="v-item-title">([^<]+)</div>')
_RE_PIC = re.compile(r'data-original="(/vod[^"]+)"')
_RE_REM = re.compile(r'v-item-bottom">\s*<span>(.*?)</span>', re.S)
_RE_SITEM = re.compile(r'<a href="/detail/(\d+)\.html" class="search-result-item">(.*?)</a>', re.S)
_RE_STITLE = re.compile(r'class="title">([^<]+)</div>')
_RE_STYPE = re.compile(r'search-result-item-header">\s*<div>([^<]+)</div>')
_RE_TAGS = re.compile(r'class="tags">(.*?)</div>', re.S)
_RE_TOKEN = re.compile(r'name="t" value="([^"]+)"')
_RE_SRC = re.compile(r'playSource\s*=\s*\{\s*src:\s*"([^"]+)"')
_RE_M3U8 = re.compile(r'https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*')
_RE_TAB = re.compile(r'source-item-label">([^<]+)</span>\s*<span class="source-item-sublabel">([^<]*)')
_RE_EP = re.compile(r'href="(/play/\d+-\d+-\d+\.html)"[^>]*>\s*<span>([^<]*)</span>')
_TAG = re.compile(r'<[^>]+>')


def _clean(s):
    return re.sub(r'\s+', ' ', _TAG.sub(' ', s or '')).replace('&amp;', '&').strip()


def _pic(path):
    if not path:
        return ''
    if path.startswith('http'):
        return path
    return PIC + path


def _list(html):
    out, seen = [], set()
    for vid, blk in _RE_ITEM.findall(html or ''):
        if vid in seen:
            continue
        t = _RE_TITLE.search(blk)
        if not t:
            continue
        seen.add(vid)
        p = _RE_PIC.search(blk)
        r = _RE_REM.search(blk)
        out.append({'vod_id': vid, 'vod_name': _clean(t.group(1)),
                    'vod_pic': _pic(p.group(1) if p else ''),
                    'vod_remarks': _clean(r.group(1)) if r else ''})
    return out


def _search_list(html):
    out, seen = [], set()
    for vid, blk in _RE_SITEM.findall(html or ''):
        if vid in seen:
            continue
        t = _RE_STITLE.search(blk)
        if not t:
            continue
        seen.add(vid)
        p = _RE_PIC.search(blk)
        ty = _RE_STYPE.search(blk)
        tg = _RE_TAGS.search(blk)
        rem = ((ty.group(1).strip() + ' ') if ty else '') + (_clean(tg.group(1)) if tg else '')
        out.append({'vod_id': vid, 'vod_name': _clean(t.group(1)),
                    'vod_pic': _pic(p.group(1) if p else ''),
                    'vod_remarks': rem.strip(' /')})
    return out or _list(html)


def _page(items, pg, pagecount=1):
    return {'list': items, 'page': int(pg), 'pagecount': pagecount,
            'limit': len(items), 'total': len(items)}


class Spider(_Base):
    def getName(self):
        return '可可影视'

    def init(self, extend=''):
        self.host = HOST
        try:
            ext = json.loads(extend) if isinstance(extend, str) and extend.strip().startswith('{') else None
            if ext and ext.get('host'):
                self.host = str(ext['host']).rstrip('/')
            elif isinstance(extend, str) and extend.startswith('http'):
                self.host = extend.rstrip('/')
        except Exception:
            pass
        self._s = None
        if _rq is not None:
            self._s = _rq.Session()
            self._s.headers.update({'User-Agent': _UA, 'Referer': self.host + '/'})
            try:
                from requests.adapters import HTTPAdapter
                ad = HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=0)
                self._s.mount('https://', ad)
                self._s.mount('http://', ad)
            except Exception:
                pass
        self._cache = {}   # key -> (expire_ts, value)
        self._token = ''
        self._token_ts = 0
        return []

    # ---- 基础请求/缓存 ----
    def _get(self, url, timeout=10):
        try:
            if self._s is not None:
                r = self._s.get(url, timeout=(3.05, timeout))
                if r.status_code != 200:
                    return ''
                r.encoding = 'utf-8'
                return r.text
            import urllib.request
            req = urllib.request.Request(url, headers={'User-Agent': _UA, 'Referer': self.host + '/'})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode('utf-8', 'ignore')
        except Exception:
            return ''

    def _cached(self, key, ttl, fn):
        now = time.time()
        hit = self._cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
        val = fn()
        if val:
            self._cache[key] = (now + ttl, val)
        return val

    def _home_items(self):
        def fetch():
            html = self._get(self.host + '/')
            m = _RE_TOKEN.search(html or '')
            if m:
                self._token, self._token_ts = m.group(1), time.time()
            return _list(html)[:48]
        return self._cached('home', 180, fetch) or []

    # ---- 接口 ----
    def homeContent(self, filter):
        return {'class': [{'type_id': k, 'type_name': v} for k, v in CLASSES],
                'filters': {}, 'list': self._home_items()}

    def homeVideoContent(self):
        return _page(self._home_items(), 1)

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg or 1)
        url = self.host + ('/channel/%s.html' % tid if pg <= 1 else '/channel/%s-%d.html' % (tid, pg))
        items = self._cached('cat:%s:%d' % (tid, pg), 180,
                             lambda: _list(self._get(url))) or []
        return _page(items, pg, pg + 1 if len(items) >= 40 else pg)

    def _get_token(self, force=False):
        if self._token and not force and time.time() - self._token_ts < 900:
            return self._token
        self._cache.pop('home', None)
        self._home_items()  # 顺带刷新首页缓存
        return self._token

    def searchContent(self, key, quick, pg=1):
        def do_search(token):
            if not token:
                return []
            url = self.host + '/search?k=' + quote(str(key)) + '&t=' + quote(token)
            return _search_list(self._get(url))

        def fetch():
            items = do_search(self._get_token())
            if not items:  # token 可能过期, 强制刷新重试一次
                items = do_search(self._get_token(force=True))
            return items
        items = self._cached('search:' + str(key), 120, fetch) or []
        return _page(items, 1)

    def detailContent(self, ids):
        vid = str(ids[0]) if ids else ''
        if not vid:
            return {'list': []}
        detail = self._cached('detail:' + vid, 300, lambda: self._detail(vid))
        return {'list': [detail] if detail else []}

    def _detail(self, vid):
        html = self._get(self.host + '/detail/%s.html' % vid)
        if not html:
            return None
        title = ''
        m = re.search(r'class="detail-title">(.*?)</div>', html, re.S)
        if m:
            for s in re.findall(r'<strong>([^<]+)</strong>', m.group(1)):
                if 'kkys' not in s.lower() and '𝕜' not in s:
                    title = _clean(s)
                    break
        if not title and '<title>' in html:
            title = _clean(html.split('<title>', 1)[1].split('-', 1)[0])
        p = _RE_PIC.search(html)
        desc = re.search(r'class="detail-desc">\s*<p>(.*?)</p>', html, re.S)
        tags = re.findall(r'class="detail-tags-item">([^<]+)</a>', html)
        tabs = _RE_TAB.findall(html)
        blocks = re.split(r'<div class="episode-list"', html)[1:]
        froms, urls, used = [], [], {}
        for i, blk in enumerate(blocks):
            eps, seen = [], set()
            for href, name in _RE_EP.findall(blk):
                if href in seen:
                    continue
                seen.add(href)
                eps.append('%s$%s' % ((_clean(name) or '正片').replace('$', '').replace('#', ''), href))
            if not eps:
                continue
            label = _clean(tabs[i][0]) if i < len(tabs) else '线路%d' % (i + 1)
            sub = _clean(tabs[i][1]) if i < len(tabs) else ''
            name = label + ('(%s)' % sub if sub and sub not in label else '')
            if name in used:
                used[name] += 1
                name = '%s%d' % (name, used[name])
            else:
                used[name] = 1
            froms.append(name)
            urls.append('#'.join(eps))
        if not urls:  # 兜底: 任意 /play/ 链接按线路号分组
            lines, order = {}, []
            for href, line, name in re.findall(
                    r'href="(/play/\d+-(\d+)-\d+\.html)"[^>]*>(?:\s*<span>)?([^<]*)', html):
                if _clean(name) == '立即播放':
                    continue
                if line not in lines:
                    lines[line] = []
                    order.append(line)
                ep = '%s$%s' % ((_clean(name) or '正片').replace('$', '').replace('#', ''), href)
                if ep not in lines[line]:
                    lines[line].append(ep)
            froms = ['线路' + l for l in order]
            urls = ['#'.join(lines[l]) for l in order]
        return {'vod_id': vid, 'vod_name': title, 'vod_pic': _pic(p.group(1) if p else ''),
                'vod_remarks': ' '.join(tags[1:]) if len(tags) > 1 else '',
                'vod_year': tags[0] if tags and re.match(r'^\d{4}$', tags[0].strip()) else '',
                'vod_content': _clean(desc.group(1)) if desc else '',
                'vod_play_from': '$$$'.join(froms), 'vod_play_url': '$$$'.join(urls)}

    def playerContent(self, flag, pid, vipFlags):
        pid = str(pid or '').strip()
        # 防御: pid 误传整串 vod_play_url 时只取第一集地址
        pid = pid.split('$$$')[0].split('#')[0]
        if '$' in pid:
            pid = pid.rsplit('$', 1)[1]
        pid = pid.strip()
        if '.m3u8' in pid or '.mp4' in pid:
            return {'parse': 0, 'url': pid, 'header': {'Referer': self.host + '/', 'User-Agent': _UA}}
        play_url = urljoin(self.host + '/', pid)
        cached = self._cache.get('play:' + pid)
        if cached and cached[0] > time.time():
            return cached[1]
        result = {'parse': 1, 'url': play_url,
                  'header': {'Referer': self.host + '/', 'User-Agent': _UA}}
        html = self._get(play_url)
        src = ''
        m = _RE_SRC.search(html or '')
        if m:
            src = m.group(1).strip()
        if not src:
            m = _RE_M3U8.search(html or '')
            src = m.group(0) if m else ''
        if src and self._probe(src):
            result = {'parse': 0, 'url': src,
                      'header': {'Referer': self.host + '/', 'User-Agent': _UA}}
            self._cache['play:' + pid] = (time.time() + 120, result)
        return result

    def _probe(self, url):
        """探活 m3u8: 通才直出, 不通回退 parse:1(真机已验证可播), 避免直出死链。"""
        try:
            if self._s is not None:
                r = self._s.get(url, timeout=(2, 3), stream=True)
                try:
                    if r.status_code != 200:
                        return False
                    chunk = r.raw.read(1024, decode_content=True) or b''
                    return b'#EXTM3U' in chunk or 'mpegurl' in (r.headers.get('Content-Type') or '').lower()
                finally:
                    r.close()
            import urllib.request
            req = urllib.request.Request(url, headers={'User-Agent': _UA, 'Referer': self.host + '/'})
            with urllib.request.urlopen(req, timeout=4) as resp:
                return b'#EXTM3U' in resp.read(1024)
        except Exception:
            return False

    def localProxy(self, param):
        return [404, 'text/plain', b'']
