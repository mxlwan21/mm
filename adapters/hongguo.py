# 红果短剧 (hongguoduanju.com + 番茄 App 接口 fqnovel.com)
# 数据层: 官网 SSR _ROUTER_DATA (首页/分类/榜单/详情), 官网 JSON 搜索 /api/search/result?query=
# 分集层: 官网详情只公开前 accessible_episode_cnt 集的 v1_ 不透明 id;
#         全集数字 vid 走 App 签名接口 GET /reading/bookapi/directory/all_items/v/
# 播放层: v1_ id -> 官网静态明文 mp4 /video/public/<id>/360p.mp4 (parse=0 直出);
#         数字 vid -> App 取流 (preload / video_tab / multi_video_model, 需匿名设备注册+签名),
#         返回 CENC 加密 mp4, 经本地 HTTP Range 代理逐样本 AES-128-CTR 解密后给播放器。
# 签名: x-gorgon/x-helios/x-medusa/x-argus/x-ladon 纯 Python 实现 (SM3 自带, 无 cryptography 依赖;
#       AES 用 pycryptodome Crypto, Pobox 环境自带)。
# 参考 (只学接口思路, 代码自写): 见 notes_hongguo.md
HOST = 'https://hongguoduanju.com'

import base64, gzip, hashlib, json, random, re, struct, threading, time, uuid
from urllib.parse import quote, parse_qs
try:
    import requests as _rq
except Exception:
    _rq = None
try:
    from Crypto.Cipher import AES as _AES
except Exception:
    _AES = None
try:
    from base.spider import Spider as _Base
except Exception:
    _Base = object

_WEB_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0'
_APP_UA = 'com.phoenix.read/72232 (Linux; U; Android 16; zh_CN; 25053RT47C; Build/BP2A.250605.031.A3)'
_VIDEO_UA = 'com.phoenix.read/71332 (Linux; U; Android 16; zh_CN; 25053RT47C; Build/BP2A.250605.031.A3; Cronet/TTNetVersion:04657795 2026-01-23 QuicVersion:c67e9834 2025-09-08)'
_PLAY_UA = 'com.phoenix.read/71532 (Linux; U; Android 9; SM-N9860; Build/PQ3A.190705.10241111;tt-ok/3.12.13.20)'
_REGISTER_API = 'https://log5-applog-lf.fqnovel.com/service/2/device_register/?tt_data=a&cronet_version=8d40f833_2026-03-03&ttnet_version=4.2.243.31-douyin&use_store_region_cookie=1'
# 协议常量 (tt_data=a 注册/ spade URL 解密共用的派生盐, 来自公开逆向资料)
_SALT = bytes.fromhex('4dd4c2e6b83162090e52b3c7a6733ba41cb2462b829ab58a196b39db57177524f49baf7f08e8d68d26a72e37c1a95a2f1f05a51892aef2949732b62a38aadd58')

def _u32(x):
    return x & 0xFFFFFFFF
def _rol(x, n):
    n &= 31
    return _u32((x << n) | (x >> ((32 - n) & 31))) if n else _u32(x)
def _ror(x, n):
    n &= 31
    return _u32((x >> n) | (x << ((32 - n) & 31))) if n else _u32(x)
def _s(v, d=''):
    return str(d if v is None else v).strip()
def _clean_url(v):
    return _s(v).replace('\\/', '/').replace('\\u0026', '&').replace('&amp;', '&')

# ---------- SM3 (GB/T 32905, 纯 Python) ----------
def _sm3(data):
    if isinstance(data, str):
        data = data.encode()
    bitlen = len(data) * 8
    data = data + b'\x80'
    data += b'\x00' * ((56 - len(data) % 64) % 64) + struct.pack('>Q', bitlen)
    st = [0x7380166F, 0x4914B2B9, 0x172442D7, 0xDA8A0600, 0xA96F30BC, 0x163138AA, 0xE38DEE4D, 0xB0FB0E4E]
    for off in range(0, len(data), 64):
        w = list(struct.unpack('>16I', data[off:off + 64]))
        for i in range(16, 68):
            x = w[i - 16] ^ w[i - 9] ^ _rol(w[i - 3], 15)
            w.append(_u32(x ^ _rol(x, 15) ^ _rol(x, 23) ^ _rol(w[i - 13], 7) ^ w[i - 6]))
        a, b, c, d, e, f, g, h = st
        for i in range(64):
            a12 = _rol(a, 12)
            s1 = _rol(_u32(a12 + e + _rol(0x79CC4519 if i < 16 else 0x7A879D8A, i)), 7)
            s2 = s1 ^ a12
            ff = (a ^ b ^ c) if i < 16 else ((a & b) | (a & c) | (b & c))
            gg = (e ^ f ^ g) if i < 16 else ((e & f) | (~e & g))
            t1 = _u32(ff + d + s2 + (w[i] ^ w[i + 4]))
            t2 = _u32(gg + h + s1 + w[i])
            d, c, b, a = c, _rol(b, 9), a, t1
            h, g, f = g, _rol(f, 19), e
            e = _u32(t2 ^ _rol(t2, 9) ^ _rol(t2, 17))
        st = [_u32(x ^ y) for x, y in zip(st, [a, b, c, d, e, f, g, h])]
    return struct.pack('>8I', *st)

# ---------- 字节系签名 (gorgon / helios / medusa) ----------
def _get_iv(iv, data):
    v = _u32(iv)
    for i, byte in enumerate(data):
        if i & 1 == 0:
            v = _u32((v >> 4) ^ v ^ _u32(v << 6) ^ byte)
        else:
            v = _u32(~((v >> 7) ^ v ^ (byte | _u32(v << 12))))
    return v

def _sum_md5(data):
    check = 0x20220420
    for i in range(12):
        temp = ((check >> 3) ^ check) if i & 1 == 0 else ((check >> 5) ^ check)
        check = (data[i] ^ _u32(check << 7)) if i & 1 == 0 else (data[i] | _u32(check << 11))
        if i & 1:
            check = ~check
        check = _u32(check ^ temp)
    return _u32((check | 4) ^ 0x1000000)

_B2_SV = [0xa7aefe20,0x7149f1d6,0x47e4ca07,0xe9b58f67,0x93b924de,0xc614d0f5,0x38afe0ef,0xb2bbad73,0xe24444c3,0x9d3aec9b,0xdf7b37e4,0xd8b16d40,0xf8ac31b8,0x76b9a90b,0x31d833ee,0x953fce64,0x353595a4,0x4609c13b,0x36925008,0x8c6d0925,0x5df5c177,0x1cfbf52b,0x8a4fa7f0,0x114ca35e,0x8193f984,0x7a7a8733,0x316ab4d5,0x3c20cfc9,0xa6d84453,0x3a18500c,0x798ec47a,0x97a76b28,0x66c4ff96,0x51716443,0xdd2fc3b,0xb5696da7,0xbbeb3ac5,0x5c53d204,0xd32608ce,0x7279b9ec,0xf4188ecf,0xf7d793db,0x332cc491,0xab76ae15,0x9bebe727,0x18a01384,0x5be9f8a7,0x5f90a754,0x39b663c0,0x36673c83,0x7c92f514,0x9d7d94d7,0xe2e8d9aa,0x5f7e9ea9,0x7abd4551,0x569e05da,0x40a25632,0x3df5a9a5,0xbab37d80,0x454286dc,0x3f5d4e78,0x3d7b75d,0xb1fe4af7,0xa5ab26a3]
_B2_ORDERS = bytes.fromhex('0f0704000908030a060b050d0e010c020f05080c0009020103070e060b0a0d04060500070c000a04080f010b0d09020e060b02050403080101070a000d0c090e0d070e0f0b0208030c0509010004060a0d0902060f0b0a040807000c0503010e0c090f07060f030e020d0405010b0a000c050a090e0802040407030f01060b000b0f0408020a0700090d06010e03050c0b060a0508020c03070f0e090d0001040906080f050800040a0b030d01020c0e090d0c0604070a03030f00080105020e01000d0f090a0b0e0402080703060c0501080a0c0f0905060b000304020e070d04080f000c0f0e0d0a01060207090503040205080d0b0a0606000e0f070c09030a08040f000b01060d0c0709030e05020a070b050f00020e0108030d0c0609040d070f08050f06040b0a0e0c090002030d0c020704010b0e0e08060f09050003')
_TT02 = [0xebb64faf,0x7aadcc2,0xcf3187bf,0xe01138ff,0x6d0bfcff,0x5a30a3be,0xb41ad638,0x34180eb8,0xf233eb6f,0xb1a584cc,0xccc30dc7,0x47d1db51,0xd55653de,0x70a84fa1,0x57473c12,0xf76f0288,0x2c077f0a,0xda0dcad0,0xfbb86f6c,0xfdc4cf00,0x688a020d,0xe676c6a6,0x8cd6338b,0x1a3c8d0e,0xcce8b06b,0x6ad0ed0b,0xa0522717,0xdc71ac83,0x2285db71,0xd5b4dda6,0x736f8650,0x6560306c,0x617ce2a6,0xe423417e,0xa40e143,0x544e4032,0x88dffb2a,0x716c1ae0,0x4c467a88,0x5b23bb3,0xe1d0b866,0xbaa3dcb8,0xae3374d3,0xc3381a50,0x1702f75b,0xfe6da368,0xf0b4cf48,0x4e0ffbb8,0x72aad10d,0x26c53a3d,0xf2bce0f6,0xb4557581,0x4a257fdd,0x8c3182a2,0xab0b3b86,0x3d5dfb14,0x4f103634,0xd37b52d7,0x444eff16,0xeb0a33d1,0x6ca86f6e,0x284ba7,0x8387cfa,0x5fb37586]

def _md5_v3_step(kind, a, b, c, d, m, shift, const):
    if kind == 0:
        f = (b & c) | ((~b) & d)
    elif kind == 1:
        f = (b & d) | (c & (~d))
    elif kind == 2:
        f = b ^ c ^ d
    else:
        f = c ^ (b | (~d))
    return _u32(b + _rol(_u32(a + f + m + const), shift))

def _md5_sum_v3(message, count_v2, orders, count_v1):
    sv = [_ror(v, count_v1) for v in _B2_SV]
    start = [_ror(v, count_v2) for v in (0x79E0F2FB, 0xC8B52570, 0xEBC2F8CD, 0x7C104D93)]
    end = [_ror(v, (count_v2 + 6) & 255) for v in (0x19BE4866, 0xE85986B4, 0xE19B326E, 0x71D1D7D4)]
    m = list(struct.unpack('<16I', message[:64]))
    regs = list(start)
    slot = [0, 3, 2, 1]
    for kind, shifts, offset in (
            (0, [7, 12, 17, 22] * 4, 0), (1, [5, 9, 14, 20] * 4, 16),
            (2, [4, 11, 16, 23] * 4, 32), (3, [6, 10, 15, 21] * 4, 48)):
        for i in range(16):
            phase = i & 3
            a, b, c, d = regs
            args = [(a, b, c, d), (d, a, b, c), (c, d, a, b), (b, c, d, a)][phase]
            regs[slot[phase]] = _md5_v3_step(kind, args[0], args[1], args[2], args[3],
                                             m[orders[offset + i]], shifts[i], sv[offset + i])
    ret = struct.pack('<4I', *[_u32((start[i] + regs[i]) ^ end[i]) for i in range(4)])
    return ret + struct.pack('<I', _sum_md5(ret))

