"""ET-102M operator UI tests. Playwright intercepts every request, including static files.

Usage:
    python3 -B tests/check_teleop_ui.py [--web /path/to/kit/web] [--images DIR] [--webgl]

All hardware responses and POST acknowledgements are fixtures. No service is started.
"""
import argparse
import os
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[2] / 'console' / 'web'
ORIGIN = 'http://127.0.0.1:45799/'
SESSION = 'f' * 32
TOKEN = 'fixture-only'


class Fixture:
    def __init__(self, page, web):
        self.web = web.resolve()
        self.page = page
        self.seq = 0
        self.buttons = {}
        self.posts = []
        self.errors = []
        self.mode = 'idle'
        self.action = 'restart'
        self.side = 'auto'
        self.started = time.time() - 1
        self.nonce = '1' * 32
        self.issue = ''
        self.readers = 0
        self.defer_park = False
        self.parked = False
        self.delayed = None
        self.inspection = False
        page.set_default_timeout(9000)
        page.on('pageerror', lambda error: self.errors.append(str(error)))
        page.on('console', lambda msg: self.errors.append(msg.text[:250]) if msg.type == 'error' else None)
        page.route('**/*', self.respond)

    def wizard(self):
        if self.mode == 'idle':
            return dict(id='', active=False, state='idle')
        offer = {'running': 'park', 'return_wait': 'park', 'paused': 'resume'}.get(self.mode, '')
        prompt = None
        if self.mode == 'prompt':
            prompt = dict(key='enable', nonce='e' * 32, expires=self.started + 200)
        if self.mode == 'paused' and self.action == 'trial':
            offer = {'release':'unlock', 'return':'park'}.get(self.issue, '')
        if self.issue == 'mismatch':
            offer = 'resume'
        return dict(id=SESSION, active=self.mode != 'done', action=self.action, side=self.side,
                    leader_shift=getattr(self,"leader_shift",{}),
                    state=self.mode, started=self.started, prompt=prompt, lines=[], parked=self.parked,
                    control=offer, control_nonce=self.nonce if offer else '',
                    error='Targets frozen. Support arms. Check the input and realign or stop.' if self.mode=='paused' else '')

    def snapshot(self):
        self.readers += 1
        if self.issue != 'frozen':
            self.seq += 1
        stamp = time.time() - (10 if self.issue == 'old' else 0)
        rows = {}
        for key, fraction in [('left', .82), ('right', .24)]:
            if self.side in ('left', 'right') and self.side != key:
                continue
            pos = [0, 1, 1.4, -.9, .3, .7, fraction]
            if self.issue == 'malformed' and key == 'left':
                pos = [0]
            rows[key] = dict(state='running' if self.issue == 'row' else self.mode, trial_action={'release':'unlock','return':'park'}.get(self.issue,''), trial_reason='ready' if self.issue in ('release','return') else 'feedback', button='locked' if self.issue in ('hold','release') else 'unlocked', samples=self.seq, command=[1] * 7,
                             return_ready=self.issue!='hold', return_reason='button',
                             lag_deg=[2,0,0,0,0,0], recovered=1, jaw_request=.25,
                             yam=dict(position=pos, sequence=self.seq, monotonic_ns=self.seq * 100000000))
        return dict(mode='trial' if self.action == 'trial' else 'start', timestamp=stamp,
                    state=self.mode, sides=rows)

    def respond(self, route):
        req = route.request
        if not req.url.startswith(ORIGIN):
            self.errors.append('Unexpected origin')
            return route.abort()
        name = urlparse(req.url).path.strip('/')
        if not name.startswith('api/'):
            path = (self.web / (name or 'index.html')).resolve()
            assert path.is_relative_to(self.web) and path.is_file() and req.method == 'GET', name
            return route.fulfill(path=path)
        if req.method == 'POST':
            assert name == 'api/wizard' and req.headers.get('x-et-session') == TOKEN
            payload = req.post_data_json
            self.posts.append(payload)
            action = payload['action']
            if action == 'restart':
                self.side = payload['side']
            self.mode = dict(pair='working', trial='prompt', restart='prompt', answer='running', resume='resuming',
                             unlock='paused', park='parking', stop='stopping', cancel='stopping')[action]
            if self.defer_park and action == 'park':
                self.delayed = (route, self.wizard())
                return
            return route.fulfill(json=self.wizard())
        assert req.method == 'GET'
        if name == 'api/status':
            if self.issue == 'offline':
                # Malformed application response simulates lost service, no real network error.
                return route.fulfill(content_type='application/json', body='invalid')
            return route.fulfill(json=dict(runtime=self.snapshot(), token=TOKEN, inspection=self.inspection))
        if name == 'api/wizard':
            return route.fulfill(json=self.wizard())
        if name == 'api/devices':
            return route.fulfill(json=dict(
                installed=True, busy=self.mode not in ('idle', 'done'), inspection=self.inspection,
                ports=[dict(path=f'/mock/usb{i}', tty=f'mock{i}') for i in range(2)],
                cans=[dict(channel=f'can{i}', serial=f'mock{i}', up=True) for i in range(2)]
            ))
        assert name == 'api/adapt', name
        sides = {key: dict(paired=True, verified=True, issues=[], leader_present=True, channel=f'can{i}')
                 for i, key in enumerate(('left', 'right'))}
        sides['left'].update(grip_deg=[0,2.248,24.8,56.2], grip_target=[0,0,.7,1])
        sides['right'].update(grip_deg=[-.5,1.732,20.5,55.3], grip_target=[0,0,.7,1])
        for side, mode in self.buttons.items():
            sides[side].update(paired=mode is not None, button=mode, verified=False)
        return route.fulfill(json=dict(schema=1, ready=True, selected=['left', 'right'], issues=[], sides=sides))

    def refresh(self, mode=None, issue=''):
        if mode:
            self.mode = mode
        self.issue = issue
        self.page.evaluate('window.stationUI.reload()')

    def capture(self, directory, name):
        p = self.page
        assert p.evaluate('document.body.scrollWidth<=innerWidth'), name
        assert not self.errors, self.errors
        if directory:
            p.screenshot(path=str(directory / (name + '.png')), full_page=True)


