from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest
import app
import local_model
from test_app import client, upload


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
