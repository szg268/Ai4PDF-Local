from unittest.mock import MagicMock, patch

import pytest

import app


LOCAL_URL = 'http://127.0.0.1:11434/v1'
MODEL = 'translategemma:12b'
UPSTREAM_SECRET = 'synthetic-upstream-secret'


@pytest.fixture
def body():
    return {'config': {'baseUrl': LOCAL_URL, 'model': MODEL}}


@pytest.fixture
def messages():
    return [{'role': 'user', 'content': 'Translate this synthetic sentence.'}]


def response(status, text=None):
    result = MagicMock()
    result.__enter__.return_value = result
    result.status_code = status
    result.ok = status == 200
    result.is_redirect = False
    result.text = UPSTREAM_SECRET
    result.content = UPSTREAM_SECRET.encode()
    result.json.return_value = (
        {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}
        if status == 200 else {'error': {'message': UPSTREAM_SECRET}}
    )
    return result


def test_local_500_retries_once_and_returns_text(body, messages):
    with patch.object(app.requests, 'post', side_effect=[
        response(500), response(200, 'Synthetic translation.')
    ]) as post:
        assert app.complete(body, messages) == 'Synthetic translation.'

    assert post.call_count == 2
    for call in post.call_args_list:
        assert call.args[0] == LOCAL_URL + '/chat/completions'
        assert call.kwargs['json']['model'] == MODEL
        assert call.kwargs['json']['messages'] == messages


def test_persistent_local_500_is_sanitized_after_one_retry(body, messages):
    with patch.object(app.requests, 'post', return_value=response(500)) as post:
        with pytest.raises(ValueError) as error:
            app.complete(body, messages)

    assert post.call_count == 2
    assert '500' in str(error.value)
    assert UPSTREAM_SECRET not in str(error.value)


@pytest.mark.parametrize(('base_url', 'status'), [
    (LOCAL_URL, 401),
    ('https://gateway.example.invalid/v1', 500),
])
def test_other_errors_are_not_retried(body, messages, base_url, status):
    body['config']['baseUrl'] = base_url
    with patch.object(app.requests, 'post', return_value=response(status)) as post:
        with pytest.raises(ValueError) as error:
            app.complete(body, messages)

    post.assert_called_once()
    assert str(status) in str(error.value)
    assert UPSTREAM_SECRET not in str(error.value)


def test_repeat_limit_changes_sampling_and_isolates_paragraph(body, messages):
    failure = response(500)
    failure.text = 'prediction aborted, token repeat limit reached ' + UPSTREAM_SECRET
    with patch.object(app.requests, 'post', return_value=failure) as post:
        with pytest.raises(ValueError, match='本段重复生成') as error:
            app.complete(body,messages)
    assert UPSTREAM_SECRET not in str(error.value)
    assert 'API 返回' not in str(error.value)
    first, retry = post.call_args_list
    assert 'temperature' not in first.kwargs['json']
    assert retry.kwargs['json']['frequency_penalty'] > 0


def test_contents_page_skips_leaders_but_keeps_prose():
    from metadata_filter import mark_metadata
    texts = ['Contents','I The geometry of prices 7',
             '11 Port graphs from cube exclusion ' + '. ' * 14 + '54',
             'References ................... 84',
             'We used 54 graphs ... and compared [11].',
             'Manual text .... 82']
    rows = [dict(page=6,text=t,translatable=True) for t in texts]
    rows[-1]['manual'] = True
    mark_metadata(rows,[])
    assert [p['translatable'] for p in rows] == [False]*4+[True,True]