def pairing_modes(browser, args, locale):
    p = browser.new_page(locale=locale, service_workers='block')
    f = Fixture(p, args.web)
    f.buttons = dict(left=None, right=None)
    p.goto(ORIGIN + '#yam')
    p.click('[data-job="pair"]')
    p.wait_for_function("document.querySelector('#wbutton').value === 'latching'")
    assert p.input_value('#wside') == 'left'
    assert p.is_disabled('#wbutton') and not p.is_checked('#wchange')
    p.check('#wchange')
    p.select_option('#wbutton', 'momentary')
    p.evaluate('window.stationUI.refreshText()')
    assert p.input_value('#wbutton') == 'momentary'
    p.uncheck('#wchange')
    assert p.is_disabled('#wbutton') and p.input_value('#wbutton') == 'latching'
    p.select_option('#wside', 'right')
    assert p.is_disabled('#wbutton') and p.input_value('#wbutton') == 'latching'
    f.capture(args.images, 'new-default-'+locale)
    p.check('#wchange')
    p.select_option('#wbutton', 'off')
    p.click('#wback')
    p.click('[data-job="pair"]')
    assert p.input_value('#wbutton') == 'latching' and p.is_disabled('#wbutton')
    f.buttons = dict(left='momentary', right='off')
    p.reload()
    p.click('[data-job="pair"]')
    p.wait_for_function("document.querySelector('#wbutton').value === 'momentary'")
    assert p.is_disabled('#wbutton')
    p.check('#wchange')
    p.select_option('#wbutton', 'latching')
    p.evaluate('loadPlan()')
    assert p.input_value('#wbutton') == 'latching'
    p.select_option('#wside', 'right')
    assert p.input_value('#wbutton') == 'off' and p.is_disabled('#wbutton')
    p.select_option('#wside', 'left')
    assert p.input_value('#wbutton') == 'momentary' and not p.is_checked('#wchange')
    p.click('#wback')
    p.click('[data-job="trial"]')
    assert p.is_disabled('#whold')
    p.check('#wrenew')
    assert p.is_disabled('#whold') and not p.is_checked('#wchange')
    p.check('#wchange')
    p.select_option('#whold', 'latching')
    p.uncheck('#wchange')
    assert p.input_value('#whold') == '' and p.is_disabled('#whold')
    assert p.is_disabled('#wbegin') and not p.is_checked('#wconfirmed')
    assert not f.posts and not f.errors, f.errors
    p.close()


