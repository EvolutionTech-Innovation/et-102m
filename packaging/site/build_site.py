#!/usr/bin/env python3
"""Build the ET-102M public site using the delivery kit's viewer and offline examples."""
import argparse
import json
import re
import shutil
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASE = "https://github.com/EvolutionTech-Innovation/et-102m/releases/"
LAUNCH = '<a href="et102m://open" class="tertiary"><span data-t="Open console|打开本机控制台"></span><svg><use href="#arrUp"/></svg></a>'
CTA = (
    '<div class="go"><a href="@base@/et102m-ubuntu-amd64.deb" class="primary" download aria-describedby="firstRun">'
    '<span data-t="Download for Ubuntu|一键下载 Ubuntu 版"></span><svg><use href="#down"/></svg></a>'
    + LAUNCH +
    '<small id="firstRun" data-t="Open the .deb in Ubuntu and confirm installation.|首次使用请在 Ubuntu 打开 .deb 并确认安装。"></small></div>'
)
CSP = "default-src 'none'; script-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'"


def download_base(value):
    if value.startswith('/'):
        raise argparse.ArgumentTypeError('Use a same-site relative download directory.')
    value = value.rstrip('/')
    if re.fullmatch(r'(?:\./)?[\w-][\w.-]*(?:/[\w-][\w.-]*)*|\.', value, re.ASCII):
        return value
    if re.fullmatch(re.escape(RELEASE) + r'(?:download/[\w-][\w.+-]*|latest/download)', value, re.ASCII):
        return value
    raise argparse.ArgumentTypeError('Use a relative directory or the official GitHub release asset directory.')



def customer_portal(html, base):
    """Use the public Release on Pages and keep local installers self-contained."""
    if not base.startswith(RELEASE):
        return html
    html = html.replace('<meta name="theme-color"', '<meta name="description" content="Explore the Evolution Tech ET-102M HD leader arm in 3D, check wiring and install the open-source Ubuntu console for YAM teleoperation."><link rel="canonical" href="https://evolutiontech-innovation.github.io/et-102m/">\n<meta name="theme-color"')
    html = html.replace('Open the .deb in Ubuntu and confirm installation.|首次使用请在 Ubuntu 打开 .deb 并确认安装。','RC5 prerelease · Open the .deb in Ubuntu.|RC5 预发布版 · 请在 Ubuntu 打开 .deb。')
    html = html.replace('The installer detects your Ubuntu version automatically.|安装程序会自动识别 Ubuntu 版本。','RC5 prerelease · Free download, no sign-in. Supervised evaluation only. Hardware validation pending.|RC5 预发布版 · 免登录免费下载。仅供现场监督试用，实机验收待完成。')
    return html.replace('SHA256SUMS ↓</a></p>', 'SHA256SUMS ↓</a></p>\n      <p class="sub"><a class="link" href="https://github.com/EvolutionTech-Innovation/et-102m" data-t="Source code ↗|源代码 ↗"></a> · <a class="link" href="https://github.com/EvolutionTech-Innovation/et-102m/blob/main/RELEASE.md" data-t="RC5 release notes ↗|RC5 发布说明 ↗"></a></p>')


def replace_block(src, start, end, replacement=''):
    # Abort on changes to the upstream structure instead of quietly exposing a live control.
    if src.count(start) != 1:
        raise ValueError(f'Check web source before publishing. Expected one {start!r}')
    prefix, rest = src.split(start)
    return prefix + replacement + rest[rest.index(end):]


def offline_js(js):
    js = replace_block(js, "const local=", "let lang=")
    js = replace_block(js, "$('side').onchange=", "$('exportBtn').onclick=", """
$('side').onchange=()=>{ $('case').value='wrist';showSample() };
""")
    js = replace_block(js, 'function requestLimit()', "window.addEventListener('hashchange',route)")
    js = js.replace("['guide','diagnostics','yam']", "['guide','diagnostics','download','yam']")
    js = js.replace("const daily=dest==='teleop'&&$('teleopTab')&&local;", "const daily=dest==='teleop';")
    for phrase in ("if(!translating&&source!=='snapshot')stopWatch();", "if($('modal').open)$('modal').close();",
                   "drawYam();", "window.stationUI?.refreshText();", "if(page==='yam')loadPlan();",
                   "window.stationUI?.route();"):
        js = js.replace(phrase, '')
    if re.search(r"/api/|\b(?:fetch|WebSocket|EventSource|XMLHttpRequest|sendBeacon|stationUI|stopWatch)\b|127\.0\.0\.1", js):
        raise ValueError('Unexpected controller code in the public viewer')
    return js


