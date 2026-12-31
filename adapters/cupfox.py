# 茶杯狐 (cupfox) - 旧版聚合站 www.cupfox.in 仍在运营: 分类/搜索/详情SSR + /tea/{id}-{ep} 接口返回多线路m3u8直链
# 注意: cupfox.app/cupfox.love 已转型豆瓣片单站(无播放源), 若引擎用 sites.json 里的旧 host 覆盖 HOST, 这里自动纠正回 cupfox.in
HOST = 'https://www.cupfox.in'
_DEFAULT_HOST = 'https://www.cupfox.in'
_LIST_HOSTS = ('cupfox.app', 'cupfox.love')  # 片单站域名, 不能当聚合站用

import re, json
from urllib.parse import quote
try:
    import requests as _rq
except Exception:
    _rq = None
try:
    from bs4 import BeautifulSoup as _BS
except Exception:
    _BS = None
try:
    from base.spider import Spider as _Base
except Exception:
    _Base = object

_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
CLASSES = [('tv', '电视剧'), ('movie', '电影'), ('anime', '动漫'), ('show', '综艺'), ('doc', '纪录片')]


def _host():
    h = str(globals().get('HOST') or '').strip().rstrip('/')
    if not h or any(x in h for x in _LIST_HOSTS):
        return _DEFAULT_HOST
    if not h.startswith('http'):
        h = 'https://' + h
    return h


