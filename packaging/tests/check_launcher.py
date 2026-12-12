"""Unpack and test the application and injected desktop opener as an unprivileged user."""
import argparse
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time


def status(port, path="/api/status", headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request('GET', path, headers=headers or {})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def check(args, tmp):
    version = args.version
    root = Path(tmp)
    stage = root / 'root'
    home = root / "home"
    home.mkdir()
    if args.deb:
        subprocess.run(["dpkg-deb", "-x", str(args.deb), stage], check=True)
        app = stage / 'opt/evolution-tech/et-102m'
        launcher = stage / 'usr/bin/et102m'
        entry = stage / 'usr/share/applications/et102m.desktop'
    else:
        app = args.fixture.resolve()
        launcher = args.launcher / 'et102m'
        entry = args.launcher / 'et102m.desktop'
    stub = root / 'xdg-open'
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$HOME/opened"\n')
    stub.chmod(0o755)
    os_file = root / 'os-release'
    os_file.write_text(f'ID=ubuntu\nVERSION_ID="{version}"\n')
    port = args.port
    code = launcher.read_text()
    for old, replacement in [('/opt/evolution-tech/et-102m', str(app)), ('/usr/bin/xdg-open', str(stub)),
                             ('/etc/os-release', str(os_file)), ('PORT = 8791', f'PORT = {port}'),
                             ('#!/usr/bin/python3', '#!'+str(args.python.absolute()))]:
        assert code.count(old) == 1, old
        code = code.replace(old, replacement)
    launch = root / 'et102m'
    launch.write_text(code)
    launch.chmod(0o755)
    env = dict(HOME=str(home), XDG_DATA_HOME=str(home / 'xdg'), XDG_CONFIG_HOME=str(home / 'cfg'),
               XDG_CACHE_HOME=str(home / 'cache'), PATH=os.environ['PATH'], LANG="C.UTF-8")
    handle = home / "opened"
    state = home / '.local/state/evolution-tech/et102m'
    log = state / 'launcher.log'
    menu = home / 'xdg/applications'
    menu.mkdir(parents=True)
    desktop = menu / 'et102m.desktop'
    desktop.write_text(entry.read_text().replace('/usr/bin/et102m', str(launch)))
    subprocess.run(['desktop-file-validate', desktop],env=env,check=True)
    subprocess.run(['update-desktop-database', menu],env=env,check=True)
    result = subprocess.check_output(['gio','mime','x-scheme-handler/et102m'],env=env,text=True)
    assert 'et102m.desktop' in result, result

    def call(*argv):
        return subprocess.run([launch,*argv],env=env,capture_output=True,timeout=60)
    for bad in ('et102m://open?enable=1','et102m://open#run','et102m://open/left','--enable','et102m://evil','et102m://open;whoami'):
        assert call(bad).returncode == 2
    assert not handle.exists()
    expected = os_file.read_text()
    other = "22.04" if version == "24.04" else "24.04"
    for invalid in ("ID=ubuntu\nVERSION_ID=26.04", "ID=debian\nVERSION_ID=22.04",
                    "ID=ubuntu\nVERSION_ID=../../xx", "ID=ubuntu\nVERSION_ID="+other, ""):
        os_file.write_text(invalid)
        reply = call()
        assert reply.returncode == 1 and b"Detected" in reply.stderr, reply
        assert not handle.exists() and not log.exists()
    os_file.write_text(expected)
    print(version, "unsupported OS, wrong Python and malformed profiles rejected", flush=True)
    start = time.monotonic()
    def run(*argv):
        proc = subprocess.Popen([launch,*argv],env=env)
        try:
            for _ in range(1200):
                if proc.poll() is not None:
                    raise RuntimeError('startup failure '+(log.read_text()[-1200:] if log.exists() else ''))
                if handle.exists() and handle.read_text().strip():
                    break
                time.sleep(.10)
            else:
                raise RuntimeError("timeout")
            assert handle.read_text().strip()==f"http://127.0.0.1:{port}/#teleop"
            c,s=status(port)
            assert c == 200 and not s['inspection']
            c,w=status(port,'/api/wizard',{'X-ET-Session':s['token']})
            assert c==200 and not w['active'], w
            c,d=status(port,'/api/devices',{'X-ET-Session':s['token']})
            assert c==200 and d['installed'], d
            assert status(port,'/api/devices')[0]==403
            assert status(port,'/api/status',{'Origin':'https://example.org'})[0]==403
            print(version,'launch in',round(time.monotonic()-start,2),'seconds, installed, idle, rejects foreign origin',flush=True)
            return proc,s['token']
        except BaseException:
            stop(proc)
            raise
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=8)
    proc,token=run()
    try:
        abi = {"22.04": "3.10", "24.04": "3.12"}[version]
        assert f"Ubuntu {version} • Python {abi} • amd64" in log.read_text()
        selected = (app / "profiles" / version / "wheelhouse.sha256").read_text()
        assert len(selected.splitlines()) == 23
        for row in selected.splitlines():
            assert row.split(maxsplit=1)[1]+": OK" in log.read_text(), row
        assert log.read_text().count(".whl: OK") == 23
        # Discover without running the suites a second time. Match the launcher's
        # working directories and selected environment, including new RC5 cases.
        kit = next((home / ".local/share/evolution-tech/et102m").glob("*/kit"))
        python = kit / "runtime/.venv/bin/python"
        counts = []
        for cwd, directory in ((kit / "runtime", "."), (kit, "tests")):
            discover = ("import sys, unittest; loader=unittest.TestLoader(); "
                        "suite=loader.discover(sys.argv[1]); "
                        "assert not loader.errors, loader.errors; print(suite.countTestCases())")
            count = subprocess.check_output([python, "-E", "-s", "-B", "-c", discover, directory],
                                            cwd=cwd, env=env, text=True, timeout=30)
            counts.append(int(count.strip().splitlines()[-1]))
        logged = [int(n) for n in re.findall(r"^Ran (\d+) tests? in ", log.read_text(), re.M)]
        assert min(counts) > 0 and counts == logged, (counts, logged)
        assert len(re.findall(r"^OK(?:$| \()", log.read_text(), re.M)) == len(counts)
        print(version, "runtime and desktop test counts", counts, flush=True)
        assert call('et102m://open/').returncode==0
        assert len(handle.read_text().splitlines()) == 2
        subprocess.run(['gio','open','et102m://open'], env=env,check=True)
        for _ in range(70):
            if len(handle.read_text().splitlines()) == 3:
                break
            time.sleep(.1)
        assert len(handle.read_text().splitlines()) == 3
        assert status(port)[1]['token']==token
        (state/'session.sha256').write_text('0'*64)
        assert call('et102m://open').returncode==1
        assert len(handle.read_text().splitlines())==3
        print(version,'GIO handler, repeat-open and identity check OK',flush=True)
    finally:
        stop(proc)
    handle.unlink()
    start = time.monotonic()
    proc,token2=run('et102m://open')
    stop(proc)
    assert token != token2
    handle.unlink()
    with socket.socket() as dummy:
        dummy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        dummy.bind(('127.0.0.1',port))
        dummy.listen()
        conflict=call()
        assert conflict.returncode==1 and 'is busy' in conflict.stderr.decode(),conflict
    assert not handle.exists()
    if args.repair:
        installed=next((home/'.local/share/evolution-tech/et102m').glob('*/kit/web/station.js'))
        before=hashlib.sha256(installed.read_bytes()).hexdigest()
        installed.write_text('bad copy')
        start=time.monotonic()
        proc,token=run('et102m://open')
        stop(proc)
        assert hashlib.sha256(installed.read_bytes()).hexdigest()==before
        print(version,'tampered file restored',flush=True)
    print(version,'passed',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--version',choices=['22.04','24.04'],required=True)
    p.add_argument('--port',type=int,default=18791)
    p.add_argument('--python',type=Path,required=True)
    p.add_argument('--deb',type=Path)
    p.add_argument('--fixture',type=Path)
    p.add_argument('--launcher',type=Path)
    p.add_argument('--repair',action='store_true')
    args=p.parse_args()
    with tempfile.TemporaryDirectory(prefix='et102m-test-') as tmp:
        check(args,tmp)
