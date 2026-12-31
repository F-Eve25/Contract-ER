"""Automated intern contract filler.  Run with:  python app.py"""
from openpyxl import load_workbook
import io
import hashlib
import json
import re
import uuid
import zipfile
from pathlib import Path

from flask import session, Flask, abort, render_template, request, send_file
from docx import Document
from docx.oxml.ns import qn
from docx.text.run import Run

# A tag looks like ~<column_name|\
TAG = re.compile(r"~<\s*(\w+)\s*\|\\")


# ---------- Template helpers ----------
def all_paragraphs(doc):
    """Every paragraph in the body, tables, headers and footers."""
    parts = [doc.part] + [
        rel.target_part for rel in doc.part.rels.values()
        if rel.reltype.endswith(("/header", "/footer"))
    ]
    for part in parts:
        yield from part.element.iter(qn("w:p"))


def find_tags(template_bytes):
    tags = set()
    for p in all_paragraphs(Document(io.BytesIO(template_bytes))):
        text = "".join(Run(r, None).text for r in p.iter(qn("w:r")))
        tags.update(TAG.findall(text))
    return tags


def find_broken_tags(template_bytes):
    """Text that looks like a tag but is typed wrongly, so it would stay in the contract."""
    broken = []
    for p in all_paragraphs(Document(io.BytesIO(template_bytes))):
        text = "".join(Run(r, None).text for r in p.iter(qn("w:r")))
        leftover = TAG.sub(" ", text)
        broken += re.findall(r"~<[^~]{0,40}|[^\s~]{0,30}\|\\", leftover)
    return broken


def fill_paragraph(p, values):
    """Replace tags while keeping formatting, even if Word split a tag into pieces."""
    runs = [Run(r, None) for r in p.iter(qn("w:r"))]
    texts = [r.text for r in runs]
    matches = list(TAG.finditer("".join(texts)))

    # Work from the last tag to the first so earlier positions stay correct
    for m in reversed(matches):
        start, end = m.span()
        pos = 0
        for i, text in enumerate(texts):
            run_start, run_end = pos, pos + len(text)
            pos = run_end
            if run_end <= start or run_start >= end:
                continue  # this run is not part of the tag
            before = text[:max(start - run_start, 0)]
            after = text[end - run_start:] if end < run_end else ""
            # The value goes into the run where the tag starts
            value = values[m.group(1)] if run_start <= start else ""
            texts[i] = before + value + after

    if matches:
        for run, new_text in zip(runs, texts):
            if run.text != new_text:
                run.text = new_text  # "\n" becomes a line break


def fill_contract(template_bytes, values):
    doc = Document(io.BytesIO(template_bytes))
    for p in all_paragraphs(doc):
        fill_paragraph(p, values)
    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


from flask import redirect, url_for
from records import read_table, status_copy, STATUS
from datetime import datetime
import time

app = Flask(__name__)
app.secret_key = uuid.uuid4().bytes + uuid.uuid4().bytes
app.config.update(SESSION_COOKIE_NAME='op4_owner', SESSION_COOKIE_SAMESITE='Strict')
app.config.update(MAX_CONTENT_LENGTH=20*1024*1024, TRUSTED_HOSTS=['localhost','127.0.0.1'])
BASE = Path(__file__).resolve().parent
LOCAL = BASE/'local'
DOCX_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
SESSIONS = {}
FIELDS = dict(company_name='Company name',company_address='Office address',
              hr_representative_name='HR representative',hr_representative_title='HR job title',
              hr_email='HR email',governing_jurisdiction='Governing jurisdiction',dispute_venue='Dispute venue')


def save(path, value):
    LOCAL.mkdir(exist_ok=True)
    temp = LOCAL/uuid.uuid4().hex
    temp.write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding='utf8')
    temp.replace(path)


def load(path):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else {}


def library():
    entries = {f.stem:(f.name,f) for f in sorted((BASE/'builtins').glob('*.docx'))}
    for path in sorted(LOCAL.glob('*.docx')):
        entries[path.stem]=(load(path.with_suffix('.json'))['name'],path)
    return entries


@app.before_request
def housekeeping():
    if request.method=='POST' and request.headers.get('Origin') not in (None,request.host_url.rstrip('/')):
        abort(403)
    for key,item in list(SESSIONS.items()):
        if time.monotonic()-item['created']>3600:
            SESSIONS.pop(key,None)
    sid = (request.view_args or {}).get('sid')
    if sid in SESSIONS and session.get('owner') != SESSIONS[sid]['owner']:
        abort(404)


@app.after_request
def no_cache(response):
    response.headers['X-Frame-Options']='DENY'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='no-store'
    response.headers['Referrer-Policy']='same-origin'
    return response


def page(step='upload', errors=(), **data):
    return render_template('index.html',step=step,errors=errors,library=library(),
                           profile=load(LOCAL/'profile.json'),fields=FIELDS,sample=load(BASE/'samples'/'company.json'),**data)


