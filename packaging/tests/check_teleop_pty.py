"""Use the shipping HTTP handler and wizard against a temporary PTY-only CLI."""
import argparse
import os
import sys
import threading
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright

def main():
    opt=argparse.ArgumentParser(description=__doc__)
    opt.add_argument("kit",type=Path)
    opt.add_argument("images",type=Path)
    opt.add_argument("--interrupt-return",action="store_true",help="Simulate a suspended return and require a second operator confirmation")
    args=opt.parse_args()
    root=args.kit.resolve()
    args.images.mkdir(parents=True,exist_ok=True)
    sys.path[:0]=[str(root),str(root/"tests")]
    import support, wizard, test_operator
    case=test_operator.Operator()
    with ExitStack() as stack:
        stack.callback(case.doCleanups)
        case.setUp()
        if args.interrupt_return:
            (case.root/'interrupt').touch()
        # Fail closed if the script is not the no-I/O simulator.
        assert wizard.RUNTIME.parent==case.root and (wizard.RUNTIME/"evt.py").read_text()==test_operator.FAKE
        stack.enter_context(patch.object(support,'STATE',case.root))
        for name in ['inventory','can_links']:
            stack.enter_context(patch.object(support,name,return_value=[]))
        stack.enter_context(patch.object(support,'run_scan',side_effect=AssertionError('No physical scan')))
        sides={key:dict(paired=True, verified=True, issues=[], leader_present=True, channel='can'+str(i),
                         grip_target=[0.,0.,.7,1.],grip_deg=[0.,1.,30.,60.],button="off",can_present=True)
               for i,key in enumerate(('left','right'))}
        stack.enter_context(patch.object(support,'adaptation_plan',return_value=dict(
            schema=1,ready=True,selected=list(sides),issues=[],sides=sides)))
        stack.enter_context(patch.object(wizard,'_devices',return_value=dict(ports=[dict(path='test-port',tty='mock0'),dict(path='test-port',tty='mock1')],
            cans=[dict(channel=side['channel'],serial='sim'+key,up=True) for key,side in sides.items()])))
        srv=support.console(0)
        thread=threading.Thread(target=srv.serve_forever,daemon=True)
        thread.start()
        stack.callback(srv.server_close)
        stack.callback(srv.shutdown)
        pw=stack.enter_context(sync_playwright())
        browser=pw.chromium.launch(executable_path=os.environ.get("ET_CHROME") or None,
                                   args=["--enable-unsafe-swiftshader"])
        stack.callback(browser.close)
        p=browser.new_page(viewport={'width':1440,'height':960},locale='zh-CN')
        p.set_default_timeout(13000)
        errors=[]
        posts=[]
        p.on("request",lambda r:posts.append(r.post_data_json["action"]) if r.method=='POST' else None)
        p.on("pageerror",lambda e: errors.append(str(e)))
        def capture(name):
            p.evaluate("window.scrollTo(0,0)")
            p.wait_for_timeout(420)
            p.screenshot(path=args.images/(name+'.png'),full_page=True)
        try:
            p.goto('http://'+srv.host+'/#teleop')
            p.wait_for_selector('#wrestart:enabled')
            assert not p.locator('a[href*=".deb"]').count()
            capture("daily")
            p.click('#wrestart')
            p.select_option('#wside','both')
            p.check('#wconfirmed')
            p.click('#wbegin')
            p.fill('#wanswer','ENABLE')
            p.click('#wreply')
            p.wait_for_selector('#wresume:visible')
            assert p.is_disabled('#wresume')
            capture('pause')
            p.check('#wcontrolConfirm')
            p.click('#wresume')
            p.wait_for_selector('#wpark:visible')
            assert p.is_disabled('#wpark')
            p.wait_for_selector('#follower[data-state="live"]')
            capture("following")
            assert srv.wizard.status()['state']=='running'
            p.reload()
            p.wait_for_selector('#wpark:visible')
            assert not p.is_checked('#wcontrolConfirm')
            p.check('#wcontrolConfirm')
            p.click('#wpark')
            if args.interrupt_return:
                p.locator("#wpark:visible").filter(has_text="继续回位").wait_for()
                assert not p.is_checked('#wcontrolConfirm')
                assert p.is_disabled('#wpark')
                capture('return-confirm')
                assert srv.wizard.status()['state']=='return_wait'
                assert posts.count('park')==1
                p.check('#wcontrolConfirm')
                p.click('#wpark')
            p.wait_for_selector('#sessionStrip',state='hidden')
            end=srv.wizard.status()
            assert end['state']=='done' and end['parked'] and not end['active'],end
            assert not errors,errors
            assert posts==['restart','answer','resume','park']+(['park'] if args.interrupt_return else []),posts
            print('PASS Chrome -> loopback -> PTY, requests',posts,'parked',end['parked'])
        except Exception:
            print('errors',errors,'requests',posts,'state',srv.wizard.status()['state'])
            capture('failure')
            raise
if __name__=='__main__':
    main()