def _get(url, timeout=15):
    try:
        if _rq is not None:
            r = _rq.get(url, headers={'User-Agent': _UA, 'Referer': _host() + '/'}, timeout=timeout)
            r.encoding = 'utf-8'
            return r.text if r.status_code == 200 else ''
        import urllib.request
        req = urllib.request.Request(url, headers={'User-Agent': _UA, 'Referer': _host() + '/'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode('utf-8', 'ignore')
    except Exception:
        return ''


def _soup(html):
    return _BS(html, 'lxml') if (_BS and html) else None


def _page(items, pg, pagecount=1):
    return {'list': items, 'page': int(pg), 'pagecount': int(pagecount),
            'limit': len(items), 'total': len(items)}


def _clean(s):
    return re.sub(r'[\$#]+', ' ', str(s or '')).strip()


def _cards(html):
    """卡片: div.movie-list-item > a[href=/vod-detail/{id}.html] + img + .movie-title + .movie-rating"""
    out, seen, host = [], set(), _host()
    s = _soup(html)
    if s:
        for item in s.select('div.movie-list-item'):
            a = item.select_one('a[href*="/vod-detail/"]')
            if not a:
                continue
            m = re.search(r'/vod-detail/(\d+)\.html', a.get('href') or '')
            if not m or m.group(1) in seen:
                continue
            t = item.select_one('.movie-title')
            name = t.get_text(strip=True) if t else ''
            if not name:
                continue
            seen.add(m.group(1))
            img = item.find('img')
            pic = (img.get('src') or img.get('data-original') or '') if img else ''
            if pic.startswith('//'):
                pic = 'https:' + pic
            elif pic.startswith('/'):
                pic = host + pic
            r = item.select_one('.movie-rating')
            rating = r.get_text(strip=True) if r else ''
            out.append({'vod_id': m.group(1), 'vod_name': name, 'vod_pic': pic,
                        'vod_remarks': ('评分 ' + rating) if rating else ''})
        return out
    # 无 bs4 时的正则兜底
    for chunk in re.split(r'movie-list-item', html or '')[1:]:
        m = re.search(r'/vod-detail/(\d+)\.html', chunk)
        t = re.search(r'movie-title">([^<]+)<', chunk)
        if not m or not t or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        img = re.search(r'<img[^>]+src="([^"]+)"', chunk)
        pic = img.group(1) if img else ''
        if pic.startswith('/'):
            pic = host + pic
        r = re.search(r'movie-rating">([^<]+)<', chunk)
        out.append({'vod_id': m.group(1), 'vod_name': t.group(1).strip(), 'vod_pic': pic,
                    'vod_remarks': ('评分 ' + r.group(1).strip()) if r else ''})
    return out


def _tea(vid, slug):
    """GET /tea/{id}-{ep_slug} (电影其他版本 slug 为空时 /tea/{id}) -> [{play_data, src_site}], 线路名列表"""
    url = _host() + '/tea/' + str(vid) + (('-' + slug) if slug and slug != 'default' else '')
    txt = _get(url)
    if not txt:
        return [], []
    try:
        d = json.loads(txt)
    except Exception:
        return [], []
    plays = [p for p in (d.get('video_plays') or []) if isinstance(p, dict) and p.get('play_data')]
    labels = [re.sub(r'\s+', '', x) for x in
              re.findall(r'class="[^"]*pbtn"[^>]*>([^<]+)<', d.get('html_content') or '')]
    return plays, labels


def _probe(url):
    """探活 m3u8: 部分线路对当前网络 403/404, 选第一条能出 #EXTM3U 的; 全失败时调用方回退首条"""
    if _rq is None or not str(url).startswith('http'):
        return False
    try:
        r = _rq.get(url, headers={'User-Agent': _UA}, timeout=5, stream=True)
        try:
            if r.status_code != 200:
                return False
            chunk = next(r.iter_content(256), b'') or b''
            return b'#EXTM3U' in chunk or 'video' in (r.headers.get('Content-Type') or '')
        finally:
            r.close()
    except Exception:
        return False


def _filters():
    years = [{'n': '全部', 'v': ''}] + [{'n': str(y), 'v': str(y)} for y in range(2026, 2009, -1)] + \
            [{'n': '2010以前', 'v': 'lt__2010'}]
    countries = [('全部', ''), ('大陆', 'cn'), ('美国', 'us'), ('香港', 'hk'), ('台湾', 'tw'),
                 ('日本', 'jp'), ('韩国', 'kr'), ('英国', 'gb'), ('法国', 'fr'), ('德国', 'de'),
                 ('印度', 'in'), ('泰国', 'th'), ('俄罗斯', 'ru')]
    genres = [('全部', ''), ('剧情', 'ju-qing'), ('喜剧', 'xi-ju'), ('爱情', 'ai-qing'),
              ('动作', 'dong-zuo'), ('科幻', 'ke-huan'), ('悬疑', 'xuan-yi'), ('惊悚', 'jing-song'),
              ('恐怖', 'kong-bu'), ('犯罪', 'fan-zui'), ('战争', 'zhan-zheng'), ('古装', 'gu-zhuang'),
              ('动画', 'dong-hua'), ('纪录', 'ji-lu')]
    spec = [{'key': 'year', 'name': '年份', 'value': years},
            {'key': 'country', 'name': '地区',
             'value': [{'n': n, 'v': v} for n, v in countries]},
            {'key': 'genre', 'name': '类型',
             'value': [{'n': n, 'v': v} for n, v in genres]}]
    return {tid: spec for tid, _ in CLASSES}


class Spider(_Base):
    def getName(self):
        return '茶杯狐'

    def init(self, extend=''):
        # 独立导入时 ext 可能带 host 覆盖; 引擎模式下 HOST 已被 sites.json 覆盖, _host() 负责纠正片单站域名
        try:
            ext = str(extend or '').strip()
            if ext.startswith('{'):
                h = str(json.loads(ext).get('host') or '').strip()
                if h:
                    globals()['HOST'] = h
            elif ext.startswith('http'):
                globals()['HOST'] = ext
        except Exception:
            pass
        return []

    def homeContent(self, filter):
        items = _cards(_get(_host() + '/'))[:36]
        return {'class': [{'type_id': k, 'type_name': v} for k, v in CLASSES],
                'filters': _filters(), 'list': items}

    def homeVideoContent(self):
        return _page(_cards(_get(_host() + '/'))[:36], 1)

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg or 1)
        tid = str(tid or 'tv')
        m = re.search(r'(tv|movie|anime|show|doc)', tid)
        tid = m.group(1) if m else 'tv'
        ext = extend if isinstance(extend, dict) else {}
        params = {k: str(ext.get(k) or '') for k in ('year', 'country', 'genre')}
        if any(params.values()):
            q = '&'.join('%s=%s' % (k, quote(v)) for k, v in params.items() if v)
            url = '%s/filter/?type=%s&%s&page=%d' % (_host(), tid, q, pg)
        else:
            url = '%s/type/%s/?page=%d' % (_host(), tid, pg)
        items = _cards(_get(url))
        return _page(items, pg, pg + 1 if len(items) >= 20 else pg)

    def searchContent(self, key, quick, pg=1):
        kw = str(key or '').strip()
        if not kw:
            return _page([], 1)
        items = _cards(_get(_host() + '/search?q=' + quote(kw)))
        return _page(items, 1, 1)

    def detailContent(self, ids):
        vid = str(ids[0]).strip() if ids else ''
        # 兼容旧版片单源收藏: vod_id 形如 "豆瓣id|片名" -> 按片名在聚合站搜索定位
        if '|' in vid:
            name = vid.split('|', 1)[1].strip()
            hits = self.searchContent(name, False, 1).get('list') or []
            exact = [h for h in hits if h['vod_name'] == name] or hits
            if exact:
                vid = exact[0]['vod_id']
        m = re.search(r'(\d{5,})', vid)
        if not m:
            return {'list': [{'vod_id': vid, 'vod_name': '茶杯狐已升级为聚合播放源',
                              'vod_pic': '', 'vod_remarks': '请从首页分类重新进入',
                              'vod_content': '旧版片单入口已下线, 现在首页/分类/搜索里都是可直接播放的影视。',
                              'vod_play_from': '茶杯狐', 'vod_play_url': ''}]}
        vid = m.group(1)
        html = _get('%s/vod-detail/%s.html' % (_host(), vid))
        name, pic, content = '', '%s/uimg/%s.jpg' % (_host(), vid), ''
        type_name = area = year = actor = director = remarks = ''
        eps = []  # [(slug, 集名)] 站内倒序, 下面反转成正序
        s = _soup(html)
        if s:
            t = s.select_one('.movie-list-title')
            name = t.get_text(strip=True) if t else ''
            img = s.select_one('img.a5-img') or s.find('img')
            if img and (img.get('src') or '').startswith('/'):
                pic = _host() + img.get('src')
            blocks = s.select('.movie-list-subject-block')
            if blocks:
                head = [x.strip() for x in blocks[0].get_text('|', strip=True).split('|') if x.strip()]
                if head:
                    type_name = head[0]
                if len(head) > 1:
                    area = head[1]
                ym = [x for x in head if re.fullmatch(r'\d{4}', x)]
                year = ym[0] if ym else ''
            meta = blocks[-1].get_text(' ', strip=True) if blocks else ''
            actor = self._grab(meta, r'主演:\s*(.*?)\s*导演:')
            director = self._grab(meta, r'导演:\s*(.*?)\s*评分:')
            rating = self._grab(meta, r'评分:\s*([\d.]+)')
            if rating:
                remarks = '评分 ' + rating
            intro = s.select_one('.movie-list-subject-todo')
            if intro:
                content = re.sub(r'^简介:\s*', '', intro.get_text('\n', strip=True))
            seen = set()
            for b in s.select('.play-btn'):
                slug = (b.get('ep_slug') or '').strip() or 'default'
                ep_name = _clean(b.get_text(strip=True)) or slug
                if (slug, ep_name) in seen:
                    continue
                seen.add((slug, ep_name))
                eps.append((slug, ep_name))
        if not name:
            tm = re.search(r'<title>([^<]+)</title>', html or '')
            name = re.sub(r'\s*在线观看.*$', '', tm.group(1)).strip() if tm else vid
        if not eps:
            # 正则兜底 / 页面结构变化时至少给一集入口
            found = re.findall(r'ep_slug="([^"]*)"[^>]*>([^<]+)<', html or '')
            eps = [((slug.strip() or 'default'), _clean(n)) for slug, n in found] or \
                  [('default', '正片')]
        def _ep_key(item):
            slug = item[0]
            m = re.fullmatch(r'ep(\d+)', slug)
            if m:
                return (0, int(m.group(1)))
            return (2, 0) if slug == 'default' else (1, 0)
        # 剧集按集号正序; 电影正片/HD 在前, "其他版本"(default) 放最后
        eps = sorted(eps, key=_ep_key) if any(re.fullmatch(r'ep\d+', s) for s, _ in eps) \
            else sorted(eps, key=lambda x: 1 if x[0] == 'default' else 0)
        # 用第一集探一次 /tea 拿线路清单, 生成多线路; 播放时按线路 src_site 选源, 失效自动换其它线路
        plays, labels = _tea(vid, eps[0][0])
        lines, seen_src = [], set()
        for i, p in enumerate(plays):
            src = str(p.get('src_site') or '').strip()
            if not src or src in seen_src:
                continue
            seen_src.add(src)
            label = labels[i] if i < len(labels) and labels[i] else src.upper() + '云'
            lines.append((label, src))
        if not lines:
            lines = [('茶杯狐聚合', '')]
        play_from, play_url = [], []
        for label, src in lines:
            play_from.append(_clean(label) or '茶杯狐')
            play_url.append('#'.join(
                '%s$%s-%s%s' % (ep_name, vid, slug, ('@' + src) if src else '')
                for slug, ep_name in eps))
        if len(eps) > 1:
            remarks = (remarks + ' ' if remarks else '') + '共%d集' % len(eps)
        return {'list': [{'vod_id': vid, 'vod_name': name, 'vod_pic': pic,
                          'type_name': type_name, 'vod_year': year, 'vod_area': area,
                          'vod_actor': actor, 'vod_director': director,
                          'vod_remarks': remarks, 'vod_content': content,
                          'vod_play_from': '$$$'.join(play_from),
                          'vod_play_url': '$$$'.join(play_url)}]}

    @staticmethod
    def _grab(text, pat):
        m = re.search(pat, text or '')
        return m.group(1).strip() if m else ''

    def playerContent(self, flag, pid, vipFlags):
        p = str(pid or '').strip()
        if p.startswith('http') and ('.m3u8' in p or '.mp4' in p):
            return {'parse': 0, 'jx': 0, 'url': p, 'header': {'User-Agent': _UA}}
        m = re.match(r'(\d+)-([^@#$]+)(?:@(.+))?$', p)
        if not m:
            return {'parse': 1, 'url': _host() + '/', 'header': {'User-Agent': _UA}}
        vid, slug, want_src = m.group(1), m.group(2), (m.group(3) or '').strip()
        plays, _labels = _tea(vid, slug)
        if not plays:
            return {'parse': 1, 'jx': 0,
                    'url': '%s/vod-detail/%s.html' % (_host(), vid),
                    'header': {'User-Agent': _UA, 'Referer': _host() + '/'}}
        # 优先用户选的线路, 其余按站内顺序兜底; 逐条探活选第一条能播的
        ordered = [x for x in plays if str(x.get('src_site') or '') == want_src] + \
                  [x for x in plays if str(x.get('src_site') or '') != want_src]
        chosen = ordered[0]['play_data']
        cands = [c['play_data'] for c in ordered[:10]]
        try:
            # 并行探活, 总耗时约一条的超时; 按优先顺序取第一条活的
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=len(cands)) as ex:
                oks = list(ex.map(_probe, cands))
            for url, ok in zip(cands, oks):
                if ok:
                    chosen = url
                    break
        except Exception:
            for url in cands:
                if _probe(url):
                    chosen = url
                    break
        return {'parse': 0, 'jx': 0, 'url': chosen,
                'header': {'User-Agent': _UA, 'Referer': _host() + '/'}}

    def localProxy(self, param):
        return [404, 'text/plain', b'']