@app.get('/')
def home():
    view = request.args.get('view')
    step = view if view in ('details','results','database') else 'upload'
    sid = session.get('latest')
    if sid in SESSIONS and SESSIONS[sid]['owner']==session.get('owner'):
        return details_page(sid,step=step)
    return page(step)


@app.post('/profile')
def profile():
    values = {k:request.form.get(k,'').strip() for k in FIELDS}
    if request.form.get('clear') or not any(values.values()):
        (LOCAL/'profile.json').unlink(missing_ok=True)
        return redirect('/?saved=cleared')
    save(LOCAL/'profile.json',values)
    return redirect('/?saved=profile')


def check_template(raw):
    tags = find_tags(raw)
    if not tags or find_broken_tags(raw):
        raise ValueError('Check the Word placeholders. Use tags like ~<intern_full_name|\\')
    return tags


@app.post('/library')
def register():
    file = request.files.get('template')
    if not file or not file.filename.lower().endswith('.docx'):
        return page(errors=['Choose a DOCX template.'])
    name = Path(file.filename).name
    if any(n.casefold()==name.casefold() for n,p in library().values()):
        return page(errors=['This template name already exists. Rename the file first.'])
    raw = file.read()
    try:
        check_template(raw)
    except Exception:
        return page(errors=['Use a valid DOCX with complete tags like ~<intern_full_name|\\'])
    key = uuid.uuid4().hex
    save(LOCAL/(key+'.json'),{'name':name})
    (LOCAL/(key+'.docx')).write_bytes(raw)
    return redirect('/?saved=template&pick='+key)


@app.get('/library/<key>')
def original(key):
    name,path = library().get(key) or abort(404)
    return send_file(path,as_attachment=True,download_name=name)


@app.post('/remove/<key>')
def remove(key):
    name,path = library().get(key) or abort(404)
    if path.parent!=LOCAL:
        abort(403)
    path.unlink()
    path.with_suffix('.json').unlink()
    (LOCAL/(key+'.map.json')).unlink(missing_ok=True)
    return redirect('/?saved=removed')


def batch_digest(candidates, jobs):
    """Compare parsed content across file names, row order and upload methods."""
    def canonical(rows, ignored=()):
        return sorted(json.dumps({k:v for k,v in row.items() if k not in ignored},
                                 sort_keys=True) for row in rows.values())
    payload = [canonical(candidates, STATUS), canonical(jobs)]
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()


@app.post('/upload')
def upload():
    key = request.form.get('key','')
    try:
        book,candidates = read_table(request.files['candidates'],True)
        _,jobs = read_table(request.files['jobs'])
        if key in library():
            name,path = library()[key]
            raw = path.read_bytes()
        else:
            name = request.files['template'].filename
            raw = request.files['template'].read()
            key = ''
        tags = check_template(raw)
    except ValueError as e:
        return page(errors=[str(e)])
    except Exception:
        return page(errors=['Check both lists and the DOCX template. Use unencrypted files.'])
    profile = load(LOCAL/'profile.json')
    sources = {'Candidate list':[k for k in next(iter(candidates.values())) if k not in STATUS],
               'Job list':list(next(iter(jobs.values()))),
               'Company profile':[k for k in FIELDS if profile.get(k)]}
    options = {f'{group}:{col}':col for group,cols in sources.items() for col in cols}
    saved = load(LOCAL/(key+'.map.json')) if key else {}
    choices = {}
    manual = []
    defaults = {}
    for tag in sorted(tags):
        exact = [s for s,c in options.items() if c==tag]
        if len(exact)==1 or tag=='job_id':
            defaults[tag] = exact[0]
        elif not exact and tag in FIELDS:
            defaults[tag] = 'blank'
        else:
            defaults[tag] = 'text'
        source = saved.get(tag)
        if source not in options:
            source = defaults[tag]
            if source=='text':
                manual.append(tag)
        choices[tag] = dict(source=source,text='')
    sid = uuid.uuid4().hex
    original = io.BytesIO()
    book.save(original)
    SESSIONS[sid] = dict(owner=session.setdefault('owner',uuid.uuid4().hex),created=time.monotonic(),book=original.getvalue(),candidates=candidates,
        jobs={r['job_id']:r for r in jobs.values()},profile=profile,columns=sources,
        options=options,defaults=defaults,choices=choices,manual=manual,template=raw,name=name,key=key,
        digest=batch_digest(candidates,jobs),template_digest=hashlib.sha256(raw).hexdigest(),
        contracts={},results={})
    return details_page(sid)


def details_page(sid,errors=(),step='details'):
    d = SESSIONS[sid]
    return page(step,errors,sid=sid,digest=d['digest'],template_digest=d['template_digest'],
                defaults=d['defaults'],profile_digest=hashlib.sha256(json.dumps(d['profile'],sort_keys=True).encode()).hexdigest(),
                candidate_count=len(d['candidates']),columns=d['columns'],choices=d['choices'],
                manual_tags=d['manual'],matched_tags=sorted(set(d['choices'])-set(d['manual'])),
                template_name=d['name'],used_profile=d['profile'],
                previous=sum(r.get('generation_status','').lower()=='generated' for r in d['candidates'].values()),
                **d['results'])


