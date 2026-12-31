# 云端源通用引擎 v2: ext 传站点 key
# 加载顺序: GitCode 云端适配器(6秒超时) -> 本地缓存 -> 内嵌兜底适配器
# 云端拉不到绝不阻塞: init 不抛异常, home 异常时返回带 class 的空列表,
# 避免 Pobox 判定「脚本没有加载成功 spider-null」。
# 内嵌段由 build_engine.py 从 adapters/*.py 生成, 勿手改 _EMBEDDED。
import base64, json, time, zlib
try:
    import requests as _rq
except Exception:
    _rq = None
try:
    from base.spider import Spider as _Base
except Exception:
    _Base = object

_REPO_API = 'https://api.gitcode.com/api/v5/repos/mxlwan21/my-config/contents/'
_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36'
_TIMEOUT = 6
_FALLBACK_SITES = [
    {'key': '6vdy', 'name': '6v电影', 'host': 'https://www.6vdy.org', 'adapter': 'adapters/6vdy.py', 'enabled': True},
    {'key': 'hongguo', 'name': '红果短剧', 'host': 'https://hongguoduanju.com', 'adapter': 'adapters/hongguo.py', 'enabled': True},
    {'key': 'cupfox', 'name': '茶杯狐', 'host': 'https://www.cupfox.in', 'adapter': 'adapters/cupfox.py', 'enabled': True},
    {'key': 'keke', 'name': '可可影视', 'host': 'https://www.keke1.app', 'adapter': 'adapters/keke.py', 'enabled': True},
]
_FALLBACK_CLASSES = {
    '6vdy': [('xijupian', '喜剧片'), ('dongzuopian', '动作片'), ('dianshiju/guoju', '国产剧')],
    'hongguo': [('/category/real-drama', '真人剧'), ('/rank/hot-drama', '热播榜')],
    'cupfox': [('tv', '电视剧'), ('movie', '电影'), ('anime', '动漫'), ('show', '综艺'), ('doc', '纪录片')],
    'keke': [('1', '电影'), ('2', '连续剧'), ('3', '动漫'), ('4', '综艺纪录'), ('6', '短剧')],
}
_MEM_CACHE = {}
_TTL = 600
_EMBEDDED = {
    '6vdy': (
        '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'
        'm57VjjsoQQ2vn5SwZ/jf3HOM5Q=='
    ),
    'hongguo': (
        'eNrsffl7HMdx6O/8KybKJ+2uACzmPpaC9OHkfQEgKQle7TcnsMRe3AsAJfmTD8lxYlvOez5iWz7iU3Fiyflivzi2Y/8xTwDJ/+JV'
        'VffM9MzOLkCJdpKX0BY520d1d3V1dXV1VfVfSg9/+8OT77338Pu/OP7iz6TyXrezuzvqBiO3c29U9bttaU56+PWfP/rS56XlXk86'
        '+cpPjt/9kRTd73THYQvzK+f+Ujr5+i9PvvzB8T9/tiYdf/B3D//9b6WtrU2psXnj9vb6ZmNteXtZKj/+6Tce//2vF4//6p2H//y7'
        'xZOfvnf85a8vPvrwpyefe7syH1e7vHXjunTy1fce/uqH0qLbay4OQrfv7y32w8GoNXzp/ijsHy1BgwDl8XfeERpkgI7f/fnx2/90'
        '/Pu3jr/4Zcn1/XAwaHqtsBH2moNuEDb8zlCCeg+//XlprDSkj37z5cdvvXvyd1+RmsF5gBr/OX77fSgFgzr+xTelcTOQHv36lzT6'
        'h7/4w/FXv8xxcGF9W4KOuUGzs7vodbv72N+g2Q/9Ybd/tOi2Wo3mMGwPFseLiKL/9YuTr/2BeoxNA9CFF3nfH3/3WydvfQa6cfKN'
        'L0jtni4tQpthd7E38lpNf/GFZvDiombKvSrmlXtufxAuydLD7/zq+Au/rYj9FnoMwLHDx+9+4+TXn4FK/bDVdQNpUSLQjaHrwXcb'
        'cNpssJQ24Kc1Lz1+763jL/0RBvnogz8c//gLJ//y/vE7X5pj467MC209+uPXjr/zPWl1/fqqdPzXPzj+8B3s+rz08Hfvnrz3T8fv'
        '/VK6uL19U9p0O7uh9NHvfvTwq+88fuurJz/4V8iVlte3FhTVXljd3pQe/exHUPn4q195+LtvcSR96/3/+9ZnoS3WbE06XNjt9ne7'
        'ncXDhb2w1ewO4KMdBqOBCx9uf3eECS036HaAmD+Ubh4NgYoBud97+JVfSuWta5r06As/P/7NT+elk2/+QPL7R71hd7fv9vaOpI/+'
        '8N1Hv/5GikTomfTwa+9LvSNWLOi2Q2mVPuelm12veyg9/MqHxz/8HINYYR09fvezj976nFRG+vvFTxl9nLz13Uf/+uE8jf0Hn8Hi'
        '73yrUoPhfkbqdIfhoMFXWrUdnLt4Y2tbWpJKe8Nhb1BbXJxYhKVz55rtXrc/lDx3EJqA590Hzd68tOcO9lpNb166N+h25qW+24EO'
        'w7/hvDQY9kf+cF4a7nEahc9mGzJGo2ZwLurDyh71W1C5ShQlcfj3R9C5eYnSGvcH54b9o9o5xAzP74ewCAfDgeQOpEb//rnw0A97'
        'Q2md/ml2O6ww5MB4rnc7YQqAmmSorK42e3thP4aJSEdw8O80eFikECDiozroAQ0n4LbYL4S4ArnTQGIewOx692DFnjvXuLu+0ri9'
        'jNNwrfug2Wq5i0ZVlsp3m4DTg4F0fVtS5Kp8XoIEUz8vHZp6BddYK7wbeleaw0VDs6qaKZWvXNy+dnVeajX3Q+lC6O93K9LqHnQ1'
        'XFQ0pSrj/6QtN3L7zbjKerCb5pXONZZv3uQ9gamv9va6Yad5WMVpXLRUVVOl8tVmZ3R4Xrp9XlruBP0uLHjFPC892GusXj8vqYZs'
        'aJvburV6XloZNVvB4spNdbkKyaYMQ4KGlrUKNHPn0tr6jakNKdpTaeg8TDnM2nBxe/t6OLwT9gc4A7JuGpblGJIqq+aCrCyomnRr'
        '1PTjfN+0QsfWdMw3FmRnQbaxxzevLr8yvcNGcYed89LWtYXrjm3KcTdv3tKWq4ojW9BNRVZ1Bf6cHw4XuvuLWlVRq4pWVWVscHP9'
        'wqUt3MOWb14SF2iru2ssuDD53d2FVlQVtkPYsfrjph8uqotBiB+NfrjbHAzD/uJLw2EjcIfukvucTzhpjNlwl+xAlyNb0xoMHRr8'
        '/7nhUCyhV9WqqmtVTVkIuqOjZue5EazPAew0rIFup+HDFtQMl5QSMqQvv/vogw+Of/Obx194Vyon7UqMny9Kg54bhNLtzasx+337'
        'n4Hrwb548qs/PPza9x9+56vAK7/7E+RatJ8+fgs49N8++vXnT77xrcq5xtbyVeRX3hHwsSouw73wsFzSg0D31dD0bE0xVdmRQ0P1'
        'NN9yTUvTPFdXfE/VTdWzVcf1DNtVHNPTnMAzLMWyDFWPdMdzIyuS7dAOTDtQTddSQ83yFdcxXDVSItlwDcV2VDeMVEd3LE31TNXV'
        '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'
        'lEoFdMXSFUfXNLMYFjahmDlkqYAsPUtwqMcyi+ZFRTWWpdqaTebqmpGpZs7KtKZmCuDtbCErAwFwtpDppwa4KaW+RlPmWsM6m2HQ'
        'buYGrqnTq0OudibgSEUvN93uJHRjWrPmtAwkm3SAdTSj3Fq58TLuUsmezDfZ0lxHvuQah68O5MH6yw86t26s399s31rp9JqrkXNb'
        'XfWPvJF2uNfefXBjefmwY6mRObp/v31we/DKVVvbb213mvL1+4fBhWYYNq+PnJsXbg62Nl9eubay6I82vNveNe3K6u2bl667N8cX'
        'x1t35fHBDb8zur13/eL9zTu95vK9xe317rp8xVHmjOa9o97tV7aXtwd7Tntdu7LVvW69cjQeG4o/OtpU17SX92/rnb32JfWw3b5z'
        'sK1sXrt7ZTjy9MG9w2V/c+1q/2b3ytYNdfm2s3H1qhtcu/myYVl3I8e4tHHP3Ni/snFnqAWrlwbtC7dX9Zfn7t46vHp5fOhtHq67'
        'N2727l++8fLRg8svm3N3Dt372vKDa9HG4t3loNtULvbmLm+6dwzzwW5vZdi7e9Ox2hf1te6F9Uv3lbmN8R376tHWonYwPhjterdu'
        'HHhqXzXbl9evDZqjtVvbm525g/4rQf/OhZU7rb1L2t1be0f9e7dX7lzrX90wTNNqtW776+7N1Qs371y4umbfv2Fcbd2w966sjpet'
        'O86c3b3sO97LYev+nVtX965Z5raxeHfY2daNy1fuNef2gpfli93rq2trd0dXblxfvBW6hyvG6FJ762V5Tz0Yy3faN9UHgXoULvcO'
        'L/q9wZ2tuWur6tHGwbKvrljdlf3t+4N9ZWt9vN27pkbt6NqtzfWV21GzI6/szTXvm+vjmzfd8d7dS+qll51QO1p2B9Z2e1G7sn5P'
        'vd1ubfQ0c/+6fij3r11d2ewfjvbk24sPbl+8ph/6y9deuXf5Ff1at3N4o7X48pzb6g3Va9rda5esA+3i1U7v0kpzd3i9eXlkbavK'
        'WL9ptrYC4+7GbmfYubY+tLobjvryg82r+5e9bf9C++Wwt754+86NC+b6ovxKZy/amruvmqPhXX90+KDX7R6Fa6q/1rqiLNoHTqDa'
        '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'
    ),
    'cupfox': (
        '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'
    ),
    'keke': (
        'eNrVOmtzHNWV3+dX3JVtuhuNemYsQZyxxi5DKYHiEZclkt0ajVWtmSupUU93090jWVG5ypAY2wnGVLANuxi8hsRQBJcwMdiRDP4x'
        'cc+Mvu1P2HPuo98jwUJqKypbmrl97nmfc885tw+Q8MoW/vv27vDTN4m6SldpTTdcVyMTpH/nk/Difw4//aT/0Tvj4ZvnwzvvDx6+'
        'C7+Pkv6f7vSvfrd762viWsbGrNPz2lT3vTbpv/92//oF0p3sHSGDD+6FF7ZV1/B8Wq9qZdJ/++P+vZ3wz3eH9/4SfvDR7rlzCTwM'
        'qlY6QHbP3Qy3bw9vvz544+91suJ0aQV//drsUIeE5+8Orn72+MG5/he3+n94N7xyHZh558bg3sckcFapTTiH4Z8vA9hREl58c3B3'
        'pzLcut3/3fnBzTv9974RIgCh8MvXdz/8ePfWzvDrL8MPvhtcuhDevBm+c5msedTX29764Z/9XG87XfXxgx3xpLLmdGoVMnx0Ffif'
        'qk6CTO99Orh0kaMKz3/Wf+uNxw+u9v94vX/+4/Die8Nbn2ml5341O0caRFkJAtevVyrr6+t6pGildPL5Z5NPM8SVUsnsuo4XEI+W'
        'yau+Y5dJYHZpaclzuqTnWZa5qDPlEQH3Ws8JABQeveqYdinwNuolAj8Rmtd61A98YvhkwXutRM+0qRuQGfbHdGwODE+AqZcdm8YI'
        'GMVFwwdLu2AMT2Kc5d8Q3zPwdBRGfAY4ncVXaTsolRZeOYFiv+T81rQso/KUXiXqb0y746z75OU5Uqvq1aMEFp6eOkrOPD2lkROu'
        'a9Hf0MUXzKDy1OTP9MmnifrCc3MvvVgmlrlKyS9pe9XRyLMrHrpM7TAgILPGkuGZAlwpPfviidnZmVmg21SVmlImyuDq1+D7Cjin'
        'qhzGheGjjwY7d8JLn/K1SVwL//BZ/+Ff+cIU27XzcHhpe7D9efjtNb78NFu+yTe2SgunZhaen5t5CSh5FM3omhZVPWXaICseXWqM'
        'VTo0MEyros53xrV5fSXoWmOkbRm+3xhbmzAD2h07pupPHtemK8YxwA1YZjWGdu75uRdnsnhTOycCM7Ao7G+enm6NA4aOuXZM4bu5'
        's6X2dozAmHA8c9m0DasxpqKPN0+Pwc4xselUXhBBadEJAgdYnfefnPZdw5Y8s88ptmf/z+rwqeG1VyYgLHpWsKdqZvfSzR5KmZ37'
        'j5O5bXmyEyvUAEfn0uL2IlxzJ345O4oDY9mPWGdbUnb91QszL2d32kaXwsYxsmZYPfikpg0zeypnzTgfA5cN+D+/Cb8gNdfhT3b/'
        'S5OvHMkiYHnoOCSi5ul5f2xemT7WGp/XMaHHC09Gwj6TUxujzfVlGYvUSqiceYV0lci8iQ1+bzG550lN0Jk5meOSuY1aQXEr4DQT'
        '4j/3HW2seRq4TLglRycdE7CCnXLeiJvG8Wmp1KFLZKFtUcNWfY0nMI8GPc/GLcAmgM/74xj0BH4hNrbKvvnE8YiiaJruUeCvTVXl'
        'CaPrHkXoJxRN9wPPdNWIimu24YwMVgQZc4nYTkBwhS8kaCuKBMHHgMjwAn/dDFZUZjZFy+1AuCT3GP/jfFWQt0w/UJnS+GanF4AI'
        'FI5SyJIt/BgAryz/g1hrZqdMFq1VYtpEJjl9CdK2YVkMi5A9ZgSYhU0Ij0jjdfxpO3Zg2j0aLQZANEpyOg9BFchpSXSonmAfREhL'
        'NzodFWjHm12BHrRQiNwTzyHhFT4H3eCZTe2OuqlAmlwwO0qd64R9xXCFBeE4gb7sOT1XrWlaOcWt/GF7wPy4hXlBtIGZmFALTkxQ'
        '5h67Pdo1vFU/JurFRBGJJ5Gc1ZJuAIJI+3M5f6QbzP6T/GD2/8kRgo2IATgaikGWpa9Cxi/2JtoFEFUNNiKbyNiHGIRUwSwEpKSd'
        'YVWVvrOctiNQk1D/Et4In4SsCqkoWs770D0SPhflQmOZqngU+GXiLsN/+N52enbQqKWz8KaCm4GQAFYQEr/ageoua2KBbYXV6HOa'
        'd8DRNfG5RW1OFTcGTmBYqcWzwB47rUSpq7JaVjCEfC/T4GVQtupTaymfg5VkjwX1vNxl2mbAtpQJPROAGRupgMEn+orjYyxgCxF7'
        'nizI5Q/sBhjsDXTLMTq+ytExu5m+acM5YcMpxFchlANPI4bdEVSlT6aOk03wRmZw1gIkiQFOpCf26yA6HD7AZZL1IhGACnLQ5MAt'
        'OByFf1QSLs2ksb4v26NPvyIGxLYissUdS5QswPJpqyz4sjlKaAVbJtNnSQkfpXHE2wBMn6W+D2RUrQhG52Wmr/dcKM0pxPYrPvUm'
        'TixT5svQN4GTnqJL1KMefI9FhJxSkXl+pK9EjZzsAyE5Gm4A9GQ799zc3MkTfC230+igM8YAqus41gIkXRt6OpDIb0xB0OJa1zjj'
        'm7+ljSNlAh8hM4DWqd+oasU2ArG7GKBq1AdDtWR0vhd0MfDeNh1h17bRXsEmdfMsLB0gq3SDTBwj4IKu6dGFABINK8S1zDY+emjI'
        '+izzAPbBs2o2LTRbPBUcIBPwQ8Kb24Nb54Zb9/t336jwIQV7EKWLBQw1ni6gt+dTAMikjVo14fg5e4NjSt8b6Zyy9JG6RUIpEuqk'
        'Xn0q+qrlrYKVBgZk0PPBGzqU/FuDHK5W64VHRbqYTT3RqQ3bTRvPVqUXLE0cKQASdbgeQESnZeUOLIYiwsFL6b041kgD6Kf4Xy6y'
        'CL7Gj4o6TEpZKvDVgbNahe+xYqVGcXgCnaZbHyktPARURgfydIeiilWhH2DLXLYdj37vfBbrP/Yt5vgd4V7g9sBiANpYshO+ZTvr'
        'oDxkWcdfiey1YgaR+zBMzIUATapcQyjM3/C3WW2RY4iwkDMEqLWiJxBygH0pmS6xmDSsohTLyDeBdAtrL2R5nIsC8Fo2BGEtoQOc'
        'Mi6wEz97kOPjJRpAgZc5Y1ilKyWX8Znwi7RbdGXFiK2+LBkTxXI2cLsjDjSeVsr5HNONSrZyoZ0SoieKr2Z96kgrq5qENjt4wEMp'
        'WSa1I9UyV4SGLGcyWP/tv4RXPkknLdz4LNTkEEXCuZZMCw6OfJW0ycckEFvNTSXYcCkvZ1exIsNvoppdO8saEFhew15CTPRa+aJU'
        '4YQQ4ebZMpH1IpcrYWqs7pLcsjlzkuU8q7xMzWMCBWkxsjYc3suOt5EWP8DyHEtbzp4s/RJEXEx+vI5FJddi80EKkc4mXAzKmPaK'
        'AaevVTnks9GHQg4hDVayL5PpBqmJwj0BOHGoE8GqgqFEUmfSpOMZXADEqR/y64c6qV3cJwrTfPRjGd3FjlEXLhfHCoijadKRClWc'
        '7ASWQdwaihXX5eRYg0xVuXzASyl1VPK4kE7neG3a+IVhRWV76mzk5zfmJjwgGTD7loghMpENt2ny8+wJl4odBlhUX+iu40Yhhadx'
        'tpxI+hRG1+6t7fDB7fDi/f71L3dvX9+99TWvD0p70I10wdNM2glZgn+tZ7ZXUbFRbyW3dBwxFVAZLi1XUbDGGx+NPK8SFi32XKXC'
        'SRxfbSjwlV1aqNgj4KnB+uMngsQTzkhhIksOMDLOVdo/g0tnj2WOcAgP0rQi8dm+OlqHOw80eMPffTt8dKF/42aZhA+3w4vfCItd'
        'uDzcusavrPKF077kuevOeVB1FsrPMOwTuxx1HdUpVQyBezibzPeKwWRm48P6tEuZHT+hWZz08JYP1uGw561ox5dDhOwUB+ALIylq'
        '85utswlbIvmckHyZCclmIJNVkE/mHg7KQdgoSCuNJMWhWsibIMW4RhbiDCNQceERYcz/PkWBuOpI5OvUaEpoBJ8VqiTVdrJLjXTj'
        '0eVjbeFN0eUDpxpdDaUuIZCWvIoYXX7gsevjmQuActLnKdNgZMdeTgz5+XdAG1cjBZ054FdWVzd8hUcTJC/dctaho+Q9vvI/H167'
        'ET8rbiSk9NGgvhBqEcrm1dzYkG1llKbZ52MKEsprPUMDAXTftUzoPeVGDA6oV+XyBF8Ap99r3MjHXrFL++097YYA/OLJlcZzR5kO'
        '75k4sthMGS8ACHmTJu1mSHRJRIt+NOR8JjXejYEWLae9KuhxDYBTgGPJ+x3qmj60KxMYXWOSRLNWj9MNjiN81tTib592xMgZ/2/G'
        'YY/+Z0ZTZ2r3utTD+QhnIONi1PVHjK+T6PAWqUywspSD7JmTkZg4yy30W9xVPMceOYXOTaMRR95dgWs50VUO+QcP+azWkjNh5JOl'
        'aqV/55PBpQtK4oLpIPaByYUDfKHMuC0+woBanv1C1tmlXBwE6BdNsxXldSiFsCjDZTE1VAbbj4b3t0SxaGLplpl19Rbz+Gqj8aXH'
        'AMxiDcEWVsHqIV9DUogWqzr4g7GNf0UK4bC5GbpUh3AB9L68TnC1iSAtMg4Fde65YAdMJgTGhXJiW3bA6dM9iWRpsACRjsG8IFtc'
        'xW5zQNHxtQ8VjKvlDhWEZDVLeP5GuH2tTh7v7PR/f4Xwa1Sy++530MP137rErRdeuY/vz+z8Pu0Lpk0hthwP3/losN4qU+zFkYWw'
        'cXwlElLxXCh/q8veB8jf66rH69HVrnZc3hWL3FIYs6kQaoCtBn/9Y3j5b/z9I+UHRjE2ISBZ5FqokWIU7FETf7dYIioEYqqUBkTY'
        'osTA/esnTAlFUgGZpEyc8X0lk6xTV8u7LYotsgFWZhbzDgtJMLFzbQLfIL1YUIG8MGpbVL2NvgBjx3T5R9xvZe62FCK4w2MUTzJN'
        'tqW4AF1p1HMrI3BtwCGPjOH+Kis02ZmNKQuCpGsErAI4Pd/ZnDqLZhSA8qZG2wd9m1fm8d0fVg/p+0RWcOyNBYNwAW2IIh88eFAI'
        'zayqlRMwYLU0CJoxOVZBKOplxkCWgV092mrNdH9hoeYSM5Cof8BPfDoWvTchgaAxfv+r8LtbdQY+3Np6/PC/+9fuPX7wFUnyRvrv'
        'fRNe+Ty8cn3wxRfQhu1+8GZ448vww3MZavBblnAoisYUzr8fYN+S2RSiC53RzfYtMSpP4pL1YRG5jESImL1qI5Ez0fWuO1VMLXJ+'
        '9gIgGAE6HoWbg2lW4dNsHIGNnl0DWHbUfTauuiItNuQbhWpuv5vsX3g7VjAOZq8msfbMzfQ7Ygu6P//Ix8OJ6Uuh2AK2lkwG+LIW'
        'nkqRRmqxRoQkRdOqn0BRua5P0ktMd7x2vlcT73HtNQ7O92IcUzf3XkH2wMf3vgpH0Pjm134T6DSRKssb3aIOHgFZucVkdz1nkaqw'
        'lrNazjixuwL4qCniT2Cb7PVAyhXZRUFy0jfORyOc39ycgC8nJgFCXnkxl5B6bGyMv/LM3oeuk91z/9W/dJm/Fl0mjx9chgX+HrR8'
        '/Vkd3LjZv7Ed3v9q9/O3hluvh1e2oESBbLv7+qPwvNjav7MDldo/zr0B+P/ZF3+Hy2RSY3fv1OjyKVQOQ+Ed8w++FUyomM1pi0uy'
        'lZ69ir2m7hnr/D6sVj08VSb8TkyefJxR9OnFglvGBKVF5cDMv89BMLD8yrFjJHRduoyOiauqF93IszQmzrGJuQ2XKpo8nMTwIn/X'
        'jm/VWiMU5Olty/GzNzT/eteYU/tfYKY1HV9novl+4MUld48oAKH9N6yTnnNmQwQhxJLRzd/aNKeqU3iZRM8E2GCYNiQNcI9W6X8B'
        'L4t+dQ=='
    ),
}


