/* DRisight dashboard: a small hash-routed single-page app with no build step. */
(() => {
  const { api, esc, toast, theme } = Dri;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const LABELS = ['No DR', 'Mild', 'Moderate', 'Severe', 'Proliferative DR'];
  const view = $('#view');
  let ME = null, CFG = { symptoms: [], max_upload_mb: 10 };

  // ------------------------------------------------------------ formatting
  const d2 = iso => iso ? new Date(iso) : null;
  const fmtDate = iso => iso ? d2(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '–';
  const fmtTime = iso => iso ? d2(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : '–';
  const day = s => { if (!s) return null; const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
  const fmtDay = s => s ? day(s).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '–';
  function due(s) {
    if (!s) return '<span class="muted">–</span>';
    const t = new Date(); t.setHours(0, 0, 0, 0);
    const n = Math.round((day(s) - t) / 864e5);
    if (n < 0) return `<span class="overdue">${-n} day${n === -1 ? '' : 's'} overdue</span>`;
    if (n === 0) return '<span class="overdue">Due today</span>';
    return `<span title="${esc(fmtDay(s))}">in ${n < 60 ? n + ' days' : Math.round(n / 30) + ' months'}</span>`;
  }
  const pill = g => g == null ? '<span class="pill soft">Not screened</span>' : `<span class="pill pg${g}">${LABELS[g]}</span>`;
  const eyeName = e => ({ left: 'Left eye', right: 'Right eye' }[e] || 'Eye not recorded');
  const reviewTag = s => s.review_status === 'agree' ? '<span class="tag ok">Confirmed</span>'
    : s.review_status === 'disagree' ? '<span class="tag warn">Regraded</span>'
      : (s.grade >= 2 || s.uncertain) ? '<span class="tag alert">Needs review</span>' : '<span class="tag">Not reviewed</span>';
  const statusTag = st => ({ pending: '<span class="tag alert">Not yet referred</span>', referred: '<span class="tag warn">Referred</span>', attended: '<span class="tag ok">Seen by specialist</span>', closed: '<span class="tag">Closed</span>' }[st] || esc(st));
  const urg = u => `<span class="tag urg-${esc(u)}">${esc(u ? u[0].toUpperCase() + u.slice(1) : '')}</span>`;
  const qs = o => { const p = new URLSearchParams(); for (const [k, v] of Object.entries(o)) if (v !== '' && v != null) p.set(k, v); const s = p.toString(); return s ? '?' + s : ''; };
  const debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  // ------------------------------------------------------------ dialogs
  function open(id, title, html) {
    const dlg = $('#' + id);
    $('h2', dlg).textContent = title;
    const body = $('.dbody', dlg); body.innerHTML = html;
    if (!dlg.open) dlg.showModal();
    body.scrollTop = 0;
    return body;
  }
  const close = id => { const d = $('#' + id); if (d.open) d.close(); };
  for (const dlg of $$('dialog')) {
    dlg.addEventListener('click', e => { if (e.target === dlg || e.target.closest('[data-close]')) dlg.close(); });
  }

  // ------------------------------------------------------------ router
  const routes = { overview, screen, patients, patient, referrals, screenings, account };
  function parse() {
    const h = location.hash.replace(/^#\/?/, '') || 'overview';
    const [path, query] = h.split('?');
    const [name, id] = path.split('/');
    return { name: name === 'patients' && id ? 'patient' : name, id, q: Object.fromEntries(new URLSearchParams(query || '')) };
  }
  let navSeq = 0;
  async function route() {
    const my = ++navSeq;
    const r = parse();
    r.stale = () => my !== navSeq;   // a newer navigation started: stop rendering this one
    const fn = routes[r.name] || overview;
    const navKey = r.name === 'patient' ? 'patients' : r.name;
    $$('#nav a').forEach(a => a.classList.toggle('on', a.dataset.r === navKey));
    for (const id of ['drawer', 'modal']) close(id);
    view.innerHTML = '<div class="loading"><span class="spin"></span></div>';
    try { await fn(r); }
    catch (e) {
      if (r.stale()) return;
      view.innerHTML = `<div class="panel empty"><b>This page could not load</b>${esc(e.message)}<div class="btns" style="justify-content:center"><button class="btn sm" id="retry">Try again</button></div></div>`;
      $('#retry').onclick = route;
    }
    view.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }

  async function badge() {
    try {
      const st = await api('/stats');
      const el = $('#refCount');
      el.hidden = !st.overdue_referrals; el.textContent = st.overdue_referrals;
      el.title = st.overdue_referrals + ' overdue';
      return st;
    } catch (e) { return null; }
  }

  // ------------------------------------------------------------ overview
  async function overview(r) {
    const [st, refs, duePts, toReview] = await Promise.all([
      api('/stats'), api('/referrals?status=open'), api('/patients?due=1'), api('/screenings?review=pending&limit=200')]);
    if (r.stale()) return;
    const name = (ME.full_name || ME.username).split(' ')[0];
    const needsReview = toReview.filter(s => s.grade >= 2 || s.uncertain);
    if (!st.screenings && !st.patients) {
      view.innerHTML = `<div class="ph"><div><h1>Welcome, ${esc(name)}</h1><p>Your screening records will appear here.</p></div></div>
        <div class="panel empty"><b>No screenings yet</b>Register a patient and upload a retinal photo to run your first screening.
        <div class="btns" style="justify-content:center"><a class="btn" href="#/screen">Start a screening</a></div></div>`;
      return;
    }
    const maxW = Math.max(1, ...st.per_week);
    const maxC = Math.max(1, ...st.counts);
    const todo = [
      ...refs.filter(r => r.overdue).map(r => ({ html: `<span class="tag alert">Overdue referral</span><a href="#/patients/${r.patient_id}">${esc(r.patient_name)}</a>`, when: due(r.due_date) })),
      ...needsReview.slice(0, 8).map(s => ({ html: `<span class="tag warn">Review result</span><a href="#" data-s="${s.id}">${esc(s.patient_name)}, ${esc(eyeName(s.eye).toLowerCase())}</a>`, when: pill(s.grade) })),
      ...duePts.slice(0, 8).map(p => ({ html: `<span class="tag">Re-screen</span><a href="#/screen?patient=${p.id}">${esc(p.name)}</a>`, when: p.n_screenings ? due(p.next_due) : 'Never screened' })),
    ];
    view.innerHTML = `
      <div class="ph"><div><h1>Welcome, ${esc(name)}</h1><p>${esc(ME.facility || 'Your screening activity')}, as of ${fmtDate(new Date().toISOString())}.</p></div>
        <div class="actions"><a class="btn" href="#/screen">New screening</a></div></div>
      <div class="tiles">
        <a class="tile" href="#/screenings"><b>${st.screenings}</b><span>Screenings</span></a>
        <a class="tile" href="#/patients"><b>${st.patients}</b><span>Patients</span>${st.due_rescreening ? `<em>${st.due_rescreening} due for re-screening</em>` : ''}</a>
        <a class="tile" href="#/screenings?review=pending"><b>${st.awaiting_review}</b><span>Results awaiting clinician review</span></a>
        <a class="tile" href="#/referrals"><b>${st.open_referrals}</b><span>Open referrals</span>${st.overdue_referrals ? `<em>${st.overdue_referrals} overdue</em>` : ''}</a>
      </div>
      <div class="cols">
        <div class="stack">
          <section class="panel"><h2>Needs attention</h2>
            ${todo.length ? `<ul class="todo">${todo.map(t => `<li>${t.html}<span class="when">${t.when}</span></li>`).join('')}</ul>`
              : '<p class="muted">Nothing is overdue and every flagged result has been reviewed.</p>'}
          </section>
          <section class="panel"><h2>Screenings per week</h2>
            <div class="weeks" role="img" aria-label="Screenings in each of the last 8 weeks: ${st.per_week.join(', ')}">
              ${st.per_week.map((n, i) => `<div><b>${n || ''}</b><i style="height:${n / maxW * 85}%"></i><small>${day(st.weeks[i]).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}</small></div>`).join('')}
            </div>
          </section>
        </div>
        <section class="panel"><h2>Results by grade</h2>
          <p class="small muted">Uses the clinician's grade where a result was reviewed.</p>
          <div class="dist">${st.counts.map((c, i) => `<div class="r"><span>${LABELS[i]}</span><div class="bar"><i style="width:${c / maxC * 100}%;background:var(--g${i})"></i></div><span class="num">${c}</span></div>`).join('')}</div>
          <p class="small" style="margin-top:14px"><b>${st.referable}</b> referable (moderate or worse) · <b>${st.uncertain}</b> flagged as uncertain</p>
        </section>
      </div>`;
    $$('[data-s]', view).forEach(a => a.onclick = e => { e.preventDefault(); showScreening(+a.dataset.s); });
  }

  // ------------------------------------------------------------ patient form
  function patientForm(p = {}, isNew = true) {
    const sel = (name, opts, v) => `<select name="${name}">${opts.map(([val, txt]) => `<option value="${val}" ${String(v ?? '') === val ? 'selected' : ''}>${txt}</option>`).join('')}</select>`;
    return `<form class="pform" novalidate><div class="grid g2">
      <label class="f span2">Full name<input name="name" required maxlength="80" value="${esc(p.name)}"></label>
      <label class="f">Age<input name="age" type="number" inputmode="numeric" min="1" max="120" required value="${esc(p.age)}"></label>
      <label class="f">Sex${sel('sex', [['', 'Select'], ['female', 'Female'], ['male', 'Male'], ['other', 'Other']], p.sex)}</label>
      <label class="f">Years with diabetes<input name="diabetes_years" type="number" inputmode="decimal" min="0" max="80" step="0.5" required value="${esc(p.diabetes_years)}"></label>
      <label class="f">Diabetes type${sel('diabetes_type', [['', 'Select'], ['type2', 'Type 2'], ['type1', 'Type 1'], ['gestational', 'Gestational'], ['other', 'Other'], ['unknown', 'Not known']], p.diabetes_type)}</label>
      <label class="f">Latest HbA1c <small>(%, optional)</small><input name="hba1c" type="number" inputmode="decimal" min="3" max="20" step="0.1" value="${esc(p.hba1c)}"></label>
      <label class="f">Retinopathy found before?${sel('prev_dr', [['', 'Select'], ['none', 'No'], ['yes', 'Yes'], ['unknown', 'Not known']], p.prev_dr)}</label>
      <label class="f">Phone <small>(optional)</small><input name="phone" type="tel" inputmode="tel" maxlength="20" value="${esc(p.phone)}"></label>
      <label class="f">Village or town<input name="village" maxlength="80" value="${esc(p.village)}"></label>
      <label class="f">District<input name="district" maxlength="80" value="${esc(p.district)}"></label>
      ${isNew ? `<label class="f">Patient ID <small>(leave blank to auto-number)</small><input name="code" maxlength="30" placeholder="e.g. RMP-0042"></label>` : ''}
      <div class="span2 checks"><label class="chk"><input type="checkbox" name="on_insulin" ${p.on_insulin ? 'checked' : ''}>On insulin</label>
        <label class="chk"><input type="checkbox" name="hypertension" ${p.hypertension ? 'checked' : ''}>High blood pressure</label></div>
      <label class="f span2">Notes <small>(optional)</small><textarea name="notes" maxlength="1000">${esc(p.notes)}</textarea></label>
    </div>
    <div class="btns"><button class="btn">${isNew ? 'Save patient' : 'Save changes'}</button>${isNew ? '' : '<button type="button" class="btn ghost" data-close>Cancel</button>'}</div></form>`;
  }
  function readPatient(form) {
    const f = new FormData(form), o = {};
    for (const k of ['name', 'sex', 'diabetes_type', 'prev_dr', 'phone', 'village', 'district', 'notes', 'code']) if (f.has(k)) o[k] = f.get(k).trim();
    o.age = parseInt(f.get('age'), 10);
    o.diabetes_years = parseFloat(f.get('diabetes_years'));
    o.hba1c = f.get('hba1c') ? parseFloat(f.get('hba1c')) : null;
    o.on_insulin = f.has('on_insulin'); o.hypertension = f.has('hypertension');
    if (!o.name) throw new Error('Enter the patient\'s name.');
    if (!(o.age >= 1 && o.age <= 120)) throw new Error('Enter an age between 1 and 120.');
    if (!(o.diabetes_years >= 0 && o.diabetes_years <= 80)) throw new Error('Enter how many years the patient has had diabetes (0 if newly diagnosed).');
    return o;
  }
  function bindPatientForm(form, onSave, isNew = true) {
    form.onsubmit = async e => {
      e.preventDefault();
      const b = $('button.btn', form);
      try {
        const body = readPatient(form);
        b.disabled = true;
        const p = isNew ? await api('/patients', { method: 'POST', json: body }) : await api('/patients/' + form.dataset.id, { method: 'PATCH', json: body });
        toast(isNew ? `Patient ${p.code} saved` : 'Changes saved');
        onSave(p);
      } catch (err) { toast(err.message, true); }
      finally { b.disabled = false; }
    };
  }

  // ------------------------------------------------------------ new screening
  async function screen(r) {
    const st = { patient: null, eye: 'right', blob: null, url: null };
    view.innerHTML = `
      <div class="ph"><div><h1>New screening</h1><p>Choose the patient, photograph one eye, and run the AI check.</p></div></div>
      <div class="cols">
        <div class="stack">
          <section class="panel"><h2><span class="stepnum">1</span>Patient</h2><div id="pBox"></div></section>
          <section class="panel" id="imgPanel"><h2><span class="stepnum">2</span>Eye and image</h2>
            <div class="row" style="margin-bottom:16px"><span class="small muted">Which eye?</span>
              <div class="seg" role="group" aria-label="Eye">
                <button type="button" data-eye="right" aria-pressed="true">Right</button>
                <button type="button" data-eye="left" aria-pressed="false">Left</button>
                <button type="button" data-eye="unspecified" aria-pressed="false">Not recorded</button></div></div>
            <label class="drop" id="drop" tabindex="0">
              <input type="file" id="file" accept="image/jpeg,image/png,image/webp" class="sr">
              <span id="dropInner"><b>Choose a fundus photo</b><br>or drag it here. JPG or PNG, up to ${CFG.max_upload_mb} MB.</span>
            </label>
            <p class="small muted" style="margin-top:12px">Symptoms the patient reports</p>
            <div class="checks" id="symptoms">${CFG.symptoms.map(s => `<label class="chk"><input type="checkbox" value="${esc(s)}">${esc(s)}</label>`).join('')}</div>
            <label class="f" style="margin-top:14px">Notes <small>(optional)</small><textarea id="notes" maxlength="1000" placeholder="e.g. pupils dilated, image taken at camp"></textarea></label>
            <div class="btns"><button class="btn" id="go" disabled>Analyze image</button><span class="small muted" id="goHint">Choose a patient and an image first.</span></div>
            <div id="qualityMsg"></div>
          </section>
        </div>
        <div id="result" class="stack"><section class="panel"><h2>Result</h2><p class="muted">The AI grade, the explanation heatmap and the next step will appear here.</p>
          <p class="small muted">Tip: dilate pupils where possible and keep the optic disc and macula in frame. Blurry or dark images are rejected so you can retake them while the patient is still here.</p></section></div>
      </div>`;

    const pBox = $('#pBox');
    function renderPick() {
      if (st.patient) {
        const p = st.patient;
        pBox.innerHTML = `<div class="chosen"><div><b>${esc(p.name)}</b><div class="small muted">${esc(p.code)} · ${esc(p.age)} years · diabetes ${esc(p.diabetes_years)} yrs${p.village ? ' · ' + esc(p.village) : ''}</div></div>
          <button type="button" class="link" id="chg" style="margin-left:auto">Change</button></div>`;
        $('#chg').onclick = () => { st.patient = null; renderPick(); ready(); };
        return;
      }
      pBox.innerHTML = `<div class="pick"><label class="f">Find a registered patient<input id="ps" placeholder="Name, patient ID, village or phone" autocomplete="off"></label>
        <ul class="results" id="pr" hidden></ul></div>
        <p class="small muted" style="margin:12px 0 0">Not registered yet? <button type="button" class="link" id="newP">Register a new patient</button></p>
        <div id="newPForm" hidden style="margin-top:16px"></div>`;
      const search = debounce(async () => {
        const q = $('#ps').value.trim(), ul = $('#pr');
        if (!q) { ul.hidden = true; return; }
        try {
          const rows = await api('/patients?q=' + encodeURIComponent(q));
          ul.hidden = false;
          ul.innerHTML = rows.length ? rows.slice(0, 20).map(p => `<li><button type="button" data-id="${p.id}"><b>${esc(p.name)}</b><span class="small muted">${esc(p.code)} · ${esc(p.age)} yrs${p.village ? ' · ' + esc(p.village) : ''}</span><span style="margin-left:auto">${pill(p.last_grade)}</span></button></li>`).join('')
            : '<li class="small muted" style="padding:12px">No patient matches. Register them below.</li>';
          $$('button', ul).forEach(b => b.onclick = async () => { st.patient = await api('/patients/' + b.dataset.id); renderPick(); ready(); });
        } catch (e) { toast(e.message, true); }
      });
      $('#ps').oninput = search;
      $('#newP').onclick = () => {
        const box = $('#newPForm'); box.hidden = !box.hidden;
        if (!box.hidden) {
          box.innerHTML = patientForm();
          bindPatientForm($('form', box), p => { st.patient = p; renderPick(); ready(); });
          $('input[name=name]', box).focus();
        }
      };
    }

    function ready() {
      const ok = st.patient && st.blob;
      $('#go').disabled = !ok;
      $('#goHint').textContent = ok ? '' : !st.patient ? 'Choose a patient first.' : 'Choose an image first.';
    }

    $$('[data-eye]').forEach(b => b.onclick = () => {
      st.eye = b.dataset.eye;
      $$('[data-eye]').forEach(x => x.setAttribute('aria-pressed', x === b));
    });

    const drop = $('#drop'), file = $('#file');
    async function take(f) {
      if (!f) return;
      $('#qualityMsg').innerHTML = '';
      try {
        st.blob = await prepareImage(f);
        if (st.url) URL.revokeObjectURL(st.url);
        st.url = URL.createObjectURL(st.blob);
        $('#dropInner').innerHTML = `<img src="${st.url}" alt="Selected retinal image"><b>${esc(f.name)}</b><br><span class="small">${(st.blob.size / 1024).toFixed(0)} KB to upload · click to choose a different image</span>`;
      } catch (e) { st.blob = null; toast(e.message, true); }
      ready();
    }
    file.onchange = () => take(file.files[0]);
    drop.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); file.click(); } };
    drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
    drop.ondragleave = () => drop.classList.remove('over');
    drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); take(e.dataTransfer.files[0]); };

    $('#go').onclick = async () => {
      const b = $('#go'); b.disabled = true; b.innerHTML = '<span class="spin"></span> Analyzing';
      $('#qualityMsg').innerHTML = '';
      const fd = new FormData();
      fd.append('file', st.blob, 'fundus.jpg');
      fd.append('patient_id', st.patient.id);
      fd.append('eye', st.eye);
      fd.append('symptoms', $$('#symptoms input:checked').map(i => i.value).join(', '));
      fd.append('notes', $('#notes').value);
      try {
        const s = await api('/screenings', { method: 'POST', body: fd });
        const res = $('#result');
        res.innerHTML = '';
        renderResult(s, res, { fresh: true, onOtherEye: () => {
          const other = st.eye === 'right' ? 'left' : 'right';
          $(`[data-eye=${other}]`).click();
          st.blob = null; file.value = '';
          $('#dropInner').innerHTML = `<b>Choose the ${other} eye photo</b><br>or drag it here.`;
          ready(); $('#imgPanel').scrollIntoView({ behavior: 'smooth' });
        } });
        if (matchMedia('(max-width: 980px)').matches) res.scrollIntoView({ behavior: 'smooth' });
        toast('Screening saved');
        badge();
      } catch (e) {
        if (e.status === 422 && e.data && e.data.quality) {
          const q = e.data.quality;
          $('#qualityMsg').innerHTML = `<div class="flag alert"><b>Retake this photo.</b> ${esc(e.message.replace(/^Poor image quality: /, 'Problem: '))}
            <div class="small" style="margin-top:6px">Sharpness ${q.sharpness} (needs 15+) · brightness ${q.brightness} · retina visible ${q.visible}%</div></div>`;
        } else toast(e.message, true);
      } finally { b.innerHTML = 'Analyze image'; ready(); }
    };

    if (r.q.patient) { try { st.patient = await api('/patients/' + r.q.patient); } catch (e) { toast(e.message, true); } }
    if (r.stale()) return;
    renderPick(); ready();
  }

  async function prepareImage(f) {
    if (!/^image\/(jpeg|png|webp)$/.test(f.type)) throw new Error('Choose a JPG or PNG image.');
    if (f.size > 40 * 1024 * 1024) throw new Error('That file is too large. Choose an image under 40 MB.');
    // Resize on the device: faster uploads on weak connections, same AI result (the model works at 224 px).
    const bmp = await createImageBitmap(f);
    const MAX = 1280, s = Math.min(1, MAX / Math.max(bmp.width, bmp.height));
    if (s === 1 && f.type === 'image/jpeg' && f.size < 1.5e6) return f;
    const c = document.createElement('canvas');
    c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
    c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
    return await new Promise((ok, bad) => c.toBlob(b => b ? ok(b) : bad(new Error('Could not process this image.')), 'image/jpeg', 0.92));
  }

  // ------------------------------------------------------------ result view (new screening + drawer)
  function renderResult(s, host, opt = {}) {
    const g = s.final_grade ?? s.grade;
    const refer = g >= 2;
    const el = document.createElement('div');
    el.className = 'stack';
    const flags = [];
    if (s.change && s.change_type !== 'first') flags.push(`<div class="flag ${s.change_type === 'worse' ? 'alert' : s.change_type === 'better' ? 'ok' : 'info'}">${esc(s.change)}</div>`);
    if (s.uncertain) flags.push(`<div class="flag warn"><b>Uncertain result.</b> ${esc((s.uncertain_reasons || []).join(' '))} Ask a clinician to review this image.</div>`);
    if (s.referral && ['pending', 'referred'].includes(s.referral.status)) flags.push(`<div class="flag alert"><b>Referral open:</b> ${esc(s.referral.urgency)}, due by ${fmtDay(s.referral.due_date)}. <a href="#/referrals">Manage referrals</a></div>`);
    const heatIsOverlay = s.heat_kind !== 'blended';
    el.innerHTML = `
      <section class="panel">
        <div class="verdict">
          <div><div class="small muted">${esc(s.patient ? s.patient.name + ' · ' : '')}${esc(eyeName(s.eye))} · ${fmtTime(s.created_at)}</div>
            <div class="grade" style="color:var(--g${g});margin-top:6px">${LABELS[g]}</div>
            <div class="conf">${s.review_status === 'disagree' ? `Clinician grade. The AI said ${esc(s.severity)} (${s.confidence}%).` : `AI confidence ${s.confidence}%${s.review_status === 'agree' ? ', confirmed by a clinician' : ''}`}</div></div>
          <div style="margin-left:auto">${refer ? '<span class="tag alert">Refer to ophthalmologist</span>' : '<span class="tag ok">No referral needed</span>'}</div>
        </div>
        <p style="margin-top:14px">${esc(s.review_status === 'disagree' ? '' : s.advice)} Next screening of this eye is due ${fmtDay(s.next_due)}.</p>
        ${flags.join('')}
      </section>
      <section class="panel"><h2>Why the AI decided this</h2>
        <div class="xai">
          <figure><div class="frame"><img src="${s.image_url}" alt="Retinal image" loading="lazy"></div><figcaption>Retinal image</figcaption></figure>
          <figure><div class="frame">${heatIsOverlay ? `<img src="${s.image_url}" alt="" loading="lazy"><img class="heat" src="${s.heatmap_url}" alt="Grad-CAM heatmap over the retinal image" style="opacity:.8">` : `<img src="${s.heatmap_url}" alt="Grad-CAM heatmap">`}</div>
            <figcaption>Grad-CAM heatmap: red and yellow regions influenced the prediction most.</figcaption></figure>
        </div>
        ${heatIsOverlay ? '<div class="opacity"><label for="op' + s.id + '">Heatmap strength</label><input type="range" id="op' + s.id + '" min="0" max="100" value="80"></div>' : ''}
        <p class="small muted" style="margin-top:10px">The heatmap shows where the model looked. It is not a confirmed lesion map.</p>
      </section>
      <section class="panel"><h2>Probability for each grade</h2>
        <div class="probs">${(s.probs || []).map((p, i) => `<div class="r ${i === s.grade ? 'top' : ''}"><span>${LABELS[i]}</span><div class="bar"><i style="width:${p}%;background:var(--g${i})"></i></div><span>${p}%</span></div>`).join('')}</div>
        ${s.quality ? `<p class="small muted" style="margin-top:12px">Image quality ${s.quality.score}/100: sharpness ${s.quality.sharpness}, brightness ${s.quality.brightness}, retina visible ${s.quality.visible}%.</p>` : ''}
        ${s.symptoms ? `<p class="small"><b>Symptoms:</b> ${esc(s.symptoms)}</p>` : ''}${s.notes ? `<p class="small"><b>Notes:</b> ${esc(s.notes)}</p>` : ''}
      </section>
      <section class="panel" id="rv${s.id}"></section>
      <div class="btns">
        <a class="btn" href="${s.report_url}" target="_blank" rel="noopener">Download PDF report</a>
        ${s.patient ? `<a class="btn ghost" href="#/patients/${s.patient.id || s.patient_id}">Open patient record</a>` : ''}
        ${opt.fresh ? '<button type="button" class="btn ghost" data-other>Screen the other eye</button>' : ''}
        ${opt.drawer ? '<button type="button" class="btn danger" data-del style="margin-left:auto">Delete screening</button>' : ''}
      </div>`;
    host.appendChild(el);
    const op = $('#op' + s.id, el);
    if (op) op.oninput = () => $('img.heat', el).style.opacity = op.value / 100;
    if (opt.fresh) $('[data-other]', el).onclick = opt.onOtherEye;
    if (opt.drawer) $('[data-del]', el).onclick = async () => {
      if (!confirm('Delete this screening and its images? This cannot be undone.')) return;
      try { await api('/screenings/' + s.id, { method: 'DELETE' }); toast('Screening deleted'); close('drawer'); opt.onChange && opt.onChange(); badge(); }
      catch (e) { toast(e.message, true); }
    };
    renderReview(s, $('#rv' + s.id, el), updated => { host.innerHTML = ''; renderResult({ ...updated, change: s.change, change_type: s.change_type }, host, opt); opt.onChange && opt.onChange(); badge(); });
  }

  function renderReview(s, box, onSaved, editing = false) {
    if (s.review_status !== 'pending' && !editing) {
      box.innerHTML = `<h2>Clinician review</h2>
        <p>${s.review_status === 'agree' ? 'Agreed with the AI grade.' : `Changed the grade from ${esc(s.severity)} to <b>${esc(LABELS[s.review_grade])}</b>.`}</p>
        ${s.review_note ? `<p class="small">${esc(s.review_note)}</p>` : ''}
        <p class="small muted">${esc(s.reviewed_by || '')}, ${fmtTime(s.reviewed_at)}. <button type="button" class="link" data-edit>Change review</button></p>`;
      $('[data-edit]', box).onclick = () => renderReview(s, box, onSaved, true);
      return;
    }
    box.innerHTML = `<h2>Clinician review</h2>
      <p class="small muted">A doctor or optometrist confirms or corrects the AI grade. A corrected grade updates referrals and the next screening date.</p>
      <div class="seg" role="group" aria-label="Review decision" style="margin:6px 0 14px">
        <button type="button" data-v="agree" aria-pressed="true">Agree with AI</button><button type="button" data-v="disagree" aria-pressed="false">Change the grade</button></div>
      <div class="grid g2">
        <label class="f" data-g hidden>Clinician's grade<select name="grade">${LABELS.map((l, i) => `<option value="${i}" ${i === s.grade ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="f">Reviewed by<input name="reviewer" maxlength="80" placeholder="${esc(ME.full_name || ME.username)}" value="${esc(s.reviewed_by || '')}"></label>
        <label class="f span2">Note <small>(optional)</small><textarea name="note" maxlength="1000">${esc(s.review_note || '')}</textarea></label>
      </div>
      <div class="btns"><button type="button" class="btn" data-save>Save review</button></div>`;
    let v = 'agree';
    $$('[data-v]', box).forEach(b => b.onclick = () => { v = b.dataset.v; $$('[data-v]', box).forEach(x => x.setAttribute('aria-pressed', x === b)); $('[data-g]', box).hidden = v !== 'disagree'; });
    if (s.review_status === 'disagree') $('[data-v=disagree]', box).click();
    $('[data-save]', box).onclick = async () => {
      try {
        const body = { status: v, note: $('[name=note]', box).value, reviewer: $('[name=reviewer]', box).value };
        if (v === 'disagree') body.grade = +$('[name=grade]', box).value;
        const u = await api(`/screenings/${s.id}/review`, { method: 'POST', json: body });
        toast('Review saved'); onSaved(u);
      } catch (e) { toast(e.message, true); }
    };
  }

  async function showScreening(id, onChange) {
    const body = open('drawer', 'Screening result', '<div class="loading"><span class="spin"></span></div>');
    try {
      const s = await api('/screenings/' + id);
      $('#drawerTitle').textContent = `Screening #${s.id}`;
      body.innerHTML = '';
      renderResult(s, body, { drawer: true, onChange: onChange || (() => { if (parse().name !== 'screen') route(); }) });
    } catch (e) { body.innerHTML = `<p class="flag alert">${esc(e.message)}</p>`; }
  }

  // ------------------------------------------------------------ patients
  async function patients(r) {
    view.innerHTML = `<div class="ph"><div><h1>Patients</h1><p>Everyone you have registered, with their latest result.</p></div>
      <div class="actions"><button class="btn" id="addP">Register patient</button></div></div>
      <section class="panel"><div class="filters"><input class="in" id="q" placeholder="Search name, ID, village or phone" value="${esc(r.q.q || '')}">
        <select class="in" id="due"><option value="">All patients</option><option value="1" ${r.q.due ? 'selected' : ''}>Due for screening</option></select></div>
        <div id="list"></div></section>`;
    const load = async () => {
      const rows = await api('/patients' + qs({ q: $('#q').value.trim(), due: $('#due').value }));
      if (r.stale()) return;
      const list = $('#list');
      if (!rows.length) { list.innerHTML = `<div class="empty"><b>${$('#q').value || $('#due').value ? 'No patients match' : 'No patients yet'}</b>${$('#q').value || $('#due').value ? 'Try a different search.' : 'Register your first patient to start screening.'}</div>`; return; }
      list.innerHTML = `<div class="scroll"><table class="tbl"><thead><tr><th>ID</th><th>Name</th><th class="num">Age</th><th>Village</th><th>Latest result</th><th>Last screened</th><th>Next screening</th></tr></thead><tbody>
        ${rows.map(p => `<tr class="click" data-id="${p.id}" tabindex="0"><td>${esc(p.code)}</td><td><b>${esc(p.name)}</b>${p.open_referrals ? ' <span class="tag alert">Referral open</span>' : ''}</td><td class="num">${esc(p.age)}</td><td>${esc(p.village || '–')}</td><td>${pill(p.last_grade)}</td><td>${fmtDate(p.last_screened)}</td><td>${p.n_screenings ? due(p.next_due) : '<span class="overdue">Never screened</span>'}</td></tr>`).join('')}
        </tbody></table></div><p class="small muted" style="margin-top:12px">${rows.length} patient${rows.length === 1 ? '' : 's'}</p>`;
      $$('tr[data-id]', list).forEach(tr => { tr.onclick = () => location.hash = '#/patients/' + tr.dataset.id; tr.onkeydown = e => { if (e.key === 'Enter') tr.click(); }; });
    };
    $('#q').oninput = debounce(load); $('#due').onchange = load;
    $('#addP').onclick = () => {
      const b = open('modal', 'Register patient', patientForm());
      bindPatientForm($('form', b), p => { close('modal'); location.hash = '#/patients/' + p.id; });
    };
    await load();
  }

  async function patient(r) {
    const p = await api('/patients/' + r.id);
    if (r.stale()) return;
    const sx = { female: 'Female', male: 'Male', other: 'Other' }[p.sex] || '–';
    const dt = { type1: 'Type 1', type2: 'Type 2', gestational: 'Gestational', other: 'Other', unknown: 'Not known' }[p.diabetes_type] || '–';
    const byEye = {};
    for (const s of p.screenings) (byEye[s.eye] = byEye[s.eye] || []).push(s);
    view.innerHTML = `
      <div class="ph"><div><p class="small"><a href="#/patients">Patients</a></p><h1>${esc(p.name)}</h1><p>${esc(p.code)} · registered ${fmtDate(p.created_at)}</p></div>
        <div class="actions"><a class="btn" href="#/screen?patient=${p.id}">New screening</a><button class="btn ghost" id="edit">Edit details</button></div></div>
      <section class="panel"><dl class="facts">
        <div><dt>Age / sex</dt><dd>${esc(p.age)} / ${sx}</dd></div>
        <div><dt>Diabetes</dt><dd>${dt}, ${esc(p.diabetes_years)} years</dd></div>
        <div><dt>HbA1c</dt><dd>${p.hba1c ? esc(p.hba1c) + '%' : '–'}</dd></div>
        <div><dt>Treatment</dt><dd>${p.on_insulin ? 'On insulin' : 'Not on insulin'}${p.hypertension ? ', high BP' : ''}</dd></div>
        <div><dt>Earlier retinopathy</dt><dd>${{ none: 'No', yes: 'Yes', unknown: 'Not known' }[p.prev_dr] || '–'}</dd></div>
        <div><dt>Phone</dt><dd>${p.phone ? `<a href="tel:${esc(p.phone)}">${esc(p.phone)}</a>` : '–'}</dd></div>
        <div><dt>Village / district</dt><dd>${esc([p.village, p.district].filter(Boolean).join(', ') || '–')}</dd></div>
      </dl>${p.notes ? `<p class="small" style="margin:14px 0 0">${esc(p.notes)}</p>` : ''}</section>
      <section class="panel"><h2>Progression</h2>
        ${p.screenings.length ? Object.entries(byEye).map(([eye, list]) => `<div class="eye tl-eye"><p class="eye small" style="font-weight:600;margin:6px 0">${esc(eyeName(eye))}</p><div class="tl">
          ${list.map(s => { const g = s.final_grade; return `<div class="pt"><div class="dot" style="background:var(--g${g})"></div><b>${LABELS[g]}</b><span class="muted">${fmtDate(s.created_at)}</span></div>`; }).join('')}</div></div>`).join('')
          : `<div class="empty"><b>Not screened yet</b><a class="btn sm" href="#/screen?patient=${p.id}">Screen now</a></div>`}
      </section>
      ${p.screenings.length ? `<section class="panel"><h2>Screenings</h2><div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Eye</th><th>Result</th><th class="num">AI confidence</th><th>Review</th><th></th></tr></thead><tbody>
        ${[...p.screenings].reverse().map(s => `<tr class="click" data-s="${s.id}" tabindex="0"><td>${fmtTime(s.created_at)}</td><td>${esc(eyeName(s.eye))}</td><td>${pill(s.final_grade)}</td><td class="num">${s.confidence}%</td><td>${reviewTag(s)}</td><td><a href="${s.report_url}" target="_blank" rel="noopener" data-stop>PDF</a></td></tr>`).join('')}
      </tbody></table></div></section>` : ''}
      ${p.referrals.length ? `<section class="panel"><h2>Referrals</h2><div id="prefs"></div></section>` : ''}
      <p style="margin-top:28px"><button class="btn danger sm" id="delP">Delete patient and all records</button></p>`;
    $$('tr[data-s]').forEach(tr => { tr.onclick = e => { if (!e.target.closest('[data-stop]')) showScreening(+tr.dataset.s); }; tr.onkeydown = e => { if (e.key === 'Enter') showScreening(+tr.dataset.s); }; });
    if (p.referrals.length) renderRefs($('#prefs'), p.referrals.map(x => ({ ...x, patient_name: p.name, patient_phone: p.phone })), true);
    $('#edit').onclick = () => {
      const b = open('modal', 'Edit patient', patientForm(p, false));
      const f = $('form', b); f.dataset.id = p.id;
      bindPatientForm(f, () => { close('modal'); route(); }, false);
    };
    $('#delP').onclick = async () => {
      if (!confirm(`Delete ${p.name} and all their screenings and referrals? This cannot be undone.`)) return;
      try { await api('/patients/' + p.id, { method: 'DELETE' }); toast('Patient deleted'); location.hash = '#/patients'; badge(); }
      catch (e) { toast(e.message, true); }
    };
  }

  // ------------------------------------------------------------ referrals
  function renderRefs(host, rows, compact) {
    host.innerHTML = rows.map(r => `<div class="ref-card">
      <div><div class="who">${compact ? `<b>${fmtDate(r.created_at)}</b>` : `<a href="#/patients/${r.patient_id}">${esc(r.patient_name)}</a> <span class="small muted">${esc(r.patient_code || '')}</span>`}</div>
        <div class="meta">${urg(r.urgency)}${r.grade != null ? pill(r.grade) : ''}<span>Due ${fmtDay(r.due_date)}${r.overdue ? ' <span class="overdue">(overdue)</span>' : ''}</span>
          ${r.facility ? `<span>To ${esc(r.facility)}</span>` : ''}${!compact && r.patient_phone ? `<a href="tel:${esc(r.patient_phone)}">${esc(r.patient_phone)}</a>` : ''}${!compact && r.patient_village ? `<span>${esc(r.patient_village)}</span>` : ''}</div>
        ${r.notes ? `<div class="small" style="margin-top:6px">${esc(r.notes)}</div>` : ''}${r.outcome ? `<div class="small" style="margin-top:4px"><b>Outcome:</b> ${esc(r.outcome)}</div>` : ''}</div>
      <div class="side-a">${statusTag(r.status)}<button type="button" class="btn ghost sm" data-r="${r.id}">Update</button></div></div>`).join('');
    $$('[data-r]', host).forEach(b => b.onclick = () => editRef(rows.find(r => r.id === +b.dataset.r)));
  }
  function editRef(r) {
    const b = open('modal', 'Update referral', `<form><p class="muted" style="margin-top:0">${esc(r.patient_name)}</p><div class="grid g2">
      <label class="f">Status<select name="status">${[['pending', 'Not yet referred'], ['referred', 'Referred'], ['attended', 'Seen by specialist'], ['closed', 'Closed']].map(([v, t]) => `<option value="${v}" ${r.status === v ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
      <label class="f">Due by<input type="date" name="due_date" value="${esc(r.due_date || '')}"></label>
      <label class="f span2">Referred to <small>(hospital or eye clinic)</small><input name="facility" maxlength="120" value="${esc(r.facility || '')}" placeholder="e.g. District Hospital eye OPD"></label>
      <label class="f span2">Notes<textarea name="notes" maxlength="1000">${esc(r.notes || '')}</textarea></label>
      <label class="f span2">Specialist's findings <small>(after the visit)</small><textarea name="outcome" maxlength="1000">${esc(r.outcome || '')}</textarea></label>
      </div><div class="btns"><button class="btn">Save referral</button><button type="button" class="btn ghost" data-close>Cancel</button></div></form>`);
    $('form', b).onsubmit = async e => {
      e.preventDefault();
      const f = new FormData(e.target), body = {};
      for (const k of ['status', 'facility', 'notes', 'outcome']) body[k] = f.get(k);
      if (f.get('due_date')) body.due_date = f.get('due_date');
      try { await api('/referrals/' + r.id, { method: 'PATCH', json: body }); toast('Referral saved'); close('modal'); route(); badge(); }
      catch (err) { toast(err.message, true); }
    };
  }
  async function referrals(r) {
    const status = r.q.status || 'open';
    const tabs = [['open', 'Open'], ['pending', 'Not yet referred'], ['referred', 'Referred'], ['attended', 'Seen'], ['closed', 'Closed'], ['all', 'All']];
    const rows = await api('/referrals?status=' + status);
    if (r.stale()) return;
    view.innerHTML = `<div class="ph"><div><h1>Referrals</h1><p>Patients with moderate retinopathy or worse, tracked until a specialist sees them.</p></div></div>
      <div class="seg" role="group" aria-label="Filter referrals" style="margin-bottom:16px;flex-wrap:wrap">${tabs.map(([v, t]) => `<button type="button" aria-pressed="${v === status}" data-t="${v}">${t}</button>`).join('')}</div>
      <section class="panel" id="refs"></section>`;
    $$('[data-t]').forEach(b => b.onclick = () => location.hash = '#/referrals?status=' + b.dataset.t);
    if (!rows.length) $('#refs').innerHTML = `<div class="empty"><b>No referrals here</b>${status === 'open' ? 'Referrals open automatically when a screening finds moderate retinopathy or worse.' : 'Try another filter.'}</div>`;
    else renderRefs($('#refs'), rows);
  }

  // ------------------------------------------------------------ screenings
  async function screenings(r) {
    view.innerHTML = `<div class="ph"><div><h1>Screenings</h1><p>Every AI result, newest first.</p></div></div>
      <section class="panel"><div class="filters">
        <input class="in" id="q" placeholder="Search patient name or ID" value="${esc(r.q.q || '')}">
        <select class="in" id="grade"><option value="">All grades</option><option value="referable">Referable (moderate or worse)</option><option value="uncertain">Uncertain</option>${LABELS.map((l, i) => `<option value="${i}">${l}</option>`).join('')}</select>
        <select class="in" id="review"><option value="">Any review status</option><option value="pending">Not reviewed</option><option value="agree">Confirmed</option><option value="disagree">Regraded</option></select>
      </div><div id="list"></div></section>`;
    $('#grade').value = r.q.grade || ''; $('#review').value = r.q.review || '';
    const load = async () => {
      const rows = await api('/screenings' + qs({ q: $('#q').value.trim(), grade: $('#grade').value, review: $('#review').value }));
      if (r.stale()) return;
      const list = $('#list');
      if (!rows.length) { list.innerHTML = '<div class="empty"><b>No screenings match</b>Change the filters, or <a href="#/screen">run a new screening</a>.</div>'; return; }
      list.innerHTML = `<div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Patient</th><th>Eye</th><th>Result</th><th class="num">AI confidence</th><th>Review</th></tr></thead><tbody>
        ${rows.map(s => `<tr class="click" data-s="${s.id}" tabindex="0"><td>${fmtTime(s.created_at)}</td><td><b>${esc(s.patient_name)}</b> <span class="small muted">${esc(s.patient_code)}</span></td><td>${esc(eyeName(s.eye))}</td><td>${pill(s.final_grade)}${s.uncertain ? ' <span class="tag warn">Uncertain</span>' : ''}</td><td class="num">${s.confidence}%</td><td>${reviewTag(s)}</td></tr>`).join('')}
      </tbody></table></div><p class="small muted" style="margin-top:12px">${rows.length} screening${rows.length === 1 ? '' : 's'}</p>`;
      $$('tr[data-s]', list).forEach(tr => { tr.onclick = () => showScreening(+tr.dataset.s, load); tr.onkeydown = e => { if (e.key === 'Enter') tr.click(); }; });
    };
    $('#q').oninput = debounce(load); $('#grade').onchange = load; $('#review').onchange = load;
    await load();
  }

  // ------------------------------------------------------------ account
  async function account() {
    view.innerHTML = `<div class="ph"><div><h1>Account</h1><p>Signed in as <b>${esc(ME.username)}</b> since ${fmtDate(ME.created_at)}.</p></div>
      <div class="actions"><button class="btn ghost" id="out">Log out</button></div></div>
      <div class="cols"><div class="stack">
        <section class="panel"><h2>Profile</h2><p class="small muted">Your name and facility are printed on screening reports.</p>
          <form id="prof" class="grid g2"><label class="f">Full name<input name="full_name" maxlength="80" value="${esc(ME.full_name || '')}"></label>
            <label class="f">Facility<input name="facility" maxlength="120" value="${esc(ME.facility || '')}"></label>
            <div class="span2"><button class="btn">Save profile</button></div></form></section>
        <section class="panel"><h2>Change password</h2><p class="small muted">You stay logged in here. Other devices are logged out.</p>
          <form id="pw" class="grid g2"><label class="f">Current password<input name="old" type="password" autocomplete="current-password" required></label>
            <label class="f">New password <small>(6+ characters)</small><input name="new" type="password" autocomplete="new-password" minlength="6" required></label>
            <div class="span2"><button class="btn">Change password</button></div></form></section></div>
        <section class="panel"><h2>Delete account</h2><p class="small">Permanently deletes your account and every patient, screening and referral you created.</p>
          <form id="del"><label class="f">Confirm with your password<input name="password" type="password" autocomplete="current-password" required></label>
          <div class="btns"><button class="btn danger">Delete my account</button></div></form></section></div>`;
    $('#out').onclick = async () => { await api('/auth/logout', { method: 'POST' }).catch(() => {}); location.href = '/'; };
    $('#prof').onsubmit = async e => {
      e.preventDefault(); const f = new FormData(e.target);
      try { ME = { ...ME, ...await api('/auth/me', { method: 'PATCH', json: { full_name: f.get('full_name'), facility: f.get('facility') } }) }; showMe(); toast('Profile saved'); }
      catch (err) { toast(err.message, true); }
    };
    $('#pw').onsubmit = async e => {
      e.preventDefault(); const f = new FormData(e.target);
      if (f.get('new').length < 6) { toast('New password needs at least 6 characters.', true); return; }
      try { await api('/auth/password', { method: 'POST', json: { old: f.get('old'), new: f.get('new') } }); e.target.reset(); toast('Password changed'); }
      catch (err) { toast(err.message, true); }
    };
    $('#del').onsubmit = async e => {
      e.preventDefault();
      if (!confirm('Delete your account and all its records permanently?')) return;
      try { await api('/auth/delete-account', { method: 'POST', json: { password: new FormData(e.target).get('password') } }); location.href = '/'; }
      catch (err) { toast(err.message, true); }
    };
  }

  // ------------------------------------------------------------ start
  function showMe() {
    $('#meName').textContent = ME.full_name || ME.username;
    $('#meFacility').textContent = ME.facility || '@' + ME.username;
    $('#avatar').textContent = (ME.full_name || ME.username)[0].toUpperCase();
  }
  $('#themeBtn').onclick = () => theme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  theme();
  (async () => {
    try {
      [ME, CFG] = await Promise.all([api('/auth/me'), api('/config')]);
    } catch (e) {
      if (e.status !== 401) view.innerHTML = `<div class="panel empty"><b>Cannot reach the server</b>${esc(e.message)}<div class="btns" style="justify-content:center"><button class="btn sm" onclick="location.reload()">Try again</button></div></div>`;
      return;
    }
    showMe(); badge();
    window.addEventListener('hashchange', route);
    route();
  })();
})();
