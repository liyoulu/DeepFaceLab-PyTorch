"""Embed locally vendored Lucide SVGs into existing controls; no runtime dependency.
Run this, then tools/build_monitor_assets.py. Icon order assertions catch new controls.
"""
from pathlib import Path
import re
import json

ROOT=Path(__file__).resolve().parents[1]
ASSETS=ROOT/'assets/icons/lucide'
CUSTOM=ROOT/'assets/icons/ui'
SVG_RE=re.compile(r'<svg\b.*?</svg>',re.S)


def body(name, base=ASSETS):
    """本地矢量图；assets/icons/ui 里的自定义图（face-outline / film-stack …）自动兜底。"""
    for folder in ((base,) if base is not ASSETS else (ASSETS, CUSTOM)):
        path=folder/(name+'.svg')
        if path.exists():
            source=path.read_text(encoding='utf-8')
            return re.search(r'<svg\b[^>]*>(.*)</svg>',source,re.S)[1]
    raise FileNotFoundError('svg 不在 vendored 目录里：'+name)


def svg(name, old='<svg width="18" height="18"></svg>'):
    attrs=dict(re.findall(r'([\w:-]+)="([^"]*)"',old.split('>')[0]))
    keep={key:attrs[key] for key in ('id','class','style','width','height','role') if key in attrs}
    prefix='lucide'
    if name not in {'trash-refresh','square-solid','play-solid','grip-solid','circle-dot-solid'} \
            and not (ASSETS/(name+'.svg')).exists() and (CUSTOM/(name+'.svg')).exists():
        # assets/icons/ui 里的自定义图（face-outline / film-stack / edit-in …）
        # 必须标 ui: 前缀，否则 ui_lint 会按 lucide 去查、报"没有对应的 SVG 资源"。
        content=body(name, CUSTOM)
        prefix='ui'
    elif name=='face-outline':
        # Lucide has no featureless face contour; this one glyph is local.
        content=body('face-outline',CUSTOM)
        prefix='ui'
    elif name=='trash-refresh':
        content='<g transform="translate(0 0) scale(.82)">'+body('trash-2')+'</g><circle cx="17" cy="17" r="6.5" fill="var(--inset)" stroke="none"/><g transform="translate(11 11) scale(.5)">'+body('refresh-cw')+'</g>'
    elif name=='square-solid':
        # Lucide square-stop draws two outlines; at 18px that reads as two empty
        # squares. Use one solid rounded square, the usual stop glyph.
        content=body('square').replace('<rect ','<rect fill="currentColor" ')
        name='square'
    elif name=='play-solid':
        # The monitor's start action keeps a filled play glyph.
        content=body('play').replace('<path ','<path fill="currentColor" ')
        name='play'
    elif name=='grip-solid':
        # Landmark dots were solid in the original UI; hollow rings read as marks.
        content=body('grip').replace('<circle ','<circle fill="currentColor" ')
        name='grip'
    elif name=='circle-dot-solid':
        # Radios need a visible selected dot; Lucide's r=1 inner circle is almost
        # invisible at 16px, so keep Lucide's outer ring and fill an r=5 core.
        content=body('circle')+'<circle cx="12" cy="12" r="5" fill="currentColor" />'
        name='circle-dot'
    else:
        content=body(name)
    attrs=' '.join(key+'="'+value+'"' for key,value in keep.items())
    content=re.sub(r'\s+',' ',content).strip()
    return '<svg '+attrs+' viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="'+prefix+':'+name+'" aria-hidden="true">'+content+'</svg>'


def sequence(text,names):
    """只用于占位符（`<svg width=.. height=..></svg>`，没有 data-icon 可循）。"""
    matches=list(SVG_RE.finditer(text))
    if len(matches)!=len(names):
        raise ValueError('Icon inventory changed: expected '+str(len(names))+', got '+str(len(matches)))
    iterator=iter(names)
    return SVG_RE.sub(lambda m:svg(next(iterator),m[0]),text)


DATA_ICON=re.compile(r'data-icon="(?:lucide|ui):([a-z0-9-]+)"')


