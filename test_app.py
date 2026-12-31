import io
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import app
from openpyxl import load_workbook

SAMPLES = app.BASE/'samples'


class BatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr,app,'LOCAL',app.LOCAL)
        self.addCleanup(app.SESSIONS.clear)
        app.LOCAL = Path(folder.name)
        self.client = app.app.test_client()
        self.client.post('/profile',data=app.load(SAMPLES/'company.json'))

    def batch(self, source='Candidates', key='template3', retry=False):
        raw = (SAMPLES/(source+'.xlsx')).read_bytes() if isinstance(source,str) else source
        r=self.client.post('/upload',data={'key':key,'candidates':(io.BytesIO(raw),'list.xlsx'),
            'jobs':(io.BytesIO((SAMPLES/'Jobs.xlsx').read_bytes()),'jobs.xlsx')})
        self.assertIn(b'mapping-form',r.data)
        sid=next(reversed(app.SESSIONS))
        d=app.SESSIONS[sid]
        self.assertFalse(d['manual'])
        form={'source__'+k:v['source'] for k,v in d['choices'].items()}
        if retry:
            form['regenerate']='yes'
        r=self.client.post('/generate/'+sid,data=form)
        self.assertIn(b'Batch summary',r.data)
        needs_excel = any(item['status'] != 'Generated' for item in d['results']['report'])
        self.assertEqual(b'Download updated Excel' in r.data, needs_excel)
        guidance = b'Download the updated Excel file to review errors, correct any issues, and re-upload it without regenerating previously completed documents. ' if needs_excel else b''
        self.assertIn(b'<p>' + guidance + b'Results stay available in this browser for one hour while the app runs.</p>', r.data)
        self.assertEqual(b'Download all DOCX' in r.data, bool(d['contracts']))
        return sid,d

    def test_templates_and_downloads(self):
        for key in app.library():
            sid,d=self.batch(key=key)
            self.assertEqual(len(d['contracts']),10)
            url='/download/'+sid
            z=ZipFile(io.BytesIO(self.client.get(url).data))
            self.assertEqual(len(z.namelist()),10)
            first=z.namelist()[0]
            doc=z.read(first)
            self.assertFalse(app.find_tags(doc))
            xml=ZipFile(io.BytesIO(doc)).read('word/document.xml')
            for text in [b'Mina Tan',b'Data Analyst Intern',b'Orchard Demo Labs']:
                self.assertIn(text,xml)
            self.assertEqual(self.client.get(url+'/'+first).data,doc)
            selected=self.client.post(url+'/selected',data={'filename':first})
            self.assertEqual(ZipFile(io.BytesIO(selected.data)).namelist(),[first])
            self.client.post('/clear/'+sid)
            self.assertEqual(self.client.get(url).status_code,404)

    def test_blank_profile_and_restore(self):
        self.client.post('/profile',data={'clear':'1'})
        sid,d=self.batch()
        self.assertEqual(len(d['contracts']),10)
        self.assertIn(sid.encode(),self.client.get('/?view=results').data)
        other=app.app.test_client()
        for prefix in ['/status/','/download/','/details/']:
            self.assertEqual(other.get(prefix+sid).status_code,404)
        d['created']-=3601
        self.assertNotIn(sid.encode(),self.client.get('/').data)
        self.assertEqual(self.client.get('/status/'+sid).status_code,404)

    def test_retry(self):
        sid,d=self.batch('Candidates_mixed')
        self.assertEqual(len(d['contracts']),6)
        raw=self.client.get('/status/'+sid).data
        book=load_workbook(io.BytesIO(raw))
        sheet=book.active
        self.assertEqual([c.value for c in sheet['D'][1:]],['Generated']*6+['Error']*3+['Generated'])
        sheet['B8']='J01'
        sheet['H9']=1400
        sheet['F10']=sheet['F2'].value
        fixed=io.BytesIO()
        book.save(fixed)
        _,again=self.batch(fixed.getvalue())
        self.assertEqual(len(again['contracts']),3)
        self.assertEqual(load_workbook(io.BytesIO(again['xlsx'])).active['W2'].value,sheet['W2'].value)
        self.assertEqual(len(self.batch(again['xlsx'])[1]['contracts']),0)
        self.assertEqual(len(self.batch(again['xlsx'],retry=True)[1]['contracts']),10)

    def test_library(self):
        raw=(app.BASE/'builtins'/'template3.docx').read_bytes()
        self.client.post('/library',data={'template':(io.BytesIO(raw),'Custom.docx')})
        key=next(k for k,v in app.library().items() if v[0]=='Custom.docx')
        self.assertEqual(len(self.batch(key=key)[1]['contracts']),10)
        self.client.post('/remove/'+key)
        self.assertNotIn(key,app.library())
        self.assertEqual([p.name for p in app.LOCAL.iterdir()],['profile.json'])
