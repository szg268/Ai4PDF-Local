from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from flask import jsonify, request


SCHEMA_VERSION = 1
_SHA256 = re.compile(r'[0-9a-f]{64}')


def _pdf_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _paragraphs(document):
    return list(document.get('translationParagraphs', document.get('paragraphs', [])))


def _valid_language(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 50:
        raise ValueError('目标语言无效。')
    return value


def _anchor(value, document):
    if not isinstance(value, dict) or set(value) != {'page', 'paragraphId', 'offset'}:
        raise ValueError('阅读锚点格式无效。')
    page = value['page']
    paragraph_id = value['paragraphId']
    offset = value['offset']
    if type(page) is not int or not 1 <= page <= document['pageCount']:
        raise ValueError('阅读锚点页码无效。')
    paragraph = next((p for p in _paragraphs(document) if p.get('id') == paragraph_id), None)
    if paragraph is None or paragraph.get('page') != page:
        raise ValueError('阅读锚点段落无效。')
    if type(offset) not in (int, float) or not math.isfinite(offset) or offset < 0:
        raise ValueError('阅读锚点偏移无效。')
    return {'page': page, 'paragraphId': paragraph_id, 'offset': offset}


def _saved_anchor(saved, document):
    candidate = saved.get('anchor', saved.get('recoveryAnchor'))
    if candidate is not None:
        try:
            return _anchor(candidate, document)
        except ValueError:
            pass
    page = saved.get('page', 1)
    if type(page) is not int or not 1 <= page <= document['pageCount']:
        page = 1
    paragraph = next((p for p in _paragraphs(document) if p.get('page') == page), None)
    if paragraph is None:
        paragraph = next(iter(_paragraphs(document)), None)
    if paragraph is None:
        raise ValueError('文档没有可恢复的段落。')
    return {'page': paragraph['page'], 'paragraphId': paragraph['id'], 'offset': 0}


def _fresh(saved, key, paragraph):
    current = paragraph['translationSourceHash']
    recorded = saved.get('translationSources', {}).get(key)
    if recorded is not None:
        return recorded == current
    source = paragraph.get('translationSource', paragraph.get('text'))
    return source == paragraph.get('text')


def _payload(server, doc_id, language):
    document = server.read_doc(doc_id)
    saved = server.state(doc_id)
    paragraphs = []
    for paragraph in sorted(_paragraphs(document), key=lambda p: (p['page'], p['id'])):
        key = language + ':' + paragraph['id']
        translation = saved.get('translations', {}).get(key)
        if not translation or not _fresh(saved, key, paragraph):
            continue
        item = {
            'id': paragraph['id'],
            'page': paragraph['page'],
            'sourceHash': paragraph['translationSourceHash'],
            'translation': translation,
        }
        model = saved.get('translationModels', {}).get(key)
        if isinstance(model, str) and 0 < len(model) <= 200:
            item['model'] = model
        paragraphs.append(item)
    return {
        'schemaVersion': SCHEMA_VERSION,
        'pdfSha256': _pdf_sha256(server.folder(doc_id) / 'original.pdf'),
        'language': language,
        'anchor': _saved_anchor(saved, document),
        'paragraphs': paragraphs,
    }


def _import_payload(value, document, pdf_sha256, language):
    required = {'schemaVersion', 'pdfSha256', 'language', 'anchor', 'paragraphs'}
    if not isinstance(value, dict) or set(value) != required:
        raise ValueError('恢复文件结构无效。')
    if type(value['schemaVersion']) is not int or value['schemaVersion'] != SCHEMA_VERSION:
        raise ValueError('不支持的恢复文件版本。')
    if not isinstance(value['pdfSha256'], str) or not _SHA256.fullmatch(value['pdfSha256']):
        raise ValueError('PDF 指纹无效。')
    if value['pdfSha256'] != pdf_sha256:
        raise ValueError('恢复文件与当前 PDF 不匹配。')
    if value['language'] != language:
        raise ValueError('恢复文件目标语言不匹配。')
    if not isinstance(value['paragraphs'], list):
        raise ValueError('恢复文件段落格式无效。')
    anchor = _anchor(value['anchor'], document)
    by_id = {p['id']: p for p in _paragraphs(document)}
    seen = set()
    paragraphs = []
    for item in value['paragraphs']:
        if not isinstance(item, dict) or not {'id', 'page', 'sourceHash', 'translation'} <= set(item):
            raise ValueError('恢复文件段落格式无效。')
        if set(item) - {'id', 'page', 'sourceHash', 'translation', 'model'}:
            raise ValueError('恢复文件段落含有不支持的字段。')
        if not isinstance(item['id'], str) or item['id'] not in by_id or item['id'] in seen:
            raise ValueError('恢复文件段落 ID 无效。')
        if type(item['page']) is not int or by_id[item['id']].get('page') != item['page']:
            raise ValueError('恢复文件段落页码无效。')
        if not isinstance(item['sourceHash'], str) or not _SHA256.fullmatch(item['sourceHash']):
            raise ValueError('恢复文件原文指纹无效。')
        if not isinstance(item['translation'], str) or not item['translation'].strip():
            raise ValueError('恢复文件译文无效。')
        if 'model' in item and (not isinstance(item['model'], str) or not item['model'].strip() or len(item['model']) > 200):
            raise ValueError('恢复文件模型信息无效。')
        seen.add(item['id'])
        paragraphs.append(item)
    return anchor, paragraphs


def register(server):
    @server.app.route('/api/documents/<doc_id>/recovery', methods=['GET', 'POST'])
    def recovery(doc_id):
        language = _valid_language(request.args.get('language', '简体中文'))
        if request.method == 'GET':
            with server.LOCK:
                payload = _payload(server, doc_id, language)
            response = jsonify(payload)
            response.headers['Content-Disposition'] = 'attachment; filename="recovery.zh.json"'
            return response

        value = request.get_json(silent=True)
        if value is None:
            raise ValueError('恢复请求需要 JSON。')
        with server.LOCK:
            document = server.read_doc(doc_id)
            path = server.folder(doc_id)
            anchor, incoming = _import_payload(
                value, document, _pdf_sha256(path / 'original.pdf'), language
            )
            saved = server.state(doc_id)
            by_id = {p['id']: p for p in _paragraphs(document)}
            imported = 0
            conflicts = 0
            original_anchor = saved.get('anchor')
            original_page = saved.get('page')
            changed = False
            for item in incoming:
                paragraph = by_id[item['id']]
                if item['sourceHash'] != paragraph['translationSourceHash']:
                    conflicts += 1
                    continue
                key = language + ':' + item['id']
                existing = saved.get('translations', {}).get(key)
                if existing and _fresh(saved, key, paragraph) and existing != item['translation']:
                    conflicts += 1
                    continue
                if existing != item['translation'] or not _fresh(saved, key, paragraph):
                    saved.setdefault('translations', {})[key] = item['translation']
                    saved.setdefault('translationSources', {})[key] = item['sourceHash']
                    models = saved.setdefault('translationModels', {})
                    if 'model' in item:
                        models[key] = item['model']
                    else:
                        models.pop(key, None)
                    imported += 1
                    changed = True
                else:
                    sources = saved.setdefault('translationSources', {})
                    if sources.get(key) != item['sourceHash']:
                        sources[key] = item['sourceHash']
                        changed = True
                    if 'model' in item:
                        models = saved.setdefault('translationModels', {})
                        if models.get(key) != item['model']:
                            models[key] = item['model']
                            changed = True
            saved['anchor'] = anchor
            saved['page'] = anchor['page']
            if original_anchor != anchor or original_page != anchor['page']:
                changed = True
            if changed:
                server.write_json(path / 'state.json', saved)
            return jsonify(imported=imported, conflicts=conflicts, anchor=anchor)

    return recovery
