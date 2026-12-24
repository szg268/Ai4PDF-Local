from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest
import app
import local_model
from test_app import client, upload


def test_force_retry_after_lost_response(client, monkeypatch):
    d = upload(client)
    p = next(p for p in d['paragraphs'] if p['translatable'])
    calls = []
    def model(*args):
        calls.append(1)
        return '译文'
    monkeypatch.setattr(app, 'complete', model)
    def send(request_id):
        return client.post('/api/documents/'+d['id']+'/translate',
                           json={'paragraphId':p['id'],'force':True},
                           headers={'X-Translation-Request':request_id}).json
    assert not send('a'*36)['cached']
    assert send('a'*36)['cached']
    assert not send('b'*36)['cached']
    assert len(calls) == 2


def test_local_web_math_keeps_definitions(monkeypatch):
    body={'config':{'model':local_model.MODEL,'baseUrl':'http://127.0.0.1:11434/v1'}}
    def translate(body,messages):
        source=messages[0]['content'].split('\n\n',1)[1]
        assert source=='Let [M1] denote [M2] and [M3] be the size [12].'
        return '设[M1]表示[M2]，大小为[M3] [12]。'
    monkeypatch.setattr(app,'complete',translate)
    paragraph={'inlineMath':[{'plain':'xi','tex':'x_{i}'}]}
    text=app.translate_text(body,'简体中文',r'Let xi denote \(a+b\) and $N$ be the size [12].',paragraph)
    assert text==r'设\(x_{i}\)表示\(a+b\)，大小为$N$ [12]。'


@pytest.mark.parametrize('bad',['遗漏','重复[M1][M1]','多余[M1][M2]'])
def test_bad_math_rejected(bad):
    with pytest.raises(ValueError):
        local_model.copy_inline(r'Value \(x_i\)',lambda _:bad)


def test_missing_bitmap_definition_is_retranslated_in_pieces():
    calls=[]
    def model(text):
        calls.append(text)
        return '无效[M1]' if len(calls)==1 else text
    source='Let ⟦F1⟧ denote ⟦F2⟧, ⟦F3⟧ otherwise.'
    assert local_model.copy_inline(source,model)==source
    assert len(calls)==3 and all('⟦' not in s for s in calls)


def test_local_single_bitmap_recovery_translates_plain_fragments(monkeypatch):
    body={'config':{'model':local_model.MODEL,'baseUrl':'http://127.0.0.1:11434/v1'}}
    calls=[]
    def model(body,messages):
        text=messages[0]['content'].split('\n\n',1)[1]
        calls.append(text)
        return {'We introduce':'我们介绍','Matryoshka Representation Learning.':'套娃表示学习。'}.get(text,'无效译文')
    monkeypatch.setattr(app,'complete',model)
    result=app.translate_text(body,'简体中文',
        'We introduce ⟦F1⟧ Matryoshka Representation Learning.',{})
    assert calls==['We introduce [M1] Matryoshka Representation Learning.',
                   'We introduce','Matryoshka Representation Learning.']
    assert result=='我们介绍⟦F1⟧套娃表示学习。' and result.count('⟦F1⟧')==1


def test_local_single_bitmap_recovery_rejects_spurious_marker(monkeypatch):
    body={'config':{'model':local_model.MODEL,'baseUrl':'http://127.0.0.1:11434/v1'}}
    calls=[]
    def model(body,messages):
        calls.append(messages[0]['content'].split('\n\n',1)[1])
        return '无效译文' if len(calls)==1 else '伪造[M1]'
    monkeypatch.setattr(app,'complete',model)
    with pytest.raises(ValueError):
        app.translate_text(body,'简体中文',
            'We introduce ⟦F1⟧ Matryoshka Representation Learning.',{})
    assert calls==['We introduce [M1] Matryoshka Representation Learning.','We introduce']


def test_bitmap_variable_is_preserved_but_standalone_image_is_not():
    import pymupdf as fitz
    from structured_text import inline_images,raw_lines,visual_rows,row_text
    pdf=fitz.open()
    page=pdf.new_page()
    page.insert_text((40,80),'Let',fontsize=10)
    page.insert_text((70,80),'be the total number of users.',fontsize=10)
    pix=fitz.Pixmap(fitz.csRGB,fitz.IRect(0,0,40,40),False)
    pix.clear_with(0)
    for y in (72,160):
        page.insert_image(fitz.Rect(58,y,66,y+8),stream=pix.tobytes())
    rows=visual_rows(raw_lines(page,True),10,None)
    clips=inline_images(page,rows,10,None)
    assert len(clips)==1 and clips['⟦F1⟧']['png'].startswith('iVBOR')
    assert '⟦F1⟧' in row_text(rows[0],[],10)[0]


def test_duplicate_requests_keep_progress(client,monkeypatch):
    d=upload(client)
    p=next(p for p in d['paragraphs'] if p['translatable'])
    url='/api/documents/'+d['id']
    calls=[]
    entered=threading.Event()
    release=threading.Event()
    def model(body,messages):
        calls.append(messages)
        entered.set()
        assert release.wait(10)
        return '译文'
    monkeypatch.setattr(app,'complete',model)
    def run():
        with app.app.test_client() as c:
            return c.post(url+'/translate',json={'paragraphId':p['id'],'force':True}).json
    with ThreadPoolExecutor(2) as pool:
        first=pool.submit(run)
        assert entered.wait(5)
        second=pool.submit(run)
        assert client.patch(url+'/state',json={'page':2}).status_code==200
        time.sleep(.15)
        release.set()
        assert first.result()==second.result()
    assert len(calls)==1
    assert client.get(url).json['state']['page']==2
    monkeypatch.setattr(app,'complete',lambda *a:pytest.fail('offline cache missed'))
    assert client.post(url+'/translate',json={'paragraphId':p['id']}).json['cached']


def test_long_text_and_template(monkeypatch):
    body={'config':{'model':local_model.MODEL,'baseUrl':'http://127.0.0.1:11434/v1'}}
    calls=[]
    def echo(body,messages):
        assert len(messages)==1 and messages[0]['role']=='user'
        calls.append(messages[0]['content'])
        return calls[-1].split('\n\n',1)[1]
    monkeypatch.setattr(app,'complete',echo)
    s='This is a test. '*180 + r'10.05 Gbps [3, 4] \(a+b\).'
    result=app.translate_text(body,'简体中文',s,{'structured':True})
    assert len(calls)>1 and result.endswith(r'10.05 Gbps [3, 4] \(a+b\).')
    assert not local_model.local(dict(body,language='English'))
    assert not local_model.local({'config':dict(body['config'],baseUrl='https://example.com')})


def test_stale_result(client,monkeypatch):
    d=upload(client)
    p=next(p for p in d['paragraphs'] if p['translatable'])
    key='简体中文:'+p['id']
    def race(*args):
        s=app.state(d['id'])
        s['translations'][key]='新译文'
        app.write_json(app.folder(d['id'])/'state.json',s)
        return '旧结果'
    monkeypatch.setattr(app,'complete',race)
    r=client.post('/api/documents/'+d['id']+'/translate',json={'paragraphId':p['id']})
    assert r.status_code==400
    assert app.state(d['id'])['translations'][key]=='新译文'