def _hash_f13(query_sm3, body_md5, ts_bytes, khronos):
    iv = _get_iv(_get_iv(_get_iv(0x20230928, query_sm3), body_md5), ts_bytes)
    low = iv & 15
    iv_v0 = (low * 171) >> 9
    branch = low - iv_v0 * 3
    if branch == 2:
        v = (iv & 13) * 86
        idx = ((v >> 15) & 255) + ((v >> 8) & 255)
        n1 = [0x8980F29B, 0xEB549C7F, 0xB08726DB, 0xD40CB5E6, 0xE8F559E4][idx]
        count_v1 = (n1 + khronos + 1) & 255
        count_v2 = _u32(n1 + khronos)
        shift = (count_v2 + 5) & 7
        pad = bytes((((s | (s << 8)) >> shift) & 255) for s in (0x84, 0x96, 0x77, 0x9D, 0xD4, 0x15, 0x0B, 0xF8))
        return _md5_sum_v3(query_sm3 + body_md5 + ts_bytes + pad + bytes.fromhex('a0010000'),
                           count_v2, _B2_ORDERS[idx << 6:(idx + 1) << 6], count_v1)
    if branch != 0:
        return query_sm3[:16] + body_md5 + struct.pack('<I', _sum_md5(query_sm3 + body_md5))
    iv_v1 = [0xC4A78580, 0xB3C0FD39, 0xC58C5686, 0xC9AA3BA7, 0xF5A7ADF2, 0x963C2ED1][iv_v0]
    count_v1 = (iv_v1 + khronos + 1) & 255
    count_v2 = _u32(iv_v1 + khronos)
    tt = [_ror(v, count_v1) for v in _TT02]
    n0 = (count_v2 + 2) & 7
    pad = bytes((((s | (s << 8)) >> n0) & 255) for s in (0xFA, 0x45, 0x61, 0xD7))
    data = query_sm3 + body_md5 + ts_bytes + pad + bytes.fromhex('00000000000001a0')
    di = list(struct.unpack('>%dI' % (len(data) // 4), data))
    di0 = di[0]
    for i in range(112):
        di1, di14 = di[i + 1], di[i + 14]
        r1 = _rol(di1, 14) ^ _rol(di1, 25) ^ (di1 >> 3)
        r2 = _rol(di14, 13) ^ _rol(di14, 15) ^ (di14 >> 10)
        di.append(_u32(di0 + di[i + 9] + r1 + r2))
        di0 = di1
    init = [_ror(v, count_v2 & 31) for v in
            (0x7ABA4FC8, 0x67166507, 0x6403FA00, 0x340F512F, 984304912, 3005047866, 2874125293, 2152413264)]
    chosen = [[101, 5, 7, 6, 3, 2, 1, 0, 5, 4, 3], [96, 0, 6, 7, 5, 3, 2, 1, 5, 4, 4],
              [96, 7, 6, 2, 1, 4, 0, 5, 4, 3, 5], [99, 3, 6, 2, 4, 5, 1, 0, 0, 7, 6],
              [96, 0, 5, 6, 7, 3, 1, 2, 5, 4, 4], [100, 2, 0, 3, 5, 4, 6, 7, 2, 1, 5]][iv_v0]
    d = list(init)
    for i in range(chosen[0]):
        base = iv_v1 + i
        n1v = ((d[chosen[3]] ^ d[chosen[4]]) & d[chosen[1]]) ^ d[chosen[3]]
        n2v = _rol(d[chosen[1]], 26) ^ _rol(d[chosen[1]], 21) ^ _rol(d[chosen[1]], 7)
        n4 = _u32(di[base & 127] + n1v + n2v + tt[base & 63] + d[chosen[5]])
        n5 = _rol(d[chosen[2]], 30) ^ _rol(d[chosen[2]], 19) ^ _rol(d[chosen[2]], 10)
        n6 = (d[chosen[2]] & d[chosen[6]]) | ((d[chosen[2]] | d[chosen[6]]) & d[chosen[7]])
        n7 = _u32(n5 + n6)
        old = d[chosen[9]]
        d = [d[-1]] + d[:-1]
        d[chosen[10]] = _u32(n7 + n4)
        d[chosen[8]] = _u32(old + n4)
    ret = struct.pack('>8I', *[_u32(d[i] + init[i]) for i in range(8)])
    folded = bytes(x ^ y for x, y in zip(ret[:16], ret[16:]))
    return folded + struct.pack('<I', _sum_md5(folded))

def _branch_of(query, body, khronos):
    body_md5 = hashlib.md5(body).digest() if body else b'\x00' * 16
    iv = _get_iv(_get_iv(_get_iv(0x20230928, _sm3(query)), body_md5), struct.pack('<I', khronos))
    low = iv & 15
    return low - (((low * 171) >> 9) * 3)


def _x_gorgon(query, body, ts, rnd):
    inp = (hashlib.md5(query.encode()).digest()[:4]
           + (hashlib.md5(body).digest()[:4] if body else b'\x00' * 4)
           + b'\x00' * 4 + struct.pack('<I', 67503104) + struct.pack('>I', ts))
    key = [0x4A, 0x40, 0x16, (rnd >> 8) & 255, 0x47, 0x6C, 0x01, rnd & 255]
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i] = s[j]
    out = []
    i = j = 0
    for value in inp:
        i += 1
        x = s[i]
        j += x
        y = s[j & 255]
        s[i] = y
        out.append(value ^ s[(y + y) & 255])
    res = []
    for idx, value in enumerate(out):
        value = ((value >> 4) | (value << 4)) & 255
        nxt = out[idx + 1] if idx + 1 < len(out) else out[0]
        rev = int('{:08b}'.format((nxt ^ value) & 255)[::-1], 2)
        res.append((~(rev ^ 20)) & 255)
    return (bytes.fromhex('8404') + bytes([rnd & 255, (rnd >> 8) & 255, 0x40, 0x01]) + bytes(res)).hex()

def _ror64(x, n):
    n &= 63
    return ((x >> n) | (x << ((64 - n) & 63))) & 0xFFFFFFFFFFFFFFFF if n else x & 0xFFFFFFFFFFFFFFFF

def _x_helios(ts):
    rnd = random.getrandbits(32)
    digest = hashlib.md5(struct.pack('<I', rnd) + b'8662').hexdigest().encode()
    words = list(struct.unpack('<4Q', digest))
    table = [words[0]]
    b0, b8 = words[0], words[1]
    rest = words[2:]
    for i in range(34):
        x8 = (_ror64(b8, 8) + b0) & 0xFFFFFFFFFFFFFFFF
        x8 ^= i
        rest.append(x8)
        x8 ^= _ror64(b0, 61)
        table.append(x8)
        b0 = x8
        b8 = rest.pop(0)
    text = ('%d-1588093228-8662' % ts).encode()
    pad_len = 16 - (len(text) % 16)
    pad = text + bytes([pad_len]) * pad_len
    out = []
    for at in range(0, len(pad), 16):
        a, b = struct.unpack('<2Q', pad[at:at + 16])
        for i in range(34):
            b = table[i] ^ ((a + _ror64(b, 8)) & 0xFFFFFFFFFFFFFFFF)
            a = b ^ _ror64(a, 61)
        out.append(struct.pack('<2Q', a, b))
    return base64.b64encode(struct.pack('<I', rnd) + b''.join(out)).decode()

def _varint(n):
    out = []
    while n > 127:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)

def _proto(fields):
    out = b''
    for tag, value, typ in fields:
        if value is None or value == '':
            continue
        if typ in ('bytes', 'string', 'message'):
            body = value if isinstance(value, bytes) else str(value).encode()
            out += _varint((tag << 3) | 2) + _varint(len(body)) + body
        elif typ == 'float':
            out += _varint((tag << 3) | 5) + struct.pack('<f', float(value))
        else:
            n = value
            if typ == 'sint':
                n = (-n * 2 - 1) if n < 0 else n * 2
            out += _varint(tag << 3) + _varint(n)
    return out

def _device_proto(device_id, version):
    return _proto([
        (1, 1, 'sint'), (2, 2, 'sint'), (3, '8662', 'string'), (4, device_id, 'string'),
        (5, 'Ai6svO3PyrwDOUSmO6ZcResxu', 'string'), (6, '!noperm!', 'string'),
        (7, -888888, 'sint'), (8, -888888, 'sint'), (9, 3, 'sint'), (10, -888888, 'sint'),
        (11, '!notset!', 'string'), (12, 'Asia/Shanghai,8', 'string'), (13, 'zh_CN', 'string'),
        (14, 4, 'sint'), (16, 255.24993896484375, 'float'), (17, 35.58599090576172, 'float'),
        (18, 3.467449188232422, 'float'), (19, 3.467449188232422, 'float'),
        (20, 255.1754913330078, 'float'), (21, 42.17544174194336, 'float'),
        (22, '16', 'string'), (23, 41, 'sint'), (24, 36, 'sint'),
        (25, 1728388016635, 'sint'), (26, 1728388016635, 'sint'), (27, 1728388016635, 'sint'),
        (28, 1728388016637, 'sint'), (29, -1, 'sint'), (30, '25053RT47C', 'string'),
        (31, 'Redmi', 'string'), (32, '25053RT47C', 'string'), (33, '25053RT47C', 'string'),
        (34, 'Xiaomi', 'string'), (35, 'Redmi', 'string'), (36, 'Redmi', 'string'), (38, 31, 'sint')])

_SBOX = base64.b64decode('+n0Ia5xZs0sEXznQOEqRmQBnpiCf9U2Ccybu3xhmgzOAAxn72f6uqqmwUsYL83klTni0NqxdGieeiNu9PGPsSRXBMB/cuFbUbM3KCUPINaPvHvSW0vwOcnuUhNHqRVpiAj/TEoE0K91+5ijypUYTATsh9mE3KSoN7Yyvv51cuyR2D3XkU4nhmI2xmmVwT1RMWKtub4sjxAcRDLrPoKSO2AU9FLLadMPX577Wf95IFj6FkKFVt3dCIsmGUC4X+WQxLJvxbRxEaOPpqJOXyzJX6+Vxaq3AzMfF/WAdoi1Hp+JRaV56zgpBtpWP97mH4DoGEIq1+FvV8LyS/3wvwugbQOwb2r26mJEMsiuDQTRn+wrYdrVGBVlhI3WQhyrjUBVMrLF5667llUcEaPCGPVGLD8qO5LlO8hKCvA7V9+8oJc9bXelqVQLhM76T5/WtnT45JKji+hdX0HoNCDDWuKON/QeaxB5uImSX0h2wv0VmP2zd2yeApxHcpsVS+MC2yFwAc2B7oBkTqsk1SEvTpM2fmfMQREBUfin0Bh+iq6EvPPavhWI2IX9e3yAas7Tm/3KEj2UmlFp36kN4x0rMLBRrxuh0U/zUHM4xcAMYjJY4MonxOl/X+alpt2M3WMI7w3HLnpIBigtNiJu7T21v4P6lSd5WFgntnMEt7oF92XzRLkJbTcGmXepE/UVOG6E/0YnhfS+q26utWcuxzpooyeD2cDlK1/8w9d28VzsRjbLuALbmGlp8+d7EzS6Au7lMpZ+ECMZvQmzwJ+eLOpxR+2chdUExp8ogQyq3v9l68rX4jCwjg0+PYKAEEzcU4wHFY2ZcdIHfWL1okD3SszT0GZMyKdZJrg1L2AeerB4tC0C4crp2EHGo5FYdSP7lwkeR2ocmnR+Ia8CYviUJlzOjhRZef9xuVOn3qcjow3fQgivsAmKKkg4+sA8F8/GWeDiGNhg8JM8KtFPMYWWkx5TVFX5t73kiNRJqjlIGVXtGZFCV4gzt0xcDopuZ6xz8r9Rzafpf9ywev8jh8592gHFIqpStZPuJxmDDMrNN0uBE3V+oscdoIzTJbRJ/t+sVvqnReJOgDJKk10fjisJwqyZBmnmn2BSFj8BvVtCMEbkuPOKdzw7eA11GPs04Qw8zWtkaZWwiO/wwpojqN6K0jY5RnNZA7vn4hPSul+nKCkVnVwQvg1zVxcSCtqORmB9KrJaBbssbCQivGJVJfVTt+hYxOtq4ZvWl8f4QAQZ0zGPffCgl9s6yT4vlvIdpu4YhBwA25wtQWZsc6GJYGWHyvSdeuh3mmUI9DSq13Fsp8C1MU3tqc04/df9LoTUXVXI5INOw/e8C7Hd+5CvbkMEFnnrUUmskEw==')

class _AesV3(object):
    """medusa 用的自定义 AES 变体 (4 套 S 盒按 khronos&3 选择)。"""
    def __init__(self, key, khronos):
        ws = khronos & 3
        self.box = _SBOX[ws * 256:(ws + 1) * 256]
        self.con2 = [[1, 0, 2, 3], [2, 0, 3, 1], [0, 1, 3, 2], [1, 0, 2, 3]][ws]
        self.order = [[0, 9, 14, 11, 4, 13, 2, 7, 8, 1, 6, 15, 12, 5, 10, 3],
                      [0, 9, 14, 15, 4, 13, 2, 7, 8, 1, 6, 3, 12, 5, 10, 11],
                      [0, 9, 14, 7, 4, 13, 2, 11, 8, 1, 6, 3, 12, 5, 10, 15],
                      [0, 9, 14, 11, 4, 13, 2, 7, 8, 1, 6, 15, 12, 5, 10, 3]][ws]
        init = [0xCA025DDC, 0x823DC546, 0xC9420583, 0xC298225F][ws]
        initial = struct.pack('<I', init) * 4
        expanded = bytearray(bytes(x ^ y for x, y in zip(initial, key)) + b'\x00' * 32)
        rounds = 8
        for i in range(4, 12):
            at = 4 * (i - 1)
            a, b, c, d = expanded[at], expanded[at + 1], expanded[at + 2], expanded[at + 3]
            if i & 3 == 0:
                t = ((_u32(init >> (rounds & 24))) ^ self.box[b]) & 255
                b, c, d, a = self.box[c], self.box[d], self.box[a], t
            rounds += 2
            expanded[at + 4] = a ^ expanded[at - 12]
            expanded[at + 5] = b ^ expanded[at - 11]
            expanded[at + 6] = c ^ expanded[at - 10]
            expanded[at + 7] = d ^ expanded[at - 9]
        self.keys = [list(expanded[i * 4:i * 4 + 4]) for i in range(12)]

    def _add_con(self, rows, keys):
        for i in range(4):
            for j in range(4):
                rows[i][j] ^= keys[i][self.con2[j]]

    def _block(self, value):
        rows = [list(value[i * 4:i * 4 + 4]) for i in range(4)]
        self._add_con(rows, self.keys[0:4])
        for rnd in (1, 2):
            for i in range(4):
                for j in range(4):
                    rows[i][j] = self.box[rows[i][j]]
            old = [r[:] for r in rows]
            rows = [old[self.con2[i]] for i in range(4)]
            flat = [x for r in rows for x in r]
            rows = [[flat[self.order[i * 4 + j]] for j in range(4)] for i in range(4)]
            if rnd == 1:
                rows = [[rows[i][self.con2[j]] for j in range(4)] for i in range(4)]
                for i in range(4):
                    t = rows[0][i] ^ rows[1][i] ^ rows[2][i] ^ rows[3][i]
                    u = rows[0][i]
                    xt = lambda x: ((x << 1) ^ (0x1B if x & 128 else 0)) & 255
                    rows[0][i] ^= t ^ xt(rows[0][i] ^ rows[1][i])
                    rows[1][i] ^= t ^ xt(rows[1][i] ^ rows[2][i])
                    rows[2][i] ^= t ^ xt(rows[2][i] ^ rows[3][i])
                    rows[3][i] ^= t ^ xt(rows[3][i] ^ u)
            self._add_con(rows, self.keys[rnd * 4:rnd * 4 + 4])
        for i in range(4):
            for j in range(4):
                rows[i][j] ^= self.keys[4 + i][j]
        return bytes(x for r in rows for x in r)

    def encrypt(self, data, iv):
        plain = bytearray(32)
        for i in range(31):
            at = i * 8
            plain[i] = ((data[at] >> 4) & 2) | (data[at + 1] & 64) | ((data[at + 2] >> 2) & 1) \
                | ((data[at + 3] << 3) & 128) | ((data[at + 4] >> 1) & 4) \
                | ((data[at + 5] << 3) & 16) | ((data[at + 6] << 5) & 32) | ((data[at + 7] >> 4) & 8)
        plain[31] = 1
        blocks = []
        prev = iv
        for i in range(0, 32, 16):
            prev = self._block(bytes(x ^ y for x, y in zip(plain[i:i + 16], prev)))
            blocks.append(prev)
        key = b''.join(blocks)
        out = bytearray(data)
        for i in range(31):
            at, k = i * 8, key[i]
            out[at] = (out[at] & 0xDF) | ((k << 4) & 32)
            out[at + 1] = (out[at + 1] & 0xBF) | (k & 64)
            out[at + 2] = (out[at + 2] & 0xFB) | ((k << 2) & 4)
            out[at + 3] = (out[at + 3] & 0xEF) | ((k >> 3) & 16)
            out[at + 4] = (out[at + 4] & 0xF7) | ((k + k) & 8)
            out[at + 5] = (out[at + 5] & 0xFD) | ((k >> 3) & 2)
            out[at + 6] = (out[at + 6] & 0xFE) | ((k >> 5) & 1)
            out[at + 7] = (out[at + 7] & 0x7F) | ((k << 4) & 128)
        return key[-1:] + bytes(out)

def _xmxor(data, key):
    enc = bytearray(len(data))
    for i, byte in enumerate(data):
        at = (i * 4) & 28
        d0, d1 = key[at], key[at + 1]
        d2 = ((((byte << 4) | (byte >> 4)) & 255) + d0) & 255
        d2 = (~d2) ^ d1
        d2 = (((d2 & 255) << 3) | ((d2 & 255) >> 5)) & 255
        d2 = (d2 + d1) & 255
        d2 = (d2 ^ d0) & 255
        enc[len(data) - i - 1] = (~d2) & 255
    last = enc[-1] ^ enc[-2]
    first = enc[0]
    enc[0] = (~last + first) & 255
    enc[1] = ((enc[0] ^ enc[-1] ^ 254) + enc[1]) & 255
    enc[2] = (enc[2] + ((last - first) ^ (((enc[1] << 3) | (enc[1] >> 5)) & 255) ^ 2)) & 255
    for i in range(len(enc) - 4):
        temp = (((enc[i + 2] << 3) | (enc[i + 2] >> 5)) & 255) ^ enc[i + 1] ^ (i + 3)
        enc[i + 3] = (~temp + enc[i + 3]) & 255
    enc[-1] ^= enc[-2]
    enc[0] = ((enc[0] ^ enc[1]) + sum(enc[1:])) & 255
    return bytes(enc)

def _x_medusa(query, body, ts, device_id, version_name):
    body_md5 = hashlib.md5(body).digest() if body else b'\x00' * 16
    query_sm3 = _sm3(query)
    query_body_ts = _hash_f13(query_sm3, body_md5, struct.pack('<I', ts), ts)
    nested = _proto([(1, 111, 'sint'), (2, 10, 'sint'), (3, 694367, 'sint'), (5, 586952199, 'sint')])
    env = _proto([
        (1, random.randint(100, 120), 'sint'), (2, 146331399, 'sint'), (3, 146331396, 'sint'),
        (5, 7, 'sint'), (6, 'v04.06.04.03-bugfix', 'string'), (7, random.randint(10001, 12000), 'sint'),
        (12, _device_proto(device_id, version_name), 'message'),
        (13, _proto([(1, int(time.time()), 'sint'), (2, -2, 'sint'), (4, 200, 'sint')]), 'message'),
        (14, version_name, 'string')])
    query_hash = _sm3(query.encode() + body_md5 + b'none')
    message = _proto([
        (1, bytes.fromhex('f7e85ffad7d7dc3bd62ac87057cf6118'), 'bytes'), (2, 3, 'sint'),
        (3, random.getrandbits(32), 'sint'), (4, '8662', 'string'), (5, device_id, 'string'),
        (6, '1588093228', 'string'), (7, version_name, 'string'), (8, 'v04.06.04-ml-android', 'string'),
        (9, 67503104, 'sint'), (10, bytes.fromhex('4001000000000000'), 'bytes'), (12, ts, 'sint'),
        (13, query_body_ts, 'bytes'), (14, query_sm3[:6], 'bytes'), (15, nested, 'message'),
        (16, 'AXYQOS6n2m60x1fVZHIrH3iol', 'string'), (17, ts, 'sint'), (19, query_hash, 'bytes'),
        (20, 'none', 'string'), (21, 312, 'sint'), (23, env, 'message'),
        (24, '{"cmr":16777216,"cmr2":16777216,"un_h":1879194040,"vpn":0,"kd":0,"fkd":3672518972,"pd":-1872573247,"dyn":"","do":0,"tk":true}', 'string')])
    rnd = random.getrandbits(32)
    sign_key = bytes.fromhex('8ebdfa3806ecc5cee79423e6029ed82540bc2218bb7eaef71cb691f7aa8aa2f5')
    key_hash = _sm3(sign_key + struct.pack('<I', rnd) + sign_key)
    d1 = (rnd >> 16) & 255
    d2 = _u32(~(((d1 << 11) | (rnd >> 24)) ^ (d1 >> 5) ^ d1))
    seed = struct.pack('<I', d2)
    transformed = _xmxor(message, key_hash)
    transformed = (bytes.fromhex('4001000000000000') + transformed)[::-1]
    transformed = bytes(b ^ seed[(~i) & 3] for i, b in enumerate(transformed))
    check = ((query_sm3[0] & 63) << 14) | 0x18000001 | ((query_body_ts[0] & 63) << 8)
    packed = b'\x35' + struct.pack('<I', random.getrandbits(32)) + struct.pack('<I', check) \
        + transformed + bytes([(rnd >> 16) & 255, (rnd >> 24) & 255])
    encrypted = _AesV3(bytes.fromhex('f1593376766ea98d34f31b057a9d5be4'), ts).encrypt(
        packed, bytes.fromhex('1fe109a4125283f418de9e051a969e12'))
    version = bytes.fromhex('03000000f7e85ffad7d7dc3bd62ac87057cf6118')
    prefix = b''.join(struct.pack('<I', _u32(struct.unpack('<I', version[i:i + 4])[0] ^ ts)) for i in range(0, 20, 4))
    return base64.b64encode(prefix + bytes([rnd & 255, (rnd >> 8) & 255, 0, 1]) + encrypted).decode()

def _sign_headers(query, body, ts, ticket, device_id, version_name, ua):
    return {
        'User-Agent': ua,
        'Accept': 'application/json; charset=utf-8,application/x-protobuf',
        'x-ss-req-ticket': str(ticket), 'x-tt-request-tag': 't=0;n=0', 'sdk-version': '2',
        'passport-sdk-version': '50561', 'x-xs-from-web': '0', 'x-khronos': str(ts),
        'x-ladon': base64.b64encode(struct.pack('>I', ts)).decode(),
        'x-argus': base64.b64encode(struct.pack('<I', ts)).decode(),
        'x-gorgon': _x_gorgon(query, body, ts, random.randint(0, 65535)),
        'x-helios': _x_helios(ts),
        'x-medusa': _x_medusa(query, body, ts, device_id, version_name),
        'x-tt-dt': '',
    }

def _encode_query(pairs):
    # 签名对 query 字节敏感: 与 urllib.parse.quote 一致, 额外编码 !'()
    def enc(v):
        return quote(str('' if v is None else v), safe='').replace('!', '%21').replace("'", '%27') \
            .replace('(', '%28').replace(')', '%29')
    return '&'.join('%s=%s' % (enc(k), enc(v)) for k, v in pairs)


# ---------- V5 播放签名 (7.4.7.32 currentApp 通道) ----------
_V5_MAGIC = bytes.fromhex('2d4b4fca49750d433fb5ae2c226dcc56')
_V5_SIGN_KEY = bytes.fromhex('b23c2a470a20d105dc3f8c4438f8272ed46d6c89ffdcdedd5108698d26e9489d')
_V5_SBOX = bytes.fromhex('53290fe9e51f316f90f74a7e034d367784ab49237cd0135cdc632c322fd3be0e2624a417ecd9151a7ff64f60730a87f9445ec6ada2f865d22b696c4188f24c0df37b75510b939f6bc2fe6883e68bc8c722181ba0bdb08c9871b50c9a16b46eea8eed20ba4b8a14e0fcf1468dbbef05a93e5a9d7dcf06898635c1fd99f5de287a80c594daaab19b6279fbd75070cb52eb2555c456e39e7839853874e2f0013ac0b64742d8ca10e4b79c955de8b843ce4ed464a6a72ed508091c92e7b3eedd1e1dd12afac321618fa3d65f9167c982f43d66a53c6a1997585b346dbf9672ff37cdbc073b2dae11453304df00815476b2a13fccdb30b957a8acafe127400248591238922563e36406d37a24100b7902a028044e218453c2a399199c9d13dc40c55ba67e502273850ebdc1a2e2188b8f2d9e3cb909b8c46a2a9f4a6dd93007eafa65b7b3a881aa908cc74f0ad76bbbb58617c37012ca05a469fd44e62eecf1e4272ce860c0ae5eadf99b20d8f0234174006f3f110d7657d01645d4eff8f71471cbfe1cb2f52648727bf3c9de55153e031b4d61757db63dbf7782eeafe9018a8891362fb14759ac32bab03b349aeb5a377c5156be4c8dfbe13a684bda39cf836697c894545fe0f2491acea9fc6252f4ff1e0fe72bd2df6e67a7f635e5bcc6d1a5dd951d89960887a18eb40c785cdb1f80ed42299333ab98cdd67f316cd54346585dccd759fb722789b08807cc0fda293f7e5e1819bb0353517020b31d3d00374952bea2c421e862040a9ec892a05b266b7a0d0cc316f483b81af39715657ffe32ad8de0c13077646035236ee5363e5f900e9a7cf850a81cd9960b6df73317226f99eaa6fff15cec34acb98246639b918ab2851466a7cdfc4ad1b52c2ae95a58d3734e47ddd5b7560193f644ef9c408b7dee39b4d6aabf4de761e3252d4c7ba3843187745d55e6a5db05d42b45caed43c0c5d0b64bfa9d94a4a9d8f2f0e1a108dcfd288fd2bc1fc7bd675412138169cb09249875ba3b68cfb11180afae104fc9789571c6dfce02413886796ae21e3c488cc21b9f423a066c2eabf98e2fdeeb5776e4f5d09a515ba58cbbab3e37b09fd4f6d9244df80512e84cd7956be301cf64f1429d58577cc241f3a2c655144f81aaf95a4e108da894b38970561ae9002619fbbac91fa922ed202bfc62cb08e0de2a7f3631435f8b47c8a3c563b4db4071ce74c46da6fa696a9e282d1e825d663b93bfd56c48dce1884bb10fccea063929f746443fd830a4232e53da21a1f2d1bdfebc3a02c10a1b8ad31d04fd616590d272ac737e98eb33af60528716bee78ec0ee8699031177277d9cff32542c67caf5f44591681335ae0e178f3409a7803db83892dde5b9b7f0c750e24aef077badd678a09b850b84ec1597e4963cb5e675df1c0d6fb618496ecd76c35c798325590c2fb27a5e')
_V5_TOKEN = 'A' + base64.urlsafe_b64encode(bytes(random.getrandbits(8) for _ in range(18))).decode().rstrip('=')
_PROCESS_STARTED = int(time.time() * 1000)

def _v5_branch(query_sm3, body_md5, ts):
    iv = _get_iv(_get_iv(_get_iv(0x20230928, query_sm3), body_md5), struct.pack('<I', ts))
    return iv & 15

def _v5_hash_f13(query_sm3, body_md5, ts):
    seed = 0x9D4A97C2
    count = _u32(seed + ts)
    table = [_ror(v, count + 1) for v in _TT02]
    shift = (count + 2) & 7
    pad = bytes((((s | (s << 8)) >> shift) & 255) for s in (0xFA, 0x45, 0x61, 0xD7))
    data = query_sm3 + body_md5 + struct.pack('<I', ts) + pad + bytes.fromhex('00000000000001a0')
    di = list(struct.unpack('>%dI' % (len(data) // 4), data))
    for i in range(112):
        x, y = di[i + 1], di[i + 14]
        di.append(_u32(di[i] + di[i + 9]
                       + (_rol(x, 14) ^ _rol(x, 25) ^ (x >> 3))
                       + (_rol(y, 13) ^ _rol(y, 15) ^ (y >> 10))))
    init = [_ror(v, count) for v in
            (0x7ABA4FC8, 0x67166507, 0x6403FA00, 0x340F512F, 984304912, 3005047866, 2874125293, 2152413264)]
    state = list(init)
    for i in range(96):
        base = seed + i
        n1 = ((state[4] ^ state[0]) & state[1]) ^ state[4]
        n2 = _rol(state[1], 26) ^ _rol(state[1], 21) ^ _rol(state[1], 7)
        n4 = _u32(di[base & 127] + n1 + n2 + table[base & 63] + state[6])
        n5 = _rol(state[3], 30) ^ _rol(state[3], 19) ^ _rol(state[3], 10)
        n6 = (state[3] & state[5]) | ((state[3] | state[5]) & state[2])
        old = state[7]
        state = [state[-1]] + state[:-1]
        state[7] = _u32(n5 + n6 + n4)
        state[0] = _u32(old + n4)
    ret = struct.pack('>8I', *[_u32(state[i] + init[i]) for i in range(8)])
    folded = bytes(x ^ y for x, y in zip(ret[:16], ret[16:]))
    return folded + struct.pack('<I', _sum_md5(folded) | 0x20)

class _CarrierV5(object):
    def __init__(self, key, ts):
        word = ts & 3
        self.box = _V5_SBOX[word * 256:(word + 1) * 256]
        self.con = [[2, 0, 3, 1], [1, 3, 2, 0], [3, 2, 1, 0], [2, 3, 1, 0]][word]
        self.order = [[0, 9, 14, 15, 4, 13, 2, 7, 8, 1, 6, 3, 12, 5, 10, 11],
                      [0, 9, 14, 11, 4, 13, 2, 3, 8, 1, 6, 15, 12, 5, 10, 7],
                      [0, 9, 14, 3, 4, 13, 2, 15, 8, 1, 6, 11, 12, 5, 10, 7],
                      [0, 9, 14, 15, 4, 13, 2, 3, 8, 1, 6, 11, 12, 5, 10, 7]][word]
        init = [0xBBB5DE72, 0xD4638D5B, 0x92A5F73B, 0x89F8A1C9][word]
        initial = struct.pack('<I', init) * 4
        expanded = bytearray(bytes(x ^ y for x, y in zip(initial, key)) + b'\x00' * 32)
        rounds = 8
        for i in range(4, 12):
            at = 4 * (i - 1)
            a, b, c, d = expanded[at], expanded[at + 1], expanded[at + 2], expanded[at + 3]
            if i & 3 == 0:
                temp = ((_u32(init >> (rounds & 24))) ^ self.box[b]) & 255
                b, c, d, a = self.box[c], self.box[d], self.box[a], temp
            rounds += 2
            expanded[at + 4] = a ^ expanded[at - 12]
            expanded[at + 5] = b ^ expanded[at - 11]
            expanded[at + 6] = c ^ expanded[at - 10]
            expanded[at + 7] = d ^ expanded[at - 9]
        self.keys = [list(expanded[i * 4:i * 4 + 4]) for i in range(12)]

    def _block(self, value):
        rows = [list(value[i * 4:i * 4 + 4]) for i in range(4)]
        def add(offset):
            for i in range(4):
                for j in range(4):
                    rows[i][j] ^= self.keys[offset + i][self.con[j]]
        add(0)
        for rnd in (1, 2):
            before = [[self.box[v] for v in row] for row in rows]
            flat = [x for i in self.con for x in before[i]]
            rows = [[flat[self.order[i * 4 + j]] for j in range(4)] for i in range(4)]
            if rnd == 1:
                rows = [[rows[i][self.con[j]] for j in range(4)] for i in range(4)]
                for i in range(4):
                    t = rows[0][i] ^ rows[1][i] ^ rows[2][i] ^ rows[3][i]
                    u = rows[0][i]
                    xt = lambda x: ((x << 1) ^ (0x1B if x & 128 else 0)) & 255
                    rows[0][i] ^= t ^ xt(rows[0][i] ^ rows[1][i])
                    rows[1][i] ^= t ^ xt(rows[1][i] ^ rows[2][i])
                    rows[2][i] ^= t ^ xt(rows[2][i] ^ rows[3][i])
                    rows[3][i] ^= t ^ xt(rows[3][i] ^ u)
            add(rnd * 4)
        for i in range(4):
            for j in range(4):
                rows[i][j] ^= self.keys[4 + i][j]
        return bytes(x for r in rows for x in r)

    def encrypt(self, source, iv):
        wire = [6, 5, 3, 4, 2, 7, 1, 0]
        compact = [1, 7, 3, 6, 2, 0, 4, 5]
        plain = bytearray(32)
        for i in range(31):
            for j in range(8):
                plain[i] |= ((source[i * 8 + j] >> wire[j]) & 1) << compact[j]
        plain[31] = 1
        first = self._block(bytes(x ^ y for x, y in zip(plain[:16], iv)))
        key = first + self._block(bytes(x ^ y for x, y in zip(plain[16:], first)))
        out = bytearray(source)
        for i in range(31):
            for j in range(8):
                at = i * 8 + j
                out[at] = (out[at] & ~(1 << wire[j])) | (((key[i] >> compact[j]) & 1) << wire[j])
        return key[31:] + bytes(out)

def _v5_medusa(query_sm3, f13, ts, who):
    brand = who.get('device_brand') or 'HONOR'
    dtype = who.get('device_type') or ''
    now = int(time.time() * 1000)
    device = _proto([
        (1, 1, 'sint'), (2, 2, 'sint'), (3, '8662', 'string'), (4, who['device_id'], 'string'),
        (5, _V5_TOKEN, 'string'), (6, '!noperm!', 'string'),
        (7, -888888, 'sint'), (8, -888888, 'sint'), (9, 3, 'sint'), (10, -888888, 'sint'),
        (11, '!notset!', 'string'), (12, 'Asia/Shanghai,8', 'string'), (13, 'zh_CN', 'string'),
        (14, 4, 'sint'),
        (16, 0, 'float'), (17, 0, 'float'), (18, 0, 'float'), (19, 0, 'float'),
        (20, 0, 'float'), (21, 0, 'float'),
        (22, who.get('os_version') or '', 'string'), (23, 41, 'sint'), (24, 36, 'sint'),
        (25, _PROCESS_STARTED, 'sint'), (26, _PROCESS_STARTED, 'sint'),
        (27, _PROCESS_STARTED, 'sint'), (28, now, 'sint'), (29, -1, 'sint'),
        (30, dtype, 'string'), (31, brand, 'string'), (32, dtype, 'string'),
        (33, dtype, 'string'), (34, brand, 'string'), (35, brand, 'string'),
        (36, brand, 'string'), (38, 31, 'sint')])
    env = _proto([
        (1, random.randint(100, 120), 'sint'), (2, 247235599, 'sint'), (3, 247235596, 'sint'),
        (5, 7, 'sint'), (6, 'v04.10.03.04-bugfix', 'string'),
        (7, random.randint(10001, 12000), 'sint'), (8, who.get('channel') or '', 'string'),
        (12, device, 'message'),
        (13, _proto([(1, ts, 'sint'), (2, -2, 'sint'), (4, 200, 'sint')]), 'message'),
        (14, who.get('version_name') or '', 'string')])
    message = _proto([
        (1, _V5_MAGIC, 'bytes'), (2, 5, 'sint'), (3, random.getrandbits(32), 'sint'),
        (4, '8662', 'string'), (5, who['device_id'], 'string'), (6, '646637794', 'string'),
        (7, who.get('version_name') or '', 'string'), (8, 'v04.10.03-ml-android', 'string'),
        (9, 0x040A0300, 'sint'), (10, b'\x00' * 8, 'bytes'), (12, ts, 'sint'),
        (13, f13, 'bytes'), (14, query_sm3[:6], 'bytes'),
        (15, _proto([(1, 305, 'sint'), (2, 4, 'sint'), (3, 694367, 'sint'),
                     (5, 1621072674, 'sint')]), 'message'),
        (16, _V5_TOKEN, 'string'), (17, ts, 'sint'), (20, 'none', 'string'),
        (21, 369, 'sint'), (23, env, 'message'),
        (24, '{"cmr":16777216,"cmr2":16777216,"un_h":11,"vpn":0,"kd":0,"dyn":"","do":1,"tk":true}', 'string')])
    nonce = random.getrandbits(32)
    high = (nonce >> 16) & 255
    key_hash = _sm3(_V5_SIGN_KEY + struct.pack('<I', nonce) + _V5_SIGN_KEY)
    seed = struct.pack('<I', _u32(~(((high << 11) | (nonce >> 24)) ^ (high >> 5) ^ high)))
    transformed = (b'\x00' * 8 + _xmxor(message, key_hash))[::-1]
    transformed = bytes(b ^ seed[(~i) & 3] for i, b in enumerate(transformed))
    check = 0x18000001 | ((query_sm3[0] & 63) << 14) | ((f13[0] & 63) << 8)
    packed = b'\xca' + struct.pack('<I', random.getrandbits(32)) + struct.pack('<I', check) \
        + transformed + bytes([(nonce >> 16) & 255, (nonce >> 24) & 255])
    encrypted = _CarrierV5(hashlib.md5(_V5_SIGN_KEY[:16]).digest(), ts).encrypt(
        packed, hashlib.md5(_V5_SIGN_KEY[16:]).digest())
    prefix = bytearray(struct.pack('<I', 5) + _V5_MAGIC)
    time_bytes = struct.pack('<I', ts)
    for i in range(len(prefix)):
        prefix[i] ^= time_bytes[i & 3]
    return base64.b64encode(bytes(prefix) + bytes([nonce & 255, (nonce >> 8) & 255, 0, 1])
                            + encrypted).decode()

def _v5_helios(ts):
    nonce = struct.pack('<I', random.getrandbits(32))
    ascii_hex = hashlib.md5(nonce + b'8662').hexdigest().encode()
    words = list(struct.unpack('<4Q', ascii_hex))
    table = [words[0]]
    b0, b8 = words[0], words[1]
    rest = words[2:]
    for i in range(34):
        value = ((_ror64(b8, 8) + b0) & 0xFFFFFFFFFFFFFFFF) ^ i
        rest.append(value)
        value ^= _ror64(b0, 61)
        table.append(value)
        b0 = value
        b8 = rest.pop(0)
    text = ('%d-646637794-8662' % ts).encode()
    pad_len = 16 - len(text) % 16
    data = text + bytes([pad_len]) * pad_len
    out = []
    for at in range(0, len(data), 16):
        a, b = struct.unpack('<2Q', data[at:at + 16])
        for i in range(34):
            b = table[i] ^ ((a + _ror64(b, 8)) & 0xFFFFFFFFFFFFFFFF)
            a = b ^ _ror64(a, 61)
        out.append(struct.pack('<2Q', a, b))
    return base64.b64encode(nonce + b''.join(out)).decode()

def _sign_v5(base, pairs, body):
    """返回 (url, headers); body 为 gzip 字节或 None。branch 必须为 12, 靠 _rticket 微调。"""
    now = int(time.time() * 1000)
    ts = now // 1000
    body_md5 = hashlib.md5(body).digest() if body else hashlib.md5(b'').digest()
    who = dict(pairs)
    for offset in range(1024):
        query = _encode_query(pairs + [('_rticket', str(now + offset))])
        query_sm3 = _sm3(query)
        if _v5_branch(query_sm3, body_md5, ts) != 12:
            continue
        f13 = _v5_hash_f13(query_sm3, body_md5, ts)
        headers = {'x-khronos': str(ts), 'x-helios': _v5_helios(ts),
                   'x-medusa': _v5_medusa(query_sm3, f13, ts, who)}
        if body:
            headers['x-ss-stub'] = body_md5.hex().upper()
        return base + '?' + query, headers
    return None, None


# ---------- HTTP / 设备身份 ----------
_session = None
def _sess():
    global _session
    if _session is None and _rq is not None:
        _session = _rq.Session()
    return _session

def _http(method, url, headers=None, data=None, timeout=15):
    try:
        if _rq is not None:
            r = _sess().request(method, url, headers=headers or {}, data=data, timeout=timeout)
            r.encoding = 'utf-8'
            return r.status_code, r.text, dict(r.headers)
        import urllib.request
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode('utf-8', 'ignore'), dict(resp.headers)
    except Exception:
        return 0, '', {}

def _http_bytes(url, headers=None, timeout=20):
    try:
        if _rq is not None:
            r = _sess().get(url, headers=headers or {}, timeout=timeout)
            return r.status_code, r.content, dict(r.headers)
        import urllib.request
        req = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except Exception:
        return 0, b'', {}

_IDENTITY = None
def _identity():
    """浏览态匿名身份: 随机 iid/device_id 即可 (目录接口实测可通), 进程内固定。"""
    global _IDENTITY
    if _IDENTITY is None:
        _IDENTITY = {'iid': str(random.randint(10 ** 15, 9 * 10 ** 15)),
                     'device_id': str(random.randint(10 ** 15, 9 * 10 ** 15)),
                     'cdid': str(uuid.uuid4())}
    return _IDENTITY

def _device_pairs(version_code, version_name, identity=None, extra=None):
    ident = identity or _identity()
    pairs = [('iid', ident['iid']), ('device_id', ident['device_id']), ('ac', 'wifi'),
             ('channel', 'update_64'), ('aid', '8662'), ('app_name', 'novelread'),
             ('version_code', version_code), ('version_name', version_name),
             ('device_platform', 'android'), ('os', 'android'), ('ssmix', 'a'),
             ('device_type', '25053RT47C'), ('device_brand', 'Redmi'), ('language', 'zh'),
             ('os_api', '36'), ('os_version', '16'), ('manifest_version_code', version_code),
             ('resolution', '1280*2772'), ('dpi', '520'), ('update_version_code', version_code),
             ('host_abi', 'arm64-v8a'), ('dragon_device_type', 'phone'), ('pv_player', version_code),
             ('compliance_status', '0'), ('need_personal_recommend', '1'), ('player_so_load', '1'),
             ('is_android_pad_screen', '0')]
    if extra:
        pairs += list(extra)
    return pairs

def _signed_get(url, pairs, version_name='7.2.2.32', ua=_APP_UA, timeout=15):
    ts = int(time.time())
    ticket = int(time.time() * 1000)
    query = _encode_query(pairs + [('ts', str(ts)), ('_rticket', str(ticket))])
    headers = _sign_headers(query, None, ts, ticket, dict(pairs).get('device_id', ''), version_name, ua)
    status, text, _ = _http('GET', url + '?' + query, headers=headers, timeout=timeout)
    if status != 200 or not text.strip():
        return None
    try:
        return json.loads(text)
    except Exception:
        return None

def _signed_post(url, pairs, body_text, version_name, ua, timeout=15, branch0=False):
    body = body_text.encode()
    ts = int(time.time())
    ticket = int(time.time() * 1000)
    query = ''
    for n in range(128):
        query = _encode_query(pairs + [('ts', str(ts)), ('_rticket', str(ticket + n))])
        if not branch0 or _branch_of(query, body, ts) == 0:
            ticket += n
            break
    headers = _sign_headers(query, body, ts, ticket, dict(pairs).get('device_id', ''), version_name, ua)
    headers['Content-Type'] = 'application/json; charset=UTF-8'
    headers['x-ss-stub'] = hashlib.md5(body).hexdigest().upper()
    status, text, _ = _http('POST', url + '?' + query, headers=headers, data=body, timeout=timeout)
    if status != 200 or not text.strip():
        return None
    try:
        return json.loads(text)
    except Exception:
        return None

# ---------- 官网 SSR ----------
_cache = {}
def _cached(key, ttl, fn):
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    value = fn()
    if value:
        _cache[key] = (now, value)
    return value

def _router_data(html):
    if not html:
        return None
    start = html.find('_ROUTER_DATA')
    if start < 0:
        return None
    first = html.find('{', start)
    if first < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(first, len(html)):
        ch = html[i]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in '{[':
            depth += 1
        elif ch in '}]':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[first:i + 1])
                except Exception:
                    return None
    return None

def _web_page(path, timeout=8):
    for _attempt in range(2):
        status, text, _ = _http('GET', HOST + path, headers={
            'User-Agent': _WEB_UA, 'Accept-Language': 'zh-CN,zh;q=0.9', 'Referer': HOST + '/'}, timeout=timeout)
        if status == 200 and text:
            return text
    return ''

def _card(item):
    if not isinstance(item, dict):
        return None
    src = item.get('video_data') if isinstance(item.get('video_data'), dict) else item
    sid = _s(src.get('series_id') or src.get('seriesId') or src.get('id'))
    name = _s(src.get('series_name') or src.get('series_title') or src.get('title') or item.get('name'))
    if not sid or not name:
        return None
    try:
        count = int(src.get('episode_cnt') or src.get('episodeCount') or 0)
    except Exception:
        count = 0
    remarks = _s(src.get('episode_right_text')) or ('全%d集' % count if count else '')
    tags = src.get('tags') or src.get('category_list') or []
    tag_names = [_s(t.get('name') if isinstance(t, dict) else t) for t in tags] if isinstance(tags, list) else []
    return {'vod_id': sid, 'vod_name': name,
            'vod_pic': _clean_url(src.get('series_cover') or src.get('cover') or src.get('seriesCover')),
            'vod_remarks': remarks, 'type_name': '/'.join([t for t in tag_names if t][:5]),
            'vod_content': _s(src.get('series_intro') or src.get('description') or src.get('intro'))}

def _cards(items):
    out, seen = [], set()
    for item in items or []:
        card = _card(item)
        if card and card['vod_id'] not in seen:
            seen.add(card['vod_id'])
            out.append(card)
    return out

def _find_rank_list(value, depth=0):
    if depth > 6 or not isinstance(value, (dict, list)):
        return None
    if isinstance(value, list):
        for item in value:
            found = _find_rank_list(item, depth + 1)
            if found:
                return found
        return None
    if isinstance(value.get('rankList'), list):
        return value
    for item in value.values():
        found = _find_rank_list(item, depth + 1)
        if found:
            return found
    return None

def _find_named_list(value, key, depth=0):
    if depth > 6 or not isinstance(value, (dict, list)):
        return None
    if isinstance(value, list):
        for item in value:
            found = _find_named_list(item, key, depth + 1)
            if found:
                return found
        return None
    if isinstance(value.get(key), list) and value[key]:
        return value[key]
    for item in value.values():
        found = _find_named_list(item, key, depth + 1)
        if found:
            return found
    return None

def _home_items():
    def load():
        data = _router_data(_web_page('/'))
        page = ((data or {}).get('loaderData') or {}).get('page') or {}
        items = []
        for section in page.get('homeSections') or []:
            items += section.get('video_list') or []
        items += page.get('bannerList') or []
        return _cards(items)
    return _cached('home', 180, load) or []

def _category_items(route, pg):
    def load():
        path = route + (('?page=%d' % pg) if pg > 1 else '')
        html = _web_page(path)
        loader = ((_router_data(html) or {}).get('loaderData') or {})
        items = _find_named_list(loader, 'recommendList')
        if items:
            return _cards(items)
        rank = _find_rank_list(loader)
        if rank:
            return _cards(rank.get('rankList'))
        out, seen = [], set()
        for sid, name in re.findall(r'/detail\?series_id=(\d+)[^>]*aria-label="(?:查看)?([^"]+?)(?:短剧)?"', html):
            if sid not in seen:
                seen.add(sid)
                out.append({'vod_id': sid, 'vod_name': name, 'vod_pic': '', 'vod_remarks': ''})
        return out
    return _cached('cat:%s:%d' % (route, pg), 180, load) or []

CLASSES = [('/category/real-drama', '真人剧'), ('/rank/hot-drama', '热播榜'),
           ('/rank/hot-real-drama', '真人热播'), ('/rank/hot-comic-drama', '漫剧热播'),
           ('/rank/hot-ai-drama', 'AI剧热播')]

def _page(items, pg, pagecount=1):
    return {'list': items, 'page': int(pg), 'pagecount': pagecount,
            'limit': len(items), 'total': len(items)}

# ---------- 搜索 ----------
def _web_search(keyword, pg):
    """官网 JSON 搜索: 只校验 UA, 参数名必须是 query; 部分 IP 会被 bdms 回 444。"""
    word = keyword[:30]
    path = '/api/search/result?query=' + quote(word)
    if pg > 1:
        path += '&page=%d' % pg
    status, text, _ = _http('GET', HOST + path, headers={
        'User-Agent': _WEB_UA, 'Accept': 'application/json, text/plain, */*',
        'Referer': HOST + '/search/' + quote(word)}, timeout=6)
    if status != 200:
        return None
    try:
        body = json.loads(text)
    except Exception:
        return None
    if not isinstance(body.get('searchList'), list):
        return None
    return {'list': _cards(body['searchList']),
            'pagecount': int(body.get('totalPages') or pg) if body.get('hasMore') else pg,
            'total': int(body.get('totalCount') or 0)}

def _app_search(keyword, pg):
    """App 签名搜索 (tab_type=11 短剧); 未注册身份在部分网络回空, 失败返回 None。"""
    ident = None
    try:
        ident = _playback_identity()
    except Exception:
        ident = None
    pairs = _device_pairs('72232', '7.2.2.32', identity=ident, extra=[
        ('query', keyword), ('count', '20'), ('offset', str(max(0, (pg - 1) * 20))),
        ('tab_type', '11'), ('bookshelf_search_plan', '4'), ('use_correct', 'true'),
        ('user_is_login', '0')])
    data = _signed_get('https://api5-normal-sinfonlinea.fqnovel.com/reading/bookapi/search/tab/v',
                       pairs, timeout=12)
    if not data or int(data.get('code') or 0) != 0:
        return None
    tabs = data.get('search_tabs') or (data.get('data') or {}).get('search_tabs') or []
    tab = next((t for t in tabs if int(t.get('tab_type') or 0) == 11), {})
    out, seen = [], set()
    for cell in tab.get('data') or []:
        cells = [cell]
        if isinstance(cell.get('lynx_data'), str):
            try:
                cells += json.loads(cell['lynx_data']).get('cell_data') or []
            except Exception:
                pass
        for item in cells:
            videos = item.get('video_data') if isinstance(item, dict) else None
            video = next((v for v in videos if isinstance(v, dict)), None) if isinstance(videos, list) else None
            if not video:
                continue
            title = ((item.get('search_high_light') or {}).get('title') or {}).get('text') \
                or video.get('title') or item.get('cell_name')
            sid = _s(video.get('series_id') or item.get('book_id') or item.get('search_result_id'))
            if not sid or not title or sid in seen:
                continue
            seen.add(sid)
            out.append({'vod_id': sid, 'vod_name': _s(title),
                        'vod_pic': _clean_url(video.get('cover') or video.get('cover_url')),
                        'vod_remarks': ('全%s集' % video['episode_cnt']) if video.get('episode_cnt') else _s(video.get('rec_text')),
                        'vod_content': _s(video.get('video_desc'))})
    if not out:
        return None
    return {'list': out, 'pagecount': pg + 1 if tab.get('has_more') else pg, 'total': len(out)}

def _scan_search(keyword):
    out, seen = [], set()
    for route, _name in CLASSES:
        for item in _category_items(route, 1):
            if keyword in item['vod_name'] and item['vod_id'] not in seen:
                seen.add(item['vod_id'])
                out.append(item)
    for item in _home_items():
        if keyword in item['vod_name'] and item['vod_id'] not in seen:
            seen.add(item['vod_id'])
            out.append(item)
    return out

# ---------- 详情 / 分集 ----------
def _series_detail(series_id):
    def load():
        data = _router_data(_web_page('/detail?series_id=' + quote(str(series_id))))
        loader = ((data or {}).get('loaderData') or {})
        for page in loader.values():
            if isinstance(page, dict) and isinstance(page.get('seriesDetail'), dict):
                return page['seriesDetail']
        return None
    return _cached('detail:' + str(series_id), 300, load)

def _directory(series_id):
    """全集数字 vid: 签名 GET directory/all_items (随机浏览身份实测可通)。"""
    def load():
        for host in ('api5-normal-sinfonlinea.fqnovel.com', 'api5-normal-sinfonlineb.fqnovel.com'):
            pairs = _device_pairs('72232', '7.2.2.32', extra=[
                ('book_id', str(series_id)), ('need_version', 'true')])
            data = _signed_get('https://' + host + '/reading/bookapi/directory/all_items/v/',
                               pairs, timeout=12)
            if not data or int(data.get('code') or 0) != 0:
                continue
            rows = ((data.get('data') or {}).get('item_data_list')) or []
            ids, seen = [], set()
            for row in rows:
                vid = _s(row.get('item_id') or row.get('vid') or row.get('video_id')) if isinstance(row, dict) else ''
                if re.fullmatch(r'[1-9]\d{9,29}', vid) and vid not in seen:
                    seen.add(vid)
                    ids.append(vid)
            if ids:
                return ids
        return None
    return _cached('dir:' + str(series_id), 600, load)


# ---------- App 取流 ----------
_BIZ = {'detail_page_version': 0, 'device_level': 3, 'disable_digg_stat': False,
        'need_all_video_definition': True, 'need_mp4_align': False, 'use_os_player': False,
        'use_server_dns': False, 'video_platform': 1024}
_play_identity = {'value': None, 'time': 0}

def _register_device():
    """匿名设备注册 (tt_data=a): gzip 报文 AES-128-CBC 加密, 换 device_id/iid。"""
    if _AES is None:
        return None
    now = int(time.time() * 1000)
    cdid = str(uuid.uuid4())
    header = {
        'display_name': '红果免费短剧', 'update_version_code': 73932, 'manifest_version_code': 73932,
        'app_version_minor': '7.3.9.32', 'aid': 8662, 'channel': 'update_64',
        'package': 'com.phoenix.read', 'app_version': '7.3.9.32', 'version_code': 73932,
        'sdk_version': '3.7.0-rc.34-fanqie-xiaoshuo', 'sdk_target_version': 29, 'git_hash': '3a88f4e',
        'os': 'Android', 'os_version': '16', 'os_api': 36, 'device_model': '25053RT47C',
        'device_brand': 'Redmi', 'device_manufacturer': 'Redmi', 'cpu_abi': 'arm64-v8a',
        'release_build': 'b5e187f', 'density_dpi': 520, 'display_density': 'mdpi',
        'resolution': '1280x2772', 'language': 'zh', 'timezone': 8, 'access': 'wifi',
        'not_request_sender': 0, 'carrier': 'CHINA MOBILE', 'mcc_mnc': '46000',
        'rom': 'eng.root.20231116.160340', 'rom_version': 'W528JS release-keys', 'cdid': cdid,
        'sig_hash': '56a962410c494bbaf0b58dba20cae56f',
        'openudid': ''.join(random.choice('0123456789abcdef') for _ in range(16)),
        'clientudid': str(uuid.uuid4()), 'ipv6_list': [], 'region': 'CN',
        'tz_name': 'Asia/Shanghai', 'tz_offset': 28800, 'sim_region': 'cn',
        'sim_serial_number': [], 'oaid_may_support': False, 'req_id': str(uuid.uuid4()),
        'device_platform': 'android',
        'custom': {'account_region_src': 'fallback', 'account_region': 'cn', 'host_bit': 64,
                   'dragon_device_type': 'phone'},
        'pre_installed_channel': '', 'apk_first_install_time': now, 'is_system_app': 0,
        'sdk_flavor': 'china', 'guest_mode': 0,
    }
    compressed = gzip.compress(json.dumps(
        {'magic_tag': 'ss_app_log', 'header': header, '_gen_time': now},
        ensure_ascii=False).encode())
    rnd = bytes(random.getrandbits(8) for _ in range(32))
    derived = hashlib.sha512(hashlib.sha512(rnd).digest() + _SALT).digest()
    plain = hashlib.sha512(compressed).digest() + compressed
    plain += bytes([16 - len(plain) % 16]) * (16 - len(plain) % 16)
    cipher = _AES.new(derived[:16], _AES.MODE_CBC, derived[16:32]).encrypt(plain)
    body = bytes.fromhex('746305100000') + rnd + cipher
    status, text, _ = _http('POST', _REGISTER_API, headers={
        'User-Agent': _APP_UA, 'Accept': 'application/json',
        'Content-Type': 'application/octet-stream;tt-data=a', 'log-encode-type': 'gzip',
        'x-ss-dp': '8662', 'x-ss-req-ticket': str(now), 'x-vc-bdturing-sdk-version': '4.0.3.cn',
        'lc': '101', 'sdk-version': '2', 'passport-sdk-version': '5051452',
        'x-neptune': '-8|50:51:59:30:40:47:49:39',
        'x-ss-stub': hashlib.md5(body).hexdigest().upper()}, data=body, timeout=12)
    if status != 200:
        return None
    try:
        data = json.loads(text)
    except Exception:
        return None
    device_id = _s(data.get('device_id_str') or data.get('device_id'))
    iid = _s(data.get('install_id_str') or data.get('install_id'))
    if not device_id or not iid:
        return None
    return {'device_id': device_id, 'iid': iid, 'cdid': cdid}

def _playback_identity(fresh=False):
    if not fresh and _play_identity['value'] and time.time() - _play_identity['time'] < 6 * 3600:
        return _play_identity['value']
    ident = _register_device()
    if ident:
        _play_identity['value'] = ident
        _play_identity['time'] = time.time()
    return ident

def _model_from(data, vid):
    if not isinstance(data, dict):
        return None
    root = data.get('data') if isinstance(data.get('data'), dict) else data
    rows = root.get('1004') or root.get('video_model_data') or root
    if not isinstance(rows, dict):
        return None
    entry = rows.get(str(vid))
    if not isinstance(entry, dict):
        entry = next((v for v in rows.values() if isinstance(v, dict)), None)
    if not isinstance(entry, dict):
        return None
    model = entry.get('video_model') or entry
    if isinstance(model, str):
        try:
            model = json.loads(model)
        except Exception:
            return None
    return model if isinstance(model, dict) and (model.get('video_list') or model.get('fallback_api')) else None

def _preload_model(vid):
    """App 启动预热接口: 无签名 POST, 部分网络会挂起, 短超时。"""
    ident = _identity()
    pairs = [('iid', ident['iid']), ('device_id', ident['device_id']), ('ac', 'wifi'),
             ('channel', 'oppo_8662_64'), ('aid', '8662'), ('app_name', 'novelread'),
             ('version_code', '71532'), ('version_name', '7.1.5.32'), ('device_platform', 'android'),
             ('os', 'android'), ('ssmix', 'a'), ('device_type', 'SM-N9860'), ('device_brand', 'Samsung'),
             ('language', 'zh'), ('os_api', '28'), ('os_version', '9'),
             ('manifest_version_code', '71532'), ('resolution', '900*1600'), ('dpi', '320'),
             ('update_version_code', '71532'), ('host_abi', 'arm64-v8a'),
             ('dragon_device_type', 'pad'), ('pv_player', '71532'), ('compliance_status', '0'),
             ('need_personal_recommend', '1'), ('player_so_load', '1'), ('is_android_pad_screen', '0')]
    body = json.dumps({'biz_param': _BIZ, 'dr_scene': 'preload',
                       'mixed_video_id_map': {'1004': [str(vid)]}})
    status, text, _ = _http('POST',
        'https://api5-normal-sinfonlineb.fqnovel.com/novel/player/multi_video_model/preload/v1?'
        + _encode_query(pairs),
        headers={'User-Agent': _PLAY_UA, 'Referer': 'https://novelquickapp.com/',
                 'Content-Type': 'application/json', 'Accept': 'application/json'},
        data=body.encode(), timeout=6)
    if status == 200 and text.strip():
        try:
            return _model_from(json.loads(text), vid)
        except Exception:
            return None
    return None

def _tab_model(vid, ident):
    """video_tab 签名 GET 取流: 需注册身份 + 签名 branch=0。"""
    pairs = _device_pairs('71332', '7.1.3.32', identity=ident, extra=[
        ('video_id', str(vid)), ('video_id_type', '0'), ('device_level', '1'),
        ('need_all_video_definition', '1'), ('need_mp4_align', '0'), ('use_os_player', '0'),
        ('video_platform', '1024'), ('source', '0'), ('from_video_id', '')])
    ts = int(time.time())
    ticket = int(time.time() * 1000)
    query = ''
    for n in range(128):
        query = _encode_query(pairs + [('ts', str(ts)), ('_rticket', str(ticket + n))])
        if _branch_of(query, None, ts) == 0:
            ticket += n
            break
    headers = _sign_headers(query, None, ts, ticket, ident['device_id'], '7.1.3.32', _VIDEO_UA)
    for host in ('api5-normal-sinfonlineb.fqnovel.com', 'api5-normal-hl.fqnovel.com'):
        status, text, _ = _http('GET',
            'https://%s/reading/bookapi/video_tab/multi_video_model/v1/?%s' % (host, query),
            headers=headers, timeout=10)
        if status == 200 and text.strip():
            try:
                model = _model_from(json.loads(text), vid)
            except Exception:
                model = None
            if model:
                return model
    return None

def _multi_model(vid, ident):
    pairs = _device_pairs('71332', '7.1.3.32', identity=ident,
                          extra=[('cdid', ident.get('cdid') or str(uuid.uuid4()))])
    body = json.dumps({'biz_param': _BIZ, 'mixed_video_id_map': {'1004': [str(vid)]}})
    data = _signed_post('https://api5-normal-sinfonlineb.fqnovel.com/novel/player/multi_video_model/v1/',
                        pairs, body, '7.1.3.32', _PLAY_UA, timeout=12, branch0=True)
    return _model_from(data, vid) if data else None

def _fetch_model(vid):
    def load():
        for attempt in range(2):
            ident = _playback_identity(fresh=(attempt > 0))
            if not ident:
                break
            model = _current_tab_model(vid, ident)
            if model:
                return model
            if attempt == 0:
                model = _preload_model(vid)
                if model:
                    return model
            model = _current_model(vid, ident) or _player_v5_model(vid, ident) \
                or _tab_model(vid, ident) or _multi_model(vid, ident)
            if model:
                return model
        return _preload_model(vid)
    return _cached('model:' + str(vid), 240, load)

def _derive_key(spade_a):
    raw = base64.b64decode(_s(spade_a).replace('-', '+').replace('_', '/'))
    if len(raw) < 3:
        raise ValueError('spade_a too short')
    v8 = min(len(raw) - (raw[0] ^ raw[1] ^ raw[2]) + 47, len(raw) - 1)
    if v8 < 33:
        raise ValueError('spade_a invalid')
    work = bytearray(raw[1:1 + v8])
    a, b = 85, 246
    for i in range(v8):
        old = work[i]
        prev = a if i & 1 else b
        if i & 1:
            a = old
        else:
            b = old
        work[i] = (-21 - bin(i).count('1') + (prev ^ old)) & 255
    return bytes.fromhex(work[1:33].decode('ascii'))

def _decrypt_spade_url(value, seed):
    raw = base64.b64decode(_s(value))
    if len(raw) < 5 or raw[0] != 0xA8 or raw[2] != 0x01 or raw[3] != 0x00 or _AES is None:
        return ''
    cipher_len = (len(raw) - 4) // 16 * 16
    if not cipher_len:
        return ''
    h1 = hashlib.sha512(seed).digest()
    h2 = hashlib.sha512(h1 + _SALT).digest()
    plain = _AES.new(h2[:16], _AES.MODE_CBC, h2[16:32]).decrypt(raw[4:4 + cipher_len])
    if plain and 1 <= plain[-1] <= 16:
        plain = plain[:-plain[-1]]
    return plain.rstrip(b'\x00').decode('utf-8', 'ignore')

def _stream_rows(model):
    info = model
    rows = []
    for _round in range(3):
        video_list = info.get('video_list') if isinstance(info, dict) else None
        items = video_list if isinstance(video_list, list) else \
            list(video_list.values()) if isinstance(video_list, dict) else []
        for item in items:
            if not isinstance(item, dict) or not (item.get('main_url') or item.get('backup_url')):
                continue
            meta = item.get('video_meta') or {}
            codec = _s(item.get('codec_type') or meta.get('codec_type')).lower()
            if codec in ('h264', 'avc', 'avc1'):
                rank, codec_name = 0, 'h264'
            elif codec in ('hevc', 'h265', 'hvc1', 'hev1', 'bytevc1'):
                rank, codec_name = 1, 'hevc'
            else:
                continue
            width = int(item.get('vwidth') or item.get('width') or meta.get('vwidth') or 0)
            height = int(item.get('vheight') or item.get('height') or meta.get('vheight') or 0)
            pixels = min(width, height) if width and height else 0
            rows.append({'rank': rank, 'codec': codec_name, 'pixels': pixels, 'item': item,
                         'seed': info.get('key_seed') or model.get('key_seed')})
        if rows:
            break
        fallback = info.get('fallback_api') if isinstance(info, dict) else None
        if isinstance(fallback, str):
            try:
                fallback = json.loads(fallback).get('fallback_api') or fallback
            except Exception:
                pass
        if isinstance(fallback, list):
            fallback = fallback[0] if fallback else ''
        if not fallback:
            break
        url = _s(fallback)
        if _round == 1:
            url += ('&' if '?' in url else '?') + 'codec_type=3'
        status, text, _ = _http('GET', url, headers={'User-Agent': _VIDEO_UA}, timeout=12)
        if status != 200:
            break
        try:
            info = (json.loads(text).get('video_info') or {}).get('data') or {}
        except Exception:
            break
    rows.sort(key=lambda r: (r['rank'], -r['pixels']))
    return rows

def _resolve_stream(vid):
    """返回 {url, key(bytes|None), codec, ua} 或 None。"""
    def load():
        model = _fetch_model(vid)
        if not model:
            return None
        rows = _stream_rows(model)
        if not rows:
            return None
        row = rows[0]
        item = row['item']
        url = _clean_url(item.get('main_url') or item.get('backup_url'))
        seed = row.get('seed')
        if seed and url and not url.startswith('http'):
            try:
                url = _decrypt_spade_url(url, base64.b64decode(seed)) or url
            except Exception:
                pass
        spade = item.get('spade_a') or (item.get('encrypt_info') or {}).get('spade_a')
        key = None
        if spade:
            try:
                key = _derive_key(spade)
            except Exception:
                key = None
        if not url.startswith('http'):
            return None
        return {'url': url, 'key': key, 'codec': row['codec'], 'ua': _PLAY_UA}
    return _cached('stream:' + str(vid), 240, load)

_CURRENT_DEVICE = [('aid', '8662'), ('app_name', 'novelread'), ('version_code', '74732'),
                   ('version_name', '7.4.7.32'), ('update_version_code', '74732'),
                   ('manifest_version_code', '74732'), ('os', 'android'), ('ssmix', 'a'),
                   ('channel', 'update_64'), ('device_platform', 'android'),
                   ('device_type', '25053RT47C'), ('device_brand', 'Redmi'),
                   ('os_version', '16'), ('os_api', '36'), ('ac', 'wifi'),
                   ('language', 'zh'), ('host_abi', 'arm64-v8a')]

def _current_pairs(ident, extra=None):
    pairs = list(_CURRENT_DEVICE) + [('iid', ident['iid']),
                                     ('cdid', ident.get('cdid') or str(uuid.uuid4())),
                                     ('device_id', ident['device_id'])]
    if extra:
        pairs += list(extra)
    return pairs

def _current_tab_model(vid, ident):
    """currentApp video_tab 签名 GET (V5, 7.4.7.32): 全档清晰度。"""
    pairs = _current_pairs(ident, extra=[
        ('video_id', str(vid)), ('video_id_type', '0'), ('device_level', '1'),
        ('need_all_video_definition', '1'), ('need_mp4_align', '0'), ('use_os_player', '0'),
        ('video_platform', '1024'), ('source', '0'), ('from_video_id', '')])
    for host in ('api5-normal-sinfonlineb.fqnovel.com', 'api5-normal-hl.fqnovel.com',
                 'api5-normal-lf.fqnovel.com'):
        url, headers = _sign_v5('https://%s/reading/bookapi/video_tab/multi_video_model/v1/' % host,
                                pairs, None)
        if not url:
            return None
        headers.update({'User-Agent': 'com.phoenix.read/73932 (Linux; U; Android 16; zh_CN; '
                                      '25053RT47C; Build/BP2A.250605.031.A3; '
                                      'Cronet/TTNetVersion:04657795 2026-01-23 QuicVersion:c67e9834 2025-09-08)',
                        'Accept': 'application/json; charset=utf-8',
                        'Accept-Language': 'zh-CN,zh;q=0.9'})
        status, text, _ = _http('GET', url, headers=headers, timeout=12)
        if status == 200 and text.strip():
            try:
                model = _model_from(json.loads(text), vid)
            except Exception:
                model = None
            if model:
                return model
            return None  # 空/异常正文多为 IP 风控, 换主机无意义
        if status in (403, 429):
            return None
    return None

def _current_model(vid, ident):
    """currentApp 单集 video_model 签名 POST (V5, gzip 正文): 通常 720P。"""
    payload = json.dumps({'video_id': str(vid), 'video_id_type': 0, 'device_level': 4,
                          'need_all_video_definition': True, 'need_mp4_align': False,
                          'use_os_player': False, 'video_platform': 1024, 'source': 4,
                          'from_video_id': ''})
    body = gzip.compress(payload.encode())
    pairs = _current_pairs(ident)
    for host in ('reading.snssdk.com', 'api5-normal-sinfonlineb.fqnovel.com',
                 'api5-normal-hl.fqnovel.com', 'api5-normal-lf.fqnovel.com'):
        url, headers = _sign_v5('https://%s/novel/player/video_model/v1/' % host, pairs, body)
        if not url:
            return None
        headers.update({'User-Agent': 'okhttp/4.12.0', 'Accept': 'application/json',
                        'Content-Type': 'application/json; charset=utf-8',
                        'Content-Encoding': 'gzip'})
        status, text, _ = _http('POST', url, headers=headers, data=body, timeout=12)
        if status == 200 and text.strip():
            try:
                data = json.loads(text)
            except Exception:
                return None
            model = _model_from(data, vid)
            if not model and isinstance(data.get('data'), dict):
                inner = data['data'].get('video_model')
                if isinstance(inner, str):
                    try:
                        inner = json.loads(inner)
                    except Exception:
                        inner = None
                if isinstance(inner, dict) and inner.get('video_list'):
                    model = inner
            return model
        if status in (403, 429):
            return None
    return None

def _player_v5_model(vid, ident):
    """multi_video_model/player/v1 签名 POST (V5, 7.4.3.32 设备档)。"""
    device = [('aid', '8662'), ('app_name', 'novelread'), ('version_code', '74332'),
              ('version_name', '7.4.3.32'), ('channel', 'vivo_8662_64'),
              ('device_platform', 'android'), ('device_type', 'PGT-AN10'),
              ('device_brand', 'HONOR'), ('os_version', '12'), ('update_version_code', '74332'),
              ('iid', ident['iid']), ('cdid', ident.get('cdid') or str(uuid.uuid4())),
              ('device_id', ident['device_id'])]
    payload = json.dumps({'biz_param': dict(_BIZ, disable_video_relate_book=False),
                          'mixed_video_id_map': {'1004': [str(vid)]}, 'dr_scene': 'player'})
    body = gzip.compress(payload.encode())
    url, headers = _sign_v5(
        'https://api5-normal-sinfonlineb.fqnovel.com/novel/player/multi_video_model/player/v1',
        device, body)
    if not url:
        return None
    headers.update({'User-Agent': 'com.phoenix.read/73932 (Linux; U; Android 12; zh_CN_#Hans; '
                                  'PGT-AN10; Build/V417IR;tt-ok/3.12.13.20)',
                    'Accept': 'application/json; charset=utf-8',
                    'Content-Type': 'application/json; charset=utf-8',
                    'Content-Encoding': 'gzip'})
    status, text, _ = _http('POST', url, headers=headers, data=body, timeout=12)
    if status == 200 and text.strip():
        try:
            return _model_from(json.loads(text), vid)
        except Exception:
            return None
    return None


# ---------- CENC 解密 / 本地 Range 代理 ----------
def _read_box(data, offset):
    if offset < 0 or offset + 8 > len(data):
        return None
    size = struct.unpack('>I', data[offset:offset + 4])[0]
    typ = data[offset + 4:offset + 8].decode('ascii', 'ignore')
    header = 8
    if size == 1:
        if offset + 16 > len(data):
            return None
        size = struct.unpack('>Q', data[offset + 8:offset + 16])[0]
        header = 16
    elif size == 0:
        size = len(data) - offset
    if size < header or offset + size > len(data):
        return None
    return {'offset': offset, 'size': size, 'type': typ, 'body': offset + header}

def _find_box(data, typ, start=0):
    offset = max(0, start)
    while offset + 8 <= len(data):
        box = _read_box(data, offset)
        if box and box['type'] == typ:
            return box
        offset += 1
    return None

def _box_body(data, typ, start=0):
    box = _find_box(data, typ, start)
    return data[box['body']:box['offset'] + box['size']] if box else None

def _parse_track(moov, track):
    stbl = _find_box(moov, 'stbl', track['body'])
    if not stbl:
        return None
    stsz = _box_body(moov, 'stsz', stbl['body'])
    stsc = _box_body(moov, 'stsc', stbl['body'])
    chunk_box = _find_box(moov, 'stco', stbl['body']) or _find_box(moov, 'co64', stbl['body'])
    saiz = _box_body(moov, 'saiz', stbl['body'])
    saio = _box_body(moov, 'saio', stbl['body'])
    if not all([stsz, stsc, chunk_box, saiz, saio]) or len(stsz) < 12 or len(saiz) < 9 or len(saio) < 8:
        return None
    default_size, sample_count = struct.unpack('>2I', stsz[4:12])
    if default_size:
        sizes = [default_size] * sample_count
    else:
        sizes = [struct.unpack('>I', stsz[12 + i * 4:16 + i * 4])[0]
                 for i in range(sample_count) if 16 + i * 4 <= len(stsz)]
    if len(sizes) != sample_count:
        return None
    chunk_count = struct.unpack('>I', moov[chunk_box['body'] + 4:chunk_box['body'] + 8])[0]
    width = 8 if chunk_box['type'] == 'co64' else 4
    offsets = []
    for i in range(chunk_count):
        at = chunk_box['body'] + 8 + i * width
        if at + width > chunk_box['offset'] + chunk_box['size']:
            return None
        offsets.append(struct.unpack('>Q' if width == 8 else '>I', moov[at:at + width])[0])
    entries = []
    for i in range(struct.unpack('>I', stsc[4:8])[0]):
        at = 8 + i * 12
        if at + 8 > len(stsc):
            return None
        entries.append(struct.unpack('>2I', stsc[at:at + 8]))
    per_chunk = []
    for idx in range(len(offsets)):
        selected = 0
        for first, count in entries:
            if first <= idx + 1:
                selected = count
        per_chunk.append(selected)
    aux_default = saiz[4]
    aux_count = struct.unpack('>I', saiz[5:9])[0]
    aux_sizes = [aux_default] * aux_count if aux_default else list(saiz[9:9 + aux_count])
    if len(aux_sizes) != aux_count:
        return None
    offset_size = 8 if saio[0] == 1 else 4
    if struct.unpack('>I', saio[4:8])[0] < 1 or 8 + offset_size > len(saio):
        return None
    aux_offset = struct.unpack('>Q' if offset_size == 8 else '>I', saio[8:8 + offset_size])[0]
    return {'sizes': sizes, 'offsets': offsets, 'per_chunk': per_chunk,
            'aux_offset': aux_offset, 'aux_sizes': aux_sizes, 'count': sample_count}

def _prepare_cenc(head, codec):
    """head = ftyp+moov; 返回 (改写后的头, [(start,end,iv),...])。"""
    ftyp_size = struct.unpack('>I', head[:4])[0]
    moov = _read_box(head, ftyp_size)
    if not moov or moov['type'] != 'moov':
        raise ValueError('invalid moov')
    moov_body = head[moov['body']:moov['offset'] + moov['size']]
    tracks, cursor = [], 0
    while True:
        track = _find_box(moov_body, 'trak', cursor)
        if not track:
            break
        tracks.append(track)
        cursor = track['offset'] + track['size']
    samples = []
    for track in tracks:
        parsed = _parse_track(moov_body, track)
        if not parsed:
            continue
        aux_total = sum(max(s, 8) for s in parsed['aux_sizes'])
        if parsed['aux_offset'] + aux_total > len(head):
            continue
        aux = head[parsed['aux_offset']:parsed['aux_offset'] + aux_total]
        sample_idx = aux_pos = 0
        for chunk, offset in enumerate(parsed['offsets']):
            for _ in range(parsed['per_chunk'][chunk] or 0):
                if sample_idx >= parsed['count']:
                    break
                size = parsed['sizes'][sample_idx]
                aux_size = max(parsed['aux_sizes'][sample_idx] or 8, 8)
                iv = aux[aux_pos:aux_pos + min(8, aux_size)].ljust(16, b'\x00')
                samples.append((offset, offset + size, iv))
                offset += size
                sample_idx += 1
                aux_pos += aux_size
    header = bytearray(head[:moov['offset'] + moov['size']])
    for src, dst in ((b'encv', b'avc1' if codec == 'h264' else b'hvc1'), (b'enca', b'mp4a')):
        at = 0
        while True:
            at = header.find(src, at)
            if at < 0:
                break
            header[at:at + 4] = dst
            at += 4
    at = 0
    while True:
        at = header.find(b'sinf', at)
        if at < 4:
            break
        size = struct.unpack('>I', header[at - 4:at])[0]
        end = at - 4 + size
        if 8 <= size < 50000 and end <= len(header):
            header[at:at + 4] = b'free'
            for i in range(at + 4, end):
                header[i] = 0
            at = end
        else:
            at += 4
    samples.sort()
    return bytes(header), samples

def _decrypt_range(data, start, key, header, samples):
    out = bytearray(data)
    end = start + len(out)
    if start < len(header):
        seg = header[start:min(end, len(header))]
        out[:len(seg)] = seg
    if not key or _AES is None:
        return bytes(out)
    for s_start, s_end, iv in samples:
        if s_end <= start:
            continue
        if s_start >= end:
            break
        overlap_start, overlap_end = max(start, s_start), min(end, s_end)
        if overlap_start >= overlap_end:
            continue
        rel = overlap_start - s_start
        counter = (int.from_bytes(iv, 'big') + rel // 16) & ((1 << 128) - 1)
        cipher = _AES.new(key, _AES.MODE_CTR, nonce=b'', initial_value=counter)
        skip = rel % 16
        if skip:
            cipher.decrypt(b'\x00' * skip)
        seg = bytes(out[overlap_start - start:overlap_end - start])
        out[overlap_start - start:overlap_end - start] = cipher.decrypt(seg)
    return bytes(out)

class _StreamProxy(object):
    """本地 HTTP Range 代理: 按需拉远端分段并解密 CENC, 供播放器直连 127.0.0.1。"""
    def __init__(self):
        self.port = None
        self.streams = {}
        self.lock = threading.Lock()

    def _prepare(self, vid):
        with self.lock:
            if vid in self.streams:
                return self.streams[vid]
        stream = _resolve_stream(vid)
        if not stream:
            return None
        status, head, headers = _http_bytes(stream['url'], headers={
            'User-Agent': stream['ua'], 'Referer': 'https://novel.snssdk.com/',
            'Range': 'bytes=0-262143'}, timeout=20)
        if status not in (200, 206) or len(head) < 16:
            return None
        total = 0
        m = re.search(r'/(\d+)$', headers.get('Content-Range') or headers.get('content-range') or '')
        if m:
            total = int(m.group(1))
        if not total:
            total = int(headers.get('Content-Length') or headers.get('content-length') or len(head))
        ftyp_size = struct.unpack('>I', head[:4])[0]
        if head[4:8] != b'ftyp' or head[ftyp_size + 4:ftyp_size + 8] != b'moov':
            return None
        moov_size = struct.unpack('>I', head[ftyp_size:ftyp_size + 4])[0]
        moov_end = ftyp_size + moov_size
        if moov_end > len(head):
            _st, extra, _h = _http_bytes(stream['url'], headers={
                'User-Agent': stream['ua'],
                'Range': 'bytes=%d-%d' % (len(head), moov_end - 1)}, timeout=20)
            head += extra
        try:
            header, samples = _prepare_cenc(head[:moov_end], stream['codec'])
        except Exception:
            return None
        entry = dict(stream, total=total, header=header, samples=samples)
        with self.lock:
            self.streams[vid] = entry
        return entry

    def fetch(self, vid, start, end):
        entry = self._prepare(vid)
        if not entry:
            return None
        end = min(end, entry['total'] - 1)
        if start > end:
            return None
        status, data, _ = _http_bytes(entry['url'], headers={
            'User-Agent': entry['ua'], 'Referer': 'https://novel.snssdk.com/',
            'Range': 'bytes=%d-%d' % (start, end)}, timeout=30)
        if status == 200:
            data = data[start:end + 1]
        elif status != 206:
            return None
        return entry, _decrypt_range(data, start, entry['key'], entry['header'], entry['samples'])

    def url_for(self, vid):
        if self.port is None:
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            proxy = self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    m = re.match(r'/play/(\d+)\.mp4', self.path)
                    if not m:
                        self.send_response(404)
                        self.end_headers()
                        return
                    vid = m.group(1)
                    entry = proxy._prepare(vid)
                    if not entry:
                        self.send_response(502)
                        self.end_headers()
                        return
                    total = entry['total']
                    start, end = 0, total - 1
                    range_header = self.headers.get('Range') or ''
                    rm = re.match(r'bytes=(\d*)-(\d*)', range_header)
                    if rm:
                        if rm.group(1):
                            start = int(rm.group(1))
                            end = int(rm.group(2)) if rm.group(2) else total - 1
                        elif rm.group(2):
                            start = max(0, total - int(rm.group(2)))
                    end = min(end, total - 1, start + 4 * 1024 * 1024 - 1)
                    result = proxy.fetch(vid, start, end)
                    if not result:
                        self.send_response(502)
                        self.end_headers()
                        return
                    _entry, data = result
                    self.send_response(206 if rm else 200)
                    self.send_header('Content-Type', 'video/mp4')
                    self.send_header('Accept-Ranges', 'bytes')
                    self.send_header('Content-Length', str(len(data)))
                    if rm:
                        self.send_header('Content-Range',
                                         'bytes %d-%d/%d' % (start, start + len(data) - 1, total))
                    self.end_headers()
                    self.wfile.write(data)

            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            self.port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()
        return 'http://127.0.0.1:%d/play/%s.mp4' % (self.port, vid)

_PROXY = _StreamProxy()

# ---------- Spider ----------
class Spider(_Base):
    def getName(self):
        return '红果短剧'

    def init(self, extend=''):
        return []

    def homeContent(self, filter):
        return {'class': [{'type_id': k, 'type_name': v} for k, v in CLASSES],
                'filters': {}, 'list': _home_items()}

    def homeVideoContent(self):
        return _page(_home_items(), 1)

    def categoryContent(self, tid, pg, filter, extend):
        route = str(tid or CLASSES[0][0])
        if not route.startswith('/'):
            route = dict((v, k) for k, v in CLASSES).get(route, CLASSES[0][0])
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        items = _category_items(route, page)
        return _page(items, page, page + 1 if items else page)

    def searchContent(self, key, quick, pg=1):
        keyword = _s(key)
        try:
            page = max(1, int(pg))
        except Exception:
            page = 1
        if not keyword:
            return _page([], page)
        result = _cached('search:%s:%d' % (keyword, page), 120,
                         lambda: _web_search(keyword, page) or _app_search(keyword, page))
        if result and result['list']:
            return {'list': result['list'], 'page': page,
                    'pagecount': result.get('pagecount') or page,
                    'limit': len(result['list']),
                    'total': result.get('total') or len(result['list'])}
        if page == 1:
            items = _scan_search(keyword)
            if items:
                return _page(items, 1)
        return _page([], page)

    def detailContent(self, ids):
        series_id = _s(ids[0]) if ids else ''
        if not series_id:
            return {'list': []}
        series = _series_detail(series_id) or {}
        title = _s(series.get('series_name') or series.get('series_title'))
        cover = _clean_url(series.get('series_cover'))
        intro = _s(series.get('series_intro'))
        try:
            count = int(series.get('episode_cnt') or
                        (series.get('series_episode_info') or {}).get('episode_cnt') or 0)
        except Exception:
            count = 0
        v1_list = [_s(v) for v in (series.get('vid_list') or [])
                   if re.fullmatch(r'v1_[A-Za-z0-9_-]{20,40}', _s(v))]
        numeric = _directory(series_id) or []
        if not count:
            count = max(len(numeric), len(v1_list))
        if not title and not count:
            return {'list': []}
        lines, urls = [], []
        if v1_list:
            lines.append('红果360P直连')
            urls.append('#'.join('第%d集$%s' % (i + 1, v) for i, v in enumerate(v1_list)))
        if numeric:
            lines.append('红果全集')
            urls.append('#'.join('第%d集$%s' % (i + 1, v) for i, v in enumerate(numeric)))
        elif count > len(v1_list):
            lines.append('红果全集')
            urls.append('#'.join('第%d集$%s|%d' % (i + 1, series_id, i + 1)
                                 for i in range(count)))
        tags = series.get('tags') or series.get('category_list') or []
        tag_names = [_s(t.get('name') if isinstance(t, dict) else t) for t in tags] \
            if isinstance(tags, list) else []
        remarks = _s(series.get('episode_right_text')) or ('全%d集' % count if count else '')
        if v1_list and count > len(v1_list):
            remarks += ' (前%d集360P直连)' % len(v1_list)
        return {'list': [{
            'vod_id': series_id, 'vod_name': title or series_id, 'vod_pic': cover,
            'vod_remarks': remarks, 'type_name': '/'.join([t for t in tag_names if t][:5]),
            'vod_content': intro,
            'vod_play_from': '$$$'.join(lines), 'vod_play_url': '$$$'.join(urls)}]}

    def playerContent(self, flag, pid, vipFlags):
        pid = _s(pid)
        # 前几集: 官网公开 v1_ id -> 明文 360P mp4 直出 (已实测 206)
        if re.fullmatch(r'v1_[A-Za-z0-9_-]{20,40}', pid):
            return {'parse': 0, 'url': '%s/video/public/%s/360p.mp4' % (HOST, pid),
                    'header': {'User-Agent': _WEB_UA, 'Referer': HOST + '/'}}
        vid = pid
        if '|' in pid:
            series_id, _, index = pid.partition('|')
            ids = _directory(series_id) or []
            try:
                vid = ids[int(index) - 1]
            except Exception:
                vid = ''
        if re.fullmatch(r'[1-9]\d{9,29}', vid or ''):
            stream = _resolve_stream(vid)
            if stream and not stream['key']:
                return {'parse': 0, 'url': stream['url'],
                        'header': {'User-Agent': stream['ua'],
                                   'Referer': 'https://novel.snssdk.com/'}}
            if stream and stream['key']:
                try:
                    return {'parse': 0, 'url': _PROXY.url_for(vid),
                            'header': {'User-Agent': _WEB_UA}}
                except Exception:
                    pass
                try:
                    base = self.getProxyUrl()
                    if base:
                        sep = '' if base.endswith(('&', '?')) else ('&' if '?' in base else '?')
                        return {'parse': 0, 'url': base + sep + 'vid=' + vid + '#.mp4',
                                'header': {'User-Agent': _WEB_UA}}
                except Exception:
                    pass
        series_id = pid.split('|')[0]
        return {'parse': 1, 'url': HOST + '/detail?series_id=' + series_id,
                'header': {'Referer': HOST + '/'}}

    def localProxy(self, param):
        try:
            if isinstance(param, str):
                try:
                    param = json.loads(param)
                except Exception:
                    param = dict((k, v[0]) for k, v in parse_qs(param).items())
            vid = _s((param or {}).get('vid')) if isinstance(param, dict) else ''
            if not re.fullmatch(r'[1-9]\d{9,29}', vid):
                return [404, 'text/plain', b'']
            entry = _PROXY._prepare(vid)
            if not entry or entry['total'] > 120 * 1024 * 1024:
                return [502, 'text/plain', b'']
            result = _PROXY.fetch(vid, 0, entry['total'] - 1)
            if not result:
                return [502, 'text/plain', b'']
            return [200, 'video/mp4', result[1]]
        except Exception:
            return [404, 'text/plain', b'']
