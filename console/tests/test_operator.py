"""End-to-end PTY tests. The test CLI can only write temporary JSON and text."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import wizard

FAKE = r"""
import json, os, select, sys, time
from pathlib import Path
base = Path.cwd().parent
assert sys.argv[1:] == ["adapt","--side","both","--run","--recover"]
assert sys.stdin.isatty()
sid = os.environ["ET_SESSION_ID"]
assert len(sid)==32
assert input("Type ENABLE to confirm. ")=="ENABLE"
print("FOLLOWING. Park and support before Ctrl+C. Torque will switch off.",flush=True)
i=0
def snapshot(state):
    global i
    i+=1
    row=dict(state=state, samples=i, button="off", yam=dict(position=[0.,0.,0.,0.,0.,0.,0.3],
        sequence=i,monotonic_ns=time.monotonic_ns(),temperature_c=[27]*7))
    if state == "return_wait": row["return_ready"]=True
    info=dict(schema=1,session=sid,mode="start",timestamp=time.time(),stamp=time.monotonic(),
              state=state,sides=dict(left=row,right=row))
    if (base/'stale').exists(): info['stamp']-=9
    if (base/'wrong').exists(): info['session']='unrelated'
    (base/'tmp.json').write_text(json.dumps(info))
    (base/'tmp.json').replace(base/'hd-status.json')
def wait(command):
    state="paused" if command=="resume" else "running"
    token=("a" if command=="resume" else "b")*32
    if command=="park" and (base/'park').exists():
        state="return_wait"
        token="c"*32
    snapshot(state)
    print("ET_CONTROL",command,token,flush=True)
    while not select.select([sys.stdin],[],[],.04)[0]:
        snapshot(state)
    line=sys.stdin.readline().strip()
    assert line==command.upper()+" "+token
    (base/command).write_text(line)
    print("ET_CONTROL clear",flush=True)
try:
    if not (base/'normal').exists():
        print("Input gap. BOTH targets frozen. Support arms, stop and inspect cables.",flush=True)
        wait("resume")
        print("ET_RESUMED",flush=True)
    wait("park")
    print("ET_PARKING",flush=True)
    if (base/'interrupt').exists():
        print("ET_PARK_WAIT",flush=True)
        wait("park")
        print("ET_PARKING",flush=True)
    for _ in range(5):
        snapshot('parking')
        time.sleep(.05)
    snapshot("stopped")
    print("ET_PARKED",flush=True)
except KeyboardInterrupt:
    (base/"direct").write_text("direct")
