import copy
import hashlib
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify


HERE = Path(__file__).resolve().parent
APP_ROOT = next(
    root for root in (HERE, HERE.parent, HERE / 'Ai4PDF-Local')
    if (root / 'app.py').exists()
)
sys.path.insert(0, str(APP_ROOT))

from recovery import register


@pytest.fixture
def recovery_app(tmp_path):
    doc_id = 'a' * 24
    folder = tmp_path / doc_id
    folder.mkdir()
    pdf = b'not-a-pdf-for-recovery-tests'
    (folder / 'original.pdf').write_bytes(pdf)
    document = {
        'id': doc_id,
        'pageCount': 2,
        'paragraphs': [
            {
                'id': 'p1-0',
                'page': 1,
                'text': 'alpha',
                'translationSource': 'alpha',
                'translationSourceHash': hashlib.sha256(b'alpha').hexdigest(),
            },
            {
                'id': 'p2-0',
                'page': 2,
                'text': 'beta',
                'translationSource': 'beta',
                'translationSourceHash': hashlib.sha256(b'beta').hexdigest(),
            },
        ],
    }
    saved = {
        'annotations': [{'id': 'keep'}],
        'messages': [{'role': 'user', 'content': 'keep private'}],
        'translations': {'简体中文:p1-0': '阿尔法'},
        'translationSources': {
            '简体中文:p1-0': document['paragraphs'][0]['translationSourceHash']
        },
        'page': 1,
    }
    writes = []
    app = Flask(__name__)
    app.config['TESTING'] = True

    def fail(message, code=400):
        return jsonify(error=message), code

    server = SimpleNamespace(
        app=app,
        LOCK=threading.RLock(),
        read_doc=lambda _doc_id: document,
        state=lambda _doc_id: saved,
        folder=lambda _doc_id: folder,
        write_json=lambda path, value: (
            writes.append(copy.deepcopy(value)),
            path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8'),
        )[-1],
        fail=fail,
    )

    @app.errorhandler(ValueError)
    def invalid(error):
        return fail(str(error))

    register(server)
    return SimpleNamespace(
        client=app.test_client(),
        doc_id=doc_id,
        document=document,
        saved=saved,
        writes=writes,
        pdf_sha256=hashlib.sha256(pdf).hexdigest(),
        path=f'/api/documents/{doc_id}/recovery',
    )


def export_payload(case, language='简体中文'):
    response = case.client.get(case.path, query_string={'language': language})
    assert response.status_code == 200
    return response.get_json()


def test_export_is_portable_and_excludes_stale_or_private_state(recovery_app):
    case = recovery_app
    stale = case.document['paragraphs'][1]
    case.saved['translations']['简体中文:' + stale['id']] = '过期译文'
    case.saved['translationSources']['简体中文:' + stale['id']] = '0' * 64
    case.saved['translationModels'] = {'简体中文:p1-0': 'local-model'}
    case.saved['anchor'] = {'page': 2, 'paragraphId': 'p2-0', 'offset': 0.5}

    response = case.client.get(case.path, query_string={'language': '简体中文'})
    payload = response.get_json()

    assert response.headers['Content-Disposition'].endswith('.zh.json"')
    assert payload == {
        'schemaVersion': 1,
        'pdfSha256': case.pdf_sha256,
        'language': '简体中文',
        'anchor': {'page': 2, 'paragraphId': 'p2-0', 'offset': 0.5},
        'paragraphs': [
            {
                'id': 'p1-0',
                'page': 1,
                'sourceHash': case.document['paragraphs'][0]['translationSourceHash'],
                'translation': '阿尔法',
                'model': 'local-model',
            }
        ],
    }
    assert 'messages' not in response.get_data(as_text=True)
    assert 'annotations' not in response.get_data(as_text=True)


def test_import_fills_gaps_replaces_stale_cache_and_is_idempotent(recovery_app):
    case = recovery_app
    first = case.document['paragraphs'][0]
    second = case.document['paragraphs'][1]
    case.saved['translations']['简体中文:p2-0'] = '旧缓存'
    case.saved['translationSources']['简体中文:p2-0'] = 'f' * 64
    payload = {
        'schemaVersion': 1,
        'pdfSha256': case.pdf_sha256,
        'language': '简体中文',
        'anchor': {'page': 2, 'paragraphId': second['id'], 'offset': 0.25},
        'paragraphs': [
            {
                'id': first['id'],
                'page': first['page'],
                'sourceHash': first['translationSourceHash'],
                'translation': '阿尔法',
            },
            {
                'id': second['id'],
                'page': second['page'],
                'sourceHash': second['translationSourceHash'],
                'translation': '贝塔',
                'model': 'portable-model',
            },
        ],
    }

    result = case.client.post(
        case.path, query_string={'language': '简体中文'}, json=payload
    )
    assert result.get_json() == {
        'imported': 1,
        'conflicts': 0,
        'anchor': payload['anchor'],
    }
    assert case.saved['translations']['简体中文:p2-0'] == '贝塔'
    assert case.saved['translationSources']['简体中文:p2-0'] == second['translationSourceHash']
    assert case.saved['translationModels']['简体中文:p2-0'] == 'portable-model'
    assert case.saved['annotations'] == [{'id': 'keep'}]
    assert case.saved['messages'][0]['content'] == 'keep private'

    repeated = case.client.post(
        case.path, query_string={'language': '简体中文'}, json=payload
    )
    assert repeated.get_json() == {
        'imported': 0,
        'conflicts': 0,
        'anchor': payload['anchor'],
    }


def test_import_persists_anchor_without_translation_changes(recovery_app):
    payload = export_payload(recovery_app)
    payload['anchor'] = {'page': 2, 'paragraphId': 'p2-0', 'offset': 0.75}
    result = recovery_app.client.post(recovery_app.path, json=payload)
    assert result.status_code == 200
    assert len(recovery_app.writes) == 1
    assert recovery_app.writes[0]['anchor'] == payload['anchor']
    assert recovery_app.writes[0]['page'] == 2


def test_import_reports_source_and_existing_translation_conflicts(recovery_app):
    case = recovery_app
    paragraph = case.document['paragraphs'][0]
    payload = export_payload(case)
    payload['paragraphs'][0]['translation'] = '冲突译文'
    response = case.client.post(case.path, json=payload)
    assert response.get_json()['imported'] == 0
    assert response.get_json()['conflicts'] == 1

    case.saved['translations'] = {}
    case.saved['translationSources'] = {}
    payload['paragraphs'][0]['sourceHash'] = '0' * 64
    response = case.client.post(case.path, json=payload)
    assert response.get_json()['imported'] == 0
    assert response.get_json()['conflicts'] == 1
    assert '简体中文:' + paragraph['id'] not in case.saved['translationSources']


@pytest.mark.parametrize(
    'change',
    [
        lambda payload: payload.update(pdfSha256='0' * 64),
        lambda payload: payload.update(schemaVersion=2),
        lambda payload: payload['anchor'].update(page=9),
        lambda payload: payload['anchor'].update(paragraphId='missing'),
        lambda payload: payload['anchor'].update(offset=-0.1),
        lambda payload: payload['paragraphs'][0].update(page=2),
        lambda payload: payload.update(unexpected='secret'),
    ],
)
def test_import_rejects_invalid_structure_fingerprint_and_anchor(recovery_app, change):
    payload = export_payload(recovery_app)
    change(payload)
    response = recovery_app.client.post(recovery_app.path, json=payload)
    assert response.status_code == 400