def _embedded_code(key):
    try:
        raw = _EMBEDDED.get(key) or ''
        if not raw:
            return ''
        return zlib.decompress(base64.b64decode(raw)).decode('utf-8', 'ignore')
    except Exception:
        return ''


def _fetch_cloud(path):
    now = time.time()
    hit = _MEM_CACHE.get(path)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    text = None
    try:
        if _rq is not None:
            r = _rq.get(_REPO_API + path, headers={'User-Agent': _UA},
                        timeout=_TIMEOUT)
            if r.status_code == 200:
                j = r.json()
                if j.get('encoding') == 'base64' and j.get('content'):
                    text = base64.b64decode(j['content']).decode('utf-8', 'ignore')
        else:
            import urllib.request
            req = urllib.request.Request(_REPO_API + path,
                                         headers={'User-Agent': _UA})
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                j = json.loads(resp.read().decode('utf-8', 'ignore'))
            if j.get('encoding') == 'base64' and j.get('content'):
                text = base64.b64decode(j['content']).decode('utf-8', 'ignore')
    except Exception:
        text = None
    if text:
        _MEM_CACHE[path] = (now, text)
    return text


class Spider(_Base):
    def getName(self):
        return getattr(self, '_site_name', '云端源')

    def _cache_get(self, k):
        try:
            v = self.getCache(k)
            if v:
                return v
        except Exception:
            pass
        return _MEM_CACHE.get('cache:' + k, (0, ''))[1]

    def _cache_set(self, k, v):
        _MEM_CACHE['cache:' + k] = (time.time(), v)
        try:
            self.setCache(k, v)
        except Exception:
            pass

    def _load_inner(self, code, key, host):
        ns = {'__name__': 'cloud_adapter_' + key}
        exec(compile(code, 'adapters/%s.py' % key, 'exec'), ns)
        inner = ns['Spider']()
        if host and 'HOST' in ns:
            ns['HOST'] = host.rstrip('/')
        try:
            inner.init('')
        except Exception:
            pass
        return inner

    def init(self, extend=''):
        # 绝不抛异常: 任何失败都退到内嵌适配器/兜底配置
        self._key = ''
        self._site = {}
        self._site_name = '云端源'
        self._inner = None
        try:
            key = ''
            host_override = ''
            ext = str(extend or '').strip()
            if ext.startswith('{'):
                try:
                    j = json.loads(ext)
                    key = str(j.get('key') or '')
                    host_override = str(j.get('host') or '')
                except Exception:
                    key = ext
            else:
                key = ext
            self._key = key
            sites = None
            raw = _fetch_cloud('sites.json')
            if raw:
                try:
                    cfg = json.loads(raw)
                    sites = cfg.get('sites') if isinstance(cfg, dict) else cfg
                    self._cache_set('cloud_sites_json', raw)
                except Exception:
                    sites = None
            if not sites:
                cached = self._cache_get('cloud_sites_json')
                if cached:
                    try:
                        cfg = json.loads(cached)
                        sites = cfg.get('sites') if isinstance(cfg, dict) else cfg
                    except Exception:
                        sites = None
            if not sites:
                sites = _FALLBACK_SITES
            site = None
            for s in sites:
                if isinstance(s, dict) and s.get('key') == key and s.get('enabled', True):
                    site = s
                    break
            if site is None:
                for s in _FALLBACK_SITES:
                    if s['key'] == key:
                        site = s
                        break
            if site is None and sites:
                site = sites[0] if isinstance(sites[0], dict) else {}
            self._site = site or {}
            self._site_name = self._site.get('name', '云端源')
            host = host_override or self._site.get('host') or ''
            adapter_path = self._site.get('adapter') or ('adapters/%s.py' % key)
            # 1) 云端最新 2) 缓存 3) 内嵌兜底; 前一档 exec 失败自动降下一档
            candidates = []
            code = _fetch_cloud(adapter_path)
            if code:
                self._cache_set('cloud_adapter_' + key, code)
                candidates.append(code)
            cached_code = self._cache_get('cloud_adapter_' + key)
            if cached_code and cached_code not in candidates:
                candidates.append(cached_code)
            embedded = _embedded_code(key)
            if embedded and embedded not in candidates:
                candidates.append(embedded)
            for cand in candidates:
                try:
                    self._inner = self._load_inner(cand, key, host)
                    break
                except Exception:
                    self._inner = None
        except Exception:
            # 最后兜底: 直接内嵌
            try:
                embedded = _embedded_code(self._key)
                if embedded:
                    self._inner = self._load_inner(embedded, self._key, '')
            except Exception:
                self._inner = None
        return []

    def _fallback_home(self):
        classes = _FALLBACK_CLASSES.get(getattr(self, '_key', ''), [])
        return {'class': [{'type_id': k, 'type_name': v} for k, v in classes],
                'filters': {}, 'list': []}

    def _call(self, method, *args):
        if getattr(self, '_inner', None) is None:
            return {'list': []}
        try:
            r = getattr(self._inner, method)(*args)
            return r if isinstance(r, dict) else {'list': []}
        except Exception:
            return {'list': []}

    def homeContent(self, filter):
        r = self._call('homeContent', filter)
        if not r.get('class'):
            fb = self._fallback_home()
            r = {'class': fb['class'], 'filters': r.get('filters') or {},
                 'list': r.get('list') or []}
        return r

    def homeVideoContent(self):
        return self._call('homeVideoContent')

    def categoryContent(self, tid, pg, filter, extend):
        return self._call('categoryContent', tid, pg, filter, extend)

    def detailContent(self, ids):
        return self._call('detailContent', ids)

    def searchContent(self, key, quick, pg=1):
        return self._call('searchContent', key, quick, pg)

    def playerContent(self, flag, pid, vipFlags):
        r = self._call('playerContent', flag, pid, vipFlags)
        if isinstance(r, dict) and r.get('url'):
            return r
        return {'parse': 1, 'url': (getattr(self, '_site', {}) or {}).get('host', ''),
                'header': {}}

    def localProxy(self, param):
        if getattr(self, '_inner', None) is not None:
            try:
                return self._inner.localProxy(param)
            except Exception:
                pass
        return [404, 'text/plain', b'']
