// Filenames are public within this browser profile. Contents stay encrypted at rest.
(() => {
  const slots = [...document.querySelectorAll('[data-slot]')];
  const dialog=document.querySelector('#auth');
  const password=document.querySelector('#secret');
  const error=document.querySelector('#auth-error');
  const ok=document.querySelector('#confirm-auth');
  const cancel=document.querySelector('#cancel-auth');
  const homeSlot = kind => document.querySelector('[data-home-slot="'+kind+'"]');
  let feedback;
  const encoder = new TextEncoder();
  const home = kind => document.querySelector('.upload-card input[name="'+kind+'"]');
  function message(text, error=false) {
    feedback.classList.toggle('error', error);
    feedback.textContent = text;
  }
  function openStorage() {
    return new Promise((resolve,reject) => {
      const req = indexedDB.open('internship-lists-v1',1);
      req.onupgradeneeded = () => req.result.createObjectStore('lists');
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }
  async function store(op,id,value,expected,target=id) {
    const db = await openStorage();
    try {
      return await new Promise((resolve,reject) => {
        const tx = db.transaction('lists',['get','keys'].includes(op)?'readonly':'readwrite');
        const table = tx.objectStore('lists');
        const req = op==='keys'?table.getAllKeys():table.get(id);
        // Check the authenticated revision within the same transaction as the write.
        if(op==='put'||op==='delete') req.onsuccess=()=>{
          const current=req.result;
          if(String(current?.iv)!==String(expected?.iv) || String(current?.salt)!==String(expected?.salt)) {
            reject(new Error('changed'));
            tx.abort();
            return;
          }
          if(op==='delete') table.delete(id);
          else if(target===id) table.put(value,id);
          else {
            // add, rather than put, prevents overwriting a different file on rename.
            table.add(value,target);
            table.delete(id);
          }
        };
        tx.oncomplete = () => resolve(req.result);
        tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  }
  async function derive(secret,salt) {
    const material = await crypto.subtle.importKey('raw',encoder.encode(secret),'PBKDF2',false,['deriveKey']);
    return crypto.subtle.deriveKey({name:'PBKDF2',hash:'SHA-256',salt,iterations:600000},
      material,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
  }
  function params(kind,record) {
    return {name:'AES-GCM',iv:record.iv,additionalData:encoder.encode(record.name?JSON.stringify([kind,record.name,record.ext]):kind+'|'+record.ext)};
  }
  function select(kind,file) {
    const transfer = new DataTransfer();
    if(file) transfer.items.add(file);
    home(kind).files=transfer.files;
    home(kind).dispatchEvent(new Event('change',{bubbles:true}));
  }
  const available={}, source={},loaded={};
  const choice=document.querySelector('#load-file');
  const fileId=(kind,name)=>kind+'/'+name;
  const fileName=(kind,id)=>id===kind?'Legacy '+kind+' (original name unavailable)':id.slice(kind.length+1);
  async function keys(kind){
    return (await store('keys')).filter(id=>id===kind || id.startsWith(kind+'/'));
  }
  function options(menu,kind,ids,preferred) {
    menu.replaceChildren(...ids.map(id=>new Option(fileName(kind,id),id)));
    if(!ids.length) menu.add(new Option('No saved files',''));
    menu.disabled=!ids.length;
    if(ids.includes(preferred)) menu.value=preferred;
  }
  function render(kind) {
    const card=homeSlot(kind);
    const file=home(kind).files[0];
    card.querySelector('.unselect').hidden=!file;
    card.querySelector('.file-picker__button').textContent=file?'Change file':'Choose file';
    card.querySelector('[data-action=use]').hidden=!!file || !available[kind];
    card.querySelector('.save-choice').hidden=!file || !!source[kind];
    card.querySelector('.name-note').hidden=!file || !!source[kind];
    card.querySelector('[data-action=save]').checked=false;
    card.querySelector('.origin').textContent=source[kind] || '';
  }
  async function describe(slot) {
    const menu=slot.querySelector('select');
    const id=menu.value;
    const record=id && await store('get',id);
    if(menu.value!==id) return;
    slot.querySelector('.state').textContent=record?
      menu.options.length+' saved · Last saved '+new Date(record.date).toLocaleString():'No saved list';
    for(const op of ['use','delete','replace']) slot.querySelector('[data-action='+op+']').disabled=!record;
  }
  async function refresh(slot) {
    const kind=slot.dataset.slot;
    const menu=slot.querySelector('select');
    const ids=await keys(kind);
    available[kind]=ids.length>0;
    options(menu,kind,ids,slot.dataset.prefer || menu.value);
    delete slot.dataset.prefer;
    render(kind);
    await describe(slot);
  }
  let busy=false;
  async function run(slot,op) {
    const kind=slot.dataset.slot;
    const label=slot.querySelector('h2').textContent;
    const onHome=feedback.id==='home-feedback';
    const choosing=onHome && op==='use';
    const picker=slot.querySelector('input');
    const file=onHome?home(kind).files[0]:picker.files[0];
    const writing=op==='save'||op==='replace';
    if(writing && (!file || !/\.(csv|xlsx)$/i.test(file.name) || !file.size || file.size>20*1024*1024))
      return message('Choose a nonempty XLSX or CSV file up to 20 MB.',true);
    const ids=await keys(kind);
    const target=writing?fileId(kind,file.name):null;
    let id=op==='save'?target:slot.querySelector('select').value;
    document.querySelector('#list-choice').hidden=!choosing;
    if(choosing){
      options(choice,kind,ids,id);
      id=choice.value;
    }
    if(op!=='save' && !ids.includes(id)) return message('No saved list found. Please select again.',true);
    if(op==='replace' && target!==id && ids.includes(target))
      return message('That filename already belongs to another list. Select that list or rename the new file.',true);
    let saved=await store('get',id);
    if(!saved && op!=='save') return message('List unavailable. Please select again.',true);
    if(op==='save' && saved && !onHome)
      return message('That filename already exists. Select it and choose Replace selected, or rename your file.',true);
    const action=writing?(saved?'replace':'save'):op==='use'?'load':'remove';
    const verb={save:'Save list',replace:'Replace list',load:onHome?'Use saved list':'Use on Home',remove:'Remove'}[action];
    document.querySelector('#auth-title').textContent=verb+' · '+label;
    document.querySelector('#auth-info').textContent={
      save:'Set a password of at least 12 characters for '+file?.name+'. It cannot be recovered.',
      replace:'Replace “'+fileName(kind,id)+'” with “'+file?.name+'”? Enter the original password to confirm.',
      load:choosing?'Choose a file and enter its original password.':'Enter the password for “'+fileName(kind,id)+'”.',
      remove:'Enter the original password to remove “'+fileName(kind,id)+'”. Results and downloads will remain.'
    }[action];
    choice.onchange=()=>{password.value=error.textContent=''; password.focus();};
    ok.textContent=verb;
    ok.classList.toggle('danger',op==='delete');
    error.textContent=password.value='';
    message('');
    await new Promise(resolve=>{
      dialog.oncancel=e=>{if(ok.disabled) e.preventDefault();};
      cancel.onclick=()=>dialog.close();
      dialog.onclose=()=>{
        password.value='';
        dialog.querySelector('form').onsubmit=null;
        resolve();
      };
      dialog.querySelector('form').onsubmit=async e=>{
        e.preventDefault();
        if(ok.disabled) return;
        const secret=password.value;
        password.value='';
        if(action==="save" && secret.length<12){
          error.textContent='Use at least 12 characters.';
          password.focus();
          return;
        }
        error.textContent='';
        choice.disabled=password.disabled=ok.disabled=cancel.disabled=true;
        ok.textContent='Working…';
        try {
          if(choosing){
            id=choice.value;
            saved=await store('get',id);
            if(!saved) throw new Error('changed');
          }
          let bytes;
          if(saved){
            const key=await derive(secret,saved.salt);
            try { bytes=await crypto.subtle.decrypt(params(kind,saved),key,saved.data); }
            catch {
              error.textContent='Incorrect password. Cannot '+action+' this list. The saved copy is unchanged.';
              return;
            }
          }
          if(writing){
            const record={name:file.name,salt:crypto.getRandomValues(new Uint8Array(16)),iv:crypto.getRandomValues(new Uint8Array(12)),
              ext:file.name.split('.').pop().toLowerCase(),date:Date.now()};
            const key=await derive(secret,record.salt);
            record.data=await crypto.subtle.encrypt(params(kind,record),key,await file.arrayBuffer());
            await store('put',id,record,saved,target);
            slot.dataset.prefer=target;
            if(onHome){
              source[kind]='Saved to Database';
              loaded[kind]=target;
            } else {
              picker.value='';
              if(loaded[kind]===id) select(kind,null);
            }
            if(feedback.id==='vault-feedback') message(label+(saved?' replaced.':' saved.'));
          } else if(op==='delete'){
            await store('delete',id,null,saved);
            if(loaded[kind]===id) select(kind,null);
            message(label+' removed.');
          } else {
            select(kind,new File([bytes],saved.name || kind+'.'+saved.ext));
            loaded[kind]=slot.dataset.prefer=id;
            source[kind]='Loaded from Database';
            if(feedback.id==='vault-feedback') message(label+' loaded and ready on Home.');
          }
          dialog.close();
        } catch(err){
          message(err.message==='changed'?'List changed in another tab. Please try again.':'Storage unavailable. Please try again.',true);
          dialog.close();
        } finally {
          choice.disabled=password.disabled=ok.disabled=cancel.disabled=false;
          ok.textContent=verb;
          if(dialog.open) password.focus();
        }
      };
      dialog.showModal();
    });
  }
  for(const slot of slots) {
    const kind=slot.dataset.slot;
    homeSlot(kind).querySelector('.unselect').onclick=()=>select(kind,null);
    slot.querySelector('select').onchange=()=>describe(slot);
    slot.querySelector('input').onchange=()=>{document.querySelector('#vault-feedback').textContent='';};
    home(kind).addEventListener('change',()=>{
      loaded[kind]=source[kind]='';
      render(kind);
      document.querySelector('#vault-feedback').textContent='';
      document.querySelector('#home-feedback').textContent='';
      slot.querySelector('.chosen').textContent='Selected on Home: '+(home(kind).files[0]?.name || 'None');
    });
    for (const panel of [slot,homeSlot(kind)]) {
      panel.addEventListener('click',async event=>{
        const op=event.target.dataset.action;
        if(!op || busy) return;
        const onHome=panel!==slot;
        feedback=document.querySelector(onHome?'#home-feedback':'#vault-feedback');
        const submit=document.querySelector('.upload-card button[type=submit]');
        busy=true;
        submit.disabled=true;
        document.querySelectorAll('[data-action=save]').forEach(btn=>btn.disabled=true);
        message('Working…');
        try {
          await run(slot,op);
          await refresh(slot);
        }
        catch { message('Storage unavailable. Check browser space or use a one-time upload on Home.',true); }
        finally {
          render(kind);
          busy=false;
          submit.disabled=false;
          document.querySelectorAll('[data-action=save]').forEach(btn=>btn.disabled=false);
        }
      });
    }
    refresh(slot).catch(()=>{slot.querySelector('.state').textContent='Storage unavailable';});
  }
  window.addEventListener('pagehide',()=>{password.value='';});
})();