def submit_preferences(browser, args):
    for job, saved, change in [('pair', None, False), ('pair','momentary',False),
                               ('pair','latching',True), ('trial','latching',False),
                               ('trial','latching',True)]:
        p = browser.new_page(locale='en-US', service_workers='block')
        f = Fixture(p, args.web)
        f.buttons = dict(left=saved, right='latching')
        p.goto(ORIGIN+'#yam')
        p.click('[data-job="'+job+'"]')
        if job == 'pair':
            p.select_option('#wusb', '/mock/usb0')
            p.select_option('#wcan', 'mock0')
        else:
            p.check('#wrenew')
        if change:
            p.check('#wchange')
            p.select_option('#wbutton' if job=='pair' else '#whold', 'momentary')
        p.check('#wconfirmed')
        p.click('#wbegin')
        p.wait_for_timeout(180)
        assert len(f.posts)==1 and not f.errors, (f.errors, f.posts)
        body=f.posts[0]
        if job=='pair':
            assert body['button']==('momentary' if change else saved or 'latching')
            assert body.get('change_button')==('yes' if change else None)
        else:
            assert body['reference']=='renew'
            assert body.get('hold')==('momentary' if change else None)
        p.close()


def workflow(browser, args):
    p = browser.new_page(viewport={'width': 1366, 'height': 840}, locale='en', service_workers='block')
    f = Fixture(p, args.web)
    p.goto(ORIGIN)
    assert p.get_attribute('.go .tertiary', 'href') == '#teleop'
    p.click('.go .tertiary')
    p.wait_for_selector('#wrestart:enabled')
    p.wait_for_selector('#yf-pins button')
    assert p.locator('[data-job="pair"]').is_hidden()
    f.capture(args.images, 'teleop-start')
    p.click('#pairTab')
    p.wait_for_selector('[data-job="trial"]')
    assert p.url.endswith('#yam') and p.is_hidden('#wrestart')
    p.click('#teleopTab')
    p.click('#wrestart')
    assert p.input_value('#wside') == 'auto'
    assert p.is_disabled('#wbegin')
    p.check('#wconfirmed')
    p.select_option('#wside', 'both')
    assert not p.is_checked('#wconfirmed') and not f.posts
    p.check('#wconfirmed')
    p.click('#wbegin')
    p.wait_for_selector('#wanswer')
    assert f.posts == [dict(action='restart', side='both')]
    p.fill('#wanswer', 'enable')
    assert p.is_disabled('#wreply')
    p.fill('#wanswer', 'ENABLE')
    p.click('#wreply')
    p.wait_for_selector('#wpark')
    assert f.posts[-1] == dict(action='answer', id=SESSION, nonce='e'*32, value='ENABLE')
    assert p.is_disabled('#wpark') and p.is_enabled('#wquick')
    p.wait_for_selector('#follower[data-state="live"]')
    assert p.inner_text('#yf-rows button:last-child b') == '24.0%'
    p.click('#yf-sides button[value="left"]')
    assert p.inner_text('#yf-rows button:last-child b') == '82.0%'
    p.check('#wcontrolConfirm')
    p.click('#zh')
    assert p.is_disabled('#wpark')
    assert '解除主臂悬停' in p.inner_text('#wcontrolHint')
    f.capture(args.images, 'teleop-following')
    p.check('#wcontrolConfirm')
    f.nonce = '2' * 32
    f.refresh()
    p.wait_for_selector('#wpark:disabled')
    assert not p.is_checked('#wcontrolConfirm')
    for issue in ['mismatch', 'old', 'malformed', 'frozen', 'offline']:
        p.check('#wcontrolConfirm')
        f.refresh(issue=issue)
        p.wait_for_selector('#wcontrol', state='hidden')
        assert p.is_enabled('#wquick') and not p.is_checked('#wcontrolConfirm')
        f.refresh()
        p.wait_for_selector('#wpark:disabled')
        assert len(f.posts) == 2
    f.action = 'run'
    f.nonce = 'a' * 32
    f.refresh(mode='paused')
    p.wait_for_selector('#wresume:disabled')
    assert p.is_hidden('#wpark') and '暂停' in p.inner_text('#wstatus')
    assert p.get_attribute('#follower', 'data-state') != 'live'
    assert 'Targets frozen' not in p.inner_text('#wphysical')
    assert '手柄开度' in p.inner_text('#wcontrolHint')
    f.capture(args.images, 'teleop-paused')
    p.check('#wcontrolConfirm')
    p.click('#wresume')
    p.wait_for_selector('#wcontrol', state='hidden')
    assert f.posts[-1] == dict(action='resume', id=SESSION, nonce='a'*32, value='RESUME')
    assert len(f.posts) == 3
    f.nonce = 'b' * 32
    f.refresh(mode='running')
    p.wait_for_selector('#wpark:disabled')
    p.check('#wcontrolConfirm')
    f.defer_park = True
    p.click('#wpark')
    p.wait_for_selector('#wcontrol', state='hidden')
    assert f.posts[-1] == dict(action='park', id=SESSION, nonce='b'*32, value='PARK')
    # A deliberately delayed park response must never block or undo the direct stop.
    p.click('#wquick')
    p.wait_for_selector('#wquick:disabled')
    assert f.posts[-1] == dict(action='stop', id=SESSION)
    route, data = f.delayed
    route.fulfill(json=data)
    p.wait_for_function("document.getElementById('wstatus').textContent.includes('停止')")
    assert len(f.posts) == 5
    assert not f.errors, f.errors
    p.close()