@app.get('/details/<sid>')
def details(sid):
    if sid not in SESSIONS:
        return page(errors=['Batch expired. Upload the lists again.'])
    view = request.args.get('view')
    return details_page(sid,step=view if view in ('upload','results','database') else 'details')


@app.post('/clear/<sid>')
def clear(sid):
    if session.get('latest')==sid:
        session.pop('latest',None)
    SESSIONS.pop(sid,None)
    return redirect('/')


def parse_date(value):
    for fmt in ('%Y-%m-%d','%d %B %Y','%B %d, %Y','%d %b %Y','%d/%m/%Y'):
        try:
            return datetime.strptime(value,fmt)
        except ValueError:
            pass
    raise ValueError('Check dates. Use YYYY-MM-DD.')


def prepare(row,d):
    for key in ('intern_id','intern_full_name','job_id'):
        if not row[key]:
            raise ValueError('Missing '+key)
    job = d['jobs'].get(row['job_id'])
    if not job:
        raise ValueError('Job ID not found')
    groups = {'Job list':job,'Candidate list':row,'Company profile':d['profile']}
    values = {}
    for tag,choice in d['choices'].items():
        source = choice['source']
        if source=='blank':
            values[tag]=''
            continue
        if source=='text':
            values[tag]=choice['text']
        else:
            group,column = source.split(':',1)
            values[tag]=groups[group][column]
        if not values[tag]:
            raise ValueError('Missing '+tag)
    if values.get('start_date') and values.get('end_date'):
        if parse_date(values['start_date'])>parse_date(values['end_date']):
            raise ValueError('End date precedes start date')
    return fill_contract(d['template'],values)


@app.post('/generate/<sid>')
def generate(sid):
    d = SESSIONS.get(sid)
    if not d:
        return page(errors=['Batch expired. Upload the lists again.'])
    choices = {}
    for tag in d['choices']:
        source = request.form.get('source__'+tag,'')
        value = request.form.get('text__'+tag,'').strip()
        if source not in d['options'] and source!='blank' and not (source=='text' and value):
            return details_page(sid,['Choose a source for '+tag])
        choices[tag] = dict(source=source,text=value if source=='text' else '')
    d['choices'] = choices
    if d['key'] in library():
        save(LOCAL/(d['key']+'.map.json'),{k:c['source'] for k,c in choices.items() if c['source'] in d['options']})
    report, contracts = [], {}
    for i,row in d['candidates'].items():
        item = dict(row=i,intern_id=row['intern_id'],name=row['intern_full_name'],
                    job_id=row['job_id'],filename='',problem='',status='Error')
        report.append(item)
        if row.get('generation_status','').lower()=='generated' and not request.form.get('regenerate'):
            item.update(status='Skipped',problem='Already generated')
            continue
        try:
            raw = prepare(row,d)
            stem = re.sub(r'[^\w-]+','_',row['intern_id']+'_'+row['intern_full_name'])[:55]
            filename = f'{i:04d}_{stem}.docx'
            contracts[filename] = raw
            item.update(status='Generated',filename=filename)
        except ValueError as e:
            item['problem']=str(e)
        except Exception:
            item['problem']='Document generation failed. Check template and row.'
    d['contracts'] = contracts
    d['results'] = dict(report=report,contracts=contracts,blank_tags=[k for k,c in choices.items() if c['source']=='blank'])
    d['xlsx'] = status_copy(load_workbook(io.BytesIO(d["book"])),report,d['name'])
    session['latest']=sid
    d['created']=time.monotonic()
    return details_page(sid,step='results')


@app.get('/status/<sid>')
def status(sid):
    raw = SESSIONS.get(sid,{}).get('xlsx') or abort(404)
    return send_file(io.BytesIO(raw),as_attachment=True,download_name='Candidates_updated.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def download_zip(contracts, archive_name):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for filename, content in contracts.items():
            z.writestr(filename, content)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=archive_name,
                     mimetype="application/zip")


@app.get("/download/<sid>")
def download_all(sid):
    contracts = SESSIONS.get(sid, {}).get("contracts") or abort(404)
    return download_zip(contracts, "intern_contracts.zip")


@app.post("/download/<sid>/selected")
def download_selected(sid):
    contracts = SESSIONS.get(sid, {}).get("contracts") or abort(404)
    filenames = request.form.getlist("filename")
    if not filenames or any(name not in contracts for name in filenames):
        abort(400)
    return download_zip({name: contracts[name] for name in filenames},
                        "selected_intern_contracts.zip")


@app.get("/download/<sid>/<filename>")
def download_one(sid, filename):
    content = SESSIONS.get(sid, {}).get("contracts", {}).get(filename) or abort(404)
    return send_file(io.BytesIO(content), as_attachment=True, download_name=filename,
                     mimetype=DOCX_TYPE)


if __name__ == "__main__":
    app.run(host="127.0.0.1",port=5050,debug=False,threaded=False)
