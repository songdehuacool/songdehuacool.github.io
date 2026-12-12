#!/usr/bin/env python3
"""Build the public navigation from the published technical article collection.
Only writes portal/index pages and article navigation; article bodies stay intact.
Uses Python standard library only. Run after Hugo and technical-site.zip extraction.
"""
from pathlib import Path
from html import escape, unescape
from html.parser import HTMLParser
from collections import Counter
from urllib.parse import urlparse
import argparse, json, re, xml.etree.ElementTree as ET
from home_animation import animated_home

SITE='https://songdehuacool.github.io'
TOPICS=[
('runtime','Go 底层原理与性能分析','从内存布局、Runtime 到性能诊断。','G','Go'),
('go-engineering','Go 工程实践','HTTP 服务、数据库、日志和应用开发。','{ }','Go'),
('go-language','Go 语言基础','类型、函数、接口、并发与测试。','01','Go'),
('systems-network','操作系统与计算机网络','进程、内存、网络协议与系统移植。','↔','系统'),
('algorithms','数据结构与算法','树、图、搜索、排序与算法设计。','⌘','算法'),
('tools','开发工具与基础概念','Git、Shell、正则与工程基础。','>_','工具'),
('publishing','博客与技术写作','静态站点、Markdown、模板与发布。','¶','写作'),
('environment','系统与设备实践','Linux、Windows、虚拟机与设备。','▦','实践'),
]
TAG_LABELS={'go':'Go','runtime':'Runtime','memory':'内存管理','concurrency':'并发','performance':'性能分析','compiler':'编译与调试','http':'HTTP','network':'网络协议','database':'数据库','security':'安全','stdlib':'标准库','language':'语言基础','testing':'测试','os':'操作系统','linux':'Linux','embedded':'嵌入式','data-structures':'数据结构','algorithms':'算法设计','tree':'树与索引','graph':'图算法','dp':'动态规划','git':'Git','shell':'Shell','hugo':'Hugo','markdown':'Markdown','web':'Web 开发','windows':'Windows','raspberry-pi':'树莓派','virtualization':'虚拟化','tools':'开发工具','life':'随笔'}
BASE_TAGS={'runtime':['go','runtime'],'go-engineering':['go','stdlib'],'go-language':['go','language'],'systems-network':[],'algorithms':[],'tools':['tools'],'publishing':['web'],'environment':[],'notes':['life']}
# Explicit topic tags. Tags describe article subject, not measured attributes.
EXTRA={
'go-pointer':'memory compiler','go-string':'memory','go-slice':'memory data-structures','go-map':'memory data-structures','go-delve':'compiler tools','go-pprof':'performance tools','go-scheduler-gc':'concurrency memory performance','go-escape':'compiler memory','go-call-stack':'compiler performance',
'go-http-routing':'http web','go-http-server':'http web','go-learning-path':'language','go-crypto':'security','go-database-sql':'database concurrency','go-logging':'tools','go-small-traps':'language','go-template':'web','go-cookie-session':'http security web','go-2048':'algorithms',
'go-first-program':'tools','go-modules':'tools','go-types':'memory','go-control-flow':'algorithms','go-text-io':'stdlib','go-collections':'data-structures','go-functions':'stdlib','go-struct-method':'stdlib','go-interface-reflect':'stdlib','go-concurrency':'concurrency','go-errors':'stdlib','go-testing':'testing performance',
'os-introduction':'os','os-user-interface':'os','os-process':'os concurrency','os-memory':'os memory','os-device-io':'os','os-filesystem':'os','os-family':'os linux windows','floating-point':'memory language','physical-layer':'network','data-link':'network','icmp-diagnostics':'network','tcp-udp':'network concurrency','http-https':'network http security','http-methods':'http network','linux-porting':'os linux embedded','debian-porting':'os linux embedded','android-porting':'os linux embedded','kernel-config':'os linux embedded',
'linked-list':'data-structures','stack-queue':'data-structures','binary-tree':'data-structures tree','binary-search-tree':'data-structures tree','heap-priority':'data-structures tree','graph-algorithms':'data-structures graph','b-tree-rb-tree':'data-structures tree database','union-find':'data-structures graph','algorithm-complexity':'algorithms performance','search-algorithms':'algorithms','sorting-algorithms':'algorithms','recursion':'algorithms','divide-conquer':'algorithms','dynamic-programming':'algorithms dp','greedy-algorithm':'algorithms','backtracking':'algorithms','branch-bound':'algorithms','string-matching':'algorithms','array-techniques':'algorithms data-structures','knapsack':'algorithms dp',
'bash-scripting':'shell linux','git-basics':'git','git-collaboration':'git','git-submodules':'git','image-format':'web','regex-glob':'shell','language-choice':'language',
'hexo-site':'markdown tools','hugo-content':'hugo markdown','hugo-layout':'hugo','markdown-workflow':'markdown','markdown-syntax':'markdown','hugo-start':'hugo','hugo-writing':'hugo markdown','hugo-config':'hugo','hugo-design':'hugo','blog-reading-list':'hugo','cdn-static-site':'hugo network',
'usb-readonly':'windows os','vm-network':'virtualization network','apt-lock':'linux os','linux-time':'linux os network','windows-workflow':'windows','windows-lock-login':'windows security','windows-desktop':'windows','windows-file-management':'windows','windows-tools':'windows tools','windows-app-management':'windows tools','windows-terminal':'windows shell','windows-automation':'windows shell','pi-blog-server':'raspberry-pi linux web','pi-direct-link':'raspberry-pi network','pi-vm-network':'raspberry-pi network virtualization','pi-setup':'raspberry-pi linux','pi-robot-design':'raspberry-pi embedded',
}
FEATURED=['go-scheduler-gc','go-slice','tcp-udp','go-database-sql']
SHORT_TITLES={'go-pointer':'Go 指针、unsafe.Pointer 与 uintptr','go-string':'深入理解 Go String','go-slice':'Go Slice：底层数组与扩容','go-map':'Go Map 底层实现','go-delve':'Delve 调试 Go 程序','go-pprof':'使用 pprof 进行性能分析','go-scheduler-gc':'Go 调度器与垃圾回收','go-escape':'Go 堆栈与逃逸分析','go-call-stack':'Go 调用栈分析','tcp-udp':'TCP 与 UDP 协议','go-database-sql':'Go 数据库编程','http-https':'HTTP 与 HTTPS 协议'}