def narrow(browser, args, width, lang):
    p = browser.new_page(viewport={'width': width, 'height': 760}, locale=lang, service_workers='block')
    f = Fixture(p, args.web)
    f.mode = 'paused'
    f.side = 'left'
    p.goto(ORIGIN + '#teleop')
    p.wait_for_selector('#wresume:disabled')
    f.capture(args.images, f'teleop-{width}')
    p.check('#wcontrolConfirm')
    p.click('#pairTab')
    p.wait_for_selector('#wcontrol', state='hidden')
    assert p.is_enabled('#wquick')
    p.click('#wlink')
    p.wait_for_selector('#wresume:disabled')
    f.action = 'trial'
    f.refresh(mode='running')
    p.wait_for_selector('#wcontrol', state='hidden')
    assert not f.posts
    f.action = 'run'
    f.refresh(mode='running')
    p.wait_for_selector('#wpark:disabled')
    p.check('#wcontrolConfirm')
    p.click('#wpark')
    p.wait_for_selector('#wcontrol', state='hidden')
    assert f.posts == [dict(action='park', id=SESSION, nonce=f.nonce, value='PARK')]
    p.wait_for_selector('#follower[data-state="live"]')
    assert ('回位反馈' if lang=='zh-CN' else 'Return feedback') in p.inner_text('#yf-mode')
    assert p.get_attribute('#yf-sides button[value="left"]', 'aria-pressed') == 'true'
    for issue in ['row', 'frozen', 'old']:
        f.refresh(issue=issue)
        p.wait_for_selector('#follower[data-state="stale"]')
        assert p.is_hidden('#wcontrol') and p.is_enabled('#wquick')
        f.refresh()
        p.wait_for_selector('#follower[data-state="live"]')
    f.parked = True
    f.refresh(mode='done')
    p.wait_for_selector('#sessionStrip', state='hidden')
    assert ('已回到本轮接合姿态' if lang=='zh-CN' else 'Return completed') in p.inner_text('#wstep')
    f.mode = 'idle'
    f.action = 'restart'
    f.inspection = True
    p.reload()
    p.wait_for_selector('#wintro')
    assert p.is_hidden('#wrestart') and len(f.posts) == 1
    assert not f.errors, f.errors
    p.close()