"""


class Operator(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        rt=self.root/"runtime"
        py=rt/".venv/bin/python"
        py.parent.mkdir(parents=True)
        py.symlink_to(sys.executable)
        (rt/"evt.py").write_text(FAKE)
        shutil.copyfile(wizard.ROOT/"wizard.py",self.root/"wizard.py")
        for k,v in (("ROOT",self.root),("RUNTIME",rt),("LOCK",self.root/"hardware.lock")):
            patcher=patch.object(wizard,k,v)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.w=wizard.Wizard()
        self.addCleanup(self.w.close)

    def wait(self, **fields):
        end=time.monotonic()+5
        while time.monotonic()<end:
            snap=self.w.status()
            if all(snap[k]==v for k,v in fields.items()):
                return snap
            time.sleep(.01)
        self.fail(str(snap))

    def start(self):
        sid=self.w.submit(dict(action="restart",side="both"))['id']
        prompt=self.wait(state="prompt")["prompt"]
        self.assertEqual(prompt["key"],"enable")
        self.w.submit(dict(action="answer",id=sid,nonce=prompt["nonce"],value="ENABLE"))
        return sid

    def wait_feedback(self, command):
        # Wait for a fresh published heartbeat as the browser would. Never
        # repeat a submitted action, even under extreme scheduling jitter.
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if self.w._fresh('paused' if command == 'resume' else 'running'):
                return
            time.sleep(.01)
        self.fail('No fresh synthetic feedback for ' + command)

    def body(self, command):
        s=self.wait(control=command)
        self.wait_feedback(command)
        self.assertFalse(any('ET_CONTROL' in line for line in s['lines']))
        return dict(action=command,id=s['id'],nonce=s['control_nonce'],value=command.upper())

    def trial(self, complete=False):
        fake=FAKE.replace('["adapt","--side","both","--run","--recover"]','["trial","--side","right"]')
        fake=fake.replace('mode="start"', 'mode="trial"').replace('dict(left=row,right=row)', 'dict(right=row)')
        trailer=('assert input("All joints, signs, grip, hold, left/right and shutdown verified? Type PASS. ")=="PASS"'
                 if complete else 'print("ET_TRIAL_UNVERIFIED",flush=True)')
        (self.root/'runtime/evt.py').write_text(fake.replace('except KeyboardInterrupt:', '    '+trailer+'\nexcept KeyboardInterrupt:'))
        (self.root/'normal').touch()
        sid=self.w.submit(dict(action='trial',side='right'))['id']
        prompt=self.wait(state="prompt")["prompt"]
        self.w.submit(dict(action="answer",id=sid,nonce=prompt["nonce"],value="ENABLE"))
        return self.body("park")

    def test_trial_return_incomplete(self):
        park=self.trial()
        with self.assertRaises(wizard.WizardError):
            self.w.submit(dict(park, action="resume", value="RESUME"))
        self.w.submit(park)
        result=self.wait(active=False)
        self.assertEqual('done',result['state'],result)
        self.assertTrue(result['parked'] and result['unverified_return'])

    def test_trial_return_pass_still_required(self):
        park=self.trial(True)
        self.w.submit(park)
        result=self.wait(state='prompt')
        self.assertTrue(result['parked'] and not result['unverified_return'])
        self.assertEqual(result['prompt']['key'], 'pass')
        self.w.submit(dict(action='answer',id=park['id'],nonce=result['prompt']['nonce'],value='PASS'))
        self.wait(state='done')

    def test_return_wait_requires_explicit_confirmation_and_new_token(self):
        (self.root/'normal').touch()
        (self.root/'interrupt').touch()
        self.start()
        original=self.body('park')
        self.w.submit(original)
        snap=self.wait(state="return_wait",control="park")
        with self.assertRaises(wizard.WizardError):
            self.w.submit(original)
        self.assertEqual((self.root/'park').read_text(),'PARK '+original['nonce'])
        self.w.submit(dict(original,nonce=snap['control_nonce']))
        self.assertTrue(self.wait(state="done")["parked"])

    def test_no_replay_no_second_enable(self):
        self.start()
        resume=self.body('resume')
        for invalid in (dict(resume,id='old'),dict(resume,action='park'),dict(resume,nonce='stale'),
                        dict(resume,value='RESUME\nPARK'),dict(resume,extra='bad')):
            with self.assertRaises(wizard.WizardError):
                self.w.submit(invalid)
        self.assertFalse((self.root/'resume').exists())
        self.wait_feedback('resume')
        self.w.submit(resume)
        with self.assertRaises(wizard.WizardError):
            self.w.submit(resume)
        park=self.body('park')
        self.assertEqual(park['id'],resume['id'])
        self.w.submit(park)
        with self.assertRaises(wizard.WizardError):
            self.w.submit(park)
        self.assertTrue(self.wait(state="done")["parked"])

    def test_stale_or_unrelated_feedback(self):
        self.start()
        cmd=self.body('resume')
        for marker in ('stale','wrong'):
            flag=self.root/marker
            flag.touch()
            for _ in range(200):
                data=json.loads((self.root/'hd-status.json').read_text())
                if marker=='wrong' and data['session']=='unrelated': break
                if marker=='stale' and time.monotonic()-data['stamp']>=9: break
                time.sleep(.01)
            else: self.fail(marker)
            with self.assertRaises(wizard.WizardError):
                self.w.submit(cmd)
            flag.unlink()
        self.assertFalse((self.root/'resume').exists())

    def test_direct_stop_has_no_return(self):
        (self.root/'normal').touch()
        sid=self.start()
        self.body('park')
        self.w.submit(dict(action='stop',id=sid))
        result=self.wait(active=False)
        self.assertFalse(result['parked'])
        self.assertFalse((self.root/'park').exists())
        self.assertTrue((self.root/'direct').exists())

    def test_incomplete_return_never_reports_success(self):
        (self.root/'normal').touch()
        rt=self.root/'runtime/evt.py'
        rt.write_text(FAKE.replace('print("ET_PARKED",flush=True)','pass'))
        self.start()
        self.w.submit(self.body('park'))
        self.assertIn("unconfirmed",self.wait(state='error')['error'])

    def test_rejected_request_is_not_repeated(self):
        rt=self.root/'runtime/evt.py'
        rt.write_text(FAKE.replace('print("ET_RESUMED",flush=True)',
           'print("ET_RESUME_FAILED",flush=True)\n        time.sleep(5)'))
        self.start()
        self.w.submit(self.body('resume'))
        self.assertFalse(self.wait(state="paused")["control_nonce"])