def public_guides(js):
    guides = json.loads(js.split('=', 1)[1].strip().rstrip(';'))
    for lang, source in guides.items():
        english = lang == 'en'
        intro = ('<p><a href="#download">Install the Ubuntu app</a> and launch it from Applications. Use the local console for all hardware checks and control. This site displays examples and saved reports only.</p>'
                 if english else '<p><a href="#download">安装 Ubuntu 版</a>，从应用菜单启动。请在本机控制台完成实机检测与遥操。本网站仅展示示例和已保存报告。</p>')
        source = replace_block(source, '<p>Extract the full kit' if english else '<p>在连接机械臂的电脑上完整解压套件',
                               '</details>', intro + '\n')
        source = source.replace(' · RC5', '').replace('RC5 版本', '软件版本').replace('RC5,', 'app version,')
        source = source.replace(' Only then press <kbd>Ctrl+C</kbd> in the service terminal to exit.', '').replace('确认停稳后，才可在服务终端按 <kbd>Ctrl+C</kbd> 退出。','')
        source = re.sub(r'<a href="#(?:yam|teleop|diagnostics)">([^<]+)</a>', r'<b>\1</b>', source)
        guides[lang] = source
    return 'window.ET_GUIDES=' + json.dumps(guides, ensure_ascii=False, indent=2) + ';\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--web', type=Path, default=HERE.parent.parent / "console" / "web")
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--download-base', type=download_base, default='./downloads')
    parser.add_argument('--menu', default='ET-102M')
    args = parser.parse_args()
    web, out = args.web.resolve(), args.out.resolve()
    if web == out or web in out.parents or out in web.parents or out == HERE:
        parser.error('Use a separate empty directory for the generated site.')
    if out.exists() and any(out.iterdir()):
        parser.error('Use a new or empty output directory. Files will never be deleted automatically.')
    template = (HERE / 'download.html').read_text(encoding='utf-8')
    downloads = template.replace('@base@', args.download_base).replace('@menu@', escape(args.menu))
    html = (web / 'index.html').read_text(encoding='utf-8')
    html = html.replace('<html lang="en">','<html lang="en" data-portable>')
    html = html.replace('<meta charset="utf-8">',f'<meta charset="utf-8"><meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="{CSP}">')
    html = html.replace('<a href="#yam">YAM</a>', '<a href="#yam">YAM</a><a href="#download" data-t="Ubuntu|安装"></a>')
    html = html.replace('Diagnostics|诊断','Demo|演示').replace('Diagnostics|设备诊断','Diagnostics demo|诊断演示')
    html = replace_block(html, '<aside id="sessionStrip"', '<main>')
    html = replace_block(html, '<div class="go">', '\n</div>', CTA.replace('@base@', args.download_base))
    html = replace_block(html, '<button class="primary" id="scanBtn"', '</div></div>')
    html = replace_block(html, '<button id="runtimeBtn"', '</div>')
    # Only reproduce the inert follower viewer, never the hardware controls.
    begin = html.index('<section id="follower">')
    viewer = html[begin:html.index('</section>', begin) + len('</section>')]
    heading = ('<section id="yam" class="page inner" hidden><div class="heading">'
               '<h2 data-t="YAM follower|YAM 从臂"></h2><a class="link" href="#download" '
               'data-t="Ubuntu app ↗|安装应用 ↗"></a></div>')
    html = replace_block(html, '<section id="yam"', '<section id="guide"', heading + viewer + '</section>\n' + downloads)
    html = replace_block(html, '<dialog id="modal">', '<script src="model/yam.js">')
    html = html.replace('<script src="station.js"></script>', '').replace(' &nbsp; / &nbsp; RC5','')
    licenses = '\n\n'.join((web / name).read_text(encoding='utf-8') for name in ('../NOTICE', '../runtime/vendor/I2RT-LICENSE', 'model/MODEL.md', 'model/THIRD_PARTY.txt', '../runtime/LICENSE'))
    html = html.replace('<div id="credits"></div>', '<div id="credits"><details><summary data-t="Model credits and licenses|模型来源与许可"></summary><pre>'+escape(licenses)+'</pre></details></div>')
    html = customer_portal(html, args.download_base)
    if html.count(f'href="{args.download_base}/et102m-ubuntu-amd64.deb"') != 2:
        raise ValueError('Homepage and installation guide must link to the same Ubuntu package.')
    if ('data-job=' in html or 'station.js' in html or html.count('et102m://open') != 2
            or '127.0.0.1' in html or 'localhost' in html or '/api/' in html):
        raise ValueError('Review the public shell before deployment.')
    files = {
        'index.html': html,
        'app.js': offline_js((web / 'app.js').read_text(encoding='utf-8')),
        'guides.js': public_guides((web / 'guides.js').read_text(encoding='utf-8')),
        'style.css': (web / 'style.css').read_text(encoding='utf-8') + '\n' + (HERE / 'landing.css').read_text(encoding='utf-8')
          + '\n@media(min-width:761px) and (max-width:1030px){nav{position:static;transform:none;gap:16px}}@media(max-width:360px){nav{gap:4px}nav a{font-size:12px}}\n',
        '.nojekyll': ''
    }
    (out / 'model').mkdir(parents=True)
    for name, content in files.items():
        (out / name).write_text(content, encoding='utf-8')
    for name in ('model/arm.js', 'model/yam.js', 'model/follower.js', 'model/THIRD_PARTY.txt', 'model/MODEL.md', 'mark.svg'):
        shutil.copyfile(web / name, out / name)
    print(f'Generated {out} with asset links at {args.download_base}. Provide the .deb and SHA256SUMS at that location.')


if __name__ == '__main__':
    main()
