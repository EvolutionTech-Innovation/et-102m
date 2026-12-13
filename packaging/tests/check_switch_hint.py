"""Replay completed read-only checks. No control requests or hardware."""
import os
from pathlib import Path
import sys

from check_teleop_ui import Fixture, ORIGIN, sync_playwright


class CompletedCheck(Fixture):
    def wizard(self):
        status = super().wizard()
        status['lines'] = ['ET_SWITCH left momentary latching',
                           'ET_SWITCH right momentary unclear']
        return status


def check(browser, lang, left, right):
    page = browser.new_page(locale=lang, viewport={'width': 1360, 'height': 900})
    fixture = CompletedCheck(page, Path(sys.argv[1]))
    fixture.mode, fixture.action, fixture.side = 'done', 'check', 'both'
    page.goto(ORIGIN + '#yam')
    page.wait_for_selector('#wstep')
    result = page.inner_text('#wstep')
    assert left in result and right in result, result
    page.click('[data-job="trial"]')
    assert left in page.inner_text('#wexplain')
    assert right not in page.inner_text('#wexplain')
    page.select_option('#wside', 'right')
    assert left not in page.inner_text('#wexplain')
    assert right in page.inner_text('#wexplain')
    assert not page.is_checked('#wconfirmed')
    assert not fixture.posts and not fixture.errors
    page.close()


if __name__ == '__main__':
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=os.environ.get('ET_CHROME') or None,
                               args=['--disable-webgl'])
        check(b, 'zh-CN', '自锁式', '信号不明确')
        check(b, 'en', 'Latching', 'Unclear signal')
        b.close()
    print('PASS EN/ZH check hints, side isolation and no automatic control requests')
