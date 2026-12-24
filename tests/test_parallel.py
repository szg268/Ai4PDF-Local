import pymupdf as fitz
from test_browser import browser, services

import pytest

@pytest.mark.parametrize('ahead',[0,1,2])
def test_parallel(browser,services,ahead):
 url=services[0]+'/'
 # Use the upstream isolated temporary document library.
 pdf=fitz.open()
 for n in range(1,9):
  page=pdf.new_page()
  if n!=7:
   page.insert_text((70,170),'Research document for testing navigation on page number '+str(n)+'.')
   page.insert_text((70,350),'Our results show lower delay and higher throughput in this experiment.')
  if n==6:page.set_rotation(90)
 payload=pdf.tobytes()
 p=browser.new_page(viewport={'width':1440,'height':900})
 p.set_default_timeout(12000)
 errors=[];jobs=[];docs={};fail=False
 p.on('pageerror',lambda e:errors.append(str(e)))
 def response(r):
  if r.request.method=='POST' and r.url==url+'api/documents':
   d=r.json();docs.update({x['id']:x for x in d.get('translationParagraphs',d['paragraphs'])})
 p.on('response',response)
 def mock(route):
  x=route.request.post_data_json
  assert set(x)=={'config','paragraphId','language','force'}
  item=docs[x['paragraphId']];jobs.append(item['page'])
  if fail:route.fulfill(status=400,json={'error':'API 连接失败'})
  else:route.fulfill(json={'text':'测试译文','sourceHash':item['translationSourceHash'],'cached':False})
 p.route('**/translate',mock)
 def local(route):
  r=route.fetch();route.fulfill(response=r,body=r.text().replace("location.port==='8766'", 'true'))
 p.route('**/static/app.js*',local)
 p.add_init_script(f"localStorage.setItem('local.ahead','{ahead}')")
 p.goto(url);p.wait_for_selector('#parallel-tab')
 p.set_input_files('#file-input',dict(name='navigation.pdf',mimeType='application/pdf',buffer=payload))
 p.wait_for_selector('#side article');p.wait_for_timeout(1800)
 print('auto',jobs,errors)
 if ahead:
  assert jobs==[1,1,2,2,3,3,4,4,5,5,6,6,8,8]
  assert p.locator('#page-number').input_value()=='1'
  assert not errors
  p.close()
  return
 assert jobs==[1,1]
 p.select_option('#ahead','2')
 def jump(n):
  p.fill('#page-number',str(n));p.press('#page-number','Enter')
 jump(4);jump(6);p.wait_for_timeout(1600)
 print('rapid navigation',jobs,p.locator('#leaf-7').inner_text())
 assert set(jobs)=={1,6,8}
 p.select_option('#scope','selected')
 right=p.locator('#side-text');left=p.locator('#pdf-scroll')
 right.evaluate('el=>el.scrollTop=100')
 right_top=right.evaluate('el=>el.scrollTop')
 assert right_top>0
 left_top=left.evaluate('el=>el.scrollTop')
 left.evaluate('el=>el.scrollTop+=document.querySelector(\'.page[data-page-number="3"]\').getBoundingClientRect().top-el.getBoundingClientRect().top')
 p.wait_for_timeout(800)
 assert left.evaluate('el=>el.scrollTop')!=left_top
 assert p.locator('#page-number').input_value()=='3'
 assert right.evaluate('el=>el.scrollTop')==right_top
 left_top=left.evaluate('el=>el.scrollTop')
 jump(6);p.wait_for_timeout(800)
 assert p.locator('#page-number').input_value()=='6'
 assert left.evaluate('el=>el.scrollTop')!=left_top
 assert right.evaluate('el=>el.scrollTop')==right_top
 p.locator('#side article[data-pid^=p6-]').first.click(position={'x':5,'y':6})
 assert p.locator('.locate-flash').count()==1
 assert '此页无可提取正文' in p.locator('#leaf-7').inner_text()
 right.evaluate('el=>el.scrollTop=0')
 left_top=left.evaluate('el=>el.scrollTop')
 jump(5);p.wait_for_timeout(800)
 assert p.locator('#page-number').input_value()=='5'
 assert left.evaluate('el=>el.scrollTop')!=left_top
 assert right.evaluate('el=>el.scrollTop')==0
 assert 5 not in jobs
 p.locator('.page[data-page-number="5"] .textLayer span').first.click()
 p.wait_for_timeout(200)
 assert p.locator('#side .chosen').get_attribute('data-pid').startswith('p5-')
 p.wait_for_timeout(500)
 assert right.evaluate('el=>el.scrollTop')>0
 assert abs(p.locator('#side .chosen').evaluate("el=>el.getBoundingClientRect().top-document.querySelector('#side-text').getBoundingClientRect().top")-12)<3
 fail=True;p.click('#execute');p.wait_for_timeout(500)
 print('failure',jobs,p.locator('#side-status').inner_text())
 assert '已暂停' in p.locator('#side-status').inner_text()
 fail=False;p.click('#hold');p.wait_for_timeout(500)
 print('retry',jobs,p.locator('#side-status').inner_text())
 assert jobs.count(5)==2 and not errors
 p.close()


def test_repeat_error_does_not_stop_next_page(browser,services,monkeypatch):
 from playwright.sync_api import expect
 from test_local_500 import response
 import app
 pdf=fitz.open()
 for text in ['An experiment with repeated tokens in the first paragraph.',
              'Contents', 'The next page must be translated correctly.']:
  page=pdf.new_page()
  page.insert_text((60,170),text)
  if text=='Contents':
   page.insert_text((60,220),'1 Introduction . . . . . . . . . . 3')
   page.insert_text((60,270),'2 Analysis . . . . . . . . . . 6')
 calls=[]
 def upstream(*args,**kwargs):
  calls.append(kwargs['json']['messages'][0]['content'])
  if 'repeated tokens' in calls[-1]:
   failure=response(500)
   failure.text='prediction aborted, token repeat limit reached'
   return failure
  return response(200,'下一页翻译成功')
 monkeypatch.setattr(app.requests,'post',upstream)
 p=browser.new_page()
 def local(route):
  r=route.fetch();route.fulfill(response=r,body=r.text().replace("location.port==='8766'",'true'))
 p.route('**/static/app.js*',local)
 p.goto(services[0]);p.wait_for_selector('#parallel-tab')
 p.set_input_files('#file-input',dict(name='repeat.pdf',mimeType='application/pdf',buffer=pdf.tobytes()))
 expect(p.locator('#side-text')).to_contain_text('下一页翻译成功',timeout=12000)
 expect(p.locator('#side-text')).to_contain_text('本段重复生成')
 assert len(calls)==3 and calls[0]==calls[1] and 'next page' in calls[2]
 p.close()
