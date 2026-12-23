import pymupdf as fitz
import pytest
from playwright.sync_api import expect

from test_browser import browser, services


@pytest.fixture
def recovery_page(browser, services):
    base, _, model_calls = services
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    attempts = []
    paragraphs = {}
    errors = []
    failure = {'persistent': False}
    page.on('pageerror', lambda error: errors.append(str(error)))

    def document_response(response):
        if response.request.method == 'POST' and response.url == base + '/api/documents':
            document = response.json()
            paragraphs.update({
                item['id']: item
                for item in document.get('translationParagraphs', document['paragraphs'])
            })

    def translate(route):
        if route.request.method != 'POST':
            route.continue_()
            return
        paragraph_id = route.request.post_data_json['paragraphId']
        attempts.append(paragraph_id)
        if failure['persistent'] or len(attempts) == 1:
            route.abort('connectionreset')
        else:
            route.fulfill(json={
                'text': '模拟译文',
                'sourceHash': paragraphs[paragraph_id]['translationSourceHash'],
                'cached': False,
            })

    def enable_local(route):
        response = route.fetch()
        route.fulfill(response=response, body=response.text().replace("location.port==='8766'", 'true'))

    page.on('response', document_response)
    page.route('**/translate', translate)
    page.route('**/static/app.js*', enable_local)
    page.add_init_script("localStorage.setItem('local.ahead', '0')")
    page.goto(base)
    page.wait_for_selector('#parallel-tab')
    page.evaluate("""() => {
        window.recoveryStatuses = [];
        new MutationObserver(records => {
            for (const record of records)
                for (const node of record.addedNodes)
                    window.recoveryStatuses.push(node.textContent);
        }).observe(document.querySelector('#side-status'), {childList: true});
    }""")
    yield page, attempts, failure, errors, model_calls
    page.close()


def upload_paragraph(page):
    pdf = fitz.open()
    pdf.new_page().insert_text((70, 170), 'This research paragraph tests translation recovery.')
    payload = pdf.tobytes()
    pdf.close()
    page.set_input_files('#file-input', {
        'name': 'recovery.pdf', 'mimeType': 'application/pdf', 'buffer': payload,
    })
    expect(page.locator('#side article')).to_have_count(1, timeout=20000)


def test_dropped_translation_recovers_without_pausing(recovery_page):
    page, attempts, _, errors, model_calls = recovery_page
    upload_paragraph(page)

    expect(page.locator('#side-text')).to_contain_text('模拟译文', timeout=30000)
    expect(page.locator('#side-status')).to_contain_text('已完成 1 / 1')
    expect(page.locator('#side-status')).to_contain_text('就绪')
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert not any('已暂停' in status for status in page.evaluate('window.recoveryStatuses'))
    assert not errors
    assert model_calls['translation'] == 0


def test_persistent_network_failure_pauses_with_local_diagnostic(recovery_page):
    page, attempts, failure, errors, model_calls = recovery_page
    failure['persistent'] = True
    upload_paragraph(page)

    expect(page.locator('#side-status')).to_contain_text('已暂停', timeout=30000)
    expect(page.locator('#side-text')).to_contain_text('本地阅读器')
    expect(page.locator('#side-text')).not_to_contain_text('Failed to fetch')
    count = len(attempts)
    assert count == 3 and len(set(attempts)) == 1
    page.wait_for_timeout(1500)
    assert len(attempts) == count
    failure['persistent'] = False
    page.click('#hold')
    expect(page.locator('#side-text')).to_contain_text('模拟译文')
    expect(page.locator('#side-status')).to_contain_text('已完成 1 / 1')
    assert attempts == [attempts[0]] * 4
    assert not errors
    assert model_calls['translation'] == 0
