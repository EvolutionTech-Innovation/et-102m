"""Adapt the instructions and offline test fixture to the desktop package. Preserve all control code."""
import hashlib
import json
import re


def _virtual_reply_fixture(files):
    """Keep in-memory CAN responses deterministic on busy desktops."""
    key = "runtime/test_runtime.py"
    text = files[key].decode()
    start = text.index("    def test_actual_can_class_on_in_memory_bus(self):")
    end = text.index("\n    def ", start + 5)
    block = text[start:end]
    if ('bustype="virtual"' not in block or 'for status in (1, 1, 0):' not in block
            or block.count("thread.join()") != 1):
        raise ValueError("Review the in-memory CAN test")
    begin = block.index("            def answer():")
    finish = block.index("            try:", begin)
    # The original worker can miss a 10ms deadline under load, shifting the
    # three expected replies by one. Queue one reply per actual virtual send.
    block = block[:begin] + """            send = interface.bus.send
            statuses = iter((1, 1, 0))

            def answer(request, **kwargs):
                send(request, **kwargs)
                msg = fake.recv(timeout=0.4)
                self.assertIsNotNone(msg)
                messages.append(msg.arbitration_id)
                status = next(statuses)
                fake.send(can.Message(
                    arbitration_id=msg.arbitration_id + 16,
                    is_extended_id=False,
                    data=[16 * status + 1, 128, 0, 128, 8, 0, 26, 27],
                ))

            interface.bus.send = answer
""" + block[finish:]
    block = block.replace("        import threading\n", "").replace("                thread.join()\n", "")
    updated = text[:start] + block + text[end:]
    compile(updated, key, 'exec')
    files[key] = updated.encode()


def desktop_files(kit):
    files = dict(kit)
    _virtual_reply_fixture(files)
    book = json.loads(files['web/guides.js'].decode().split('=', 1)[1].strip().rstrip(';'))
    help_text = {
        'en': """<p>The Ubuntu app is installed. Open <b>ET-102M</b> from Applications, or choose <b>Open console</b> on the installation page. The first launch prepares a private environment and runs offline tests. Allow the browser to open the application if asked.</p>
<p>For the first setup, use <a href="#test">Connection checks</a> and then <a href="#pair">Pairing</a>. Opening the workspace does not enable the arms.</p>
<p>If serial access is denied, ask your workstation administrator to grant the operator serial access. On standard Ubuntu, an authorized operator can run this once from their own account, then sign out and back in after all sessions are safely stopped.</p>
<pre>sudo usermod -aG dialout "$USER"</pre>
<p>For startup problems see <code>~/.local/state/evolution-tech/et102m/launcher.log</code>. Keep this computer on a trusted desktop account. To reload after updating, safely finish all work and sign out and back in.</p>""",
        'zh': """<p>Ubuntu 版已安装。以后从应用菜单打开 <b>ET-102M</b>，或在安装页点<b>打开控制台</b>。首次启动会创建用户环境并执行离线自检。如浏览器询问，请确认打开应用。</p>
<p>第一次使用，请先<a href="#test">检查连接</a>，再<a href="#pair">配对标定</a>。打开控制台不会使能机械臂。</p>
<p>如果提示无串口权限，请让工作站管理员为操作员开通串口权限。在标准 Ubuntu 上，有管理权限的操作员可用自己的账号执行以下命令，安全停止所有会话后注销并重新登录。</p>
<pre>sudo usermod -aG dialout "$USER"</pre>
<p>启动失败时查看 <code>~/.local/state/evolution-tech/et102m/launcher.log</code>。请使用可信的专用桌面账户。升级后先安全结束工作，再注销并重新登录桌面。</p>"""
    }
    for lang, text in book.items():
        marker = '<p>Extract the full kit' if lang == 'en' else '<p>在连接机械臂的电脑上完整解压套件'
        before, sep, after = text.partition(marker)
        if not sep or '</details>' not in after:
            raise ValueError("Unexpected instructions")
        text = before + help_text[lang] + after[after.index('</details>'):]
        text = text.replace(' Only then press <kbd>Ctrl+C</kbd> in the service terminal to exit.', '')
        text = text.replace('确认停稳后，才可在服务终端按 <kbd>Ctrl+C</kbd> 退出。', '')
        if 'bash support.sh' in text or 'runtime/install.sh' in text:
            raise ValueError('Old instructions present')
        book[lang] = text
    files['web/guides.js'] = ('window.ET_GUIDES=' + json.dumps(book, ensure_ascii=False, indent=2) + ';\n').encode()
    page = files['web/index.html'].decode()
    page, count = re.subn(r'<details class="cli">.*?</details>', '''<div class="actions">
<a class="link" href="#install" data-t="Ubuntu help ↗|Ubuntu 使用帮助 ↗"></a>
<a class="link" href="#test" data-t="Check connections ↗|检查连接 ↗"></a>
<a class="link" href="#daily" data-t="Daily use ↗|日常操作 ↗"></a>
</div>''',page,flags=re.S)
    if count != 1:
        raise ValueError('Check the desktop help links')
    files['web/index.html'] = page.encode()
    files['SHA256SUMS'] = ''.join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        for name, data in sorted(files.items()) if name != 'SHA256SUMS').encode()
    return files