def refresh(text):
    """按每个 SVG 自己的 data-icon 名字重画一遍（从 vendored 目录取）。

    以前是按"出现顺序"配一张手写名单，界面一加图标名单就对不上（MergeStudio 的
    index.html 已经 32 个图标、名单还写 20 个）。按 id 重画与顺序无关、可反复跑，
    顺手把历史漂移一起修掉；遇到名单里没有的 id 会直接报错，不会静默画错。
    """
    def one(match):
        old=match.group(0)
        found=DATA_ICON.search(old)
        if not found:
            raise ValueError('SVG 没有 data-icon，无法按名字重画：'+old[:80])
        return svg(found.group(1),old)
    return SVG_RE.sub(one,text)


def write(path,text):
    (ROOT/path).write_text(text,encoding='utf-8',newline='\n')


def sync():
    path='assets/app-shell.js';text=(ROOT/path).read_text(encoding='utf-8')
    mapping={'trainer':'layout-dashboard','gallery':'book-user','merge':'drama','mask':'venetian-mask','settings':'sliders-horizontal','faceset':'folder'}
    icons={key:re.sub(r'^<svg[^>]*>|</svg>$','',svg(name)) for key,name in mapping.items()}
    # SVG root styling is needed inside the shell's wrapper, so retain a group.
    icons={key:'<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:'+mapping[key]+'">'+value+'</g>' for key,value in icons.items()}
    block='  var ICON = {\n'+',\n'.join(
        '    '+key+': '+json.dumps(value,ensure_ascii=False) for key,value in icons.items())+'\n  };'
    text,count=re.subn(r'(?ms)^  var ICON = \{.*?^\s*\};',lambda _:block,text,count=1)
    if count!=1:
        raise ValueError('app-shell icon table marker changed')
    start=text.index("'<button id=\"app-shell-btn\"")
    end=text.index("</svg></button>'",start)+len("</svg></button>'")
    block=text[start:end]
    prefix=block[:block.index("'<svg")]
    text=text[:start]+prefix+"'"+svg('panel-left')+"</button>'"+text[end:]
    write(path,text)

    # 页面内的图标一律按 data-icon 重画（顺序无关），不再维护手写名单
    for path in ('WebUI/trainer.html','MergeStudio/ui/index.html',
                 'MergeStudio/ui/js/params.js','MergeStudio/ui/js/app.js',
                 'tools/faceid_browser.py'):
        text=(ROOT/path).read_text(encoding='utf-8')
        write(path,refresh(text))

    # 单端口入口页：卡片图标（顺序 = gateway.ROUTES 的顺序），写成一张常量表供页面取用
    path='WebUI/gateway.py';text=(ROOT/path).read_text(encoding='utf-8')
    # 按图标名生成，入口页卡片按 icon 名取用（同一服务可以有两张卡：
    # 启动训练 chart-line / 角度分布 chart-scatter 都走 monitor 主机）
    CARD_PLACEHOLDER='<svg width="17" height="17"></svg>'
    cards={'layout-dashboard':'layout-dashboard','book-user':'book-user','drama':'drama',
           'venetian-mask':'venetian-mask','chart-scatter':'chart-scatter',
           'sliders-horizontal':'sliders-horizontal'}
    block=('# 卡片图标：由 tools/sync_ui_icons.py 生成（开始）—— 别手改\n'
           '_CARD_ICONS = {\n'+',\n'.join(
               '    '+json.dumps(key)+': '+json.dumps(svg(name, CARD_PLACEHOLDER),ensure_ascii=False)
               for key,name in cards.items())+'\n}\n\n'
           '# 卡片图标：由 tools/sync_ui_icons.py 生成（结束）')
    # 用两端显式标记圈定范围：早先按"到下一个 } 为止"匹配，把紧跟着的 HOP_BY_HOP 吃掉了。
    text,count=re.subn(r'(?ms)^# 卡片图标：由 tools/sync_ui_icons\.py 生成（开始）.*?^# 卡片图标：由 tools/sync_ui_icons\.py 生成（结束）',
                       lambda _:block,text,count=1)
    if count!=1:
        raise ValueError('gateway 的 _CARD_ICONS 标记变了')
    write(path,text)


if __name__=='__main__':
    sync()
    print('Lucide icons synchronized into sidebars, monitor, gallery and MergeStudio controls.')