def leader_shift(browser, args, locale):
    p = browser.new_page(viewport={"width":1366,"height":840}, locale=locale,service_workers="block")
    f = Fixture(p,args.web)
    f.action,f.side,f.mode = "trial","left","working"
    f.leader_shift = {"left":dict(joint=6,degrees=3.5,phase="moving")}
    p.goto(ORIGIN+"#yam")
    p.wait_for_selector("#wshift")
    txt = p.inner_text("#wshift")
    assert "J6" in txt and "3.5°" in txt and ("稳住" if locale=="zh-CN" else "still") in txt, txt
    p.wait_for_function("document.getElementById('ymap').textContent.includes('24.8° = 70%')")
    f.capture(args.images,"leader-shift-"+locale)
    p.select_option("#ysel","right")
    p.wait_for_function("document.getElementById('ymap').textContent.includes('20.5° = 70%')")
    f.leader_shift["left"]["phase"]="steady"
    f.refresh()
    p.wait_for_selector('#wshift[data-steady="true"]')
    assert p.input_value("#ysel") == "right"
    f.leader_shift = {}
    f.refresh()
    p.wait_for_selector("#wshift",state="hidden")
    assert not f.posts and not f.errors
    p.close()

    p = browser.new_page(viewport={"width":390,"height":860},locale=locale,service_workers="block")
    f = Fixture(p,args.web)
    f.action,f.side,f.mode="restart","both","working"
    f.leader_shift={s:dict(joint=i,degrees=2.3,phase="moving") for i,s in enumerate(("left","right"),1)}
    p.goto(ORIGIN+"#teleop")
    p.wait_for_selector("#wshift")
    assert all(x in p.inner_text("#wshift") for x in ("J1","J2"))
    f.capture(args.images,"leader-shift-dual-"+locale)
    assert not f.posts and not f.errors
    p.close()


def trial_pause(browser, args, locale):
    p = browser.new_page(viewport={'width': 1366, 'height': 840}, locale=locale, service_workers='block')
    f = Fixture(p, args.web)
    f.action, f.side, f.mode = 'trial', 'left', 'paused'
    p.goto(ORIGIN + '#yam')
    p.wait_for_selector('#wpark:disabled')
    assert p.is_disabled('#wcontrolConfirm') and p.is_enabled('#wquick')
    f.refresh(issue='release')
    p.wait_for_selector('#wunlock:disabled')
    p.check('#wcontrolConfirm')
    assert p.is_disabled('#wpark')
    f.capture(args.images, 'trial-release-'+locale)
    p.click('#wunlock')
    p.wait_for_timeout(250)
    assert [r['action'] for r in f.posts] == ['unlock']
    f.nonce = 'c'*32
    f.refresh(issue='return')
    p.wait_for_selector('#wcontrolConfirm:enabled')
    assert p.is_disabled('#wpark') and not p.is_checked('#wcontrolConfirm')
    p.check('#wcontrolConfirm')
    f.refresh(issue='old')
    p.wait_for_selector('#wcontrolConfirm:disabled')
    assert p.is_disabled('#wpark') and p.is_hidden('#wunlock')
    f.nonce = 'd'*32
    f.refresh(issue='return')
    p.wait_for_selector('#wcontrolConfirm:enabled')
    assert not p.is_checked('#wcontrolConfirm')
    f.capture(args.images,'trial-recovered-'+locale)
    p.check('#wcontrolConfirm')
    p.click('#wpark')
    p.wait_for_selector('#wcontrol', state='hidden')
    assert [r['action'] for r in f.posts] == ['unlock','park']
    assert not f.errors, f.errors
    p.close()


