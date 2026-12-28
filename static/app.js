/* المدرسة الذكية — لوحة الويب (SPA بسيطة، عربية RTL) */
(function () {
  'use strict';
  var KEY = 'ss_token';
  var TOKEN = new URLSearchParams(location.search).get('t') || localStorage.getItem(KEY) || '';
  if (TOKEN) localStorage.setItem(KEY, TOKEN);
  var ME = null, ROLE = '', CUR = null;
  var DAYS = ['السبت', 'الأحد', 'الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة'];
  var ROLE_LABEL = { manager: 'مدير المدرسة', deputy: 'وكيل', classsup: 'مشرف فصل', teacher: 'معلم', student: 'طالب', parent: 'ولي أمر', supervisor: 'مشرف المنصة' };
  var TPL = { mcq: 'اختيار من متعدد', tf: 'صح أم خطأ', fill: 'أكمل الفراغ', match: 'مطابقة', memory: 'بطاقات ذاكرة', wheel: 'عجلة الحظ' };
  var ST_LABEL = { draft: 'مسودة', submitted: 'بانتظار الاعتماد', approved: 'معتمد', rejected: 'مرفوض', pending: 'بانتظار الدفع', confirmed: 'مؤكد' };

  function $(s, el) { return (el || document).querySelector(s); }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]; }); }
  function money(n) { return Number(n || 0).toLocaleString('en-US'); }
  function toast(msg, err) {
    var t = $('#toast'); t.textContent = msg; t.className = 'show' + (err ? ' err' : '');
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.className = ''; }, 3200);
  }
  function loading() { $('#view').innerHTML = '<div class="empty">جاري التحميل…</div>'; }
  function dash(url) { return url + (url.indexOf('?') >= 0 ? '&' : '?') + 't=' + encodeURIComponent(TOKEN); }
  function opts(arr, sel, valKey, labelKey) {
    valKey = valKey || 'id'; labelKey = labelKey || 'name';
    return arr.map(function (x) { return '<option value="' + esc(x[valKey]) + '"' + (String(x[valKey]) === String(sel) ? ' selected' : '') + '>' + esc(x[labelKey] || '') + '</option>'; }).join('');
  }
  function badge(st) {
    var cls = { approved: 'ok', active: 'ok', confirmed: 'ok', trial: 'gold', submitted: 'warn', pending: 'warn', returned: 'bad', rejected: 'bad', expired: 'bad', suspended: 'bad' }[st] || '';
    return '<span class="badge ' + cls + '">' + esc(ST_LABEL[st] || { trial: 'تجربة', active: 'نشط', expired: 'منتهي', suspended: 'موقوف', returned: 'مُعاد' }[st] || st || '') + '</span>';
  }
  function tbl(cols, rows, empty) {
    if (!rows.length) return '<div class="card"><div class="empty">' + (empty || 'لا توجد بيانات') + '</div></div>';
    return '<div class="tbl-wrap"><table><thead><tr>' + cols.map(function (c) { return '<th>' + c + '</th>'; }).join('') + '</tr></thead><tbody>' +
      rows.map(function (r) { return '<tr>' + r.map(function (c) { return '<td>' + c + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table></div>';
  }
  function card(title, inner) { return '<div class="card"><h3>' + title + '</h3>' + inner + '</div>'; }
  function isMgr() { return ROLE === 'manager' || ROLE === 'deputy'; }
  function isStaff() { return isMgr() || ROLE === 'teacher' || ROLE === 'classsup'; }

  async function api(path, opt) {
    opt = opt || {};
    var r;
    try {
      r = await fetch(path, { method: opt.method || 'GET', headers: { 'X-Token': TOKEN, 'Content-Type': 'application/json' }, body: opt.body !== undefined ? JSON.stringify(opt.body) : undefined });
    } catch (e) { throw new Error('تعذر الاتصال بالخادم'); }
    var j = null; try { j = await r.json(); } catch (e) { }
    if (!r.ok) {
      var msg = (j && (j.detail || j.error)) || ('خطأ ' + r.status);
      if (Array.isArray(msg)) msg = msg.map(function (x) { return x.msg || JSON.stringify(x); }).join('، ');
      if (r.status === 401 && path !== '/api/me') logout();
      throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    }
    return j;
  }

  /* ---------------- caches ---------------- */
  var cache = {};
  async function getClasses(force) { if (!cache.classes || force) cache.classes = (await api('/api/classes')).classes || []; return cache.classes; }
  async function getEmployees(force) { if (!cache.emps || force) cache.emps = (await api('/api/classes')).employees || []; return cache.emps; }
  async function getSubjects(force) { if (!cache.subjects || force) cache.subjects = (await api('/api/subjects')).subjects || []; return cache.subjects; }
  async function getStudents(force) { if (!cache.students || force) cache.students = (await api('/api/students')).students || []; return cache.students; }
  function clearCache() { cache = {}; }

  /* ================= VIEWS ================= */

  async function vOverview(v) {
    var d = await api('/api/overview');
    var a = d.attendance_today || {};
    var total = (a.p || 0) + (a.a || 0) + (a.l || 0) + (a.e || 0);
    var html = '<div class="stats">' +
      '<div class="stat gold"><div class="k">حضور اليوم — ' + esc(d.date) + '</div><div class="v">' + total + '</div><div class="s">' + (a.done ? '✅ تم تسجيل الحضور' : '⚠️ لم يُسجّل الحضور بعد') + '</div></div>' +
      '<div class="stat"><div class="k">حاضر / غائب</div><div class="v" style="color:var(--ok)">' + (a.p || 0) + ' <span style="font-size:15px;color:var(--bad)">/ ' + (a.a || 0) + '</span></div><div class="s">متأخر ' + (a.l || 0) + ' · بعذر ' + (a.e || 0) + '</div></div>' +
      '<div class="stat"><div class="k">متوسط الدرجات</div><div class="v">' + (d.avg == null ? '—' : d.avg) + '</div><div class="s">من 100</div></div>' +
      '<div class="stat"><div class="k">الرسوم المحصّلة</div><div class="v">' + money(d.fees.paid) + '</div><div class="s">من ' + money(d.fees.total) + ' · متبقي ' + money(d.fees.due) + '</div></div>' +
      '</div>';
    if (d.classes && d.classes.length) {
      html += card('الصفوف', tbl(['الصف', 'الطلاب', 'غائب اليوم'], d.classes.map(function (c) { return [esc(c.name), c.students, c.absent_today ? '<span class="badge bad">' + c.absent_today + '</span>' : '0']; })));
    }
    if (d.pending_payments && d.pending_payments.length) {
      html += card('دفعات اشتراك بانتظار الاعتماد', tbl(['العنوان', 'المبلغ', 'الطريقة', 'من'], d.pending_payments.map(function (p) { return [esc(p.title), money(p.amount) + ' ريال', esc(p.method), esc(p.person || '')]; })));
    }
    var two = '<div class="stats" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))">' +
      card('أحدث الواجبات', d.recent_homework && d.recent_homework.length ? d.recent_homework.map(function (h) { return '<div class="it"><b>' + esc(h.title) + '</b> <span class="muted">' + esc(h.created_at) + '</span></div>'; }).join('') : '<div class="muted">لا يوجد</div>') +
      card('أحدث الإعلانات', d.announcements && d.announcements.length ? d.announcements.map(function (x) { return '<div class="it"><b>' + esc(x.title) + '</b> <span class="muted">' + esc(x.created_at) + '</span><div class="muted">' + esc(x.body) + '</div></div>'; }).join('') : '<div class="muted">لا يوجد</div>') +
      '</div>';
    v.innerHTML = html + two;
  }

  async function vStudents(v, tab) {
    var st = tab.st;
    var classes = await getClasses(true);
    var q = st.q || '';
    var data = await api('/api/students' + (q ? '?q=' + encodeURIComponent(q) : ''));
    var list = data.students || [];
    var html = card('إضافة طالب',
      '<form id="fAdd" class="row">' +
      '<div class="f"><label>اسم الطالب</label><input name="name" required></div>' +
      '<div class="f"><label>الصف</label><select name="class_id"><option value="">— بدون صف —</option>' + opts(classes, st.cls) + '</select></div>' +
      '<div class="f"><label>ولي الأمر (اختياري)</label><input name="guardian_name"></div>' +
      '<div class="f"><label>جوال ولي الأمر</label><input name="guardian_phone" dir="ltr"></div>' +
      '<button class="btn gold">+ إضافة</button></form>' +
      '<div class="muted" style="margin-top:8px">الطلاب: ' + data.count + ' من ' + (data.max || '∞') + '</div>') +
      card('إضافة دفعة طلاب (Excel / نص)',
        '<div class="muted" style="margin-bottom:6px">كل سطر: <b>الاسم، الصف، اسم ولي الأمر، جوال ولي الأمر</b> (افصل بفاصلة). الصفوف الجديدة تُنشأ تلقائياً.</div>' +
        '<textarea id="impBox" placeholder="محمد أحمد، الصف الأول، أحمد علي، 77xxxxxxx"></textarea>' +
        '<button class="btn" id="impBtn" style="margin-top:8px">استيراد</button> <span id="impOut" class="muted"></span>');
    html += '<div class="card"><h3>الطلاب (' + list.length + ')</h3><div class="row" style="margin-bottom:10px"><div class="f" style="flex:1 1 100%"><input id="qBox" placeholder="بحث بالاسم أو الكود…" value="' + esc(q) + '"></div></div>';
    html += tbl(['الاسم', 'الكود', 'الصف', 'ولي الأمر', 'الجوال', ''],
      list.map(function (s) {
        return [esc(s.name), '<code>' + esc(s.code) + '</code>', esc(s.class_name || '—'), esc(s.guardian_name || ''),
          '<span dir="ltr">' + esc(s.guardian_phone || '') + '</span>',
          '<a class="btn ghost sm" target="_blank" href="' + dash('/api/reports/student/' + s.id + '.pdf') + '">تقرير PDF</a> ' +
          '<a class="btn ghost sm" target="_blank" href="' + dash('/api/reports/student/' + s.id + '.xlsx') + '">Excel</a> ' +
          '<button class="btn bad sm" data-del-stu="' + s.id + '">حذف</button>'];
      }), 'لا يوجد طلاب بعد');
    html += '</div>';
    v.innerHTML = html;
    $('#fAdd').addEventListener('submit', async function (e) {
      e.preventDefault();
      var f = e.target, fd = new FormData(f);
      try {
        await api('/api/students', { method: 'POST', body: { name: fd.get('name'), class_id: fd.get('class_id') || null, guardian_name: fd.get('guardian_name'), guardian_phone: fd.get('guardian_phone') } });
        toast('أُضيف الطالب'); clearCache(); tab.st.cls = fd.get('class_id'); render();
      } catch (err) { toast(err.message, true); }
    });
    $('#impBtn').addEventListener('click', async function () {
      var raw = $('#impBox').value.trim(); if (!raw) return;
      var rows = raw.split(/\r?\n/).map(function (ln) {
        var p = ln.split(/[,،\t;]/).map(function (x) { return x.trim(); });
        return { name: p[0] || '', class: p[1] || '', guardian_name: p[2] || '', guardian_phone: p[3] || '' };
      });
      try {
        var r = await api('/api/students/import', { method: 'POST', body: { rows: rows } });
        $('#impOut').textContent = 'أُضيف ' + r.added + ' — تُخطّي ' + r.skipped + (r.errors && r.errors.length ? ' — ' + r.errors.join('، ') : '');
        toast('تم الاستيراد'); clearCache(); setTimeout(render, 900);
      } catch (err) { toast(err.message, true); }
    });
    var qt; $('#qBox').addEventListener('input', function (e) { clearTimeout(qt); qt = setTimeout(function () { tab.st.q = e.target.value.trim(); render(); }, 450); });
    v.querySelectorAll('[data-del-stu]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف الطالب؟')) return;
        try { await api('/api/students/' + b.dataset.delStu, { method: 'DELETE' }); toast('حُذف'); clearCache(); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vTeachers(v, tab) {
    var d = await api('/api/teachers');
    var rows = (d.teachers || []).map(function (t) {
      var roleOpts = { teacher: 'معلم', deputy: 'وكيل', classsup: 'مشرف فصل' };
      return [esc(t.name), roleOpts[t.role] || t.role, '<code>' + esc(t.code || '') + '</code>', '<span dir="ltr">' + esc(t.phone || '') + '</span>', esc((t.classes || []).join('، ') || '—'), t.tg_linked ? '<span class="badge ok">مرتبط بالبوت</span>' : '<span class="badge">لم يربط بعد</span>',
        '<button class="btn bad sm" data-del-t="' + t.id + '">حذف</button>'];
    });
    v.innerHTML = card('إضافة معلم / موظف',
      '<form id="fT" class="row">' +
      '<div class="f"><label>الاسم</label><input name="name" required></div>' +
      '<div class="f"><label>الدور</label><select name="role"><option value="teacher">معلم</option><option value="deputy">وكيل</option><option value="classsup">مشرف فصل</option></select></div>' +
      '<div class="f"><label>الهاتف</label><input name="phone" dir="ltr"></div>' +
      '<button class="btn gold">+ إضافة</button></form>') +
      '<div class="card"><h3>الكادر (' + rows.length + ')</h3>' + tbl(['الاسم', 'الدور', 'كود الربط', 'الهاتف', 'الصفوف', 'الحساب', ''], rows, 'لا يوجد كادر بعد') + '</div>';
    $('#fT').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/teachers', { method: 'POST', body: { name: fd.get('name'), role: fd.get('role'), phone: fd.get('phone') } }); toast('أُضيف'); clearCache(); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-del-t]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف الموظف؟')) return;
        try { await api('/api/teachers/' + b.dataset.delT, { method: 'DELETE' }); toast('حُذف'); clearCache(); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vClasses(v, tab) {
    var d = await api('/api/classes');
    var classes = d.classes || [], emps = d.employees || [];
    var html = card('إضافة صف',
      '<form id="fC" class="row">' +
      '<div class="f"><label>اسم الصف</label><input name="name" required placeholder="مثال: الصف السادس أ"></div>' +
      '<div class="f"><label>المرحلة (اختياري)</label><input name="grade" placeholder="ابتدائي / إعدادي / ثانوي"></div>' +
      '<div class="f"><label>المعلم المسؤول</label><select name="teacher_id"><option value="">— بدون —</option>' + opts(emps) + '</select></div>' +
      '<button class="btn gold">+ إضافة</button></form>') +
      '<div class="card"><h3>الصفوف (' + classes.length + ')</h3>' +
      tbl(['الصف', 'المرحلة', 'المعلم', 'الطلاب', ''], classes.map(function (c) {
        return [esc(c.name), esc(c.grade), esc(c.teacher_name || '—'), c.students,
          '<button class="btn ghost sm" data-cls-stud="' + c.id + '" data-cls-name="' + esc(c.name) + '">الطلاب</button> ' +
          '<button class="btn ghost sm" data-cls-rep="' + c.id + '" data-go="reports">كشف Excel</button> ' +
          '<button class="btn bad sm" data-cls-del="' + c.id + '">حذف</button>'];
      }), 'لا يوجد صفوف بعد') + '</div><div id="clsStud"></div>';
    v.innerHTML = html;
    $('#fC').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/classes', { method: 'POST', body: { name: fd.get('name'), grade: fd.get('grade'), teacher_id: fd.get('teacher_id') || null } }); toast('أُضيف الصف'); clearCache(); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-cls-del]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف الصف؟')) return;
        try { await api('/api/classes/' + b.dataset.clsDel, { method: 'DELETE' }); toast('حُذف'); clearCache(); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-cls-rep]').forEach(function (b) {
      b.addEventListener('click', function () { window.open(dash('/api/reports/class/' + b.dataset.clsRep + '.xlsx'), '_blank'); });
    });
    v.querySelectorAll('[data-cls-stud]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var cid = b.dataset.clsStud;
        try {
          var r = await api('/api/classes/' + cid + '/students');
          var all = (await api('/api/students')).students || [];
          var inCls = {}; r.students.forEach(function (s) { inCls[s.id] = 1; });
          var others = all.filter(function (s) { return !inCls[s.id]; });
          var box = $('#clsStud');
          box.innerHTML = card('طلاب ' + esc(b.dataset.clsName) + ' (' + r.students.length + ')',
            (r.students.length ? '<div class="chips" style="margin-bottom:10px">' + r.students.map(function (s) { return '<span class="chip">' + esc(s.name) + ' <span class="muted">' + esc(s.code) + '</span></span>'; }).join('') + '</div>' : '<div class="muted">لا يوجد طلاب في الصف</div>') +
            '<div class="row"><div class="f"><label>إضافة طالب إلى الصف</label><select id="addStuSel">' + (others.length ? opts(others) : '<option value="">— كل الطلاب في صفوف —</option>') + '</select></div>' +
            '<button class="btn" id="addStuBtn" ' + (others.length ? '' : 'disabled') + '>إضافة للصف</button></div>');
          box.scrollIntoView({ behavior: 'smooth' });
          $('#addStuBtn').addEventListener('click', async function () {
            try { await api('/api/classes/' + cid + '/students', { method: 'POST', body: { student_id: $('#addStuSel').value } }); toast('أُضيف الطالب للصف'); clearCache(); render(); tab.st.showCls = cid; } catch (err) { toast(err.message, true); }
          });
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vSubjects(v) {
    var subs = await getSubjects(true);
    v.innerHTML = card('المواد الدراسية',
      '<form id="fS" class="row" style="margin-bottom:12px"><div class="f"><label>اسم المادة</label><input name="name" required placeholder="مثال: الرياضيات"></div><button class="btn gold">+ إضافة</button></form>' +
      (subs.length ? '<div class="chips">' + subs.map(function (s) { return '<span class="chip">' + esc(s.name) + ' <button data-del-sub="' + s.id + '">×</button></span>'; }).join('') + '</div>' : '<div class="muted">لا توجد مواد بعد</div>'));
    $('#fS').addEventListener('submit', async function (e) {
      e.preventDefault();
      try { await api('/api/subjects', { method: 'POST', body: { name: new FormData(e.target).get('name') } }); toast('أُضيفت المادة'); clearCache(); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-del-sub]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف المادة؟')) return;
        try { await api('/api/subjects/' + b.dataset.delSub, { method: 'DELETE' }); toast('حُذفت'); clearCache(); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vTimetable(v, tab) {
    var st = tab.st, classes = await getClasses(true), subjects = await getSubjects(true), emps = isMgr() ? await getEmployees() : [];
    if (!classes.length) { v.innerHTML = '<div class="card"><div class="empty">أضف صفاً أولاً من تبويب «الصفوف».</div></div>'; return; }
    if (!st.cid) st.cid = classes[0].id;
    var data = await api('/api/timetable?class_id=' + st.cid);
    var slots = data.slots || [];
    var map = {}; slots.forEach(function (s) { map[s.day + ':' + s.period] = s; });
    var maxP = 7; slots.forEach(function (s) { if (s.period > maxP) maxP = s.period; });
    var wd = (new Date().getDay() + 1) % 7; // JS: Sun=0 → our day index: Sat=0
    var todayIdx = (new Date().getDay() + 1) % 7;
    var html = '<div class="card"><div class="row" style="margin-bottom:12px">' +
      '<div class="f" style="max-width:240px"><label>الصف</label><select id="ttCls">' + opts(classes, st.cid) + '</select></div>' +
      (isMgr() ? '<button class="btn ghost" id="ttAuto">⚡ توليد تلقائي</button>' : '') +
      '</div>';
    html += '<div class="tbl-wrap"><table class="tt"><thead><tr><th>الحصة</th>' + DAYS.map(function (d, i) { return '<th class="' + (i === todayIdx ? 'today-col' : '') + '">' + d + '</th>'; }).join('') + '</tr></thead><tbody>';
    for (var p = 1; p <= maxP; p++) {
      html += '<tr><th>' + p + '</th>';
      for (var dd = 0; dd < 7; dd++) {
        var s = map[dd + ':' + p];
        html += '<td class="cell ' + (s ? 'has' : '') + (dd === todayIdx ? ' today-col' : '') + '" data-day="' + dd + '" data-period="' + p + '">' + (s && s.subject_name ? esc(s.subject_name) + (s.teacher_name ? '<div class="muted" style="font-size:11px">' + esc(s.teacher_name) + '</div>' : '') : '—') + '</td>';
      }
      html += '</tr>';
    }
    html += '</tbody></table></div><div class="muted" style="margin-top:8px">اضغط على أي خلية لتعديلها.</div></div><div id="ttEdit"></div>';
    v.innerHTML = html;
    $('#ttCls').addEventListener('change', function (e) { st.cid = e.target.value; render(); });
    var auto = $('#ttAuto');
    if (auto) auto.addEventListener('click', async function () {
      try { var r = await api('/api/timetable/auto', { method: 'POST', body: { class_id: Number(st.cid) } }); toast('وُزّعت ' + r.inserted + ' حصة'); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('.tt td.cell').forEach(function (td) {
      td.addEventListener('click', function () {
        var day = Number(td.dataset.day), period = Number(td.dataset.period), cur = map[day + ':' + period] || {};
        var box = $('#ttEdit');
        box.innerHTML = card('تعديل خلية — ' + DAYS[day] + ' · الحصة ' + period,
          '<div class="row">' +
          '<div class="f"><label>المادة</label><select id="ttSub"><option value="">— فارغ —</option>' + opts(subjects, cur.subject_id) + '</select></div>' +
          '<div class="f"><label>المعلم</label><select id="ttTeach"><option value="">— بدون —</option>' + opts(emps, cur.teacher_id) + '</select></div>' +
          '<button class="btn gold" id="ttSave">حفظ</button><button class="btn ghost" id="ttClear">مسح الخلية</button></div>');
        box.scrollIntoView({ behavior: 'smooth' });
        $('#ttSave').addEventListener('click', async function () {
          try { await api('/api/timetable', { method: 'POST', body: { class_id: Number(st.cid), day: day, period: period, subject_id: $('#ttSub').value || null, teacher_id: $('#ttTeach').value || null } }); toast('حُفظ'); render(); } catch (err) { toast(err.message, true); }
        });
        $('#ttClear').addEventListener('click', async function () {
          try { await api('/api/timetable', { method: 'POST', body: { class_id: Number(st.cid), day: day, period: period, clear: true } }); toast('مُسحت'); render(); } catch (err) { toast(err.message, true); }
        });
      });
    });
  }

  async function vAttendance(v, tab) {
    var st = tab.st;
    var base = await api('/api/attendance');
    var classes = base.classes || [];
    if (!classes.length) { v.innerHTML = '<div class="card"><div class="empty">لا توجد صفوف متاحة لك.</div></div>'; return; }
    if (!st.cid) st.cid = classes[0].id;
    if (!st.day) { var t = new Date(); st.day = t.getFullYear() + '-' + String(t.getMonth() + 1).padStart(2, '0') + '-' + String(t.getDate()).padStart(2, '0'); }
    var d = await api('/api/attendance?class_id=' + st.cid + '&day=' + st.day);
    var statuses = d.statuses || { present: 'حاضر', absent: 'غائب', late: 'متأخر', excused: 'بعذر' };
    var marks = {}; (d.students || []).forEach(function (s) { marks[s.id] = s.status || 'present'; });
    var html = '<div class="card"><div class="row">' +
      '<div class="f" style="max-width:240px"><label>الصف</label><select id="attCls">' + opts(classes, st.cid) + '</select></div>' +
      '<div class="f" style="max-width:190px"><label>التاريخ</label><input type="date" id="attDay" value="' + esc(st.day) + '"></div>' +
      '<button class="btn gold" id="attAll">الكل حاضر</button></div></div>';
    html += '<div class="card"><h3>' + esc(d.class ? d.class.name : '') + ' — ' + (d.students || []).length + ' طالب</h3>' +
      tbl(['الطالب', 'الحالة'], (d.students || []).map(function (s) {
        return [esc(s.name), '<div class="seg" data-sid="' + s.id + '">' + Object.keys(statuses).map(function (k) { return '<button data-v="' + k + '" class="' + (marks[s.id] === k ? 'on' : '') + '">' + esc(statuses[k]) + '</button>'; }).join('') + '</div>'];
      }), 'لا يوجد طلاب في هذا الصف') + '<div style="margin-top:12px"><button class="btn gold" id="attSave">💾 حفظ الحضور</button></div></div>';
    v.innerHTML = html;
    $('#attCls').addEventListener('change', function (e) { st.cid = e.target.value; render(); });
    $('#attDay').addEventListener('change', function (e) { st.day = e.target.value; render(); });
    v.querySelectorAll('.seg').forEach(function (seg) {
      seg.querySelectorAll('button').forEach(function (b) {
        b.addEventListener('click', function () {
          marks[seg.dataset.sid] = b.dataset.v;
          seg.querySelectorAll('button').forEach(function (x) { x.classList.remove('on'); });
          b.classList.add('on');
        });
      });
    });
    $('#attAll').addEventListener('click', function () {
      v.querySelectorAll('.seg').forEach(function (seg) {
        marks[seg.dataset.sid] = 'present';
        seg.querySelectorAll('button').forEach(function (x) { x.classList.toggle('on', x.dataset.v === 'present'); });
      });
    });
    $('#attSave').addEventListener('click', async function () {
      try { var r = await api('/api/attendance', { method: 'POST', body: { class_id: Number(st.cid), day: st.day, marks: marks } }); toast('حُفظ الحضور — ' + (r.saved != null ? r.saved : Object.keys(marks).length) + ' طالب'); } catch (err) { toast(err.message, true); }
    });
  }

  async function vGrades(v, tab) {
    var st = tab.st, classes = await getClasses(true), subjects = await getSubjects(true);
    if (!classes.length) { v.innerHTML = '<div class="card"><div class="empty">لا توجد صفوف متاحة.</div></div>'; return; }
    if (!st.cid) st.cid = classes[0].id;
    if (!st.exam) st.exam = 'شهري'; if (!st.term) st.term = 'الفصل الأول'; if (!st.max) st.max = 100;
    var html = '<div class="card"><div class="row">' +
      '<div class="f"><label>الصف</label><select id="gCls">' + opts(classes, st.cid) + '</select></div>' +
      '<div class="f"><label>المادة</label><select id="gSub"><option value="">— اختر —</option>' + opts(subjects, st.sub) + '</select></div>' +
      '<div class="f"><label>نوع الاختبار</label><select id="gExam">' + opts([{ id: 'شهري', name: 'شهري' }, { id: 'نصفي', name: 'نصفي' }, { id: 'نهائي', name: 'نهائي' }, { id: 'أعمال سنة', name: 'أعمال سنة' }, { id: 'اختبار قصير', name: 'اختبار قصير' }], st.exam) + '</select></div>' +
      '<div class="f"><label>الفصل</label><input id="gTerm" value="' + esc(st.term) + '"></div>' +
      '<div class="f" style="max-width:110px"><label>الدرجة من</label><input id="gMax" type="number" value="' + esc(st.max) + '"></div>' +
      '</div></div>';
    if (st.sub) {
      var g = await api('/api/grades?class_id=' + st.cid + '&subject_id=' + st.sub + '&exam_type=' + encodeURIComponent(st.exam) + '&term=' + encodeURIComponent(st.term));
      var studs = g.students || [];
      html += '<div class="card"><h3>إدخال الدرجات (' + studs.length + ' طالب)</h3>' +
        tbl(['الطالب', 'الدرجة (من ' + st.max + ')', 'الدرجات السابقة'], studs.map(function (s) {
          var cur = (s.scores || [])[0];
          return [esc(s.name), '<input class="g-score" data-sid="' + s.id + '" type="number" step="0.5" min="0" max="' + st.max + '" value="' + (cur && cur.score != null ? cur.score : '') + '" style="max-width:110px">',
            (s.scores || []).map(function (x) { return '<span class="badge">' + money(x.score) + '/' + money(x.max_score) + '</span>'; }).join(' ') || '—'];
        }), 'لا يوجد طلاب في الصف') +
        '<div style="margin-top:12px"><button class="btn gold" id="gSave">💾 حفظ الدرجات</button></div></div>';
    } else {
      html += '<div class="card"><div class="empty">اختر المادة لعرض الطلاب وإدخال الدرجات.</div></div>';
    }
    v.innerHTML = html;
    $('#gCls').addEventListener('change', function (e) { st.cid = e.target.value; render(); });
    $('#gSub').addEventListener('change', function (e) { st.sub = e.target.value; render(); });
    $('#gExam').addEventListener('change', function (e) { st.exam = e.target.value; render(); });
    $('#gTerm').addEventListener('change', function (e) { st.term = e.target.value; render(); });
    $('#gMax').addEventListener('change', function (e) { st.max = e.target.value; render(); });
    var save = $('#gSave');
    if (save) save.addEventListener('click', async function () {
      var scores = {};
      v.querySelectorAll('.g-score').forEach(function (i) { if (i.value !== '') scores[i.dataset.sid] = i.value; });
      try {
        var r = await api('/api/grades/bulk', { method: 'POST', body: { class_id: Number(st.cid), subject_id: Number(st.sub), exam_type: st.exam, term: st.term, max_score: Number(st.max), scores: scores } });
        toast('حُفظت ' + r.saved + ' درجة'); render();
      } catch (err) { toast(err.message, true); }
    });
  }

  async function vHomework(v, tab) {
    var classes = await getClasses(true), subjects = await getSubjects(true);
    var d = await api('/api/homework');
    var hw = d.homework || [];
    var html = card('واجب جديد',
      '<form id="fHw" class="row">' +
      '<div class="f"><label>الصف</label><select name="class_id">' + opts(classes) + '</select></div>' +
      '<div class="f"><label>المادة</label><select name="subject_id"><option value="">—</option>' + opts(subjects) + '</select></div>' +
      '<div class="f"><label>العنوان</label><input name="title" required></div>' +
      '<div class="f"><label>التسليم</label><input name="due_date" type="date"></div>' +
      '<div class="f" style="flex:1 1 100%"><label>التفاصيل</label><textarea name="body" style="min-height:60px"></textarea></div>' +
      '<button class="btn gold">+ نشر الواجب</button></form>');
    html += '<div class="card"><h3>الواجبات (' + hw.length + ')</h3>' +
      tbl(['العنوان', 'الصف', 'المادة', 'التسليم', 'سلّموا', ''], hw.map(function (h) {
        return ['<b>' + esc(h.title) + '</b><div class="muted">' + esc(h.body) + '</div>', esc(h.class_name), esc(h.subject_name || '—'), esc(h.due_date || '—'),
          '<span class="badge ' + (h.done >= h.students && h.students > 0 ? 'ok' : '') + '">' + h.done + ' / ' + h.students + '</span>',
          '<button class="btn ghost sm" data-hw-sub="' + h.id + '">التسليمات</button> <button class="btn bad sm" data-hw-del="' + h.id + '">حذف</button>'];
      }), 'لا توجد واجبات') + '<div id="hwSubs"></div></div>';
    v.innerHTML = html;
    $('#fHw').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/homework', { method: 'POST', body: { class_id: Number(fd.get('class_id')), subject_id: fd.get('subject_id') || null, title: fd.get('title'), body: fd.get('body'), due_date: fd.get('due_date') || null } }); toast('نُشر الواجب'); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-hw-del]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف الواجب؟')) return;
        try { await api('/api/homework/' + b.dataset.hwDel, { method: 'DELETE' }); toast('حُذف'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-hw-sub]').forEach(function (b) {
      b.addEventListener('click', async function () {
        try {
          var r = await api('/api/homework/' + b.dataset.hwSub + '/submissions');
          var done = r.submissions.filter(function (s) { return s.done; }), not = r.submissions.filter(function (s) { return !s.done; });
          $('#hwSubs').innerHTML = card('التسليمات',
            '<div class="muted" style="margin-bottom:6px">سلّموا (' + done.length + '):</div><div class="chips" style="margin-bottom:10px">' + (done.length ? done.map(function (s) { return '<span class="chip" style="border-color:#9dd3b0">' + esc(s.name) + '</span>'; }).join('') : '<span class="muted">لا أحد</span>') + '</div>' +
            '<div class="muted" style="margin-bottom:6px">لم يسلّموا (' + not.length + '):</div><div class="chips">' + (not.length ? not.map(function (s) { return '<span class="chip" style="border-color:#f0b4b4">' + esc(s.name) + '</span>'; }).join('') : '<span class="muted">الكل سلّم</span>') + '</div>');
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vAnnouncements(v) {
    var d = await api('/api/announcements');
    var list = d.announcements || [];
    var aud = { all: 'الجميع', students: 'الطلاب', parents: 'أولياء الأمور', teachers: 'المعلمون' };
    var html = card('إعلان جديد',
      '<form id="fAnn" class="row">' +
      '<div class="f"><label>العنوان</label><input name="title" placeholder="اختياري"></div>' +
      '<div class="f" style="max-width:180px"><label>الجمهور</label><select name="audience">' + Object.keys(aud).map(function (k) { return '<option value="' + k + '">' + aud[k] + '</option>'; }).join('') + '</select></div>' +
      '<div class="f" style="flex:1 1 100%"><label>النص</label><textarea name="body" required></textarea></div>' +
      '<button class="btn gold">📣 نشر وإرسال</button></form>') +
      '<div class="card"><h3>الإعلانات (' + list.length + ')</h3><div class="list">' +
      (list.length ? list.map(function (a) { return '<div class="it"><b>' + esc(a.title || 'إعلان') + '</b> <span class="badge">' + (aud[a.audience] || a.audience) + '</span> <span class="muted">' + esc(a.created_at) + ' · ' + esc(a.author || '') + '</span><div>' + esc(a.body) + '</div></div>'; }).join('') : '<div class="muted">لا توجد إعلانات</div>') +
      '</div></div>';
    v.innerHTML = html;
    $('#fAnn').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/announcements', { method: 'POST', body: { title: fd.get('title'), body: fd.get('body'), audience: fd.get('audience') } }); toast('نُشر الإعلان'); render(); } catch (err) { toast(err.message, true); }
    });
  }

  async function vFees(v, tab) {
    var students = await getStudents(true);
    var d = await api('/api/fees');
    var fees = d.fees || [];
    var html = card('رسم جديد',
      '<form id="fFee" class="row">' +
      '<div class="f"><label>الطالب</label><select name="student_id">' + opts(students) + '</select></div>' +
      '<div class="f"><label>البند</label><input name="title" placeholder="قسط / زي / كتب" required></div>' +
      '<div class="f" style="max-width:150px"><label>المبلغ (ريال)</label><input name="amount" type="number" required></div>' +
      '<div class="f" style="max-width:170px"><label>الاستحقاق</label><input name="due_date" type="date"></div>' +
      '<button class="btn gold">+ إضافة</button></form>');
    html += '<div class="card"><h3>الرسوم (' + fees.length + ')</h3>' +
      tbl(['الطالب', 'الصف', 'البند', 'المبلغ', 'المدفوع', 'المتبقي', 'الاستحقاق', ''], fees.map(function (f) {
        var rem = Math.max(0, f.amount - f.paid);
        return [esc(f.student), esc(f.class_name || '—'), esc(f.title), money(f.amount), money(f.paid), rem > 0 ? '<b style="color:var(--bad)">' + money(rem) + '</b>' : '<span class="badge ok">مسدد</span>', esc(f.due_date || '—'),
          (rem > 0 ? '<button class="btn ok sm" data-fee-pay="' + f.id + '" data-rem="' + rem + '">💵 تسديد</button> ' : '') + '<button class="btn bad sm" data-fee-del="' + f.id + '">حذف</button>'];
      }), 'لا توجد رسوم') + '</div>';
    v.innerHTML = html;
    $('#fFee').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/fees', { method: 'POST', body: { student_id: Number(fd.get('student_id')), title: fd.get('title'), amount: Number(fd.get('amount')), due_date: fd.get('due_date') || null } }); toast('أُضيف الرسم'); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-fee-del]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف الرسم؟')) return;
        try { await api('/api/fees/' + b.dataset.feeDel, { method: 'DELETE' }); toast('حُذف'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-fee-pay]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var amt = prompt('المبلغ المسدد (المتبقي: ' + b.dataset.rem + ')', b.dataset.rem);
        if (amt === null) return;
        try { await api('/api/fees/' + b.dataset.feePay + '/pay', { method: 'POST', body: { amount: Number(amt) || 0, method: 'cash' } }); toast('سُجّل التسديد'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vMessages(v) {
    var d = await api('/api/messages');
    var ms = d.messages || [];
    v.innerHTML = '<div class="card"><h3>الرسائل (' + ms.length + ')</h3><div class="list">' +
      (ms.length ? ms.map(function (m) {
        return '<div class="it"><b>' + esc(m.from) + '</b>' + (m.student ? ' <span class="muted">عن الطالب: ' + esc(m.student) + '</span>' : '') + ' <span class="muted">' + esc(m.created_at) + '</span>' +
          '<div>' + esc(m.body) + '</div>' +
          (m.by_school ? '' : '<div class="row" style="margin-top:6px"><div class="f"><input placeholder="اكتب الرد…" data-reply-in="' + m.id + '"></div><button class="btn sm" data-reply-btn="' + m.id + '">رد</button></div>') +
          '</div>';
      }).join('') : '<div class="muted">لا توجد رسائل</div>') + '</div></div>';
    v.querySelectorAll('[data-reply-btn]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var inp = v.querySelector('[data-reply-in="' + b.dataset.replyBtn + '"]');
        if (!inp.value.trim()) return;
        try { await api('/api/messages/reply', { method: 'POST', body: { id: Number(b.dataset.replyBtn), text: inp.value } }); toast('أُرسل الرد'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vGames(v, tab) {
    var st = tab.st, classes = await getClasses(true), subjects = await getSubjects(true);
    var d = await api('/api/games');
    var games = d.games || [], templates = d.templates || TPL;
    var html = card('لعبة تعليمية جديدة بالذكاء الاصطناعي',
      '<form id="fG" class="row">' +
      '<div class="f"><label>الصف</label><select name="class_id">' + opts(classes) + '</select></div>' +
      '<div class="f"><label>المادة</label><select name="subject_id"><option value="">—</option>' + opts(subjects) + '</select></div>' +
      '<div class="f"><label>الموضوع</label><input name="topic" required placeholder="مثال: الكسور"></div>' +
      '<div class="f"><label>القالب</label><select name="template">' + Object.keys(templates).map(function (k) { return '<option value="' + k + '">' + templates[k] + '</option>'; }).join('') + '</select></div>' +
      '<div class="f" style="max-width:90px"><label>عدد</label><input name="count" type="number" value="5" min="2" max="15"></div>' +
      '<button class="btn gold">✨ توليد</button></form>');
    html += '<div class="card"><h3>الألعاب (' + games.length + ')</h3>' +
      tbl(['العنوان', 'القالب', 'الصف', 'المادة', 'الأسئلة', 'اللاعبين', 'الحالة', 'المعلم', ''], games.map(function (g) {
        var act = '';
        if (isMgr() && g.status === 'submitted') act += '<button class="btn ok sm" data-g-st="approved" data-g-id="' + g.id + '">اعتماد</button> <button class="btn bad sm" data-g-st="rejected" data-g-id="' + g.id + '">رفض</button> ';
        else if (isMgr() && g.status !== 'approved') act += '<button class="btn ok sm" data-g-st="approved" data-g-id="' + g.id + '">اعتماد</button> ';
        act += '<button class="btn ghost sm" data-g-view="' + g.id + '">عرض</button> <button class="btn bad sm" data-g-del="' + g.id + '">حذف</button>';
        return ['<b>' + esc(g.title) + '</b>', esc(templates[g.template] || g.template), esc(g.class_name || '—'), esc(g.subject_name || '—'), g.count, g.plays, badge(g.status), esc(g.teacher || ''), act];
      }), 'لا توجد ألعاب بعد') + '<div id="gView"></div></div>';
    v.innerHTML = html;
    $('#fG').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target); var btn = e.target.querySelector('button'); btn.disabled = true; btn.textContent = 'جاري التوليد…';
      try {
        var r = await api('/api/games/ai', { method: 'POST', body: { class_id: Number(fd.get('class_id')), subject_id: fd.get('subject_id') || null, topic: fd.get('topic'), template: fd.get('template'), count: Number(fd.get('count')) } });
        toast('جُنّرت اللعبة (' + r.count + ' سؤال)'); render();
      } catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = '✨ توليد'; }
    });
    v.querySelectorAll('[data-g-del]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف اللعبة؟')) return;
        try { await api('/api/games/' + b.dataset.gDel, { method: 'DELETE' }); toast('حُذفت'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-g-st]').forEach(function (b) {
      b.addEventListener('click', async function () {
        try { await api('/api/games/' + b.dataset.gId + '/status', { method: 'POST', body: { status: b.dataset.gSt } }); toast('تم'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-g-view]').forEach(function (b) {
      b.addEventListener('click', async function () {
        try {
          var r = await api('/api/games/' + b.dataset.gView);
          var g = r.game, items = g.payload || [];
          var qs = items.map(function (it, i) {
            var ans = '';
            if (Array.isArray(it.o)) ans = 'الإجابة: ' + (it.o[it.a] != null ? it.o[it.a] : '؟');
            else if (typeof it.a === 'boolean') ans = 'الإجابة: ' + (it.a ? 'صح' : 'خطأ');
            else if (it.a != null) ans = 'الإجابة: ' + it.a;
            else if (it.r != null) ans = 'المطابق: ' + it.r;
            return '<div class="it"><b>' + (i + 1) + '. ' + esc(it.q || it.l || '') + '</b><div class="muted">' + esc(ans) + '</div></div>';
          }).join('');
          var res = r.results || [];
          $('#gView').innerHTML = card('معاينة: ' + esc(g.title),
            '<div class="muted" style="margin-bottom:6px">' + esc(g.subject_name) + ' · ' + esc(g.class_name) + ' · ' + esc(TPL[g.template] || g.template) + '</div>' +
            '<div class="list">' + qs + '</div>' +
            '<h3 style="margin-top:14px">المتصدرون</h3>' +
            (res.length ? tbl(['الطالب', 'الدرجة', 'التاريخ'], res.map(function (x) { return [esc(x.name), money(x.score) + ' / ' + money(x.max_score), esc(x.at)]; })) : '<div class="muted">لم يلعب أحد بعد</div>'));
          $('#gView').scrollIntoView({ behavior: 'smooth' });
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vLessons(v, tab) {
    var classes = await getClasses(true), subjects = await getSubjects(true);
    var d = await api('/api/lessons');
    var ls = d.lessons || [];
    var html = card('تحضير درس جديد',
      '<form id="fL" class="row">' +
      '<div class="f"><label>الصف</label><select name="class_id">' + opts(classes) + '</select></div>' +
      '<div class="f"><label>المادة</label><select name="subject_id"><option value="">—</option>' + opts(subjects) + '</select></div>' +
      '<div class="f"><label>عنوان الدرس</label><input name="title" required></div>' +
      '<div class="f" style="flex:1 1 100%"><label>التحضير</label><textarea name="body"></textarea></div>' +
      '<button class="btn gold">+ إرسال للاعتماد</button></form>');
    html += '<div class="card"><h3>الدروس (' + ls.length + ')</h3>' +
      tbl(['الدرس', 'الصف', 'المادة', 'المعلم', 'التاريخ', 'الحالة', ''], ls.map(function (l) {
        var act = '';
        if (isMgr() && l.status === 'submitted') act += '<button class="btn ok sm" data-l-dec="1" data-l-id="' + l.id + '">اعتماد</button> <button class="btn warn sm" data-l-dec="0" data-l-id="' + l.id + '">إرجاع</button> ';
        act += '<button class="btn ghost sm" data-l-game="' + l.id + '">🎮 لعبة</button> <button class="btn bad sm" data-l-del="' + l.id + '">حذف</button>';
        return ['<b>' + esc(l.title) + '</b><div class="muted">' + esc((l.body || '').slice(0, 140)) + '</div>', esc(l.class_name || '—'), esc(l.subject_name || '—'), esc(l.teacher || ''), esc(l.created_at), badge(l.status) + (l.note ? '<div class="muted">' + esc(l.note) + '</div>' : ''), act];
      }), 'لا توجد دروس') + '</div>';
    v.innerHTML = html;
    $('#fL').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/lessons', { method: 'POST', body: { class_id: Number(fd.get('class_id')), subject_id: fd.get('subject_id') || null, title: fd.get('title'), body: fd.get('body') } }); toast('أُرسل الدرس'); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-l-del]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف الدرس؟')) return;
        try { await api('/api/lessons/' + b.dataset.lDel, { method: 'DELETE' }); toast('حُذف'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-l-dec]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var ok = b.dataset.lDec === '1'; var note = '';
        if (!ok) { note = prompt('سبب الإرجاع (اختياري)') || ''; }
        try { await api('/api/lessons/' + b.dataset.lId + '/decide', { method: 'POST', body: { approve: ok, note: note } }); toast(ok ? 'اعتُمد الدرس' : 'أُعيد الدرس'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    v.querySelectorAll('[data-l-game]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var tpl = prompt('قالب اللعبة: mcq / tf / fill / match / memory / wheel', 'mcq'); if (!tpl) return;
        try { var r = await api('/api/lessons/' + b.dataset.lGame + '/togame', { method: 'POST', body: { template: tpl } }); toast('تحوّل الدرس إلى لعبة'); tab.st.lastGame = r.game_id; } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vCerts(v, tab) {
    var students = await getStudents(true);
    var d = await api('/api/certificates');
    var certs = d.certificates || [], kinds = d.kinds || ['تفوق دراسي'];
    var html = card('إصدار شهادة',
      '<form id="fCert" class="row">' +
      '<div class="f"><label>الطالب</label><select name="student_id">' + opts(students) + '</select></div>' +
      '<div class="f"><label>النوع</label><select name="kind">' + opts(kinds.map(function (k) { return { id: k, name: k }; })) + '</select></div>' +
      '<div class="f"><label>العنوان (اختياري)</label><input name="title"></div>' +
      '<div class="f" style="flex:1 1 100%"><label>نص الشهادة (اختياري)</label><input name="body"></div>' +
      '<button class="btn gold">🎓 إصدار</button></form>');
    html += '<div class="card"><h3>الشهادات (' + certs.length + ')</h3>' +
      tbl(['الطالب', 'الشهادة', 'النوع', 'التسلسل', 'التاريخ', 'الحالة', ''], certs.map(function (c) {
        return [esc(c.student), esc(c.title), esc(c.kind), '<code>' + esc(c.serial) + '</code>', esc(c.issued_at),
          c.revoked ? '<span class="badge bad">ملغاة</span>' : '<span class="badge ok">سارية</span>',
          (c.revoked ? '' : '<a class="btn ghost sm" target="_blank" href="' + dash('/api/certificates/' + c.id + '/pdf') + '">PDF</a> <a class="btn ghost sm" target="_blank" href="' + dash('/verify/' + c.token) + '">رابط التحقق</a> <button class="btn bad sm" data-c-rev="' + c.id + '">إلغاء</button>')];
      }), 'لا توجد شهادات') + '</div>';
    v.innerHTML = html;
    $('#fCert').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try {
        var r = await api('/api/certificates', { method: 'POST', body: { student_id: Number(fd.get('student_id')), kind: fd.get('kind'), title: fd.get('title'), body: fd.get('body') } });
        toast('صدرت الشهادة ' + r.certificate.serial); render();
      } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-c-rev]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('إلغاء الشهادة؟ لن يظهر رابط التحقق.')) return;
        try { await api('/api/certificates/' + b.dataset.cRev + '/revoke', { method: 'POST', body: {} }); toast('أُلغيت'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vMedia(v) {
    var d = await api('/api/media');
    var posts = d.posts || [];
    var kinds = { news: 'خبر', activity: 'نشاط', achievement: 'إنجاز' };
    var html = card('منشور جديد في المركز الإعلامي',
      '<form id="fM" class="row">' +
      '<div class="f" style="max-width:160px"><label>النوع</label><select name="kind">' + Object.keys(kinds).map(function (k) { return '<option value="' + k + '">' + kinds[k] + '</option>'; }).join('') + '</select></div>' +
      '<div class="f"><label>العنوان</label><input name="title" required></div>' +
      '<div class="f" style="flex:1 1 100%"><label>النص</label><textarea name="body"></textarea></div>' +
      '<button class="btn gold">📰 نشر</button></form>');
    html += '<div class="card"><h3>المنشورات (' + posts.length + ')</h3><div class="list">' +
      (posts.length ? posts.map(function (m) { return '<div class="it"><b>' + esc(m.title) + '</b> <span class="badge gold">' + (kinds[m.kind] || m.kind) + '</span> <span class="muted">' + esc(m.created_at) + '</span><div>' + esc(m.body) + '</div><button class="btn bad sm" data-m-del="' + m.id + '" style="margin-top:6px">حذف</button></div>'; }).join('') : '<div class="muted">لا توجد منشورات</div>') +
      '</div></div>';
    v.innerHTML = html;
    $('#fM').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/media', { method: 'POST', body: { kind: fd.get('kind'), title: fd.get('title'), body: fd.get('body') } }); toast('نُشر'); render(); } catch (err) { toast(err.message, true); }
    });
    v.querySelectorAll('[data-m-del]').forEach(function (b) {
      b.addEventListener('click', async function () {
        if (!confirm('حذف المنشور؟')) return;
        try { await api('/api/media/' + b.dataset.mDel, { method: 'DELETE' }); toast('حُذف'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vHr(v, tab) {
    var st = tab.st;
    var d = await api('/api/hr' + (st.day ? '?day=' + st.day : ''));
    var staff = d.staff || [], leaves = d.leaves || [], pays = d.payrolls || [];
    var roleL = { teacher: 'معلم', classsup: 'مشرف فصل', deputy: 'وكيل', manager: 'مدير' };
    var html = '<div class="card"><div class="row" style="justify-content:space-between;align-items:center">' +
      '<div class="f" style="max-width:200px"><label>تاريخ الحضور</label><input type="date" id="hrDay" value="' + esc(d.date) + '"></div>' +
      '<div style="display:flex;gap:8px"><button class="btn ok" id="hrIn">✅ تسجيل حضوري</button><button class="btn ghost" id="hrOut">⏹ انصرافي</button></div></div>' +
      tbl(['الموظف', 'الدور', 'الحضور', 'الانصراف'], staff.map(function (s) { return [esc(s.name), roleL[s.role] || s.role, s.check_in || '<span class="muted">—</span>', s.check_out || '<span class="muted">—</span>']; }), 'لا يوجد موظفون') + '</div>';
    html += '<div class="card"><h3>طلبات الإجازة (' + leaves.length + ')</h3>' +
      tbl(['الموظف', 'النوع', 'من', 'إلى', 'السبب', 'الحالة', ''], leaves.map(function (l) {
        return [esc(l.name), esc(l.kind), esc(l.from_date), esc(l.to_date), esc(l.reason || '—'), badge(l.status),
          (isMgr() && l.status === 'pending' ? '<button class="btn ok sm" data-lv="1" data-id="' + l.id + '">موافقة</button> <button class="btn bad sm" data-lv="0" data-id="' + l.id + '">رفض</button>' : '')];
      }), 'لا توجد طلبات') + '</div>';
    if (isMgr()) {
      var personOpts = staff.map(function (s) { return '<option value="' + s.id + '">' + esc(s.name) + '</option>'; }).join('');
      var now = new Date(); var ym = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0');
      html += card('إصدار قسيمة راتب',
        '<form id="fPay" class="row">' +
        '<div class="f"><label>الموظف</label><select name="person_id">' + personOpts + '</select></div>' +
        '<div class="f" style="max-width:130px"><label>الشهر</label><input name="month" value="' + ym + '"></div>' +
        '<div class="f"><label>الأساسي</label><input name="basic" type="number" value="0"></div>' +
        '<div class="f"><label>البدلات</label><input name="allowances" type="number" value="0"></div>' +
        '<div class="f"><label>المكافأة</label><input name="bonus" type="number" value="0"></div>' +
        '<div class="f"><label>السلف</label><input name="advance" type="number" value="0"></div>' +
        '<div class="f"><label>الخصومات</label><input name="deductions" type="number" value="0"></div>' +
        '<button class="btn gold">إصدار</button></form>');
    }
    html += '<div class="card"><h3>قسائم الرواتب (' + pays.length + ')</h3>' +
      tbl(['الموظف', 'الشهر', 'الأساسي', 'البدلات', 'المكافأة', 'السلف', 'الخصومات', 'الصافي'], pays.map(function (p) {
        return [esc(p.name), esc(p.month), money(p.basic), money(p.allowances), money(p.bonus), money(p.advance), money(p.deductions), '<b>' + money(p.net) + '</b>'];
      }), 'لا توجد قسائم') + '</div>';
    v.innerHTML = html;
    $('#hrDay').addEventListener('change', function (e) { st.day = e.target.value; render(); });
    $('#hrIn').addEventListener('click', async function () { try { await api('/api/hr/attendance', { method: 'POST', body: { kind: 'in' } }); toast('سُجّل حضورك'); render(); } catch (err) { toast(err.message, true); } });
    $('#hrOut').addEventListener('click', async function () { try { await api('/api/hr/attendance', { method: 'POST', body: { kind: 'out' } }); toast('سُجّل انصرافك'); render(); } catch (err) { toast(err.message, true); } });
    v.querySelectorAll('[data-lv]').forEach(function (b) {
      b.addEventListener('click', async function () {
        try { await api('/api/hr/leaves/' + b.dataset.id + '/decide', { method: 'POST', body: { approve: b.dataset.lv === '1' } }); toast('تم'); render(); } catch (err) { toast(err.message, true); }
      });
    });
    var fp = $('#fPay');
    if (fp) fp.addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      var b0 = {}; fd.forEach(function (v, k) { b0[k] = v; });
      b0.person_id = Number(b0.person_id); ['basic', 'allowances', 'bonus', 'advance', 'deductions'].forEach(function (k) { b0[k] = Number(b0[k] || 0); });
      try { var r = await api('/api/hr/payroll', { method: 'POST', body: b0 }); toast('صدرت القسيمة — الصافي ' + money(r.net) + ' ريال'); render(); } catch (err) { toast(err.message, true); }
    });
  }

  async function vSubscription(v, tab) {
    var st = tab.st;
    var d = await api('/api/subscription');
    var plans = d.plans || {};
    var html = '<div class="stats">' +
      '<div class="stat gold"><div class="k">الحالة</div><div class="v" style="font-size:17px">' + esc(d.status_text) + '</div><div class="s">ينتهي: ' + esc(d.expires || '—') + '</div></div>' +
      '<div class="stat"><div class="k">الباقة</div><div class="v" style="font-size:19px">' + esc(d.plan_name) + '</div><div class="s">' + d.students + ' طالب من ' + (d.max_students || '∞') + '</div></div>' +
      '</div>';
    html += '<div class="stats" style="grid-template-columns:repeat(auto-fit,minmax(260px,1fr))">';
    Object.keys(plans).forEach(function (k) {
      var p = plans[k];
      html += '<div class="card" style="margin:0"><h3>' + esc(p.name) + '</h3>' +
        '<div style="font-size:22px;font-weight:700;color:var(--navy)">' + money(p.price_yer) + ' ريال <span class="muted" style="font-size:13px">/ شهر</span></div>' +
        '<div class="muted">أو ' + money(p.stars) + ' نجمة تلغرام · حتى ' + (p.max_students ? p.max_students + ' طالب' : 'طلاب بلا حد') + '</div>' +
        (isMgr() ? '<button class="btn gold" style="margin-top:10px" data-sub-plan="' + k + '">الدفع المحلي لهذه الباقة</button>' : '') + '</div>';
    });
    html += '</div>';
    if (st.plan) {
      html += card('الدفع المحلي — ' + esc((plans[st.plan] || {}).name || st.plan),
        '<div class="muted" style="margin-bottom:8px">حوّل ' + money((plans[st.plan] || {}).price_yer) + ' ريال إلى المحفظة: <b>' + esc(d.wallet_number || '') + '</b>' + (d.wallet_name ? ' (' + esc(d.wallet_name) + ')' : '') + ' ثم أدخل رقم العملية.</div>' +
        '<form id="fLocal" class="row"><div class="f"><label>الطريقة</label><select name="method"><option value="jeeb">جيب</option><option value="onecash">ONE Cash</option><option value="cash">كاش</option></select></div>' +
        '<div class="f"><label>رقم العملية / المرجع</label><input name="ref" required dir="ltr"></div><button class="btn gold">إرسال للإدارة</button></form>');
    }
    if (isMgr()) html += card('كود تفعيل', '<form id="fCode" class="row"><div class="f"><label>أدخل كود الاشتراك</label><input name="code" dir="ltr" placeholder="SUB-XXX-XXX" required></div><button class="btn">تفعيل الكود</button></form>');
    html += '<div class="card"><h3>المدفوعات السابقة</h3>' +
      tbl(['العنوان', 'المبلغ', 'الطريقة', 'الحالة', 'المرجع', 'التاريخ'], (d.payments || []).map(function (p) {
        return [esc(p.title), money(p.amount), esc(p.method), badge(p.status), '<span dir="ltr">' + esc(p.ref || '') + '</span>', esc(p.created_at)];
      }), 'لا توجد مدفوعات') + '</div>';
    v.innerHTML = html;
    v.querySelectorAll('[data-sub-plan]').forEach(function (b) {
      b.addEventListener('click', function () { tab.st.plan = b.dataset.subPlan; render(); });
    });
    var fl = $('#fLocal');
    if (fl) fl.addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { await api('/api/subscription/local', { method: 'POST', body: { plan: st.plan, method: fd.get('method'), ref: fd.get('ref') } }); toast('أُرسل طلب الدفع للإدارة'); tab.st.plan = null; render(); } catch (err) { toast(err.message, true); }
    });
    var fc = $('#fCode');
    if (fc) fc.addEventListener('submit', async function (e) {
      e.preventDefault();
      try { var r = await api('/api/subscription/code', { method: 'POST', body: { code: new FormData(e.target).get('code') } }); toast('فُعّل الاشتراك حتى ' + r.expires); render(); } catch (err) { toast(err.message, true); }
    });
  }

  async function vAi(v, tab) {
    var st = tab.st; st.chat = st.chat || [];
    v.innerHTML = '<div class="card"><h3>المساعد الذكي</h3>' +
      '<div class="chat" id="chat">' + (st.chat.length ? st.chat.map(function (m) { return '<div class="msg ' + (m.q ? 'q' : 'a') + '">' + esc(m.t) + '</div>'; }).join('') : '<div class="muted">اسأل عن أي شيء يخص المدرسة: تقارير، أفكار دروس، صياغة إعلان…</div>') + '</div>' +
      '<form id="fAi" class="row"><div class="f" style="flex:1 1 100%"><textarea id="aiQ" placeholder="اكتب سؤالك…" style="min-height:70px"></textarea></div><button class="btn gold" id="aiBtn">إرسال</button></form></div>';
    var chat = $('#chat'); chat.scrollTop = chat.scrollHeight;
    $('#fAi').addEventListener('submit', async function (e) {
      e.preventDefault(); var q = $('#aiQ').value.trim(); if (!q) return;
      st.chat.push({ q: 1, t: q }); $('#aiQ').value = ''; render();
      try { var r = await api('/api/ai/ask', { method: 'POST', body: { q: q } }); st.chat.push({ t: r.answer || '' }); }
      catch (err) { st.chat.push({ t: '⚠️ ' + err.message }); }
      render();
    });
  }

  async function vReports(v, tab) {
    var st = tab.st;
    var classes = await getClasses(true), students = await getStudents(true);
    var html = card('تقارير المدرسة',
      '<div class="row"><a class="btn gold" target="_blank" href="' + dash('/api/reports/school.xlsx') + '">📊 تقرير المدرسة الشامل (Excel)</a></div>' +
      '<div class="row" style="margin-top:12px"><div class="f" style="max-width:260px"><label>كشف صف</label><select id="repCls">' + opts(classes, st.cls) + '</select></div><button class="btn" id="repClsBtn">تنزيل كشف الصف (Excel)</button></div>' +
      '<div class="row" style="margin-top:12px"><div class="f" style="max-width:260px"><label>تقرير طالب</label><select id="repStu">' + opts(students, st.stu) + '</select></div>' +
      '<button class="btn" id="repPdfBtn">تقرير الطالب (PDF)</button><button class="btn ghost" id="repXlsBtn">تقرير الطالب (Excel)</button></div>');
    v.innerHTML = html;
    $('#repClsBtn').addEventListener('click', function () { window.open(dash('/api/reports/class/' + $('#repCls').value + '.xlsx'), '_blank'); });
    $('#repPdfBtn').addEventListener('click', function () { window.open(dash('/api/reports/student/' + $('#repStu').value + '.pdf'), '_blank'); });
    $('#repXlsBtn').addEventListener('click', function () { window.open(dash('/api/reports/student/' + $('#repStu').value + '.xlsx'), '_blank'); });
  }

  /* ---------------- my (teacher / student / parent) ---------------- */
  async function vMy(v, tab) {
    var d = await api('/api/my');
    if (d.teacher) {
      var html = '<div class="stats">' + (d.classes || []).map(function (c) {
        return '<div class="stat gold"><div class="k">' + esc(c.name) + '</div><div class="v">' + c.students + ' <span style="font-size:13px">طالب</span></div><div class="s">' + esc((c.today || []).map(function (t) { return 'ح' + t.period + ': ' + (t.subject || '—'); }).join(' · ') || 'لا حصص اليوم') + '</div></div>';
      }).join('') + '</div><div class="muted">اليوم: ' + esc(d.day) + '</div>';
      v.innerHTML = html || '<div class="card"><div class="empty">لا صفوف مسندة إليك بعد.</div></div>';
      return;
    }
    if (d.error) { v.innerHTML = '<div class="card"><div class="empty">' + esc(d.error) + '</div></div>'; return; }
    var s = d.student, a = d.attendance_summary || {};
    var html = '<div class="stats">' +
      '<div class="stat gold"><div class="k">الطالب</div><div class="v" style="font-size:18px">' + esc(s.name) + '</div><div class="s">' + esc(s.class_name || '') + ' · ' + esc(s.code) + '</div></div>' +
      '<div class="stat"><div class="k">المتوسط</div><div class="v">' + (d.avg == null ? '—' : d.avg) + '</div><div class="s">من 100</div></div>' +
      '<div class="stat"><div class="k">حضور الشهر</div><div class="v" style="font-size:17px">حاضر ' + (a.p || 0) + '</div><div class="s">غائب ' + (a.a || 0) + ' · متأخر ' + (a.l || 0) + ' · بعذر ' + (a.e || 0) + '</div></div>' +
      '</div>';
    var hw = d.homework || [];
    html += card('الواجبات', hw.length ? '<div class="list">' + hw.map(function (h) {
      return '<div class="it"><b>' + esc(h.title) + '</b> <span class="badge">' + esc(h.subject || '') + '</span> <span class="muted">التسليم: ' + esc(h.due_date || '—') + '</span>' +
        (h.done ? ' <span class="badge ok">✅ مسلّم</span>' : ' <button class="btn gold sm" data-hw-done="' + h.id + '">تأكيد التسليم</button>') + '<div class="muted">' + esc(h.body) + '</div></div>';
    }).join('') + '</div>' : '<div class="muted">لا توجد واجبات</div>');
    var gr = d.grades || [];
    html += card('الدرجات', tbl(['المادة', 'الاختبار', 'الفصل', 'الدرجة', 'التاريخ'], gr.map(function (g) {
      return [esc(g.subject), esc(g.exam_type), esc(g.term), '<b>' + money(g.score) + '</b> / ' + money(g.max_score), esc(g.date)];
    }), 'لا توجد درجات بعد'));
    var tt = d.timetable || [];
    if (tt.length) {
      var map = {}; tt.forEach(function (t) { map[t.day + ':' + t.period] = t.subject; });
      var maxP = 1; tt.forEach(function (t) { if (t.period > maxP) maxP = t.period; });
      var ttHtml = '<div class="tbl-wrap"><table class="tt"><thead><tr><th>الحصة</th>' + (d.days || DAYS).map(function (x) { return '<th>' + x + '</th>'; }).join('') + '</tr></thead><tbody>';
      for (var p = 1; p <= maxP; p++) { ttHtml += '<tr><th>' + p + '</th>'; for (var dd = 0; dd < 7; dd++) { ttHtml += '<td>' + esc(map[dd + ':' + p] || '—') + '</td>'; } ttHtml += '</tr>'; }
      ttHtml += '</tbody></table></div>';
      html += card('الجدول الدراسي', ttHtml);
    }
    var fees = d.fees || [];
    if (fees.length) html += card('الرسوم', tbl(['البند', 'المبلغ', 'المدفوع', 'المتبقي', 'الاستحقاق'], fees.map(function (f) {
      var rem = Math.max(0, f.amount - f.paid);
      return [esc(f.title), money(f.amount), money(f.paid), rem > 0 ? '<b style="color:var(--bad)">' + money(rem) + '</b>' : '<span class="badge ok">مسدد</span>', esc(f.due_date || '—')];
    })));
    var certs = d.certificates || [];
    if (certs.length) html += card('الشهادات', '<div class="list">' + certs.map(function (c) { return '<div class="it"><b>' + esc(c.title) + '</b> <span class="muted">' + esc(c.serial) + '</span> <a class="btn ghost sm" target="_blank" href="' + esc(c.verify_url) + '">رابط التحقق</a></div>'; }).join('') + '</div>');
    var ann = d.announcements || [];
    if (ann.length) html += card('الإعلانات', ann.map(function (x) { return '<div class="it"><b>' + esc(x.title || 'إعلان') + '</b> <span class="muted">' + esc(x.created_at) + '</span><div>' + esc(x.body) + '</div></div>'; }).join(''));
    var md = d.media || [];
    if (md.length) html += card('المركز الإعلامي', md.map(function (m) { return '<div class="it"><b>' + esc(m.title) + '</b><div class="muted">' + esc(m.body) + '</div></div>'; }).join(''));
    v.innerHTML = html;
    v.querySelectorAll('[data-hw-done]').forEach(function (b) {
      b.addEventListener('click', async function () {
        try { await api('/api/my/homework/' + b.dataset.hwDone + '/done', { method: 'POST', body: {} }); toast('أُكد تسليم الواجب'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vMyMessage(v) {
    v.innerHTML = card('رسالة إلى إدارة المدرسة',
      '<form id="fMsg"><label>نص الرسالة</label><textarea id="msgTxt" required></textarea><div style="margin-top:8px"><button class="btn gold">إرسال</button></div></form>');
    $('#fMsg').addEventListener('submit', async function (e) {
      e.preventDefault();
      try { await api('/api/my/message', { method: 'POST', body: { text: $('#msgTxt').value } }); $('#msgTxt').value = ''; toast('أُرسلت الرسالة للإدارة'); } catch (err) { toast(err.message, true); }
    });
  }

  /* ---------------- supervisor ---------------- */
  async function vAdminStats(v) {
    var d = await api('/api/admin/stats');
    v.innerHTML = '<div class="stats">' +
      '<div class="stat gold"><div class="k">المدارس</div><div class="v">' + d.schools + '</div><div class="s">نشطة ' + d.active + ' · تجربة ' + d.trial + ' · منتهية ' + d.expired + ' · موقوفة ' + d.suspended + '</div></div>' +
      '<div class="stat"><div class="k">الطلاب</div><div class="v">' + money(d.students) + '</div><div class="s">المعلمون ' + money(d.teachers) + '</div></div>' +
      '<div class="stat"><div class="k">إيراد الاشتراكات</div><div class="v">' + money(d.revenue) + '</div><div class="s">ريال — دفعات بانتظار ' + d.pending_payments + '</div></div>' +
      '<div class="stat"><div class="k">الألعاب والشهادات</div><div class="v">' + d.games + ' / ' + d.certificates + '</div><div class="s">نداءات المساعد: ' + money(d.ai_calls) + '</div></div>' +
      '</div>';
  }

  async function vAdminSchools(v, tab) {
    var st = tab.st;
    var d = await api('/api/admin/schools' + (st.q ? '?q=' + encodeURIComponent(st.q) : ''));
    var html = '<div class="card"><div class="row"><div class="f" style="flex:1 1 100%"><input id="schQ" placeholder="بحث باسم المدرسة أو الكود…" value="' + esc(st.q || '') + '"></div></div></div>';
    html += '<div class="card"><h3>المدارس (' + (d.schools || []).length + ')</h3>';
    html += tbl(['المدرسة', 'الكود', 'المدير', 'الطلاب', 'الباقة', 'الحالة', 'تنتهي', ''], (d.schools || []).map(function (s) {
      return ['<b>' + esc(s.name) + '</b><div class="muted">' + esc(s.city || '') + ' ' + esc(s.stage || '') + '</div>', '<code>' + esc(s.code) + '</code>', esc(s.manager || '—'),
        s.students + '/' + (s.max_students || '∞'), esc(s.plan), badge(s.status) + (s.pending ? ' <span class="badge bad">' + s.pending + ' دفعة</span>' : ''), esc(s.plan === 'trial' ? s.trial_ends_at : s.plan_expires_at),
        '<button class="btn ghost sm" data-a="extend_trial" data-id="' + s.id + '">+14 تجربة</button> ' +
        '<button class="btn ok sm" data-a="extend_plan:regular" data-id="' + s.id + '">عادية 30ي</button> ' +
        '<button class="btn ok sm" data-a="extend_plan:premium" data-id="' + s.id + '">بريميوم 30ي</button> ' +
        (s.status === 'suspended' ? '<button class="btn sm" data-a="activate" data-id="' + s.id + '">تشغيل</button>' : '<button class="btn bad sm" data-a="suspend" data-id="' + s.id + '">إيقاف</button>')];
    }), 'لا توجد مدارس') + '</div>';
    v.innerHTML = html;
    var qt; $('#schQ').addEventListener('input', function (e) { clearTimeout(qt); qt = setTimeout(function () { tab.st.q = e.target.value.trim(); render(); }, 450); });
    v.querySelectorAll('[data-a]').forEach(function (b) {
      b.addEventListener('click', async function () {
        var a = b.dataset.a; var body = {};
        if (a.indexOf('extend_plan') === 0) { body = { action: 'extend_plan', plan: a.split(':')[1], days: 30 }; }
        else { body = { action: a }; }
        if (!confirm('تنفيذ الإجراء؟')) return;
        try { await api('/api/admin/schools/' + b.dataset.id + '/action', { method: 'POST', body: body }); toast('تم'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vAdminPayments(v) {
    var d = await api('/api/admin/payments');
    v.innerHTML = '<div class="card"><h3>المدفوعات (' + (d.payments || []).length + ')</h3>' +
      tbl(['#', 'المدرسة', 'العنوان', 'المبلغ', 'الطريقة', 'المرجع', 'الحالة', 'التاريخ', ''], (d.payments || []).map(function (p) {
        return [p.id, esc(p.school), esc(p.title), money(p.amount), esc(p.method), '<span dir="ltr">' + esc(p.ref || '') + '</span>', badge(p.status), esc(p.created_at),
          (p.status === 'pending' ? '<button class="btn ok sm" data-pay="1" data-id="' + p.id + '">تأكيد</button> <button class="btn bad sm" data-pay="0" data-id="' + p.id + '">رفض</button>' : '')];
      }), 'لا توجد مدفوعات') + '</div>';
    v.querySelectorAll('[data-pay]').forEach(function (b) {
      b.addEventListener('click', async function () {
        try { await api('/api/admin/payments/' + b.dataset.id + '/decide', { method: 'POST', body: { approve: b.dataset.pay === '1' } }); toast('تم'); render(); } catch (err) { toast(err.message, true); }
      });
    });
  }

  async function vAdminSettings(v) {
    var d = await api('/api/admin/settings');
    var pl = d.plans || {};
    var html = card('إعدادات المنصة',
      '<form id="fSet">' +
      '<div class="row">' +
      '<div class="f"><label>تجربة مجانية (أيام)</label><input name="trial_days" type="number" value="' + esc(d.trial_days) + '"></div>' +
      '<div class="f"><label>حد طلاب التجربة</label><input name="trial_max_students" type="number" value="' + esc(d.trial_max_students) + '"></div>' +
      '<div class="f"><label>حصص الجدول يومياً</label><input name="periods" type="number" value="' + esc(d.periods) + '"></div>' +
      '</div><div class="row" style="margin-top:10px">' +
      '<div class="f"><label>محفظة الدفع — الاسم</label><input name="wallet_name" value="' + esc(d.wallet_name || '') + '"></div>' +
      '<div class="f"><label>رقم المحفظة</label><input name="wallet_number" value="' + esc(d.wallet_number || '') + '" dir="ltr"></div>' +
      '</div>' +
      ['regular', 'premium'].map(function (k) {
        var p = pl[k] || {};
        return '<h3 style="margin-top:16px">باقة ' + (k === 'regular' ? 'العادية' : 'البريميوم') + '</h3><div class="row">' +
          '<div class="f"><label>الاسم</label><input name="' + k + '_name" value="' + esc(p.name || '') + '"></div>' +
          '<div class="f"><label>السعر (ريال)</label><input name="' + k + '_price_yer" type="number" value="' + esc(p.price_yer || 0) + '"></div>' +
          '<div class="f"><label>نجوم تلغرام</label><input name="' + k + '_stars" type="number" value="' + esc(p.stars || 0) + '"></div>' +
          '<div class="f"><label>حد الطلاب (0 = بلا حد)</label><input name="' + k + '_max_students" type="number" value="' + esc(p.max_students || 0) + '"></div></div>';
      }).join('') +
      '<div style="margin-top:14px"><button class="btn gold">💾 حفظ الإعدادات</button></div></form>');
    v.innerHTML = html;
    $('#fSet').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      var b = { trial_days: Number(fd.get('trial_days')), trial_max_students: Number(fd.get('trial_max_students')), periods: Number(fd.get('periods')), wallet_name: fd.get('wallet_name'), wallet_number: fd.get('wallet_number'), plans: {} };
      ['regular', 'premium'].forEach(function (k) {
        b.plans[k] = { name: fd.get(k + '_name'), price_yer: Number(fd.get(k + '_price_yer')), stars: Number(fd.get(k + '_stars')), max_students: Number(fd.get(k + '_max_students')) };
      });
      try { await api('/api/admin/settings', { method: 'PUT', body: b }); toast('حُفظت الإعدادات'); render(); } catch (err) { toast(err.message, true); }
    });
  }

  async function vAdminCodes(v) {
    var d = await api('/api/admin/codes');
    var html = card('إنشاء كود اشتراك',
      '<form id="fCode" class="row">' +
      '<div class="f"><label>الباقة</label><select name="plan"><option value="regular">عادية</option><option value="premium">بريميوم</option></select></div>' +
      '<div class="f"><label>الأيام</label><input name="days" type="number" value="30"></div>' +
      '<div class="f"><label>عدد الاستخدامات</label><input name="max_uses" type="number" value="1"></div>' +
      '<button class="btn gold">إنشاء كود</button></form><div id="codeOut" style="margin-top:10px"></div>');
    html += '<div class="card"><h3>الأكواد (' + (d.codes || []).length + ')</h3>' +
      tbl(['الكود', 'الباقة', 'الأيام', 'الاستخدام', 'المدرسة', 'التاريخ'], (d.codes || []).map(function (c) {
        return ['<code>' + esc(c.code) + '</code>', esc(c.plan), c.days, c.uses + '/' + c.max_uses, esc(c.school), esc(c.created_at)];
      }), 'لا توجد أكواد') + '</div>';
    v.innerHTML = html;
    $('#fCode').addEventListener('submit', async function (e) {
      e.preventDefault(); var fd = new FormData(e.target);
      try { var r = await api('/api/admin/codes', { method: 'POST', body: { plan: fd.get('plan'), days: Number(fd.get('days')), max_uses: Number(fd.get('max_uses')) } }); toast('أُنشئ الكود'); render(); setTimeout(function () { var o = document.getElementById('codeOut'); if (o) o.innerHTML = 'الكود: <code style="font-size:18px">' + esc(r.code) + '</code>'; }, 50); } catch (err) { toast(err.message, true); }
    });
  }

  async function vAdminBroadcast(v) {
    v.innerHTML = card('بث رسالة لجميع مديري المدارس',
      '<form id="fBc"><label>النص</label><textarea id="bcTxt" required></textarea><div style="margin-top:8px"><button class="btn gold">📣 إرسال للجميع</button></div></form>');
    $('#fBc').addEventListener('submit', async function (e) {
      e.preventDefault(); if (!confirm('إرسال الرسالة لكل مديري المدارس؟')) return;
      try { var r = await api('/api/admin/broadcast', { method: 'POST', body: { text: $('#bcTxt').value } }); $('#bcTxt').value = ''; toast('أُرسلت لـ ' + r.sent + ' مدرسة'); } catch (err) { toast(err.message, true); }
    });
  }

  /* ================= TABS ================= */
  var ALL = {
    overview: { t: 'نظرة عامة', i: '📊', r: vOverview },
    my: { t: 'ملخصي', i: '🏠', r: vMy },
    students: { t: 'الطلاب', i: '🎒', r: vStudents },
    teachers: { t: 'المعلمون والكادر', i: '👨‍🏫', r: vTeachers },
    classes: { t: 'الصفوف', i: '🏫', r: vClasses },
    subjects: { t: 'المواد', i: '📚', r: vSubjects },
    timetable: { t: 'الجدول', i: '🗓️', r: vTimetable },
    attendance: { t: 'الحضور', i: '✅', r: vAttendance },
    grades: { t: 'الدرجات', i: '📝', r: vGrades },
    homework: { t: 'الواجبات', i: '📖', r: vHomework },
    announcements: { t: 'الإعلانات', i: '📢', r: vAnnouncements },
    fees: { t: 'الرسوم', i: '💰', r: vFees },
    messages: { t: 'الرسائل', i: '✉️', r: vMessages },
    games: { t: 'الألعاب التعليمية', i: '🎮', r: vGames },
    lessons: { t: 'تحضير الدروس', i: '📑', r: vLessons },
    certificates: { t: 'الشهادات', i: '🎓', r: vCerts },
    media: { t: 'المركز الإعلامي', i: '📰', r: vMedia },
    hr: { t: 'الموارد البشرية', i: '👥', r: vHr },
    subscription: { t: 'الاشتراك', i: '💳', r: vSubscription },
    ai: { t: 'المساعد الذكي', i: '✨', r: vAi },
    reports: { t: 'التقارير', i: '📈', r: vReports },
    mymessage: { t: 'مراسلة الإدارة', i: '✉️', r: vMyMessage },
    a_stats: { t: 'إحصائيات المنصة', i: '📊', r: vAdminStats },
    a_schools: { t: 'المدارس', i: '🏫', r: vAdminSchools },
    a_payments: { t: 'المدفوعات', i: '💳', r: vAdminPayments },
    a_settings: { t: 'الإعدادات', i: '⚙️', r: vAdminSettings },
    a_codes: { t: 'أكواد الاشتراك', i: '🎟️', r: vAdminCodes },
    a_broadcast: { t: 'بث رسالة', i: '📣', r: vAdminBroadcast }
  };
  var ROLE_TABS = {
    manager: ['overview', 'students', 'teachers', 'classes', 'subjects', 'timetable', 'attendance', 'grades', 'homework', 'announcements', 'fees', 'messages', 'games', 'lessons', 'certificates', 'media', 'hr', 'subscription', 'ai', 'reports'],
    deputy: ['overview', 'students', 'teachers', 'classes', 'subjects', 'timetable', 'attendance', 'grades', 'homework', 'announcements', 'fees', 'messages', 'games', 'lessons', 'certificates', 'media', 'hr', 'subscription', 'ai', 'reports'],
    teacher: ['my', 'attendance', 'grades', 'homework', 'lessons', 'games', 'announcements', 'messages', 'media', 'ai', 'reports'],
    classsup: ['my', 'attendance', 'grades', 'homework', 'lessons', 'games', 'announcements', 'messages', 'media', 'ai', 'reports'],
    student: ['my', 'mymessage', 'ai'],
    parent: ['my', 'mymessage', 'ai'],
    supervisor: ['a_stats', 'a_schools', 'a_payments', 'a_settings', 'a_codes', 'a_broadcast']
  };
  /* reports tab needs classes/students; hide for staff (manager-only endpoints) */
  ROLE_TABS.teacher = ROLE_TABS.teacher.filter(function (x) { return x !== 'reports'; });
  ROLE_TABS.classsup = ROLE_TABS.classsup.filter(function (x) { return x !== 'reports'; });

  var tabState = {};
  function tabs() { return ROLE_TABS[ROLE] || []; }
  var CUR_ID = null;

  function logout() {
    localStorage.removeItem(KEY); TOKEN = ''; ME = null;
    $('#app').classList.add('hidden'); $('#login').classList.remove('hidden');
  }

  function buildNav() {
    var list = tabs();
    var who = ME.person || {};
    var extra = (ME.school ? esc(ME.school.name) + '<br>' + esc(ME.school.status_text || '') : 'مشرف المنصة');
    $('#who').innerHTML = '<b>' + esc(who.name || '') + '</b>' + esc(ROLE_LABEL[ROLE] || ROLE) + '<br><span style="font-size:11.5px;color:#8ea0b8">' + extra + '</span>';
    $('#nav').innerHTML = list.map(function (id) { var t = ALL[id]; return '<a data-tab="' + id + '" class="' + (id === CUR_ID ? 'on' : '') + '"><i>' + t.i + '</i>' + esc(t.t) + '</a>'; }).join('');
    var mobileIds = list.slice(0, 4);
    $('#mobbar').innerHTML = mobileIds.map(function (id) { var t = ALL[id]; return '<a data-tab="' + id + '" class="' + (id === CUR_ID ? 'on' : '') + '"><i>' + t.i + '</i>' + esc(t.t) + '</a>'; }).join('');
    document.querySelectorAll('[data-tab]').forEach(function (a) { a.onclick = function () { CUR_ID = a.dataset.tab; closeSide(); render(); }; });
  }
  function openSide() { $('#side').classList.add('open'); $('#backdrop').classList.add('show'); }
  function closeSide() { $('#side').classList.remove('open'); $('#backdrop').classList.remove('show'); }

  function render() {
    var list = tabs();
    if (!list.length) { $('#view').innerHTML = '<div class="card"><div class="empty">لا توجد صفحات لهذا الدور.</div></div>'; return; }
    if (CUR_ID && list.indexOf(CUR_ID) < 0) CUR_ID = null;
    if (!CUR_ID) CUR_ID = list[0];
    var def = ALL[CUR_ID];
    if (!tabState[CUR_ID]) tabState[CUR_ID] = {};
    $('#title').textContent = def.t;
    buildNav();
    loading();
    Promise.resolve().then(function () { return def.r($('#view'), { st: tabState[CUR_ID] }); }).catch(function (err) { $('#view').innerHTML = '<div class="card"><div class="empty" style="color:var(--bad)">' + esc(err.message || String(err)) + '</div></div>'; });
  }

  async function boot() {
    if (!TOKEN) { $('#login').classList.remove('hidden'); return; }
    try {
      ME = await api('/api/me');
    } catch (e) { logout(); return; }
    ROLE = ME.person.role;
    $('#login').classList.add('hidden'); $('#app').classList.remove('hidden');
    render();
  }

  $('#loginForm').addEventListener('submit', function (e) {
    e.preventDefault();
    var t = $('#loginToken').value.trim(); if (!t) return;
    TOKEN = t; localStorage.setItem(KEY, t); boot();
  });
  $('#refreshBtn').addEventListener('click', function () { clearCache(); render(); });
  $('#menuBtn').addEventListener('click', openSide);
  $('#backdrop').addEventListener('click', closeSide);
  async function tgLogin() {
    try {
      var t = window.Telegram && window.Telegram.WebApp;
      if (!t || !t.initData) return false;
      try { t.ready(); t.expand(); } catch (e) { }
      var r = await fetch('/api/tg_login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ initData: t.initData }) });
      var j = null; try { j = await r.json(); } catch (e) { }
      if (r.ok && j && j.token) { TOKEN = j.token; localStorage.setItem(KEY, TOKEN); return true; }
      var m = (j && (j.detail || j.error)) || 'تعذر الدخول من تلغرام';
      toast(typeof m === 'string' ? m : 'تعذر الدخول', true);
    } catch (e) { }
    return false;
  }
  (async function () {
    var tw = window.Telegram && window.Telegram.WebApp;
    if (tw && tw.initData) { TOKEN = ''; await tgLogin(); }
    boot();
  })();
})();
