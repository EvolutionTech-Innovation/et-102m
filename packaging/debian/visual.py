"""Add a read-only YAM viewer to a previously checked kit or the static site."""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / 'yam'

def integrate(data, public=False):
    out = dict(data)
    def read(file):
        return (ROOT / file).read_text()
    def get(path):
        return out["web/" + path].decode()
    def put(path, text):
        out["web/" + path] = text.encode()
    def change(file, old, new):
        raw = get(file)
        if raw.count(old) != 1:
            raise ValueError(f"Update viewer integration for {file}, {old}")
        put(file, raw.replace(old, new))
    src = get('model/arm.js')
    start = src.index('// THREE.js r180')
    end = src.index('// Pre-baked ET-102M display mesh')
    put('model/arm.js', src[:start] + 'const T = window.YTHREE;\n' + src[end:])
    put('model/yam.js','\n;\n'.join(read(name) for name in ('yam-three.js','yam.js','fallback.js')))
    put('model/follower.js',read('follower.js'))
    put('style.css',get('style.css')+'\n'+read('follower.css'))
    change('index.html','<script src="model/arm.js">','<script src="model/yam.js"></script><script src="model/arm.js">')
    change('index.html','<script src="app.js"></script>','<script src="app.js"></script><script src="model/follower.js"></script>')
    if public:
        change('app.js', "['guide','diagnostics','download']", "['guide','diagnostics','download','yam']")
        change('index.html', '<a href="#download" data-t="Ubuntu|安装">', '<a href="#yam">YAM</a><a href="#download" data-t="Ubuntu|安装">')
        heading = ('<section id="yam" class="page inner" hidden><div class="heading">'
            '<h2 data-t="YAM follower|YAM 从臂"></h2><a class="link" href="#download" '
            'data-t="Ubuntu app ↗|安装应用 ↗"></a></div>')
        change('index.html', '<section id="download"',heading+read('follower.html')+'</section>\n<section id="download"')
        put('style.css',get('style.css')+'\n@media(min-width:761px) and (max-width:1030px){nav{position:static;transform:none;gap:16px}}@media(max-width:360px){nav{gap:4px}nav a{font-size:12px}}\n')
    else:
        change('index.html','<div class="yboard">', read('follower.html')+'\n<div class="yboard">')
        change('station.js', '  renderSession();', '''  renderSession();
  // Rendering must not block the stop UI or cancel polling on a graphics error.
  try{window.ETFollower?.update(state,live,local&&ready&&!failCount&&!busy&&!dev?.inspection)}
  catch(e){console.error('Follower display',e)}
''')
        out['SHA256SUMS']=''.join(f"{hashlib.sha256(data).hexdigest()}  {path}\n" for path,data in sorted(out.items()) if path!='SHA256SUMS').encode()
    return out