def trial_return(browser, args):
    p = browser.new_page(viewport={'width': 1366, 'height': 840}, locale='zh-CN', service_workers='block')
    f = Fixture(p, args.web)
    f.action, f.side, f.mode = 'trial', 'right', 'running'
    p.goto(ORIGIN + '#yam')
    p.wait_for_selector('#wpark:disabled')
    assert p.is_visible('#wfall') and p.is_enabled('#wquick')
    for issue in ('old', 'hold'):
        p.check('#wcontrolConfirm')
        f.refresh(issue=issue)
        p.wait_for_selector('#wcontrol', state='hidden')
        assert not p.is_checked('#wcontrolConfirm') and p.is_enabled('#wquick')
        f.refresh()
        p.wait_for_selector('#wpark:disabled')
    f.capture(args.images, 'trial-return')
    p.check('#wcontrolConfirm')
    p.click('#wpark')
    p.wait_for_selector('#wcontrol', state='hidden')
    f.nonce='c'*32
    f.refresh(mode='return_wait',issue='hold')
    p.wait_for_function("document.querySelector('#wstep').textContent.includes('仍使能')")
    assert p.is_hidden('#wcontrol') and p.is_enabled('#wquick')
    p.wait_for_selector('#follower[data-state="live"]')
    assert '回位暂停' in p.inner_text('#yf-mode')
    f.capture(args.images, 'trial-return-wait')
    f.refresh()
    p.wait_for_selector('#wpark:disabled')
    f.capture(args.images,'trial-return-ready')
    assert '继续回位' in p.inner_text('#wpark') and not p.is_checked('#wcontrolConfirm')
    p.check('#wcontrolConfirm')
    p.click('#wpark')
    p.wait_for_selector('#wcontrol',state='hidden')
    p.click('#wquick')
    p.wait_for_timeout(300)
    assert [r['action'] for r in f.posts] == ['park','park','stop'], f.posts
    f.refresh(mode='idle')
    p.click('button[data-job="trial"]')
    p.select_option('#wside','right')
    p.click('#wretest')
    p.wait_for_url('**/#teleop')
    assert p.input_value('#wside')=='right' and p.is_disabled('#wbegin')
    assert not p.is_checked('#wconfirmed') and len(f.posts)==3
    assert not f.errors, f.errors
    p.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--web', type=Path, default=WEB)
    parser.add_argument('--images', type=Path)
    parser.add_argument('--webgl', action='store_true')
    args = parser.parse_args()
    if args.images:
        args.images.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('ET_CHROME') or None,
                                     args=['--enable-unsafe-swiftshader'] if args.webgl else ['--disable-webgl'])
        for locale in ('en', 'zh-CN'):
            pairing_modes(browser, args, locale)
        submit_preferences(browser, args)
        print('PASS  EN/ZH pairing defaults, manual choices and saved sides')
        trial_return(browser, args)
        for locale in ('en-US', 'zh-CN'):
            leader_shift(browser, args, locale)
            trial_pause(browser, args, locale)
        print('PASS  EN/ZH startup shift and side-specific grip preview')
        print('PASS  EN/ZH · trial pause · unlock · separate return confirmation')
        workflow(browser, args)
        narrow(browser, args, 320, 'en')
        narrow(browser, args, 390, 'zh-CN')
        browser.close()
    print('PASS  EN/ZH · restart · ENABLE · stale/lost link · resume · park · priority stop · trial · inspection')


if __name__ == '__main__':
    main()