def esc(x): return escape(str(x),quote=True)
class Rows(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.rows=[]; self.row=None; self.field=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='a' and 'index-row' in a.get('class','').split():
            self.row={'href':a['href'],'title':'','description':''}
        if self.row is not None and tag in ('h2','p'): self.field={'h2':'title','p':'description'}[tag]
    def handle_data(self,data):
        if self.row is not None and self.field: self.row[self.field]+=data
    def handle_endtag(self,tag):
        if self.row is not None and tag in ('h2','p'): self.field=None
        if self.row is not None and tag=='a': self.rows.append(self.row); self.row=None; self.field=None

def load_articles(root):
    out=[]; seen=set()
    for key,name,desc,icon,_ in TOPICS:
        file=root/'technical/pages'/('topic-'+key+'.html')
        parser=Rows(); parser.feed(file.read_text(encoding='utf-8'))
        for r in parser.rows:
            slug=Path(r['href']).stem
            if not re.fullmatch(r'[a-z0-9-]+',slug) or r['href']!=slug+'.html' or slug in seen: raise ValueError('Invalid or duplicate slug '+slug)
            if slug not in EXTRA: raise ValueError('Missing tags for '+slug)
            if not (file.parent/r['href']).is_file(): raise ValueError('Missing article '+slug)
            seen.add(slug)
            out.append({'slug':slug,'title':r['title'].strip(),'short':SHORT_TITLES.get(slug,r['title'].strip()),'description':r['description'].strip(),'category':key,'category_label':name,'url':'/technical/pages/'+r['href'],'tags':list(dict.fromkeys(BASE_TAGS[key]+EXTRA[slug].split()))})
    assert len(out)==104, len(out)
    # Existing non-technical journal: canonical page only, if Hugo produced it.
    if (root/'2024/poetry/index.html').is_file():
        out.append({'slug':'poetry','title':'最近一些杂记','short':'最近一些杂记','description':'关于生活与工作的随笔。','category':'notes','category_label':'生活随笔','url':'/2024/poetry/','tags':['life']})
    assert len({a['url'] for a in out})==len(out)
    return out

CSS=r'''
:root{color-scheme:light;--ink:#172a3d;--muted:#63758a;--accent:#295e81;--line:#dce4ec;--paper:#fff;--bg:#f6f8fa;--tint:#edf3f7;--soft:#f0f4f8;--shadow:0 6px 24px rgba(24,42,60,.05);--nav-h:68px}
html[data-theme=dark]{color-scheme:dark;--ink:#e0e9f2;--muted:#a8bacb;--accent:#8cbce0;--line:#314355;--paper:#18232e;--bg:#121c25;--tint:#243746;--soft:#1e2e3d;--shadow:none}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:86px}body{margin:0;font:16px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif;color:var(--ink);background:var(--bg);overflow-wrap:anywhere}a{color:inherit;text-decoration:none}a:focus-visible,button:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:3px}button,input{font:inherit}button{cursor:pointer}button:disabled{cursor:default} [hidden]{display:none!important}
.portal-header{position:sticky;top:0;z-index:20;background:var(--paper);border-bottom:1px solid var(--line)}.portal-nav{max-width:1240px;min-height:var(--nav-h);display:flex;align-items:center;gap:22px;justify-content:space-between;margin:auto;padding:0 26px}.portal-brand{display:flex;align-items:center;gap:11px;font-size:17px;font-weight:750;white-space:nowrap;letter-spacing:.025em;color:var(--ink)}.portal-mark{display:grid;place-items:center;width:32px;height:32px;border-radius:9px;background:var(--accent);color:var(--paper);font:700 15px/1 monospace}.portal-links{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.portal-links a{padding:8px 12px;border-radius:7px;color:var(--muted);font-size:14px;font-weight:550;white-space:nowrap}.portal-links a:hover,.portal-links a[aria-current=page]{color:var(--accent);background:var(--tint);text-decoration:none}.portal-theme{flex-shrink:0;border:1px solid var(--line);background:var(--paper);color:var(--ink);border-radius:8px;padding:5px 10px;font-size:13px;white-space:nowrap;min-width:78px}.portal-shell{max-width:1240px;margin:0 auto;padding:34px 26px 72px}.portal-hero{overflow:hidden;position:relative;background:var(--paper);border:1px solid var(--line);border-radius:18px;display:grid;grid-template-columns:minmax(0,1fr) 310px;gap:30px;align-items:center;padding:40px 42px;box-shadow:var(--shadow)}.portal-kicker{font:650 12px/1.5 ui-monospace,SFMono-Regular,monospace;color:var(--accent);letter-spacing:.11em;text-transform:uppercase}.portal-hero h1{font-size:clamp(30px,4vw,48px);letter-spacing:-.055em;line-height:1.22;margin:16px 0 12px;font-weight:760}.portal-hero p,.portal-page-intro p{color:var(--muted);margin:0;font-size:15px;max-width:630px}.portal-hero-links{display:flex;flex-wrap:wrap;gap:10px;margin-top:24px}.portal-cta{display:inline-flex;align-items:center;gap:8px;background:var(--accent);color:var(--paper);font-size:14px;font-weight:650;padding:9px 17px;border:1px solid var(--accent);border-radius:8px}.portal-cta.secondary{background:var(--paper);color:var(--accent);border-color:var(--line)}.portal-hero-links a:hover{filter:brightness(.95)}.hero-art{height:226px;position:relative;border-radius:14px;background:var(--tint);border:1px solid var(--line);overflow:hidden;display:flex;align-items:center;justify-content:center}.hero-art svg{width:100%;height:100%;display:block}.hero-art .guide{stroke:var(--line);fill:none}.hero-art .edge{stroke:var(--accent);fill:none;stroke-width:1.4}.hero-art .node{fill:var(--paper);stroke:var(--accent);stroke-width:1.2}.hero-art text{fill:var(--accent);font:600 12px ui-monospace,SFMono-Regular,monospace}.hero-caption{position:absolute;bottom:14px;left:18px;font:600 10px/1 ui-monospace,monospace;letter-spacing:.09em;color:var(--muted)}.portal-metrics{display:flex;gap:22px;align-items:center;margin-top:21px;color:var(--muted);font-size:13px}.portal-metrics b{font-size:19px;color:var(--ink);margin-right:5px;font-variant-numeric:tabular-nums}.portal-section{margin-top:42px}.portal-heading{display:flex;justify-content:space-between;align-items:baseline;gap:14px;margin-bottom:16px}.portal-heading h2{font-size:22px;line-height:1.3;letter-spacing:-.02em;margin:0}.portal-heading a{font-size:13px;color:var(--accent);font-weight:600}.portal-heading small{color:var(--muted);font-size:13px}.portal-topic-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px}.portal-topic{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:17px 18px 15px;min-width:0;transition:transform .16s,border-color .16s}.portal-topic:hover,.portal-feature:hover{border-color:var(--accent);transform:translateY(-2px)}.topic-top{display:flex;justify-content:space-between;align-items:center;gap:8px}.topic-icon{display:grid;place-items:center;width:38px;height:38px;border:1px solid var(--line);background:var(--tint);border-radius:9px;color:var(--accent);font:700 16px/1 ui-monospace,monospace}.topic-count{font-size:12px;color:var(--muted);white-space:nowrap}.portal-topic h3{font-size:16px;line-height:1.45;margin:13px 0 5px;font-weight:700;letter-spacing:-.02em}.portal-topic p{font-size:13px;color:var(--muted);line-height:1.6;margin:0;min-height:42px}.portal-feature-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px}.portal-feature{display:flex;flex-direction:column;min-height:188px;background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:18px 18px 15px;min-width:0;transition:transform .16s,border-color .16s}.feature-cat{color:var(--accent);font-size:12px;font-weight:650;display:flex;align-items:center;gap:7px}.feature-cat:before{content:"";width:7px;height:7px;border-radius:2px;background:var(--accent)}.portal-feature h3{font-size:18px;letter-spacing:-.02em;line-height:1.4;margin:12px 0 9px}.portal-feature p{color:var(--muted);font-size:13px;line-height:1.65;margin:0 0 13px}.feature-end{margin-top:auto;font-size:12px;color:var(--accent);font-weight:600}.portal-catalog{display:grid;grid-template-columns:minmax(0,1fr) 248px;gap:23px;align-items:start}.portal-list{background:var(--paper);border:1px solid var(--line);border-radius:12px;overflow:hidden}.portal-group{padding:0 20px}.portal-group-title{margin:0 -20px;padding:13px 20px 10px;border-bottom:1px solid var(--line);background:var(--soft);display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:14px;color:var(--ink);font-weight:700}.portal-group-title a{color:var(--ink)}.portal-group-title span{font-size:12px;color:var(--muted);font-weight:400}.portal-row{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:14px;border-bottom:1px solid var(--line);padding:16px 0 14px}.portal-row:last-child{border-bottom:0}.portal-row h3{font-size:16px;font-weight:650;line-height:1.55;margin:0 0 4px;letter-spacing:-.012em}.portal-row h3 a:hover{color:var(--accent)}.portal-row p{font-size:13px;line-height:1.65;color:var(--muted);margin:0 0 7px}.row-arrow{color:var(--accent);font-size:18px}.portal-tags{display:flex;gap:6px;flex-wrap:wrap;align-items:center}.portal-tag{color:var(--accent);background:var(--tint);border:1px solid var(--line);padding:3px 8px;border-radius:6px;font-size:12px;font-weight:550;line-height:1.5}.portal-tag:hover{border-color:var(--accent);text-decoration:none}.portal-aside{position:sticky;top:90px;display:grid;gap:16px}.portal-panel{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:17px}.portal-panel h3{font-size:15px;margin:0 0 12px}.portal-panel ul{list-style:none;margin:0;padding:0}.portal-panel li a{display:flex;align-items:baseline;justify-content:space-between;gap:10px;padding:8px 0;border-bottom:1px solid var(--line);font-size:13px}.portal-panel li:last-child a{border-bottom:0}.portal-panel li a span{font-variant-numeric:tabular-nums;color:var(--muted);font-size:12px}.portal-panel a:hover{color:var(--accent)}.portal-search{display:flex;align-items:center;gap:12px;flex-wrap:wrap;background:var(--paper);padding:12px;border:1px solid var(--line);border-radius:10px;margin-bottom:17px}.portal-search label{flex:1;display:flex;align-items:center;gap:10px;color:var(--muted);min-width:190px}.portal-search input{width:100%;min-width:0;border:0;outline:none!important;background:var(--paper);color:var(--ink);font-size:14px;padding:4px 2px}.portal-search:focus-within{border-color:var(--accent)}.portal-search-count{font-size:12px;color:var(--muted);white-space:nowrap}.portal-empty{color:var(--muted);padding:22px;font-size:14px}.portal-page-intro{padding:28px 32px;background:var(--paper);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow)}.portal-page-intro h1{font-size:clamp(27px,4vw,38px);letter-spacing:-.04em;margin:8px 0;line-height:1.35}.portal-breadcrumb{font-size:13px;color:var(--muted);display:flex;gap:9px;flex-wrap:wrap;margin:0 0 20px}.portal-breadcrumb a{color:var(--accent)}.portal-category-block{margin-top:16px;padding:20px;background:var(--paper);border:1px solid var(--line);border-radius:12px}.portal-category-block h2{font-size:18px;margin:0}.portal-category-block p{font-size:14px;color:var(--muted);margin:5px 0 13px}.portal-category-block .category-list{display:flex;flex-wrap:wrap;gap:7px 14px}.category-list a{font-size:13px;color:var(--accent);padding:3px 0}.tag-directory{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.tag-directory a{padding:14px 16px;border:1px solid var(--line);background:var(--paper);border-radius:10px;display:flex;gap:9px;align-items:center;justify-content:space-between;line-height:1.4}.tag-directory a:hover{border-color:var(--accent)}.tag-directory strong{color:var(--accent);font-size:15px}.tag-directory span{color:var(--muted);font-size:12px;white-space:nowrap}.portal-footer{border-top:1px solid var(--line);padding:24px 20px;text-align:center;color:var(--muted);font-size:13px;background:var(--paper)}.portal-footer a{color:var(--accent)}.article-portal-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:17px}.article-portal-meta .portal-tag{font-size:12px}.article-portal-meta .category-link{color:var(--accent);font-size:12px;font-weight:650;margin-right:8px}.portal-header .theme-toggle{border:1px solid var(--line);border-radius:8px;background:var(--paper);color:var(--ink);padding:5px 10px;font-size:13px;white-space:nowrap}
@media(max-width:1000px){.portal-hero{grid-template-columns:minmax(0,1fr) 250px;padding:32px}.hero-art{height:200px}.portal-topic-grid,.portal-feature-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.portal-catalog{grid-template-columns:minmax(0,1fr) 210px;gap:15px}.tag-directory{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:680px){:root{--nav-h:56px}.portal-nav{padding:9px 14px;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px;min-height:0}.portal-brand{font-size:15px;gap:8px}.portal-mark{width:26px;height:26px;font-size:12px}.portal-links{grid-column:1/-1;grid-row:2;gap:4px;flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}.portal-links a{font-size:13px;padding:5px 10px}.portal-theme,.portal-header .theme-toggle{font-size:12px;min-width:70px;grid-column:2;grid-row:1}.portal-shell{padding:17px 14px 46px}.portal-hero{display:block;padding:24px 21px;border-radius:13px}.hero-art{display:none}.portal-hero h1{font-size:32px;letter-spacing:-.045em}.portal-hero p{font-size:14px}.portal-hero-links{margin-top:18px}.portal-metrics{gap:15px;flex-wrap:wrap;margin-top:17px}.portal-section{margin-top:30px}.portal-heading h2{font-size:19px}.portal-topic-grid,.portal-feature-grid{gap:9px}.portal-topic,.portal-feature{padding:13px 12px;border-radius:10px}.topic-icon{width:31px;height:31px;font-size:13px}.topic-count{font-size:11px}.portal-topic h3{font-size:14px;margin:10px 0 5px}.portal-topic p{font-size:12px;min-height:0}.portal-feature{min-height:172px}.portal-feature h3{font-size:16px}.portal-feature p{font-size:12px}.feature-cat{font-size:11px}.portal-catalog{display:block}.portal-aside{position:static;margin-top:15px}.portal-group{padding:0 13px}.portal-group-title{margin:0 -13px;padding:12px 13px}.portal-row{gap:8px;padding:13px 0}.portal-row h3{font-size:15px}.portal-row p{font-size:12px}.portal-page-intro{padding:21px 18px}.tag-directory{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.tag-directory a{padding:11px 12px}.tag-directory strong{font-size:13px}.portal-category-block{padding:16px}.portal-search-count{font-size:11px}.portal-breadcrumb{margin-bottom:14px}.article-portal-meta{margin-top:10px}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}
'''
# Restrict article decoration to these specific classes, avoiding overriding body layout.
ARTICLE_CSS=''' .portal-header{position:sticky;top:0;z-index:20;background:var(--paper);border-bottom:1px solid var(--line)}.portal-nav{max-width:1270px;margin:auto;min-height:64px;padding:0 28px;display:flex;align-items:center;justify-content:space-between;gap:18px}.portal-brand{display:flex;gap:10px;align-items:center;color:var(--ink);font-weight:700;font-size:17px;white-space:nowrap}.portal-mark{display:grid;place-items:center;width:30px;height:30px;background:var(--accent);color:var(--paper);border-radius:8px;font:700 14px/1 monospace}.portal-links{display:flex;gap:5px;align-items:center}.portal-links a{color:var(--muted);font-size:14px;white-space:nowrap;padding:7px 11px;border-radius:7px}.portal-links a:hover{background:var(--tint);color:var(--accent);text-decoration:none}.article-portal-meta{display:flex;flex-wrap:wrap;gap:7px;align-items:center;margin-top:15px}.article-portal-meta .category-link{margin-right:6px;font-size:13px;font-weight:650}.article-portal-meta .portal-tag{font-size:12px;color:var(--accent);border:1px solid var(--line);background:var(--tint);border-radius:6px;padding:3px 8px}.article-portal-meta .portal-tag:hover{border-color:var(--accent);text-decoration:none}@media(max-width:680px){.portal-nav{padding:8px 15px;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:5px}.portal-brand{font-size:15px}.portal-mark{width:25px;height:25px}.portal-links{grid-column:1/-1;grid-row:2;overflow-x:auto;scrollbar-width:none}.portal-links a{font-size:12px;padding:4px 9px}.portal-header .theme-toggle{grid-column:2;grid-row:1}.article-portal-meta{margin-top:10px}.layout{padding-top:28px}}'''
JS=r'''(()=>{const root=document.documentElement,theme=document.querySelector('.portal-theme');let saved;try{saved=localStorage.getItem('technical-blog-theme')}catch(e){}function setTheme(t){root.dataset.theme=t;if(theme){theme.textContent=t==='dark'?'浅色模式':'深色模式';theme.setAttribute('aria-pressed',String(t==='dark'))}try{localStorage.setItem('technical-blog-theme',t)}catch(e){}}setTheme(saved==='dark'?'dark':saved==='light'?'light':(matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light'));theme?.addEventListener('click',()=>setTheme(root.dataset.theme==='dark'?'light':'dark'));const input=document.querySelector('#portal-search'),counter=document.querySelector('#portal-search-count');if(!input)return;const items=[...document.querySelectorAll('[data-portal-search]')];const groups=[...document.querySelectorAll('[data-portal-group]')];const empty=document.querySelector('#portal-empty');function filter(){const words=input.value.toLowerCase().trim().split(/\s+/).filter(Boolean);let n=0;for(const item of items){const ok=words.every(w=>item.dataset.portalSearch.toLowerCase().includes(w));item.hidden=!ok;if(ok)n++}for(const g of groups)g.hidden=!g.querySelector('[data-portal-search]:not([hidden])');const topics=document.querySelector('#topics');if(topics)topics.hidden=words.length>0;counter.textContent=`显示 ${n} 篇文章`;if(empty)empty.hidden=n!==0}input.addEventListener('input',filter);filter()})();'''

def nav(active='',article=False):
    links=[('/','首页','home'),('/posts/','文章','posts'),('/categories/','分类','categories'),('/tags/','标签','tags'),('/about/','关于','about')]
    return '<header class="portal-header"><nav class="portal-nav" aria-label="站点导航"><a class="portal-brand" href="/"><span class="portal-mark" aria-hidden="true">&lt;/&gt;</span>德华 · 技术笔记</a><div class="portal-links">'+''.join(f'<a href="{u}"'+(' aria-current="page"' if k==active else '')+f'>{t}</a>' for u,t,k in links)+'</div><button type="button" class="'+('theme-toggle' if article else 'portal-theme')+'" aria-label="切换页面主题">深色模式</button></nav></header>'

def page(title,description,path,body,active):
    return '<!doctype html><html lang="zh-CN" data-theme="light"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+esc(title)+' | 德华 · 技术笔记</title><meta name="description" content="'+esc(description)+'"><link rel="canonical" href="'+SITE+path+'"><link rel="icon" href="/favicon.ico"><link rel="stylesheet" href="/portal-assets/portal.css"><script defer src="/portal-assets/portal.js"></script></head><body>'+nav(active)+'<main class="portal-shell">'+body+'</main><footer class="portal-footer">德华 · 技术笔记　·　<a href="/posts/">全部文章</a>　·　<a href="/about/">关于</a></footer></body></html>'

def write(root,path,html):
    p=root/path.lstrip('/'); p.parent.mkdir(parents=True,exist_ok=True);p.write_text(html,encoding='utf-8')

def group_list(articles):
    keys=[t[0] for t in TOPICS]+['notes'];out=[]
    for k in keys:
        aa=[a for a in articles if a['category']==k]
        if aa:
            out.append(f'<section class="portal-group" data-portal-group><h2 class="portal-group-title"><a href="/categories/{k}/">{esc(aa[0]["category_label"])}</a><span>{len(aa)} 篇</span></h2>'+''.join(row(a) for a in aa)+'</section>')
    return '<div class="portal-list">'+''.join(out)+'</div>'

def search_text(a):return esc(' '.join([a['title'],a['short'],a['description'],a['category_label'],a['slug']]+[TAG_LABELS[t] for t in a['tags']]))

def taglinks(tags):return '<div class="portal-tags">'+''.join(f'<a class="portal-tag" href="/tags/{t}/">#{esc(TAG_LABELS[t])}</a>' for t in tags)+'</div>'

def row(a):return f'<article class="portal-row" data-portal-search="{search_text(a)}"><div><h3><a href="{a["url"]}">{esc(a["short"])}</a></h3><p>{esc(a["description"])}</p>{taglinks(a["tags"])}</div><a class="row-arrow" aria-label="阅读：{esc(a["short"])}" href="{a["url"]}">↗</a></article>'

def feature(a):return f'<a class="portal-feature" data-portal-search="{search_text(a)}" href="{a["url"]}"><span class="feature-cat">{esc(a["category_label"])}</span><h3>{esc(a["short"])}</h3><p>{esc(a["description"])}</p><span class="feature-end">阅读全文 ↗</span></a>'

def search_box(n):return f'<div class="portal-search"><label for="portal-search"><svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg><input id="portal-search" type="search" placeholder="搜索标题、技术关键词或标签" autocomplete="off"></label><span class="portal-search-count" id="portal-search-count" aria-live="polite">显示 {n} 篇文章</span></div>'

def intro(title,desc,kicker='技术笔记',crumb=None):return ('<div class="portal-breadcrumb"><a href="/">首页</a><span>/</span>'+crumb+'</div>' if crumb else '')+f'<header class="portal-page-intro"><div class="portal-kicker">{esc(kicker)}</div><h1>{esc(title)}</h1><p>{esc(desc)}</p></header>'

def topic_grid(articles):
    counts=Counter(a['category'] for a in articles)
    return '<div class="portal-topic-grid">'+''.join(f'<a class="portal-topic" href="/categories/{key}/"><div class="topic-top"><span class="topic-icon" aria-hidden="true">{esc(icon)}</span><span class="topic-count">{counts[key]} 篇</span></div><h3>{esc(name)}</h3><p>{esc(desc)}</p></a>' for key,name,desc,icon,_ in TOPICS)+'</div>'

def sidebar(articles):
    cats=Counter(a['category'] for a in articles);tags=Counter(t for a in articles for t in a['tags'])
    return '<aside class="portal-aside"><section class="portal-panel"><h3>文章分类</h3><ul>'+''.join(f'<li><a href="/categories/{k}/">{esc(n)}<span>{cats[k]}</span></a></li>' for k,n,*_ in TOPICS)+(' <li><a href="/categories/notes/">生活随笔<span>1</span></a></li>' if cats['notes'] else '')+'</ul></section><section class="portal-panel"><h3>热门标签</h3>'+taglinks([t for t,n in tags.most_common(18)])+'<p style="font-size:12px;margin:13px 0 0"><a href="/tags/">全部标签 →</a></p></section></aside>'

HERO_ART='''<div class="hero-art" aria-hidden="true"><svg viewBox="0 0 310 226" role="presentation"><defs><pattern id="grid" width="23" height="23" patternUnits="userSpaceOnUse"><path class="guide" d="M23 0H0V23"/></pattern></defs><rect width="310" height="226" fill="url(#grid)"/><g transform="translate(15 12)"><path class="edge" d="M140 38V72M140 106V132M78 149H140V132M202 149H140M140 149V178M45 79H91M189 79H235"/><rect class="node" x="98" y="12" width="84" height="30" rx="7"/><text x="140" y="31" text-anchor="middle">Runtime</text><rect class="node" x="91" y="66" width="98" height="38" rx="8"/><text x="140" y="89" text-anchor="middle">Go</text><rect class="node" x="4" y="64" width="73" height="30" rx="6"/><text x="40.5" y="83" text-anchor="middle">Memory</text><rect class="node" x="203" y="64" width="73" height="30" rx="6"/><text x="239.5" y="83" text-anchor="middle">Network</text><rect class="node" x="22" y="134" width="90" height="30" rx="6"/><text x="67" y="153" text-anchor="middle">Storage</text><rect class="node" x="168" y="134" width="90" height="30" rx="6"/><text x="213" y="153" text-anchor="middle">Systems</text><circle cx="140" cy="178" r="5" fill="var(--accent)"/></g></svg><span class="hero-caption">SYSTEMS / CODE / NOTES</span></div>'''

def render(root):
    articles=load_articles(root);tags=Counter(t for a in articles for t in a['tags']);cats=Counter(a['category'] for a in articles);by_slug={a['slug']:a for a in articles};n=len(articles)
    write(root,'portal-assets/portal.css',CSS);write(root,'portal-assets/portal.js',JS);write(root,'portal-assets/article-nav.css',ARTICLE_CSS)
    hero=f'<header class="portal-hero"><div><div class="portal-kicker">BACKEND ENGINEERING · 技术笔记</div><h1>从实现原理<br>到工程实践</h1><p>聚焦 Go 语言、运行时、网络协议、系统设计与工程工具。围绕技术机制组织文章，方便沿着专题持续深入。</p><div class="portal-metrics"><span><b>{cats.total()-cats.get("notes",0)}</b>篇技术文章</span><span><b>{len(TOPICS)}</b>个技术专题</span><span><b>{len(tags)}</b>个标签</span></div><div class="portal-hero-links"><a class="portal-cta" href="#archive">阅读文章 →</a><a class="portal-cta secondary" href="/categories/">浏览分类</a></div></div>{HERO_ART}</header>'
    home=hero+'<section id="archive" class="portal-section"><div class="portal-heading"><h2>精选阅读</h2><a href="/posts/">全部文章索引 →</a></div>'+search_box(n)+'<section data-portal-group><div class="portal-feature-grid">'+''.join(feature(by_slug[s]) for s in FEATURED)+'</div></section><section id="topics" class="portal-section"><div class="portal-heading"><h2>技术专题</h2><a href="/categories/">全部分类 →</a></div>'+topic_grid(articles)+'</section><section class="portal-section"><div class="portal-heading"><h2>文章归档</h2><small>按专题浏览</small></div><div class="portal-catalog"><div>'+group_list([a for a in articles if a['slug'] not in FEATURED])+'<p class="portal-empty" id="portal-empty" hidden>没有匹配的文章，请尝试其他关键词。</p></div>'+sidebar(articles)+'</div></section></section>'
    write(root,'index.html',animated_home(page('首页','Go、操作系统、网络协议、数据结构与工程实践技术文章。','/',home,'home'), n-cats.get('notes',0), len(TOPICS), len(tags)))
    archive=intro('全部文章',f'收录 {n} 篇文章，按技术专题组织。搜索标题或技术标签即可定位。','ARTICLE INDEX','全部文章')+'<section class="portal-section">'+search_box(n)+'<div class="portal-catalog"><div>'+group_list(articles)+'<p class="portal-empty" id="portal-empty" hidden>没有匹配的文章，请尝试其他关键词。</p></div>'+sidebar(articles)+'</div></section>'
    write(root,'posts/index.html',page('全部文章','完整文章索引，支持标题和技术标签搜索。','/posts/',archive,'posts'))
    category=intro('文章分类','按知识领域组织，沿专题阅读。','TOPICS','分类')+'<section class="portal-section">'+topic_grid(articles)+'</section>'
    catalog=[]
    for k,name,desc,icon,_ in TOPICS+([('notes','生活随笔','生活记录与随笔。','·','随笔')] if cats['notes'] else []):
        aa=[a for a in articles if a['category']==k]
        catalog.append(f'<section class="portal-category-block"><div class="portal-heading"><h2>{esc(name)} <small>· {len(aa)} 篇</small></h2><a href="/categories/{k}/">查看全部 →</a></div><p>{esc(desc)}</p><div class="category-list">'+''.join(f'<a href="{a["url"]}">{esc(a["short"])}</a>' for a in aa[:4])+'</div></section>')
        body=intro(name,desc+f' 本专题共 {len(aa)} 篇文章。','TOPIC',f'<a href="/categories/">分类</a><span>/</span>{esc(name)}')+'<section class="portal-section">'+search_box(len(aa))+group_list(aa)+'<p class="portal-empty" id="portal-empty" hidden>没有匹配的文章。</p></section>'
        catpage=page(name,desc,f'/categories/{k}/',body,'categories');write(root,f'categories/{k}/index.html',catpage)
        if k!='notes':write(root,f'technical/pages/topic-{k}.html',redirect(f'/categories/{k}/',name))
    category+='<section class="portal-section"><div class="portal-heading"><h2>按专题阅读</h2></div>'+''.join(catalog)+'</section>'
    write(root,'categories/index.html',page('文章分类','按 Go、系统、网络、算法等领域组织的文章分类。','/categories/',category,'categories'))
    tagbody=intro('技术标签','标签跨越文章分类，从具体技术概念查找相关文章。','TAGS','标签')+'<section class="portal-section"><div class="portal-heading"><h2>全部标签</h2><small>按关联文章数量排序</small></div><div class="tag-directory">'+''.join(f'<a href="/tags/{t}/"><strong>#{esc(TAG_LABELS[t])}</strong><span>{num} 篇 →</span></a>' for t,num in sorted(tags.items(),key=lambda x:(-x[1],TAG_LABELS[x[0]])))+'</div></section>'
    write(root,'tags/index.html',page('技术标签','跨专题技术标签索引。','/tags/',tagbody,'tags'))
    for t,num in tags.items():
        label=TAG_LABELS[t];aa=[a for a in articles if t in a['tags']]
        body=intro('# '+label,f'与 {label} 相关的 {num} 篇文章。','TAG',f'<a href="/tags/">标签</a><span>/</span>{esc(label)}')+'<section class="portal-section">'+search_box(num)+group_list(aa)+'<p class="portal-empty" id="portal-empty" hidden>没有匹配的文章。</p></section>'
        write(root,f'tags/{t}/index.html',page(label+' 标签',f'{label} 相关文章。',f'/tags/{t}/',body,'tags'))
    write(root,'technical/index.html',redirect('/categories/','技术专题'))
    write(root,'technical/pages/index.html',redirect('/posts/','全部文章',True))
    # Preserve old duplicate address as an alias to the one existing canonical note.
    if 'poetry' in by_slug:write(root,'2024/using-hugo-to-build-personal-blog/index.html',redirect('/2024/poetry/','最近一些杂记'))
    for a in articles:
        if a['category']=='notes':continue
        p=root/a['url'].lstrip('/'); old=p.read_text(encoding='utf-8')
        # Replace only navigation, head metadata, and add tag links inside article header.
        meta='<div class="article-portal-meta">'+''.join(f'<a class="portal-tag" href="/tags/{t}/">#{esc(TAG_LABELS[t])}</a>' for t in a['tags'])+'</div>'
        text,changes=re.subn(r'<header class="site-header">.*?</header>',lambda _:nav(article=True),old,count=1,flags=re.S);assert changes==1,a['slug']
        text=re.sub(r'(<header class="article-head"><div class="eyebrow">).*?(</div>)',lambda m:m[1]+f'<a href="/categories/{a["category"]}/">{esc(a["category_label"])}</a>'+m[2],text,count=1,flags=re.S)
        text,changes=re.subn(r'(<header class="article-head">.*?)(</header>)',lambda m:m[1]+meta+m[2],text,count=1,flags=re.S);assert changes==1,a['slug']
        text=text.replace('</head>',f'<link rel="stylesheet" href="/portal-assets/article-nav.css"><link rel="canonical" href="{SITE+a["url"]}"></head>',1)
        text=text.replace('href="index.html#archive"','href="/posts/"').replace('href="index.html#topics"','href="/categories/"')
        text=re.sub(r'href="topic-([a-z-]+)\.html"',r'href="/categories/\1/"',text)
        p.write_text(text,encoding='utf-8')
        # Exact article text and code blocks remain unchanged; check bytes from first body content to article-footer except internal link rewrites.
    # Add real article and taxonomy URLs to Hugo's generated sitemap (no fabricated dates).
    sitemap=root/'sitemap.xml'; ns='http://www.sitemaps.org/schemas/sitemap/0.9'
    ET.register_namespace('',ns)
    if sitemap.exists():tree=ET.parse(sitemap);top=tree.getroot()
    else:top=ET.Element('{'+ns+'}urlset');tree=ET.ElementTree(top)
    if top.tag=='{'+ns+'}urlset':
        locs={x.text for x in top.findall('.//{'+ns+'}loc')}
        new=['/','/posts/','/categories/','/tags/']+[a['url'] for a in articles]+[f'/categories/{k}/' for k in cats]+[f'/tags/{t}/' for t in tags]
        for url in new:
            if SITE+url not in locs:node=ET.SubElement(top,'{'+ns+'}url');ET.SubElement(node,'{'+ns+'}loc').text=SITE+url;locs.add(SITE+url)
        for node in list(top):
            loc=node.find('{'+ns+'}loc');u=loc.text if loc is not None else ''
            if u and ('using-hugo-to-build-personal-blog' in u or 'study-summary-of-power-supply-station' in u):top.remove(node)
        tree.write(sitemap,encoding='utf-8',xml_declaration=True)
    # Verify exact unique primary article destinations in home and archive, all generated internal paths.
    assert len(articles)==len({a['url'] for a in articles})
    assert not any('study-summary-of-power-supply-station' in a['url'] for a in articles)
    for a in articles:
        assert (root/a['url'].lstrip('/')/ 'index.html').is_file() if a['url'].endswith('/') else (root/a['url'].lstrip('/')).is_file(),a['url']
    print(json.dumps({'technical_articles':104,'journal_articles':cats.get('notes',0),'categories':len(cats),'tags':len(tags),'unique_articles':len(articles)},ensure_ascii=False))

def redirect(path,title,hash_compat=False):
    js="<script>if(location.hash==='#topics')location.replace('/categories/');else if(location.hash==='#archive')location.replace('/posts/');else location.replace('/posts/');</script>" if hash_compat else ''
    return f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{esc(title)}</title><link rel="canonical" href="{SITE+path}">{js}<meta http-equiv="refresh" content="0;url={esc(path)}"></head><body><a href="{esc(path)}">前往{esc(title)}</a></body></html>'

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('public_dir',type=Path);args=ap.parse_args();render(args.public_dir)
