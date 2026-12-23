# Usage: fork_test.py <firefox> <xpi>
# In permanent private mode: is an ad server blocked, and is the next launch
# still fast when the browser is closed while filter lists are being updated?

import json
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import WebDriverException

firefox, xpi = sys.argv[1:]
UUID = '7d8c1a52-3b0e-4f6d-9c41-5a2e8f0b6d13'

with zipfile.ZipFile(xpi) as z:
    manifest = json.loads(z.read('manifest.json'))
addon_id = manifest['browser_specific_settings']['gecko']['id']

profile = Path(tempfile.mkdtemp())
(profile / 'extensions').mkdir()
shutil.copyfile(xpi, profile / 'extensions' / f'{addon_id}.xpi')
(profile / 'extension-preferences.json').write_text(json.dumps({
    addon_id: { 'permissions': [ 'internal:privateBrowsingAllowed' ], 'origins': [] },
}))
prefs = {
    'browser.privatebrowsing.autostart': True,
    'extensions.autoDisableScopes': 0,
    'extensions.startupScanScopes': 15,
    'extensions.webextensions.uuids': json.dumps({ addon_id: UUID }),
    'xpinstall.signatures.required': False,
}


def launch():
    options = webdriver.FirefoxOptions()
    options.binary_location = firefox
    options.add_argument('-headless')
    options.add_argument('-profile')
    options.add_argument(str(profile))
    for name, value in prefs.items():
        options.set_preference(name, value)
    # Opening pages of an extension requires system access
    service = webdriver.FirefoxService(service_args=[ '--allow-system-access' ])
    driver = webdriver.Firefox(options=options, service=service)
    driver.set_script_timeout(60)
    return driver


def open_support_page(driver):
    with driver.context(driver.CONTEXT_CHROME):
        driver.execute_script('''
            gBrowser.selectedBrowser.fixupAndLoadURIString(arguments[0], {
                triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(),
            });
        ''', f'moz-extension://{UUID}/support.html')
    time.sleep(2)


def send(driver, message):
    return driver.execute_async_script('''
        const [ message, done ] = arguments;
        vAPI.messaging.send('dashboard', JSON.parse(message)).then(r => done(JSON.stringify(r ?? null)));
    ''', json.dumps(message))


def ready(driver):
    for _ in range(120):
        try:
            open_support_page(driver)
            data = json.loads(send(driver, { 'what': 'getSupportData' }))
            if data['filterset (summary)']['network'] > 10000:
                return data
            error = data
        except WebDriverException as reason:
            error = reason
        time.sleep(1)
    raise SystemExit(f'Not ready: {error}')


def last_updated(driver, list_key):
    lists = json.loads(send(driver, { 'what': 'getLists' }))
    return lists['cache'][list_key].get('writeTime', 0)


def check(name, result):
    print('OK  ' if result else 'FAIL', name, flush=True)
    if not result:
        raise SystemExit(1)


def is_blocking(driver):
    try:
        driver.get('https://ad.doubleclick.net/')
    except WebDriverException:
        pass
    return driver.current_url.startswith(f'moz-extension://{UUID}/document-blocked.html')


driver = launch()
print(json.dumps(ready(driver)))
check('version', driver.execute_script('return browser.runtime.getManifest().version') == manifest['version'])
check('ad server blocked', is_blocking(driver))
time.sleep(45)
driver.quit()

driver = launch()
check('saved filters are used', '(selfie)' in json.dumps(ready(driver)))
check('ad server blocked', is_blocking(driver))
ready(driver)
before = last_updated(driver, 'easylist')
send(driver, { 'what': 'listsUpdateNow', 'assetKeys': [ 'easylist' ] })
for _ in range(120):
    time.sleep(0.5)
    updated = last_updated(driver, 'easylist') > before
    if updated:
        break
driver.quit()
check('filter list updated', updated)

driver = launch()
check('saved filters are used after an interrupted update', '(selfie)' in json.dumps(ready(driver)))
check('ad server blocked', is_blocking(driver))
driver.quit()
