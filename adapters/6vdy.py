# 新版6v电影 (6vdy.org) - 帝国CMS HTML解析
# 详情页实测含: 在线播放(/e/DownSys/play/ bf=0..3 四条同源线路, bf=1/3 页内含明文 m3u8,
# bf=0/2 为 iframe) + magnet磁力 + 迅雷/夸克/百度网盘分享链接。无 thunder:// / ed2k。
# 线路顺序: 在线播放(优先) > 磁力下载 > 网盘。磁力 parse:0 原样返回,
# 由壳的迅雷库接管(标准 CatVod/TVBox 做法); KMRE 里播不了多为迅雷 native 库/资源无源问题,
# 在线 m3u8 线路绕开磁力, 是本版主要修复。
HOST = 'https://www.6vdy.org'

import re
from urllib.parse import urljoin, parse_qs, urlparse, unquote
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

_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')


def _host():
    return str(globals().get('HOST') or 'https://www.6vdy.org').rstrip('/')


def _get(url, timeout=15):
    try:
        if _rq is not None:
            r = _rq.get(url, headers={'User-Agent': _UA, 'Referer': _host() + '/'},
                        timeout=timeout)
            r.encoding = 'utf-8'
            return r.text if r.status_code == 200 else ''
        import urllib.request
        req = urllib.request.Request(url, headers={'User-Agent': _UA,
                                                    'Referer': _host() + '/'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode('utf-8', 'ignore')
    except Exception:
        return ''


def _post(url, data, timeout=15):
    try:
        if _rq is None:
            return ''
        r = _rq.post(url, data=data,
                     headers={'User-Agent': _UA, 'Referer': _host() + '/',
                              'Origin': _host()},
                     timeout=timeout)
        r.encoding = 'utf-8'
        return r.text if r.status_code == 200 else ''
    except Exception:
        return ''


def _soup(html):
    return _BS(html, 'lxml') if (_BS and html) else None


def _page(items, pg, pagecount=1):
    return {'list': items, 'page': int(pg), 'pagecount': pagecount,
            'limit': len(items), 'total': len(items)}


def _clean_name(name, fallback='正片'):
    # 集名不能含 $ # $$$ 分隔符
    name = re.sub(r'[\$#]+', ' ', str(name or '')).strip()
    name = re.sub(r'\s+', ' ', name)
    return name[:60] if name else fallback


# 分类与站内菜单一致(2026-12-30 实测 #menus)
CLASSES = [('xijupian', '喜剧片'), ('dongzuopian', '动作片'),
           ('aiqingpian', '爱情片'), ('kehuanpian', '科幻片'),
           ('kongbupian', '恐怖片'), ('juqingpian', '剧情片'),
           ('zhanzhengpian', '战争片'), ('jilupian', '纪录片'),
           ('donghuapian', '动画片'), ('dianshiju/guoju', '国产剧'),
           ('dianshiju/duanju', '短剧'), ('dianshiju/rihanju', '日韩剧'),
           ('dianshiju/oumeiju', '欧美剧'), ('ZongYi', '综艺')]


def _list(html):
    out, seen = [], set()
    s = _soup(html)
    if not s:
        # 无 bs4 时正则兜底 (Pobox 有 bs4, 本地测试环境可能没有)
        if not html:
            return out
        for m in re.finditer(
                r'<a[^>]+class="[^"]*zoom[^"]*"[^>]*href="([^"]+\.html)"[^>]*'
                r'(?:title="([^"]*)")?[^>]*>(.*?)</a>', html, re.S):
            href, title, inner = m.group(1), m.group(2) or '', m.group(3)
            if href in seen:
                continue
            seen.add(href)
            img = re.search(r'<img[^>]+(?:src|data-src)="([^"]+)"', inner)
            alt = re.search(r'<img[^>]+alt="([^"]*)"', inner)
            name = re.sub(r'<[^>]+>', '', title).strip() or (alt.group(1) if alt else '')
            pic = img.group(1) if img else ''
            out.append({'vod_id': href, 'vod_name': name,
                        'vod_pic': urljoin(_host() + '/', pic) if pic else '',
                        'vod_remarks': ''})
        if out:
            return out
        for m in re.finditer(r'href="(/[^"]+/\d+\.html)"[^>]*title="([^"]+)"', html):
            if m.group(1) in seen:
                continue
            seen.add(m.group(1))
            out.append({'vod_id': m.group(1), 'vod_name': m.group(2),
                        'vod_pic': '', 'vod_remarks': ''})
        return out
    blocks = s.select('#post_container .post_hover') or s.select('.post_hover')
    anchors = []
    if blocks:
        for b in blocks:
            a = b.select_one('a.zoom[href$=".html"]')
            if a:
                tag = b.select_one('[rel="category tag"]')
                anchors.append((a, tag.get_text(strip=True) if tag else ''))
    else:
        anchors = [(a, '') for a in s.select('a.zoom[href$=".html"]')]
    for a, remark in anchors:
        href = a.get('href') or ''
        if not href or href in seen:
            continue
        seen.add(href)
        img = a.find('img')
        name = re.sub(r'<[^>]+>', '', a.get('title') or '').strip()
        if not name and img:
            name = (img.get('alt') or '').strip()
        pic = ''
        if img:
            pic = img.get('src') or img.get('data-src') or ''
        out.append({'vod_id': href, 'vod_name': name,
                    'vod_pic': urljoin(_host() + '/', pic) if pic else '',
                    'vod_remarks': remark})
    return out


_PAN_RULES = [('pan.quark.cn', '夸克网盘'), ('pan.baidu.com', '百度网盘'),
              ('pan.xunlei.com', '迅雷网盘'), ('aliyundrive.com', '阿里云盘'),
              ('alipan.com', '阿里云盘'), ('drive.uc.cn', 'UC网盘'),
              ('115.com', '115网盘')]


def _meta(text, label):
    # 字段标记有 ◎ / ◉ 两种, 标签字间可能夹全角空格 (如 年　　代)
    pat = r'[◎◉]\s*' + r'\s*'.join(label) + r'\s*[:：]?[ \t]*(.*)'
    m = re.search(pat, text)
    if not m:
        return ''
    val = m.group(1).strip()
    if not val:  # 值在下一行 (如 ◉简　介 换行正文)
        rest = text[m.end():].strip()
        val = re.split(r'\n\s*(?:[◎◉]|【)', rest)[0].replace('\n', ' ')
    return re.sub(r'&middot;', '・', val).strip()[:300]


class Spider(_Base):
    def getName(self):
        return '6v电影'

    def init(self, extend=''):
        # ext 可传站点新域名(换域名时免改代码); 引擎模式下 HOST 已被外部替换
        ext = str(extend or '').strip()
        if ext.startswith('http'):
            globals()['HOST'] = ext.rstrip('/')
        return []

    def homeContent(self, filter):
        return {'class': [{'type_id': k, 'type_name': v} for k, v in CLASSES],
                'filters': {}, 'list': _list(_get(_host() + '/'))}

    def homeVideoContent(self):
        return _page(_list(_get(_host() + '/')), 1)

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg or 1)
        tid = str(tid or '').strip('/')
        url = _host() + '/' + tid + '/'
        if pg > 1:
            url += 'index_%d.html' % pg
        html = _get(url)
        # 分页总数: 取页面里最大的 index_N
        nums = [int(n) for n in re.findall(r'index_(\d+)\.html', html)]
        pc = max(nums) if nums else pg
        return _page(_list(html), pg, max(pc, pg))

    def searchContent(self, key, quick, pg=1):
        data = {'show': 'title', 'tempid': '1', 'tbname': 'article',
                'mid': '1', 'dopost': 'search', 'submit': '',
                'keyboard': str(key)}
        items = []
        for path in ('/e/search/so.php', '/e/search/index.php'):
            items = _list(_post(_host() + path, data))
            if items:
                break
        return _page(items, 1)

    def detailContent(self, ids):
        path = str(ids[0]) if ids else ''
        html = _get(urljoin(_host() + '/', path))
        s = _soup(html)
        if not s:
            return {'list': []}
        h1 = s.select_one('.article_container > h1') or \
            (s.select('h1')[-1] if s.select('h1') else None)
        title = h1.get_text(strip=True) if h1 else \
            (s.title.get_text(strip=True).split('-')[0] if s.title else '')
        img = s.select_one('#post_content img') or s.select_one('img[src*="66tutup"]')
        pic = urljoin(_host() + '/', img.get('src')) if img and img.get('src') else ''

        # --- 在线播放: /e/DownSys/play/?classid=&id=&pathidN=集序号&bf=线路号
        # bf=1/3 页内含明文 m3u8(首选), bf=0/2 为 iframe(备用); 四条同源只取两条
        groups = {}
        for a in s.find_all('a', href=True):
            href = a['href']
            if '/e/DownSys/play/' not in href:
                continue
            q = parse_qs(urlparse(href).query)
            bf = (q.get('bf') or ['0'])[0]
            ep = _clean_name(a.get_text(strip=True))
            url = urljoin(_host() + '/', href)
            groups.setdefault(bf, [])
            if url not in [u for _, u in groups[bf]]:
                groups[bf].append((ep, url))
        lines = []  # (线路名, [(集名,url),...]); 四条 bf 同源只取一条
        for bf in ('1', '3', '0', '2'):
            if groups.get(bf):
                lines.append(('在线播放', groups[bf]))
                break

        # --- 磁力: 集名用锚文本(带清晰度/字幕信息), 按 btih 去重
        magnets, seen_hash = [], set()
        for a in s.select('a[href^="magnet:"]'):
            m = a.get('href') or ''
            h = re.search(r'btih:([0-9a-zA-Z]+)', m)
            key = h.group(1).lower() if h else m
            if key in seen_hash:
                continue
            seen_hash.add(key)
            name = _clean_name(a.get_text(strip=True), '')
            if not name:
                dn = parse_qs(urlparse(m).query).get('dn') or ['']
                name = _clean_name(unquote(dn[0]), '磁力%d' % (len(magnets) + 1))
            name = re.sub(r'\.(mp4|mkv|avi|rmvb|ts)$', '', name, flags=re.I)
            magnets.append((name, m))
        if magnets:
            lines.append(('磁力下载', magnets))

        # --- 网盘分享链接(需壳/网盘源支持才能播, 否则可复制到网盘App)
        pans = {}
        for a in s.find_all('a', href=True):
            href = a['href']
            for domain, label in _PAN_RULES:
                if domain in href:
                    pans.setdefault(label, [])
                    if href not in [u for _, u in pans[label]]:
                        pwd = (parse_qs(urlparse(href).query).get('pwd')
                               or [''])[0]
                        name = '%s%d' % (label, len(pans[label]) + 1)
                        if pwd:
                            name += '(提取码%s)' % pwd
                        pans[label].append((_clean_name(name), href))
                    break
        for label in ('夸克网盘', '百度网盘', '迅雷网盘', '阿里云盘',
                      'UC网盘', '115网盘'):
            if pans.get(label):
                lines.append((label, pans[label]))

        # --- 元数据(◎字段)
        ctx = s.select_one('.context') or s.select_one('#post_content')
        text = ctx.get_text('\n') if ctx else ''
        content = _meta(text, '简介')
        if not content:
            m = re.search(r'简介[:：]?\s*(.{20,600})', text, re.S)
            content = re.sub(r'\s+', ' ', m.group(1)).strip() if m else ''
        remarks = _meta(text, '上映日期') or _meta(text, '更新')
        if not remarks and lines:
            remarks = '在线可播' if lines[0][0] == '在线播放' else '磁力/网盘'
        vod = {'vod_id': path, 'vod_name': title, 'vod_pic': pic,
               'type_name': _meta(text, '类别'),
               'vod_year': _meta(text, '年代'),
               'vod_area': _meta(text, '产地'),
               'vod_director': _meta(text, '导演'),
               'vod_actor': _meta(text, '演员') or _meta(text, '主演'),
               'vod_remarks': remarks, 'vod_content': content[:1000],
               'vod_play_from': '$$$'.join(n for n, _ in lines),
               'vod_play_url': '$$$'.join(
                   '#'.join('%s$%s' % (ep, url) for ep, url in eps)
                   for _, eps in lines)}
        return {'list': [vod]}

    def playerContent(self, flag, pid, vipFlags):
        pid = str(pid or '').strip()
        low = pid.lower()
        # 磁力/迅雷/ed2k: 标准格式 parse:0+jx:0 原样交给壳的迅雷库
        if low.startswith(('magnet:', 'thunder://', 'ed2k://')):
            return {'parse': 0, 'jx': 0, 'url': pid, 'header': {}}
        # 网盘分享页: 无网盘源接管时只能嗅探/打开分享页
        if any(d in low for d, _ in _PAN_RULES):
            return {'parse': 1, 'jx': 0, 'url': pid,
                    'header': {'User-Agent': _UA}}
        # 直链
        if re.search(r'\.(m3u8|mp4|mkv|flv)(\?|$)', low):
            return {'parse': 0, 'jx': 0, 'url': pid,
                    'header': {'User-Agent': _UA, 'Referer': _host() + '/'}}
        # 在线播放页: 取明文 m3u8/mp4, 其次 iframe 内的, 再其次 /play/<id> 拼 m3u8
        if '/e/DownSys/play/' in pid or pid.startswith('http'):
            url = self._sniff(pid)
            if url:
                return {'parse': 0, 'jx': 0, 'url': url,
                        'header': {'User-Agent': _UA,
                                   'Referer': _host() + '/'}}
            return {'parse': 1, 'jx': 0, 'url': pid,
                    'header': {'User-Agent': _UA}}
        return {'parse': 1, 'jx': 0, 'url': pid, 'header': {'User-Agent': _UA}}

    def _sniff(self, play_url):
        # bf=0/2 是 iframe 页, 同集 bf=1 页有明文 m3u8, 优先改写直取
        if 'bf=0' in play_url or 'bf=2' in play_url:
            alt = re.sub(r'pathid\d+=', 'pathid2=', play_url)
            alt = re.sub(r'bf=[02]', 'bf=1', alt)
            url = self._find_media(_get(alt))
            if url:
                return url
        html = _get(play_url)
        url = self._find_media(html)
        if url:
            return url
        s = _soup(html)
        iframe = ''
        if s:
            f = s.find('iframe')
            iframe = (f.get('src') or '') if f else ''
        if iframe:
            iframe = urljoin(play_url, iframe)
            url = self._find_media(_get(iframe, timeout=8))
            if url:
                return url
            # 红牛类 /play/<id> 的 m3u8 固定为 /play/<id>/index.m3u8
            if re.search(r'/play/[A-Za-z0-9_-]+/?$', iframe):
                return iframe.rstrip('/') + '/index.m3u8'
        return ''

    @staticmethod
    def _find_media(html):
        if not html:
            return ''
        html = html.replace('\\/', '/')
        m = re.search(r'https?://[^\s"\'<>\\]+\.(?:m3u8|mp4)(?:\?[^\s"\'<>\\]*)?',
                      html)
        return m.group(0) if m else ''

    def localProxy(self, param):
        return [404, 'text/plain', b'']
