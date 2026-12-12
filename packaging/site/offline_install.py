"""Installation shortcuts for the standalone viewer beside the Ubuntu/ directory."""
import json
from pathlib import Path

from build_site import CTA, replace_block

HERE = Path(__file__).resolve().parent
BASE = "./Ubuntu/downloads"
PACKAGE = BASE + "/et102m-ubuntu-amd64.deb"


def patch_portable(files):
    # Only the standalone page points at the sibling package, never the installed app.
    output = dict(files)
    page = output["web/index.html"].decode()
    page = replace_block(page, '<div class="go">', '\n</div>', CTA.replace('@base@', BASE))
    page = page.replace('href="http://127.0.0.1:8791/#yam" target="_blank" rel="noopener noreferrer"',
                        'href="et102m://open"')
    page = page.replace('<a class="primary" id="openConsole"',
                        f'<a class="primary" download href="{PACKAGE}" data-t="Download for Ubuntu|一键下载 Ubuntu 版"></a>'
                        '<a class="link" id="openConsole"')
    page = replace_block(page, '<div id="offline" hidden>', '<div id="online" hidden>',
                         '<div id="offline" hidden><p data-t="To scan USB, open ET-102M on the connected Ubuntu computer.|扫描 USB 时，请在连接设备的 Ubuntu 电脑上打开 ET-102M。"></p>'
                         '<a class="link" href="#install" data-t="Installation guide|安装指南"></a></div>\n')
    if page.count(PACKAGE) != 2 or page.count('et102m://open') != 2:
        raise ValueError("Check the offline installer buttons.")
    output["web/index.html"] = page.encode()
    output["web/style.css"] += b'\n' + (HERE / "landing.css").read_bytes()
    guides = json.loads(output["web/guides.js"].decode().split('=', 1)[1].strip().rstrip(';'))
    for key, source in guides.items():
        if key == 'en':
            begin = '<p>Extract the full kit'
            text = f"""<p><a download href="{PACKAGE}">Download ET-102M for Ubuntu</a> on the workstation. The same package works on Ubuntu 22.04 and 24.04 LTS for Intel / AMD 64-bit. Open the .deb with the system software installer, choose Install and confirm the prompt. Stay online for any missing system components.</p>
<p>Open <b>ET-102M</b> from Applications or <a href="et102m://open">open the local console</a>. Allow the browser to launch ET-102M if prompted. The app checks the Ubuntu version and sets up the matching environment on first launch. Follow the local connection and pairing guide.</p>
<p>This page works offline for previews. Its download link requires the adjacent <code>Ubuntu/downloads</code> folder. If you only received this page, request the installer from Evolution Tech.</p>"""
        else:
            begin = '<p>在连接机械臂的电脑上完整解压套件'
            text = f"""<p>在连接机械臂的电脑上<a download href="{PACKAGE}">一键下载 Ubuntu 版</a>。Ubuntu 22.04 和 24.04 LTS 的 Intel / AMD 64 位电脑共用这一个文件。用系统软件安装器打开 .deb，点<b>安装</b>，按系统提示确认。安装期间请联网，以便系统补齐必要组件。</p>
<p>从应用菜单启动 <b>ET-102M</b>，或点<a href="et102m://open">打开本机控制台</a>。如浏览器询问，请确认打开应用。首次启动会自动识别系统版本并配置相应环境。之后按本机控制台指引检查连接和配对。</p>
<p>单独复制此 HTML 也能查看三维演示。离线下载需要同目录下的 <code>Ubuntu/downloads</code> 文件夹。只有网页时，请向自然选择索取安装文件。</p>"""
        source = replace_block(source, begin, '</details>', text + '\n')
        source = source.replace('href="#teleop"', 'href="et102m://open"')
        guides[key] = source.replace(' Only then press <kbd>Ctrl+C</kbd> in the service terminal to exit.', '').replace('确认停稳后，才可在服务终端按 <kbd>Ctrl+C</kbd> 退出。','')
    output["web/guides.js"] = ('window.ET_GUIDES=' + json.dumps(guides, ensure_ascii=False, indent=2) + ';\n').encode()
    return output
