/* DRisight dashboard: a small hash-routed single-page app with no build step. */
(() => {
  const { api, esc, toast, theme } = Dri;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const LABELS = ['No DR', 'Mild', 'Moderate', 'Severe', 'Proliferative DR'];
  const ROLE = { health_worker: 'Health worker', doctor: 'Doctor', admin: 'Clinic admin' };
  const GENDER = { female: 'Female', male: 'Male', transgender: 'Transgender', other: 'Other', prefer_not: 'Prefer not to say' };
  const view = $('#view');
  let ME = null, CFG = { symptoms: [], max_upload_mb: 10 };
  let camStream = null;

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
  function ageFrom(dob) {
    if (!dob) return null;
    const b = day(dob), t = new Date();
    let a = t.getFullYear() - b.getFullYear();
    if (t.getMonth() < b.getMonth() || (t.getMonth() === b.getMonth() && t.getDate() < b.getDate())) a--;
    return a;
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
  const srcLink = s => `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a>`;
  const canReview = () => ME && (ME.role === 'doctor' || ME.role === 'admin');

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
  const routes = { overview, screen, patients, patient, referrals, screenings, review, reminders, clinic, learn, account };
  function parse() {
    const h = location.hash.replace(/^#\/?/, '') || 'overview';
    const [path, query] = h.split('?');
    const [name, id] = path.split('/');
    return { name: name === 'patients' && id ? 'patient' : name, id, q: Object.fromEntries(new URLSearchParams(query || '')) };
  }
  function stopCamera() { if (camStream) { camStream.getTracks().forEach(t => t.stop()); camStream = null; } }
  let navSeq = 0;
  async function route() {
    const my = ++navSeq;
    const r = parse();
    r.stale = () => my !== navSeq;   // a newer navigation started: stop rendering this one
    stopCamera();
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
      const rv = $('#revCount');
      if (rv) { rv.hidden = !st.pending_reviews || !canReview(); rv.textContent = st.pending_reviews; }
      const rm = $('#remCount');
      if (rm) { rm.hidden = !st.reminders_due; rm.textContent = st.reminders_due; }
      return st;
    } catch (e) { return null; }
  }

  // ------------------------------------------------------------ small charts
  function sparkline(points, { w = 280, h = 70, min, max, color = 'var(--brand)', fmt = v => v } = {}) {
    const vals = points.map(p => p.v);
    if (vals.length < 1) return '';
    const lo = min ?? Math.min(...vals), hi = max ?? Math.max(...vals);
    const sx = i => vals.length === 1 ? w / 2 : 14 + i * (w - 28) / (vals.length - 1);
    const sy = v => h - 16 - (hi === lo ? 0.5 : (v - lo) / (hi - lo)) * (h - 30);
    const path = vals.map((v, i) => `${i ? 'L' : 'M'}${sx(i).toFixed(1)},${sy(v).toFixed(1)}`).join(' ');
    return `<svg viewBox="0 0 ${w} ${h}" class="spark" role="img" aria-label="Trend: ${vals.join(', ')}">
      <path d="${path}" fill="none" stroke="${color}" stroke-width="2"/>
      ${vals.map((v, i) => `<circle cx="${sx(i)}" cy="${sy(v)}" r="3.5" fill="${color}"/><text x="${sx(i)}" y="${sy(v) - 7}" text-anchor="middle">${esc(fmt(v))}</text><text x="${sx(i)}" y="${h - 2}" text-anchor="middle" class="d">${esc(points[i].label)}</text>`).join('')}
    </svg>`;
  }

  // ------------------------------------------------------------ overview
  async function overview(r) {
    const [st, refs, duePts, toReview] = await Promise.all([
      api('/stats'), api('/referrals?status=open'), api('/patients?due=1'), api('/screenings?review=pending&limit=200')]);
    if (r.stale()) return;
    const name = (ME.full_name || ME.username).split(' ')[0];
    const needsReview = toReview.filter(s => s.grade >= 2 || s.uncertain);
    if (!st.screenings && !st.patients) {
      view.innerHTML = `<div class="ph"><div><h1>Welcome, ${esc(name)}</h1><p>${esc(ME.clinic_name || '')} · ${esc(ROLE[ME.role])}</p></div></div>
        <div class="panel empty"><b>No screenings yet</b>Register a patient and upload or scan a retinal photo to run your first screening.
        <div class="btns" style="justify-content:center"><a class="btn" href="#/screen">Start a screening</a>${ME.role === 'admin' ? '<a class="btn ghost" href="#/clinic">Invite your team</a>' : ''}</div></div>`;
      return;
    }
    const maxW = Math.max(1, ...st.per_week), maxC = Math.max(1, ...st.counts);
    const todo = [
      ...refs.filter(x => x.overdue).map(x => ({ html: `<span class="tag alert">Overdue referral</span><a href="#/patients/${x.patient_id}">${esc(x.patient_name)}</a>`, when: due(x.due_date) })),
      ...needsReview.slice(0, 8).map(s => ({ html: `<span class="tag warn">Review result</span><a href="#" data-s="${s.id}">${esc(s.patient_name)}, ${esc(eyeName(s.eye).toLowerCase())}</a>`, when: pill(s.grade) })),
      ...duePts.slice(0, 8).map(p => ({ html: `<span class="tag">Re-screen</span><a href="#/screen?patient=${p.id}">${esc(p.name)}</a>`, when: p.n_screenings ? due(p.next_due) : 'Never screened' })),
    ];
    view.innerHTML = `
      <div class="ph"><div><h1>Welcome, ${esc(name)}</h1><p>${esc(ME.clinic_name || '')} · ${esc(ROLE[ME.role])} · ${fmtDate(new Date().toISOString())}</p></div>
        <div class="actions"><a class="btn" href="#/screen">New screening</a></div></div>
      <div class="tiles">
        <a class="tile" href="#/screenings"><b>${st.screenings}</b><span>Screenings</span></a>
        <a class="tile" href="#/patients"><b>${st.patients}</b><span>Patients</span>${st.due_rescreening ? `<em>${st.due_rescreening} due for re-screening</em>` : ''}</a>
        <a class="tile" href="${canReview() ? '#/review' : '#/screenings?review=pending'}"><b>${st.awaiting_review}</b><span>Flagged results awaiting review</span></a>
        <a class="tile" href="#/referrals"><b>${st.open_referrals}</b><span>Open referrals</span>${st.overdue_referrals ? `<em>${st.overdue_referrals} overdue</em>` : ''}</a>
      </div>
      ${st.reminders_due ? `<a class="banner" href="#/reminders"><b>${st.reminders_due} patient${st.reminders_due === 1 ? '' : 's'}</b> need a follow-up reminder this week. Send WhatsApp or SMS reminders</a>` : ''}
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
    const today = new Date().toISOString().slice(0, 10);
    return `<form class="pform" novalidate><div class="grid g2">
      <label class="f span2">Full name<input name="name" required maxlength="80" value="${esc(p.name)}"></label>
      <label class="f">Date of birth<input name="dob" type="date" max="${today}" min="1900-01-01" required value="${esc(p.dob)}"><small class="agehint">${p.dob ? 'Age ' + ageFrom(p.dob) : ''}</small></label>
      <label class="f">Gender${sel('gender', [['', 'Select'], ['female', 'Female'], ['male', 'Male'], ['transgender', 'Transgender'], ['other', 'Other'], ['prefer_not', 'Prefer not to say']], p.gender)}</label>
      <label class="f">Years with diabetes<input name="diabetes_years" type="number" inputmode="decimal" min="0" max="80" step="0.5" required value="${esc(p.diabetes_years)}"></label>
      <label class="f">Diabetes type${sel('diabetes_type', [['', 'Select'], ['type2', 'Type 2'], ['type1', 'Type 1'], ['gestational', 'Gestational'], ['other', 'Other'], ['unknown', 'Not known']], p.diabetes_type)}</label>
      <label class="f">Latest HbA1c <small>(%, optional)</small><input name="hba1c" type="number" inputmode="decimal" min="3" max="20" step="0.1" value="${esc(p.hba1c)}"></label>
      <label class="f">Retinopathy found before?${sel('prev_dr', [['', 'Select'], ['none', 'No'], ['yes', 'Yes'], ['unknown', 'Not known']], p.prev_dr)}</label>
      <label class="f">Phone <small>(for reminders)</small><input name="phone" type="tel" inputmode="tel" maxlength="20" value="${esc(p.phone)}" placeholder="10-digit mobile"></label>
      <label class="f">District<input name="district" maxlength="80" value="${esc(p.district)}"></label>
      <label class="f span2">Address<textarea name="address" maxlength="300" rows="2" placeholder="House, street, village or town, PIN code">${esc(p.address)}</textarea></label>
      ${isNew ? `<label class="f">Patient ID <small>(leave blank to auto-number)</small><input name="code" maxlength="30" placeholder="e.g. RMP-0042"></label>` : ''}
      <div class="span2 checks"><label class="chk"><input type="checkbox" name="on_insulin" ${p.on_insulin ? 'checked' : ''}>On insulin</label>
        <label class="chk"><input type="checkbox" name="hypertension" ${p.hypertension ? 'checked' : ''}>High blood pressure</label></div>
      <label class="f span2">Notes <small>(optional)</small><textarea name="notes" maxlength="1000">${esc(p.notes)}</textarea></label>
    </div>
    <div class="btns"><button class="btn">${isNew ? 'Save patient' : 'Save changes'}</button>${isNew ? '' : '<button type="button" class="btn ghost" data-close>Cancel</button>'}</div></form>`;
  }
  function readPatient(form) {
    const f = new FormData(form), o = {};
    for (const k of ['name', 'dob', 'gender', 'diabetes_type', 'prev_dr', 'phone', 'address', 'district', 'notes', 'code']) if (f.has(k)) o[k] = f.get(k).trim();
    o.diabetes_years = parseFloat(f.get('diabetes_years'));
    o.hba1c = f.get('hba1c') ? parseFloat(f.get('hba1c')) : null;
    o.on_insulin = f.has('on_insulin'); o.hypertension = f.has('hypertension');
    if (!o.name) throw new Error('Enter the patient\'s name.');
    if (!o.dob) throw new Error('Enter the date of birth.');
    if (day(o.dob) > new Date()) throw new Error('Date of birth cannot be in the future.');
    if (!(o.diabetes_years >= 0 && o.diabetes_years <= 80)) throw new Error('Enter how many years the patient has had diabetes (0 if newly diagnosed).');
    return o;
  }
  function bindPatientForm(form, onSave, isNew = true) {
    const dob = $('[name=dob]', form);
    dob.oninput = () => { const a = ageFrom(dob.value); $('.agehint', form).textContent = dob.value && a >= 0 ? `Age ${a}` : ''; };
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
    const st = { patient: null, eye: 'right', blob: null, url: null, mode: 'upload' };
    view.innerHTML = `
      <div class="ph"><div><h1>New screening</h1><p>Choose the patient, record today's vitals, then upload or scan one eye.</p></div></div>
      <div class="cols">
        <div class="stack">
          <section class="panel"><h2><span class="stepnum">1</span>Patient</h2><div id="pBox"></div></section>
          <section class="panel"><h2><span class="stepnum">2</span>Today's vitals <small class="muted">(optional)</small></h2>
            <div class="grid g4">
              <label class="f">HbA1c <small>%</small><input id="vA1c" type="number" step="0.1" min="3" max="20" inputmode="decimal"></label>
              <label class="f">Blood sugar <small>mg/dL</small><input id="vRbs" type="number" min="20" max="800" inputmode="numeric"></label>
              <label class="f">BP systolic<input id="vSys" type="number" min="60" max="260" inputmode="numeric" placeholder="120"></label>
              <label class="f">BP diastolic<input id="vDia" type="number" min="30" max="160" inputmode="numeric" placeholder="80"></label>
            </div><p class="small muted" style="margin:8px 0 0">Vitals feed the risk calculator and are tracked across visits.</p></section>
          <section class="panel" id="imgPanel"><h2><span class="stepnum">3</span>Eye and image</h2>
            <div class="row" style="margin-bottom:14px"><span class="small muted">Which eye?</span>
              <div class="seg" role="group" aria-label="Eye">
                <button type="button" data-eye="right" aria-pressed="true">Right</button>
                <button type="button" data-eye="left" aria-pressed="false">Left</button>
                <button type="button" data-eye="unspecified" aria-pressed="false">Not recorded</button></div></div>
            <div class="seg" role="tablist" aria-label="Image source" style="margin-bottom:14px">
              <button type="button" data-mode="upload" aria-pressed="true">Upload a photo</button>
              <button type="button" data-mode="camera" aria-pressed="false">Scan with camera</button></div>
            <div id="srcBox"></div>
            <p class="small muted" style="margin-top:12px">Symptoms the patient reports</p>
            <div class="checks" id="symptoms">${CFG.symptoms.map(s => `<label class="chk"><input type="checkbox" value="${esc(s)}">${esc(s)}</label>`).join('')}</div>
            <label class="f" style="margin-top:14px">Notes <small>(optional)</small><textarea id="notes" maxlength="1000" placeholder="e.g. pupils dilated, image taken at camp"></textarea></label>
            <div class="btns"><button class="btn" id="go" disabled>Analyze image</button><span class="small muted" id="goHint">Choose a patient and an image first.</span></div>
            <div id="qualityMsg"></div>
          </section>
        </div>
        <div id="result" class="stack"><section class="panel"><h2>Result</h2><p class="muted">The AI grade, the explained images, second opinions and the next step will appear here.</p>
          <p class="small muted">Tip: dilate pupils where possible and keep the optic disc and macula in frame. Blurry or dark images are rejected so you can retake them while the patient is still here.</p></section></div>
      </div>`;

    const pBox = $('#pBox');
    function renderPick() {
      if (st.patient) {
        const p = st.patient;
        pBox.innerHTML = `<div class="chosen"><div><b>${esc(p.name)}</b><div class="small muted">${esc(p.code)} · ${esc(p.age ?? '?')} years · diabetes ${esc(p.diabetes_years)} yrs${p.address ? ' · ' + esc(p.address.split(',').slice(-2).join(',').trim()) : ''}</div></div>
          <button type="button" class="link" id="chg" style="margin-left:auto">Change</button></div>`;
        $('#chg').onclick = () => { st.patient = null; renderPick(); ready(); };
        if (p.hba1c && !$('#vA1c').value) $('#vA1c').placeholder = p.hba1c;
        return;
      }
      pBox.innerHTML = `<div class="pick"><label class="f">Find a registered patient<input id="ps" placeholder="Name, patient ID, address or phone" autocomplete="off"></label>
        <ul class="results" id="pr" hidden></ul></div>
        <p class="small muted" style="margin:12px 0 0">Not registered yet? <button type="button" class="link" id="newP">Register a new patient</button></p>
        <div id="newPForm" hidden style="margin-top:16px"></div>`;
      const search = debounce(async () => {
        const q = $('#ps').value.trim(), ul = $('#pr');
        if (!q) { ul.hidden = true; return; }
        try {
          const rows = await api('/patients?q=' + encodeURIComponent(q));
          ul.hidden = false;
          ul.innerHTML = rows.length ? rows.slice(0, 20).map(p => `<li><button type="button" data-id="${p.id}"><b>${esc(p.name)}</b><span class="small muted">${esc(p.code)} · ${esc(p.age ?? '?')} yrs</span><span style="margin-left:auto">${pill(p.last_grade)}</span></button></li>`).join('')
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
      $('#goHint').textContent = ok ? '' : !st.patient ? 'Choose a patient first.' : 'Upload or capture an image first.';
    }
    $$('[data-eye]').forEach(b => b.onclick = () => { st.eye = b.dataset.eye; $$('[data-eye]').forEach(x => x.setAttribute('aria-pressed', x === b)); });

    function setImage(blob, label) {
      st.blob = blob;
      if (st.url) URL.revokeObjectURL(st.url);
      st.url = URL.createObjectURL(blob);
      return st.url;
    }
    function renderUpload() {
      stopCamera();
      $('#srcBox').innerHTML = `<label class="drop" id="drop" tabindex="0">
          <input type="file" id="file" accept="image/jpeg,image/png,image/webp" class="sr">
          <span id="dropInner">${st.blob ? `<img src="${st.url}" alt="Selected retinal image"><b>Image ready</b><br><span class="small">click to choose a different image</span>` : `<b>Choose a fundus photo</b><br>or drag it here. JPG or PNG, up to ${CFG.max_upload_mb} MB.`}</span></label>`;
      const drop = $('#drop'), file = $('#file');
      async function take(f) {
        if (!f) return;
        $('#qualityMsg').innerHTML = '';
        try {
          const url = setImage(await prepareImage(f));
          $('#dropInner').innerHTML = `<img src="${url}" alt="Selected retinal image"><b>${esc(f.name)}</b><br><span class="small">${(st.blob.size / 1024).toFixed(0)} KB to upload · click to choose a different image</span>`;
        } catch (e) { st.blob = null; toast(e.message, true); }
        ready();
      }
      file.onchange = () => take(file.files[0]);
      drop.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); file.click(); } };
      drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
      drop.ondragleave = () => drop.classList.remove('over');
      drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); take(e.dataTransfer.files[0]); };
    }
    function renderCamera() {
      cameraUI($('#srcBox'), blob => { setImage(blob); $('#qualityMsg').innerHTML = ''; ready(); toast('Photo captured'); });
    }
    $$('[data-mode]').forEach(b => b.onclick = () => {
      st.mode = b.dataset.mode;
      $$('[data-mode]').forEach(x => x.setAttribute('aria-pressed', x === b));
      st.mode === 'camera' ? renderCamera() : renderUpload();
    });
    renderUpload();

    $('#go').onclick = async () => {
      const b = $('#go'); b.disabled = true; b.innerHTML = '<span class="spin"></span> Analyzing (about 10 seconds)';
      $('#qualityMsg').innerHTML = '';
      const fd = new FormData();
      fd.append('file', st.blob, 'fundus.jpg');
      fd.append('patient_id', st.patient.id);
      fd.append('eye', st.eye);
      fd.append('symptoms', $$('#symptoms input:checked').map(i => i.value).join(', '));
      fd.append('notes', $('#notes').value);
      fd.append('hba1c', $('#vA1c').value); fd.append('rbs', $('#vRbs').value);
      fd.append('bp_sys', $('#vSys').value); fd.append('bp_dia', $('#vDia').value);
      try {
        const s = await api('/screenings', { method: 'POST', body: fd });
        const res = $('#result');
        res.innerHTML = '';
        renderResult(s, res, { fresh: true, onOtherEye: () => {
          const other = st.eye === 'right' ? 'left' : 'right';
          $(`[data-eye=${other}]`).click();
          st.blob = null;
          st.mode === 'camera' ? renderCamera() : renderUpload();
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

  // ------------------------------------------------------------ camera scan
  function cameraUI(box, onCapture) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      box.innerHTML = '<div class="flag warn">This browser cannot use the camera here. Camera access needs a secure (https) connection and a modern browser. You can still upload a photo.</div>';
      return;
    }
    box.innerHTML = `<div class="cam">
      <div class="flag info small" style="margin-top:0">A phone or laptop camera alone cannot see the retina. Attach a <b>smartphone fundus adapter</b> (retinal lens) to the phone, or connect a <b>fundus camera</b> to this device, then start the camera.</div>
      <div class="row" style="margin:12px 0"><select class="in" id="camSel" aria-label="Camera"><option value="">Default camera (back camera on phones)</option></select>
        <button type="button" class="btn sm" id="camStart">Start camera</button>
        <button type="button" class="btn ghost sm" id="camTorch" hidden aria-pressed="false">Light on</button></div>
      <div class="camview" id="camView" hidden>
        <video id="camVid" playsinline muted autoplay></video>
        <div class="camring" id="camRing"></div>
        <div class="camhint" id="camHint">Line up the retina inside the circle</div>
      </div>
      <div class="camq" id="camQ" hidden>
        <span data-q="focus">Focus</span><span data-q="light">Light</span><span data-q="frame">Retina in circle</span>
      </div>
      <div class="row" style="margin-top:10px"><button type="button" class="btn" id="camShot" disabled>Capture photo</button>
        <label class="chk"><input type="checkbox" id="camAuto">Auto-capture when all checks are green</label></div>
      <div id="camPrev"></div></div>`;
    const vid = $('#camVid', box), sel = $('#camSel', box);
    const small = document.createElement('canvas'); small.width = 160; small.height = 120;
    const sctx = small.getContext('2d', { willReadFrequently: true });
    let timer = null, goodSince = 0, track = null;

    async function listCams() {
      try {
        const devs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput');
        const cur = sel.value;
        sel.innerHTML = '<option value="">Default camera (back camera on phones)</option>' + devs.map((d, i) => `<option value="${esc(d.deviceId)}">${esc(d.label || 'Camera ' + (i + 1))}</option>`).join('');
        sel.value = cur;
      } catch (e) { /* ignore */ }
    }
    async function start() {
      stopCamera(); clearInterval(timer);
      try {
        const video = sel.value ? { deviceId: { exact: sel.value } } : { facingMode: { ideal: 'environment' } };
        camStream = await navigator.mediaDevices.getUserMedia({ video: { ...video, width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false });
      } catch (e) {
        toast(e.name === 'NotAllowedError' ? 'Camera permission was denied. Allow camera access in the browser settings.' : 'Could not start the camera: ' + e.message, true);
        return;
      }
      vid.srcObject = camStream; await vid.play().catch(() => {});
      track = camStream.getVideoTracks()[0];
      const caps = track.getCapabilities ? track.getCapabilities() : {};
      $('#camTorch', box).hidden = !caps.torch;
      $('#camView', box).hidden = false; $('#camQ', box).hidden = false; $('#camShot', box).disabled = false;
      $('#camStart', box).textContent = 'Restart camera';
      listCams();
      timer = setInterval(check, 300);
    }
    function check() {
      if (!camStream || vid.readyState < 2) return;
      const vw = vid.videoWidth, vh = vid.videoHeight, side = Math.min(vw, vh) * 0.8;
      sctx.drawImage(vid, (vw - side) / 2, (vh - side) / 2, side, side, 0, 0, 120, 120);
      const d = sctx.getImageData(0, 0, 120, 120).data;
      const g = new Float32Array(120 * 120);
      let sum = 0, n = 0, lit = 0;
      for (let y = 0; y < 120; y++) for (let x = 0; x < 120; x++) {
        const i = (y * 120 + x), v = 0.299 * d[i * 4] + 0.587 * d[i * 4 + 1] + 0.114 * d[i * 4 + 2];
        g[i] = v;
        if ((x - 60) ** 2 + (y - 60) ** 2 < 58 * 58) { n++; if (v > 25) { lit++; sum += v; } }
      }
      let lsum = 0, lsq = 0, ln = 0;
      for (let y = 1; y < 119; y++) for (let x = 1; x < 119; x++) {
        const i = y * 120 + x;
        if (g[i] < 25) continue;
        const l = 4 * g[i] - g[i - 1] - g[i + 1] - g[i - 120] - g[i + 120];
        lsum += l; lsq += l * l; ln++;
      }
      const sharp = ln ? lsq / ln - (lsum / ln) ** 2 : 0;
      const bright = lit ? sum / lit : 0, cover = n ? lit / n : 0;
      const ok = { focus: sharp > 18, light: bright > 45 && bright < 215, frame: cover > 0.5 };
      for (const [k, v] of Object.entries(ok)) $(`[data-q=${k}]`, box).classList.toggle('good', v);
      const all = ok.focus && ok.light && ok.frame;
      $('#camRing', box).classList.toggle('good', all);
      $('#camHint', box).textContent = all ? 'Looks good. Hold steady' : !ok.frame ? 'Line up the retina inside the circle' : !ok.light ? (bright <= 45 ? 'Too dark: turn on the light' : 'Too bright: reduce the light') : 'Hold still to focus';
      if (all && $('#camAuto', box).checked) {
        goodSince = goodSince || Date.now();
        if (Date.now() - goodSince > 1200) { goodSince = 0; capture(); }
      } else goodSince = 0;
    }
    function capture() {
      if (!camStream) return;
      const c = document.createElement('canvas');
      const s = Math.min(1, 1600 / Math.max(vid.videoWidth, vid.videoHeight));
      c.width = Math.round(vid.videoWidth * s); c.height = Math.round(vid.videoHeight * s);
      c.getContext('2d').drawImage(vid, 0, 0, c.width, c.height);
      c.toBlob(b => {
        if (!b) return;
        onCapture(b);
        $('#camPrev', box).innerHTML = `<div class="captured"><img src="${URL.createObjectURL(b)}" alt="Captured photo"><span class="small">Captured. Press <b>Analyze image</b>, or capture again.</span></div>`;
        $('#camAuto', box).checked = false;
      }, 'image/jpeg', 0.92);
    }
    $('#camStart', box).onclick = start;
    sel.onchange = () => { if (camStream) start(); };
    $('#camShot', box).onclick = capture;
    $('#camTorch', box).onclick = async e => {
      const on = e.target.getAttribute('aria-pressed') !== 'true';
      try { await track.applyConstraints({ advanced: [{ torch: on }] }); e.target.setAttribute('aria-pressed', on); e.target.textContent = on ? 'Light off' : 'Light on'; }
      catch (err) { toast('This camera cannot control its light.', true); }
    };
    listCams();
  }

  // ------------------------------------------------------------ result view (new screening + drawer)
  function renderResult(s, host, opt = {}) {
    const g = s.final_grade ?? s.grade;
    const refer = g >= 2;
    const an = s.analysis || {};
    const el = document.createElement('div');
    el.className = 'stack';
    const flags = [];
    if (s.change && s.change_type !== 'first') flags.push(`<div class="flag ${s.change_type === 'worse' ? 'alert' : s.change_type === 'better' ? 'ok' : 'info'}">${esc(s.change)}</div>`);
    if (s.uncertain_reasons && s.uncertain_reasons.length) flags.push(`<div class="flag warn"><b>Treat with caution.</b> ${esc(s.uncertain_reasons.join(' '))} A doctor should review this image.</div>`);
    if (s.referral && ['pending', 'referred'].includes(s.referral.status)) flags.push(`<div class="flag alert"><b>Referral open:</b> ${esc(s.referral.urgency)}, due by ${fmtDay(s.referral.due_date)}. <a href="#/referrals">Manage referrals</a></div>`);
    const heatIsOverlay = s.heat_kind !== 'blended';
    const ev = s.evidence;
    const cmp = an.comparison;
    const vit = [s.hba1c != null && `HbA1c ${s.hba1c}%`, s.rbs != null && `sugar ${s.rbs} mg/dL`, s.bp_sys && `BP ${s.bp_sys}/${s.bp_dia || '–'}`].filter(Boolean).join(' · ');
    el.innerHTML = `
      <section class="panel">
        <div class="verdict">
          <div><div class="small muted">${esc(s.patient ? s.patient.name + ' · ' : '')}${esc(eyeName(s.eye))} · ${fmtTime(s.created_at)}${s.screened_by ? ' · by ' + esc(s.screened_by) : ''}</div>
            <div class="grade" style="color:var(--g${g});margin-top:6px">${LABELS[g]}</div>
            <div class="conf">${s.review_status === 'disagree' ? `Clinician grade. The AI said ${esc(s.severity)} (${s.confidence}%).` : `AI confidence ${s.confidence}%${s.review_status === 'agree' ? ', confirmed by a clinician' : ''}`}</div></div>
          <div style="margin-left:auto">${refer ? '<span class="tag alert">Refer to ophthalmologist</span>' : '<span class="tag ok">No referral needed</span>'}</div>
        </div>
        <div class="plain"><b>What this means:</b> ${esc(ev ? ev.plain : s.advice)}</div>
        <p style="margin:10px 0 0"><b>Next step:</b> ${esc(s.review_status === 'disagree' ? (s.final_severity + ' after clinician review.') : s.advice)} Next screening of this eye is due ${fmtDay(s.next_due)}.${vit ? ` <span class="muted small">Vitals: ${esc(vit)}</span>` : ''}</p>
        ${flags.join('')}
      </section>
      <section class="panel"><h2>Understanding the images</h2>
        <div class="xai3">
          <figure><div class="frame"><img src="${s.image_url}" alt="Retinal photo" loading="lazy"></div><figcaption><b>1. Retinal photo</b><br>The back of the eye.</figcaption></figure>
          <figure><div class="frame">${heatIsOverlay ? `<img src="${s.image_url}" alt="" loading="lazy"><img class="heat" src="${s.heatmap_url}" alt="Heatmap of where the AI looked" style="opacity:.8">` : `<img src="${s.heatmap_url}" alt="Heatmap">`}</div>
            <figcaption><b>2. Where the AI looked</b><br>Red/yellow mattered most.</figcaption></figure>
          <figure><div class="frame">${s.has_annotated ? `<img src="${s.annotated_url}" alt="Findings circled on the photo" loading="lazy">` : '<span class="muted small">Not available</span>'}</div>
            <figcaption><b>3. What was found</b><br>Circles mark spots and landmarks.</figcaption></figure>
        </div>
        <div class="legend"><span class="lg-bar"></span><span class="small">little influence</span><span class="small" style="margin-left:auto">strong influence</span></div>
        <div class="keys small"><span><i class="k red"></i>dark-red spot (possible microaneurysm or bleed)</span><span><i class="k yel"></i>yellow spot (possible exudate)</span><span><i class="k wht"></i>optic disc</span><span><i class="k gold"></i>macula, centre of vision</span></div>
        ${heatIsOverlay ? '<div class="opacity"><label for="op' + s.id + '">Heatmap strength</label><input type="range" id="op' + s.id + '" min="0" max="100" value="80"></div>' : ''}
        ${an.explanation ? `<h3 style="margin-top:16px">What the pictures show</h3><ul class="explain">${an.explanation.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        ${an.how_to_read ? `<details class="howto"><summary>How to read these pictures</summary><ul>${an.how_to_read.map(x => `<li>${esc(x)}</li>`).join('')}</ul></details>` : ''}
      </section>
      ${s.references ? `<section class="panel"><h2>Compare with reference retinas</h2>
        <div class="refs">
          <figure><div class="frame"><img src="${s.image_url}" alt="This patient's retina" loading="lazy"></div><figcaption><b>This patient</b>, ${esc(eyeName(s.eye).toLowerCase())}<br>${pill(g)}</figcaption></figure>
          ${s.references.map(ref => `<figure><div class="frame"><img src="${esc(ref.image)}" alt="${esc(ref.title)} reference photo" loading="lazy" referrerpolicy="no-referrer"></div>
            <figcaption><b>${esc(ref.title)}</b><br><span class="muted">${esc(ref.credit)}</span><br><a href="${esc(ref.page)}" target="_blank" rel="noopener">View source</a></figcaption></figure>`).join('')}
        </div>
        <div class="lookfor">${s.references.map(ref => `<div><b>${esc(ref.title)}: what to look for</b><ul>${ref.look_for.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>`).join('')}</div>
      </section>` : ''}
      ${cmp ? `<section class="panel"><h2>Second opinions</h2>
        <p class="small muted">The same photo checked by independent methods. Agreement makes the result more trustworthy.</p>
        <div class="scroll"><table class="tbl"><thead><tr><th>Method</th><th>Result</th><th>Details</th></tr></thead><tbody>
          ${cmp.methods.map(m => `<tr><td>${esc(m.method)}</td><td><b>${esc(m.result)}</b>${m.referable === true ? ' <span class="tag alert">referable</span>' : m.referable === false ? ' <span class="tag ok">not referable</span>' : ''}</td><td class="small">${esc(m.detail)}</td></tr>`).join('')}
        </tbody></table></div>
        <div class="flag ${cmp.level === 'strong' ? 'ok' : 'warn'}">${esc(cmp.agreement)}</div>
        ${an.stability ? `<details class="howto"><summary>Stability re-test details</summary><table class="tbl small"><tbody>${an.stability.rows.map(x => `<tr><td>${esc(x.variant)}</td><td>${pill(x.grade)}</td><td class="num">${x.confidence}%</td></tr>`).join('')}</tbody></table></details>` : ''}
      </section>` : ''}
      ${ev ? `<section class="panel"><h2>What published studies say</h2>
        <p class="small muted">The AI estimates <b>${s.referable_prob ?? '–'}%</b> probability that this eye has referable DR (moderate or worse). For ${esc(ev.label.toLowerCase())}, different studies report different risks because they followed different people for different lengths of time:</p>
        <div class="evid">${ev.rows.map(x => `<div class="ev"><b class="fig">${esc(x.figure)}</b><div><div>${esc(x.finding)} <span class="muted">(${esc(x.time)})</span></div><div class="small">${srcLink(x.source)}</div></div></div>`).join('')}</div>
      </section>` : ''}
      <section class="panel"><h2>AI probability for each grade</h2>
        <div class="probs">${(s.probs || []).map((p, i) => `<div class="r ${i === s.grade ? 'top' : ''}"><span>${LABELS[i]}</span><div class="bar"><i style="width:${p}%;background:var(--g${i})"></i></div><span>${p}%</span></div>`).join('')}</div>
        ${s.quality ? `<p class="small muted" style="margin-top:12px">Image quality ${s.quality.score}/100: sharpness ${s.quality.sharpness}, brightness ${s.quality.brightness}, retina visible ${s.quality.visible}%.</p>` : ''}
        ${s.symptoms ? `<p class="small"><b>Symptoms:</b> ${esc(s.symptoms)}</p>` : ''}${s.notes ? `<p class="small"><b>Notes:</b> ${esc(s.notes)}</p>` : ''}
      </section>
      <section class="panel" id="rv${s.id}"></section>
      <div class="btns">
        <a class="btn" href="${s.report_url}" target="_blank" rel="noopener">Download full PDF report</a>
        ${s.patient ? `<a class="btn ghost" href="#/patients/${s.patient.id || s.patient_id}">Open patient record</a>` : ''}
        ${opt.fresh ? '<button type="button" class="btn ghost" data-other>Screen the other eye</button>' : ''}
        ${opt.drawer && canReview() ? '<button type="button" class="btn danger" data-del style="margin-left:auto">Delete screening</button>' : ''}
      </div>`;
    host.appendChild(el);
    $$('.xai3 .frame, .refs .frame', el).forEach(fr => fr.onclick = () => {
      const imgs = $$('img', fr); if (!imgs.length) return;
      const b = open('modal', fr.parentElement.querySelector('figcaption b')?.textContent || 'Image',
        `<div class="zoom">${imgs.map(i => `<img src="${i.src}" alt="${esc(i.alt)}" class="${i.className}" style="${i.className === 'heat' ? 'opacity:' + i.style.opacity : ''}">`).join('')}</div>`);
    });
    const op = $('#op' + s.id, el);
    if (op) op.oninput = () => $('img.heat', el).style.opacity = op.value / 100;
    $$('.refs img', el).forEach(img => img.onerror = () => { img.replaceWith(Object.assign(document.createElement('span'), { className: 'muted small', textContent: 'Reference image could not load. Use "View source".' })); });
    if (opt.fresh) $('[data-other]', el).onclick = opt.onOtherEye;
    if (opt.drawer && canReview()) $('[data-del]', el).onclick = async () => {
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
        <p class="small muted">${esc(s.reviewed_by || '')}, ${fmtTime(s.reviewed_at)}.${canReview() ? ' <button type="button" class="link" data-edit>Change review</button>' : ''}</p>`;
      if (canReview()) $('[data-edit]', box).onclick = () => renderReview(s, box, onSaved, true);
      return;
    }
    if (!canReview()) {
      box.innerHTML = '<h2>Clinician review</h2><p class="muted">Awaiting review by a doctor in your clinic. It appears in their review queue.</p>';
      return;
    }
    box.innerHTML = `<h2>Clinician review</h2>
      <p class="small muted">Confirm or correct the AI grade. A corrected grade updates referrals and the next screening date.</p>
      <div class="seg" role="group" aria-label="Review decision" style="margin:6px 0 14px">
        <button type="button" data-v="agree" aria-pressed="true">Agree with AI</button><button type="button" data-v="disagree" aria-pressed="false">Change the grade</button></div>
      <div class="grid g2">
        <label class="f" data-g hidden>Clinician's grade<select name="grade">${LABELS.map((l, i) => `<option value="${i}" ${i === s.grade ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="f">Reviewed by<input name="reviewer" maxlength="80" placeholder="${esc(ME.full_name || ME.username)}" value="${esc(s.reviewed_by || '')}"></label>
        <label class="f span2">Observation / note <small>(appears in future reports)</small><textarea name="note" maxlength="1000">${esc(s.review_note || '')}</textarea></label>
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
    view.innerHTML = `<div class="ph"><div><h1>Patients</h1><p>Everyone registered in ${esc(ME.clinic_name || 'your clinic')}, with their latest result.</p></div>
      <div class="actions"><button class="btn" id="addP">Register patient</button></div></div>
      <section class="panel"><div class="filters"><input class="in" id="q" placeholder="Search name, ID, address or phone" value="${esc(r.q.q || '')}">
        <select class="in" id="due"><option value="">All patients</option><option value="1" ${r.q.due ? 'selected' : ''}>Due for screening</option></select></div>
        <div id="list"></div></section>`;
    const load = async () => {
      const rows = await api('/patients' + qs({ q: $('#q').value.trim(), due: $('#due').value }));
      if (r.stale()) return;
      const list = $('#list');
      if (!rows.length) { list.innerHTML = `<div class="empty"><b>${$('#q').value || $('#due').value ? 'No patients match' : 'No patients yet'}</b>${$('#q').value || $('#due').value ? 'Try a different search.' : 'Register your first patient to start screening.'}</div>`; return; }
      list.innerHTML = `<div class="scroll"><table class="tbl"><thead><tr><th>ID</th><th>Name</th><th class="num">Age</th><th>Gender</th><th>Address</th><th>Latest result</th><th>Next screening</th></tr></thead><tbody>
        ${rows.map(p => `<tr class="click" data-id="${p.id}" tabindex="0"><td>${esc(p.code)}</td><td><b>${esc(p.name)}</b>${p.open_referrals ? ' <span class="tag alert">Referral open</span>' : ''}</td><td class="num">${esc(p.age ?? '–')}</td><td>${esc(GENDER[p.gender] || '–')}</td><td class="small">${esc(p.address || '–')}</td><td>${pill(p.last_grade)}</td><td>${p.n_screenings ? due(p.next_due) : '<span class="overdue">Never screened</span>'}</td></tr>`).join('')}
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

  function riskPanel(risk) {
    const pct = Math.min(100, risk.score / 16 * 100);
    const lvlCls = { Low: 'ok', Moderate: 'warn', High: 'alert', 'Very high': 'alert' }[risk.level];
    return `<section class="panel"><h2>Personal risk calculator</h2>
      <div class="risk"><div class="riskhead"><span class="tag ${lvlCls}" style="font-size:15px;padding:4px 12px">${esc(risk.level)} risk</span><span class="muted small">score ${risk.score}</span></div>
        <div class="gauge"><i style="left:${pct}%"></i><span style="left:25%"></span><span style="left:50%"></span><span style="left:75%"></span></div>
        <div class="gscale small muted"><span>Low</span><span>Moderate</span><span>High</span><span>Very high</span></div></div>
      <div class="scroll"><table class="tbl small"><thead><tr><th>Risk factor</th><th>Value</th><th class="num">Points</th><th>Why it matters</th></tr></thead><tbody>
        ${risk.factors.map(f => `<tr><td><b>${esc(f.factor)}</b></td><td>${esc(f.value)}</td><td class="num">${f.points}</td><td>${esc(f.why)} <span class="muted">(${srcLink(f.source)})</span></td></tr>`).join('')}
      </tbody></table></div>
      ${risk.missing.length ? `<p class="small muted">Add ${esc(risk.missing.join(', '))} for a more complete estimate.</p>` : ''}
      <h3 style="margin-top:12px">What would lower the risk</h3><ul class="explain">${risk.tips.map(t => `<li>${esc(t)}</li>`).join('')}</ul>
      <details class="howto"><summary>Evidence behind these tips</summary><ul>${risk.evidence.map(e => `<li><b>${esc(e.factor)}:</b> ${esc(e.finding)} ${srcLink(e.source)}</li>`).join('')}</ul></details>
      <p class="small muted">${esc(risk.disclaimer)}</p></section>`;
  }

  async function patient(r) {
    const p = await api('/patients/' + r.id);
    if (r.stale()) return;
    const dt = { type1: 'Type 1', type2: 'Type 2', gestational: 'Gestational', other: 'Other', unknown: 'Not known' }[p.diabetes_type] || '–';
    const byEye = {};
    for (const s of p.screenings) (byEye[s.eye] = byEye[s.eye] || []).push(s);
    const a1c = p.vitals.filter(v => v.hba1c != null).map(v => ({ v: v.hba1c, label: day(v.date).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) }));
    const bp = p.vitals.filter(v => v.bp_sys).map(v => ({ v: v.bp_sys, label: day(v.date).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) }));
    view.innerHTML = `
      <div class="ph"><div><p class="small"><a href="#/patients">Patients</a></p><h1>${esc(p.name)}</h1><p>${esc(p.code)} · registered ${fmtDate(p.created_at)}${p.last_reminder ? ` · last reminded ${fmtDate(p.last_reminder.created_at)} by ${esc(p.last_reminder.channel)}` : ''}</p></div>
        <div class="actions"><a class="btn" href="#/screen?patient=${p.id}">New screening</a><button class="btn ghost" id="edit">Edit details</button></div></div>
      <section class="panel"><dl class="facts">
        <div><dt>Date of birth</dt><dd>${p.dob ? `${fmtDay(p.dob)} (age ${esc(p.age)})` : `Age ${esc(p.age ?? '–')}`}</dd></div>
        <div><dt>Gender</dt><dd>${esc(GENDER[p.gender] || '–')}</dd></div>
        <div><dt>Diabetes</dt><dd>${dt}, ${esc(p.diabetes_years)} years</dd></div>
        <div><dt>Latest HbA1c</dt><dd>${p.hba1c ? esc(p.hba1c) + '%' : '–'}</dd></div>
        <div><dt>Treatment</dt><dd>${p.on_insulin ? 'On insulin' : 'Not on insulin'}${p.hypertension ? ', high BP' : ''}</dd></div>
        <div><dt>Earlier retinopathy</dt><dd>${{ none: 'No', yes: 'Yes', unknown: 'Not known' }[p.prev_dr] || '–'}</dd></div>
        <div><dt>Phone</dt><dd>${p.phone ? `<a href="tel:${esc(p.phone)}">${esc(p.phone)}</a>` : '–'}</dd></div>
        <div class="wide"><dt>Address</dt><dd>${esc([p.address, p.district].filter(Boolean).join(', ') || '–')}</dd></div>
      </dl>${p.notes ? `<p class="small" style="margin:14px 0 0">${esc(p.notes)}</p>` : ''}</section>
      <div class="cols">
        <div class="stack">
          <section class="panel"><h2>Progression</h2>
            ${p.screenings.length ? Object.entries(byEye).map(([eye, list]) => `<p class="small" style="font-weight:600;margin:6px 0">${esc(eyeName(eye))}</p><div class="tl">
              ${list.map(s => `<div class="pt"><div class="dot" style="background:var(--g${s.final_grade})"></div><b>${LABELS[s.final_grade]}</b><span class="muted">${fmtDate(s.created_at)}</span></div>`).join('')}</div>`).join('')
              : `<div class="empty"><b>Not screened yet</b><a class="btn sm" href="#/screen?patient=${p.id}">Screen now</a></div>`}
          </section>
          ${a1c.length || bp.length ? `<section class="panel"><h2>Vitals over time</h2>
            ${a1c.length ? `<h3>HbA1c (%)</h3>${sparkline(a1c, { min: Math.min(5, ...a1c.map(x => x.v)), max: Math.max(11, ...a1c.map(x => x.v)), fmt: v => v })}` : ''}
            ${bp.length ? `<h3 style="margin-top:10px">Systolic blood pressure (mmHg)</h3>${sparkline(bp, { min: Math.min(100, ...bp.map(x => x.v)), max: Math.max(170, ...bp.map(x => x.v)), color: 'var(--amber)' })}` : ''}
          </section>` : ''}
        </div>
        ${riskPanel(p.risk)}
      </div>
      ${p.screenings.length ? `<section class="panel"><h2>Screenings and observations</h2><div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Eye</th><th>Result</th><th class="num">AI confidence</th><th>Vitals</th><th>Review</th><th></th></tr></thead><tbody>
        ${[...p.screenings].reverse().map(s => `<tr class="click" data-s="${s.id}" tabindex="0"><td>${fmtTime(s.created_at)}</td><td>${esc(eyeName(s.eye))}</td><td>${pill(s.final_grade)}</td><td class="num">${s.confidence}%</td><td class="small">${[s.hba1c != null && 'HbA1c ' + s.hba1c + '%', s.bp_sys && 'BP ' + s.bp_sys + '/' + (s.bp_dia || '–')].filter(Boolean).join(', ') || '–'}</td><td>${reviewTag(s)}${s.review_note ? `<div class="small muted">${esc(s.review_note)}</div>` : ''}</td><td><a href="${s.report_url}" target="_blank" rel="noopener" data-stop>PDF</a></td></tr>`).join('')}
      </tbody></table></div></section>` : ''}
      ${p.referrals.length ? `<section class="panel"><h2>Referrals</h2><div id="prefs"></div></section>` : ''}
      ${canReview() ? '<p style="margin-top:28px"><button class="btn danger sm" id="delP">Delete patient and all records</button></p>' : ''}`;
    $$('tr[data-s]').forEach(tr => { tr.onclick = e => { if (!e.target.closest('[data-stop]')) showScreening(+tr.dataset.s); }; tr.onkeydown = e => { if (e.key === 'Enter') showScreening(+tr.dataset.s); }; });
    if (p.referrals.length) renderRefs($('#prefs'), p.referrals.map(x => ({ ...x, patient_name: p.name, patient_phone: p.phone })), true);
    $('#edit').onclick = () => {
      const b = open('modal', 'Edit patient', patientForm(p, false));
      const f = $('form', b); f.dataset.id = p.id;
      bindPatientForm(f, () => { close('modal'); route(); }, false);
    };
    if ($('#delP')) $('#delP').onclick = async () => {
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
          ${r.facility ? `<span>To ${esc(r.facility)}</span>` : ''}${!compact && r.patient_phone ? `<a href="tel:${esc(r.patient_phone)}">${esc(r.patient_phone)}</a>` : ''}</div>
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
    view.innerHTML = `<div class="ph"><div><h1>Referrals</h1><p>Patients with moderate retinopathy or worse, tracked until a specialist sees them.</p></div>
      <div class="actions"><a class="btn ghost" href="#/reminders">Send reminders</a></div></div>
      <div class="seg" role="group" aria-label="Filter referrals" style="margin-bottom:16px;flex-wrap:wrap">${tabs.map(([v, t]) => `<button type="button" aria-pressed="${v === status}" data-t="${v}">${t}</button>`).join('')}</div>
      <section class="panel" id="refs"></section>`;
    $$('[data-t]').forEach(b => b.onclick = () => location.hash = '#/referrals?status=' + b.dataset.t);
    if (!rows.length) $('#refs').innerHTML = `<div class="empty"><b>No referrals here</b>${status === 'open' ? 'Referrals open automatically when a screening finds moderate retinopathy or worse.' : 'Try another filter.'}</div>`;
    else renderRefs($('#refs'), rows);
  }

  // ------------------------------------------------------------ screenings + review queue
  async function screenings(r) {
    view.innerHTML = `<div class="ph"><div><h1>Screenings</h1><p>Every AI result in your clinic, newest first.</p></div></div>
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
      list.innerHTML = `<div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Patient</th><th>Eye</th><th>Result</th><th class="num">AI confidence</th><th>Screened by</th><th>Review</th></tr></thead><tbody>
        ${rows.map(s => `<tr class="click" data-s="${s.id}" tabindex="0"><td>${fmtTime(s.created_at)}</td><td><b>${esc(s.patient_name)}</b> <span class="small muted">${esc(s.patient_code)}</span></td><td>${esc(eyeName(s.eye))}</td><td>${pill(s.final_grade)}${s.uncertain ? ' <span class="tag warn">Uncertain</span>' : ''}</td><td class="num">${s.confidence}%</td><td class="small">${esc(s.screened_by_name || s.screened_by_user || '–')}</td><td>${reviewTag(s)}</td></tr>`).join('')}
      </tbody></table></div><p class="small muted" style="margin-top:12px">${rows.length} screening${rows.length === 1 ? '' : 's'}</p>`;
      $$('tr[data-s]', list).forEach(tr => { tr.onclick = () => showScreening(+tr.dataset.s, load); tr.onkeydown = e => { if (e.key === 'Enter') tr.click(); }; });
    };
    $('#q').oninput = debounce(load); $('#grade').onchange = load; $('#review').onchange = load;
    await load();
  }

  async function review(r) {
    if (!canReview()) { view.innerHTML = '<div class="panel empty"><b>Doctors only</b>The review queue is for doctors and clinic admins. Ask your clinic admin to change your role.</div>'; return; }
    const rows = await api('/review-queue');
    if (r.stale()) return;
    const prio = p => p === 3 ? '<span class="tag alert">Urgent</span>' : p === 2 ? '<span class="tag warn">Referable</span>' : p === 1 ? '<span class="tag warn">Uncertain</span>' : '<span class="tag">Routine</span>';
    view.innerHTML = `<div class="ph"><div><h1>Review queue</h1><p>Results waiting for a doctor, most important first.</p></div></div>
      <section class="panel">${rows.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>Priority</th><th>Patient</th><th>Eye</th><th>AI result</th><th class="num">Confidence</th><th>Screened</th></tr></thead><tbody>
        ${rows.map(s => `<tr class="click" data-s="${s.id}" tabindex="0"><td>${prio(s.priority)}</td><td><b>${esc(s.patient_name)}</b> <span class="small muted">${esc(s.patient_code)}</span></td><td>${esc(eyeName(s.eye))}</td><td>${pill(s.grade)}</td><td class="num">${s.confidence}%</td><td class="small">${fmtTime(s.created_at)}<br>${esc(s.screened_by_name || s.screened_by_user || '')}</td></tr>`).join('')}
      </tbody></table></div>` : '<div class="empty"><b>All caught up</b>Every result in your clinic has been reviewed.</div>'}</section>`;
    $$('tr[data-s]').forEach(tr => { tr.onclick = () => showScreening(+tr.dataset.s, () => route()); tr.onkeydown = e => { if (e.key === 'Enter') tr.click(); }; });
  }

  // ------------------------------------------------------------ reminders
  async function reminders(r) {
    const days = r.q.days || '7';
    let lang = r.q.lang || 'en';
    const rows = await api('/reminders?days=' + days);
    if (r.stale()) return;
    view.innerHTML = `<div class="ph"><div><h1>Follow-up reminders</h1><p>Patients due for re-screening or a referral visit. Send a reminder by WhatsApp or SMS in one tap.</p></div></div>
      <div class="row" style="margin-bottom:16px;gap:16px">
        <div class="seg" role="group" aria-label="Time window">${[['7', 'Next 7 days'], ['14', '14 days'], ['30', '30 days']].map(([v, t]) => `<button type="button" data-d="${v}" aria-pressed="${v === days}">${t}</button>`).join('')}</div>
        <div class="seg" role="group" aria-label="Message language"><button type="button" data-l="en" aria-pressed="${lang === 'en'}">English</button><button type="button" data-l="hi" aria-pressed="${lang === 'hi'}">हिन्दी</button></div>
      </div>
      <section class="panel" id="rem"></section>`;
    $$('[data-d]').forEach(b => b.onclick = () => location.hash = `#/reminders?days=${b.dataset.d}&lang=${lang}`);
    $$('[data-l]').forEach(b => b.onclick = () => { lang = b.dataset.l; $$('[data-l]').forEach(x => x.setAttribute('aria-pressed', x === b)); draw(); });
    function draw() {
      const box = $('#rem');
      if (!rows.length) { box.innerHTML = '<div class="empty"><b>No reminders due</b>Nobody is due for re-screening or a referral visit in this period.</div>'; return; }
      box.innerHTML = rows.map((x, i) => {
        const m = x.messages[lang];
        return `<div class="rem-card">
          <div><div class="who"><a href="#/patients/${x.patient_id}">${esc(x.name)}</a> <span class="small muted">${esc(x.code)}</span></div>
            <div class="meta">${x.kind === 'referral' ? `<span class="tag alert">Referral visit</span>${x.urgency ? urg(x.urgency) : ''}` : '<span class="tag">Re-screening</span>'}${x.grade != null ? pill(x.grade) : ''}<span>${x.overdue ? `<span class="overdue">Overdue since ${fmtDay(x.due)}</span>` : 'Due ' + fmtDay(x.due)}</span>
              <span>${x.last_reminder ? `Last reminded ${fmtDate(x.last_reminder.created_at)} (${esc(x.last_reminder.channel)})` : 'Not reminded yet'}</span></div>
            <p class="msg">${esc(m.text)}</p></div>
          <div class="side-a">${x.phone_ok ? `<button type="button" class="btn sm wa" data-i="${i}" data-ch="whatsapp">WhatsApp</button><button type="button" class="btn ghost sm" data-i="${i}" data-ch="sms">SMS</button>`
            : '<span class="small muted">No valid phone number. <br>Add one in the patient record.</span>'}<button type="button" class="link small" data-copy="${i}">Copy message</button></div></div>`;
      }).join('');
      $$('[data-ch]', box).forEach(b => b.onclick = async () => {
        const x = rows[+b.dataset.i], ch = b.dataset.ch, link = x.messages[lang][ch];
        window.open(link, ch === 'whatsapp' ? '_blank' : '_self');
        try { await api('/reminders', { method: 'POST', json: { patient_id: x.patient_id, channel: ch, language: lang, kind: x.kind } }); x.last_reminder = { channel: ch, created_at: new Date().toISOString() }; draw(); badge(); } catch (e) { toast(e.message, true); }
      });
      $$('[data-copy]', box).forEach(b => b.onclick = async () => {
        try { await navigator.clipboard.writeText(rows[+b.dataset.copy].messages[lang].text); toast('Message copied'); } catch (e) { toast('Could not copy. Select the text instead.', true); }
      });
    }
    draw();
  }

  // ------------------------------------------------------------ clinic
  async function clinic(r) {
    const c = await api('/clinic');
    if (r.stale()) return;
    const admin = ME.role === 'admin';
    view.innerHTML = `<div class="ph"><div><h1>${esc(c.name)}</h1><p>Your clinic team. Everyone here shares the same patients and screenings.</p></div></div>
      <div class="cols"><div class="stack">
        <section class="panel"><h2>Team members</h2><div class="scroll"><table class="tbl"><thead><tr><th>Name</th><th>Role</th><th class="num">Screenings</th><th class="num">Reviews</th>${admin ? '<th></th>' : ''}</tr></thead><tbody>
          ${c.members.map(m => `<tr${m.active ? '' : ' class="muted"'}><td><b>${esc(m.full_name || m.username)}</b><div class="small muted">@${esc(m.username)}${m.id === ME.id ? ' (you)' : ''}${m.active ? '' : ' · removed'}</div></td>
            <td>${admin && m.active ? `<select class="in" data-role="${m.id}" aria-label="Role for ${esc(m.username)}">${Object.entries(ROLE).map(([k, v]) => `<option value="${k}" ${m.role === k ? 'selected' : ''}>${v}</option>`).join('')}</select>` : esc(m.role_name)}</td>
            <td class="num">${m.screenings}</td><td class="num">${m.reviews}</td>
            ${admin ? `<td>${m.active && m.id !== ME.id ? `<button class="link small" data-rm="${m.id}">Remove</button>` : ''}</td>` : ''}</tr>`).join('')}
        </tbody></table></div>
        <p class="small muted">Health workers screen patients. Doctors also review results. Clinic admins also manage the team.</p></section>
      </div><div class="stack">
        ${admin ? `<section class="panel"><h2>Invite your team</h2><p class="small">New members choose <b>Join my clinic</b> when creating an account and enter this code. They join as health workers; change their role here.</p>
          <div class="code">${esc(c.join_code)}</div>
          <div class="btns"><button class="btn ghost sm" id="copyCode">Copy code</button><button class="btn ghost sm" id="newCode">Make a new code</button></div></section>
        <section class="panel"><h2>Clinic name</h2><form id="cname" class="row"><input class="in" name="name" value="${esc(c.name)}" maxlength="120" style="flex:1;margin:0"><button class="btn sm">Save</button></form></section>`
        : `<section class="panel"><h2>Your role</h2><p>${esc(ROLE[ME.role])}</p><p class="small muted">Ask your clinic admin if you need a different role.</p></section>`}
      </div></div>`;
    $$('[data-role]').forEach(s => s.onchange = async () => {
      try { await api('/clinic/members/' + s.dataset.role, { method: 'PATCH', json: { role: s.value } }); toast('Role updated'); if (+s.dataset.role === ME.id) location.reload(); }
      catch (e) { toast(e.message, true); route(); }
    });
    $$('[data-rm]').forEach(b => b.onclick = async () => {
      if (!confirm('Remove this member from the clinic? They will no longer be able to log in. Their screenings stay in the clinic.')) return;
      try { await api('/clinic/members/' + b.dataset.rm, { method: 'DELETE' }); toast('Member removed'); route(); } catch (e) { toast(e.message, true); }
    });
    if (admin) {
      $('#copyCode').onclick = async () => { try { await navigator.clipboard.writeText(c.join_code); toast('Code copied'); } catch (e) { toast('Copy failed', true); } };
      $('#newCode').onclick = async () => { if (!confirm('Make a new code? The old code will stop working.')) return; await api('/clinic/new-code', { method: 'POST' }); toast('New code created'); route(); };
      $('#cname').onsubmit = async e => { e.preventDefault(); try { await api('/clinic', { method: 'PATCH', json: { name: new FormData(e.target).get('name') } }); ME.clinic_name = new FormData(e.target).get('name'); showMe(); toast('Clinic name saved'); route(); } catch (err) { toast(err.message, true); } };
    }
  }

  // ------------------------------------------------------------ learn (knowledge base)
  async function learn(r) {
    const lib = await api('/library');
    if (r.stale()) return;
    view.innerHTML = `<div class="ph"><div><h1>Learn about diabetic retinopathy</h1><p>The grades DRisight uses, what they look like, and the studies behind the advice.</p></div></div>
      <section class="panel"><h2>Healthy retina vs proliferative DR</h2>
        <div class="refs two">${lib.references.map(ref => `<figure><div class="frame"><img src="${esc(ref.image)}" alt="${esc(ref.title)}" loading="lazy" referrerpolicy="no-referrer"></div>
          <figcaption><b>${esc(ref.title)}</b><br><span class="muted">${esc(ref.credit)}</span> · <a href="${esc(ref.page)}" target="_blank" rel="noopener">View source</a><ul>${ref.look_for.map(x => `<li>${esc(x)}</li>`).join('')}</ul></figcaption></figure>`).join('')}</div></section>
      ${lib.grades.map(gr => `<section class="panel"><h2><span class="pill pg${gr.grade}">${esc(gr.label)}</span> ${esc(gr.full)}</h2>
        <p>${esc(gr.plain)}</p><p class="small"><b>Action:</b> ${esc(gr.advice)}</p>
        <div class="evid">${gr.evidence.map(x => `<div class="ev"><b class="fig">${esc(x.figure)}</b><div><div>${esc(x.finding)} <span class="muted">(${esc(x.time)})</span></div><div class="small">${srcLink(x.source)}</div></div></div>`).join('')}</div></section>`).join('')}
      <section class="panel"><h2>All sources</h2><ul class="explain">${lib.sources.map(s => `<li>${srcLink(s)}</li>`).join('')}</ul></section>`;
  }

  // ------------------------------------------------------------ account
  async function account() {
    view.innerHTML = `<div class="ph"><div><h1>Account</h1><p>Signed in as <b>${esc(ME.username)}</b> · ${esc(ROLE[ME.role])} at ${esc(ME.clinic_name || '')}.</p></div>
      <div class="actions"><button class="btn ghost" id="out">Log out</button></div></div>
      <div class="cols"><div class="stack">
        <section class="panel"><h2>Profile</h2><p class="small muted">Your name is printed on reports you create.</p>
          <form id="prof" class="grid g2"><label class="f">Full name<input name="full_name" maxlength="80" value="${esc(ME.full_name || '')}"></label>
            <label class="f">Facility<input name="facility" maxlength="120" value="${esc(ME.facility || '')}"></label>
            <div class="span2"><button class="btn">Save profile</button></div></form></section>
        <section class="panel"><h2>Change password</h2><p class="small muted">You stay logged in here. Other devices are logged out.</p>
          <form id="pw" class="grid g2"><label class="f">Current password<input name="old" type="password" autocomplete="current-password" required></label>
            <label class="f">New password <small>(6+ characters)</small><input name="new" type="password" autocomplete="new-password" minlength="6" required></label>
            <div class="span2"><button class="btn">Change password</button></div></form></section></div>
        <section class="panel"><h2>Delete account</h2><p class="small">Deletes your account. If you are the only member, the clinic and all its records are deleted too; otherwise the clinic's records stay with the team.</p>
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
      if (!confirm('Delete your account permanently?')) return;
      try { await api('/auth/delete-account', { method: 'POST', json: { password: new FormData(e.target).get('password') } }); location.href = '/'; }
      catch (err) { toast(err.message, true); }
    };
  }

  // ------------------------------------------------------------ start
  function showMe() {
    $('#meName').textContent = ME.full_name || ME.username;
    $('#meFacility').textContent = `${ROLE[ME.role] || ''} · ${ME.clinic_name || ''}`;
    $('#avatar').textContent = (ME.full_name || ME.username)[0].toUpperCase();
    $$('[data-role-only=review]').forEach(a => a.hidden = !canReview());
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
