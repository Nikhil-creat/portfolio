/* Connects the page to the FastAPI backend; falls back to in-browser behaviour. */
(function(){
  const base = (window.API_BASE || '').replace(/\/$/, '');
  const call = (path, opts={}, ms=20000) => {
    const c = new AbortController(); const t = setTimeout(()=>c.abort(), ms);
    return fetch(base+path, {...opts, signal:c.signal}).then(r=>{ if(!r.ok) throw new Error(r.status); return r.json() }).finally(()=>clearTimeout(t));
  };
  const post = (path, body) => call(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  let online = false;
  const pill = $('apiPill');
  call('/api/health', {}, 60000).then(h=>{
    online = true; pill.className='pill up'; pill.textContent = 'online · ' + (h.llm ? 'LLM + RAG' : 'RAG only');
  }).catch(()=>{ pill.textContent = 'offline · browser mode' });

  // agent: backend first, in-browser engine if it fails
  const local = $('askForm').onsubmit;
  $('askForm').onsubmit = async e => {
    e.preventDefault();
    const q = $('askInput').value.trim(); if(!q) return;
    if(!online) return local(e);
    playTimers.forEach(clearTimeout);
    $('trace').innerHTML=''; $('srcs').innerHTML=''; $('answer').textContent='Thinking…';
    try{
      const out = await post('/api/chat', {question:q});
      $('trace').innerHTML = out.steps.map(s=>`<div class="tstep"><b>${esc(s.k)}</b><span class="${esc(s.cls)}">${esc(s.msg)}</span></div>`).join('');
      $('answer').textContent = out.answer;
      $('srcs').innerHTML = out.sources.map(s=>`<a href="#${esc(s.sec)}">↳ ${esc(s.title)}</a>`).join('');
    }catch(err){ playAsk(q) }
  };

  // contact: save on backend, mail app as fallback
  const mail = $('mailForm').onsubmit;
  $('mailForm').onsubmit = async e => {
    e.preventDefault();
    if(!online) return mail && mail(e);
    try{
      await post('/api/contact', {name:$('cName').value, message:$('cMsg').value});
      e.target.reset(); toast('Message sent');
    }catch(err){ mail && mail(e) }
  };
  if(!base && location.hostname.endsWith('github.io')) pill.textContent='browser mode';

  // CNN: load TensorFlow.js + MobileNet only when first used
  let model;
  const load = src => new Promise((ok,no)=>{const s=document.createElement('script');s.src=src;s.onload=ok;s.onerror=no;document.head.appendChild(s)});
  $('cnnFile').onchange = async e => {
    const f = e.target.files[0]; if(!f) return;
    const img = $('cnnImg'), out = $('cnnOut');
    out.textContent = 'Loading model…';
    try{
      img.src = URL.createObjectURL(f); img.style.display='block'; await img.decode();
      if(!model){
        await load('https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@4.22.0/dist/tf.min.js');
        await load('https://cdn.jsdelivr.net/npm/@tensorflow-models/mobilenet@2.1.1/dist/mobilenet.min.js');
        model = await mobilenet.load();
      }
      const res = await model.classify(img);
      out.innerHTML = res.map(r=>`<div class="tstep"><b>${(r.probability*100).toFixed(1)}%</b><span>${esc(r.className)}</span></div>`).join('');
    }catch(err){ out.textContent = 'Could not run the model. Check your connection and try another image.' }
  };
})();
