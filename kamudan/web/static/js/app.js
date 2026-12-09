/* KAMUDAN Web Client — Minimal Vanilla JS (Theme, Guest Profile, Slide-over Drawer, Actions) */

(function () {
  "use strict";

  const STORAGE_THEME = "kamudan_theme";
  const STORAGE_PROFILE = "kamudan_guest_profile_v1";
  const STORAGE_ACTIONS = "kamudan_guest_actions_v1";
  const STORAGE_NOTES = "kamudan_guest_notes_v1";

  // ---------------- Theme ----------------

  function applyTheme(theme) {
    if (theme === "dark") {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.setAttribute("aria-label", theme === "dark" ? "Açık temaya geç" : "Karanlık temaya geç");
      btn.textContent = theme === "dark" ? "Açık" : "Koyu";
    }
  }

  function initTheme() {
    const saved = localStorage.getItem(STORAGE_THEME);
    applyTheme(saved === "dark" ? "dark" : "light");
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.addEventListener("click", function () {
        const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
        localStorage.setItem(STORAGE_THEME, next);
        applyTheme(next);
      });
    }
  }

  // ---------------- Guest LocalStorage Helpers ----------------

  function getGuestProfile() {
    try {
      const raw = localStorage.getItem(STORAGE_PROFILE);
      return raw ? JSON.parse(raw) : null;
    } catch (_) {
      return null;
    }
  }

  function setGuestProfile(profile) {
    if (!profile) {
      localStorage.removeItem(STORAGE_PROFILE);
    } else {
      localStorage.setItem(STORAGE_PROFILE, JSON.stringify(profile));
    }
  }

  function getGuestActions() {
    try {
      const raw = localStorage.getItem(STORAGE_ACTIONS);
      const parsed = raw ? JSON.parse(raw) : {};
      return {
        saved: Array.isArray(parsed.saved) ? parsed.saved : [],
        applied: Array.isArray(parsed.applied) ? parsed.applied : [],
        hidden: Array.isArray(parsed.hidden) ? parsed.hidden : [],
      };
    } catch (_) {
      return { saved: [], applied: [], hidden: [] };
    }
  }

  function toggleGuestAction(actionKey, actionType) {
    const map = { save: "saved", apply: "applied", hide: "hidden" };
    const bucket = map[actionType];
    const acts = getGuestActions();
    if (actionType === "clear") {
      acts.saved = acts.saved.filter((k) => k !== actionKey);
      acts.applied = acts.applied.filter((k) => k !== actionKey);
      acts.hidden = acts.hidden.filter((k) => k !== actionKey);
    } else if (bucket) {
      if (acts[bucket].includes(actionKey)) {
        acts[bucket] = acts[bucket].filter((k) => k !== actionKey);
      } else {
        acts[bucket].push(actionKey);
      }
    }
    localStorage.setItem(STORAGE_ACTIONS, JSON.stringify(acts));
    return acts;
  }

  function getGuestNotes() {
    try {
      const raw = localStorage.getItem(STORAGE_NOTES);
      return raw ? JSON.parse(raw) : {};
    } catch (_) {
      return {};
    }
  }

  function setGuestNote(actionKey, noteText) {
    const notes = getGuestNotes();
    const clean = (noteText || "").trim();
    if (!clean) {
      delete notes[actionKey];
    } else {
      notes[actionKey] = clean.slice(0, 500);
    }
    localStorage.setItem(STORAGE_NOTES, JSON.stringify(notes));
    return notes[actionKey] || "";
  }

  // ---------------- HTML Escape ----------------

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // ---------------- Slide-over Detail Drawer ----------------

  let lastFocusedEl = null;

  function openDrawer(jobId, focusPos) {
    const backdrop = document.getElementById("drawer-backdrop");
    const drawer = document.getElementById("job-drawer");
    const body = document.getElementById("job-drawer-body");
    const fullLink = document.getElementById("drawer-full-link");
    if (!backdrop || !drawer || !body) return;

    const posQuery = focusPos ? "?pos=" + encodeURIComponent(focusPos) : "";
    lastFocusedEl = document.activeElement;
    if (fullLink) fullLink.href = "/ilan/" + jobId + posQuery;
    body.innerHTML = '<div class="empty-state">İlan detayı yükleniyor...</div>';
    backdrop.classList.add("open");
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");

    const isAuthed = document.body.dataset.authenticated === "true";
    const guestProfile = !isAuthed ? getGuestProfile() : null;

    const req = guestProfile
      ? fetch("/api/jobs/" + jobId + "/evaluate" + posQuery, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(guestProfile),
        })
      : fetch("/api/jobs/" + jobId + posQuery);

    req
      .then((r) => {
        if (!r.ok) throw new Error("İlan yüklenemedi");
        return r.json();
      })
      .then((data) => {
        body.innerHTML = renderDrawerDetail(data, isAuthed);
        bindPositionHandlers(body, isAuthed);
      })
      .catch(() => {
        body.innerHTML = '<div class="empty-state">İlan detayı yüklenirken bir sorun oluştu.</div>';
      });
  }

  function closeDrawer() {
    const backdrop = document.getElementById("drawer-backdrop");
    const drawer = document.getElementById("job-drawer");
    if (!backdrop || !drawer) return;
    backdrop.classList.remove("open");
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    if (lastFocusedEl && typeof lastFocusedEl.focus === "function") {
      lastFocusedEl.focus();
    }
  }

  function renderStatusBadge(status, label) {
    if (status === "matched") return '<span class="badge badge-matched">' + esc(label) + "</span>";
    if (status === "uncertain") return '<span class="badge badge-uncertain">' + esc(label) + "</span>";
    if (status === "unmatched") return '<span class="badge badge-unmatched">' + esc(label) + "</span>";
    return '<span class="badge">' + esc(label) + "</span>";
  }

  function renderPositionCards(positions, isAuthed, options) {
    const opts = options || {};
    const detailMode = Boolean(opts.detailMode);
    const guestActs = !isAuthed ? getGuestActions() : null;
    const guestNotes = !isAuthed ? getGuestNotes() : null;
    const cardTag = detailMode ? "section" : "div";
    const titleTag = detailMode ? "h2" : "div";
    const titleStyle = detailMode
      ? 'style="margin:0;font-size:16px;font-weight:600;"'
      : 'style="font-weight:600;font-size:14px;"';
    const noteSaveLabel = detailMode ? "Notu Kaydet" : "Kaydet";
    const rawLimit = detailMode ? 40 : 30;
    const rawTitle = detailMode ? "İlanın Ham Koşul Metni" : "İlanın Ham Koşul Satırları";

    let html = "";
    (positions || []).forEach(function (pos) {
      const ak = pos.action_key;
      const isSaved = isAuthed ? pos.is_saved : guestActs.saved.includes(ak);
      const isApplied = isAuthed ? pos.is_applied : guestActs.applied.includes(ak);
      const isHidden = isAuthed ? pos.is_hidden : guestActs.hidden.includes(ak);
      const noteVal = isAuthed ? pos.note || "" : guestNotes[ak] || "";
      const focusedClass = pos.is_focused ? " position-focused" : "";

      const kpssText = pos.kpss_required
        ? [pos.kpss_year, (pos.kpss_types || []).join("/"), pos.kpss_min_score ? "Min " + pos.kpss_min_score : ""]
            .filter(Boolean)
            .join(" · ") || "KPSS"
        : "KPSS Aranmıyor";

      let groupedHtml = "";
      const grouped = pos.grouped_uncontrolled || {};
      const cats = Object.keys(grouped);
      if (cats.length) {
        groupedHtml = detailMode
          ? '<div style="margin-top:14px;"><div style="font-size:13px;font-weight:600;margin-bottom:6px;">Kontrol Edilmeyen Özel Şartlar</div>'
          : '<div style="margin-top:10px;">';
        cats.forEach(function (cat) {
          groupedHtml +=
            '<div style="margin-bottom:8px;"><div style="font-weight:600;font-size:12.5px;color:var(--text-primary);">' +
            esc(cat) +
            '</div><ul style="margin:4px 0 0 18px;padding:0;font-size:12.5px;color:var(--text-secondary);">';
          grouped[cat].forEach(function (line) {
            groupedHtml += "<li>" + esc(line) + "</li>";
          });
          groupedHtml += "</ul></div>";
        });
        groupedHtml += "</div>";
      }

      let rawHtml = "";
      if (pos.raw_condition_lines && pos.raw_condition_lines.length) {
        rawHtml =
          '<details class="accordion"><summary>' +
          rawTitle +
          " (" +
          pos.raw_condition_lines.length +
          ' satır)</summary><div class="accordion-body"><ul style="margin:8px 0 0 16px;padding:0;">' +
          pos.raw_condition_lines
            .slice(0, rawLimit)
            .map(function (ln) {
              return "<li>" + esc(ln) + "</li>";
            })
            .join("") +
          "</ul></div></details>";
      }

      html +=
        "<" + cardTag + ' class="panel' + focusedClass + '" style="margin-bottom:' + (detailMode ? "14px" : "12px") + ';" data-ak="' + esc(ak) + '">' +
        '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:8px;flex-wrap:wrap;">' +
        "<" + titleTag + " " + titleStyle + ">" +
        esc(pos.title) +
        "</" + titleTag + ">" +
        renderStatusBadge(pos.status, pos.status_label) +
        "</div>" +
        '<div class="job-row-meta tabular" style="margin-bottom:8px;">' +
        "<span>İl: <strong>" +
        esc(pos.city) +
        "</strong></span>" +
        "<span>Kontenjan: <strong>" +
        esc(pos.quota != null ? pos.quota : "Belirtilmemiş") +
        "</strong></span>" +
        "<span>Düzey: <strong>" +
        esc(pos.education_label) +
        "</strong></span>" +
        "<span>KPSS: <strong>" +
        esc(kpssText) +
        "</strong></span>" +
        "</div>" +
        (pos.qualification_codes && pos.qualification_codes.length
          ? '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px;" class="mono">Nitelik Kodları: ' +
            esc(pos.qualification_codes.join(", ")) +
            "</div>"
          : "") +
        (pos.explanation
          ? '<div style="font-size:13px;color:var(--text-secondary);margin-bottom:6px;">' +
            esc(pos.explanation) +
            "</div>"
          : "") +
        (pos.matched_fields_text && pos.matched_fields_text !== "Yok"
          ? '<div style="font-size:12.5px;color:var(--badge-match-text);margin-bottom:4px;"><strong>Eşleşen Alanlar:</strong> ' +
            esc(pos.matched_fields_text) +
            "</div>"
          : "") +
        (pos.issues_text && pos.issues_text !== "Yok"
          ? '<div style="font-size:12.5px;color:var(--badge-uncertain-text);margin-bottom:6px;"><strong>Belirsiz / Uyumsuz Alanlar:</strong> ' +
            esc(pos.issues_text) +
            "</div>"
          : "") +
        (pos.critical_warnings_text
          ? '<div style="font-size:12.5px;color:var(--badge-uncertain-text);margin-bottom:8px;"><strong>Başvurmadan önce kendiniz kontrol edin:</strong> ' +
            esc(pos.critical_warnings_text) +
            "</div>"
          : "") +
        '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;' + (detailMode ? "padding-top:10px;border-top:1px solid var(--border-default);" : "") + '">' +
        '<button type="button" class="btn btn-sm js-pos-action ' +
        (isSaved ? "is-active" : "") +
        '" data-ak="' +
        esc(ak) +
        '" data-action="save">' +
        (isSaved ? "Kaydedildi" : "Kaydet") +
        "</button>" +
        '<button type="button" class="btn btn-sm js-pos-action ' +
        (isApplied ? "is-active" : "") +
        '" data-ak="' +
        esc(ak) +
        '" data-action="apply">' +
        (isApplied ? "Başvuruldu" : "Başvurdum") +
        "</button>" +
        '<button type="button" class="btn btn-sm js-pos-action ' +
        (isHidden ? "is-active" : "") +
        '" data-ak="' +
        esc(ak) +
        '" data-action="hide">' +
        (isHidden ? "Gizli" : "Gizle") +
        "</button>" +
        "</div>" +
        '<div style="margin-top:10px;">' +
        '<label class="field-label">Kişisel Başvuru Notu</label>' +
        '<div class="note-input-row">' +
        '<input type="text" class="input js-pos-note-input" data-ak="' +
        esc(ak) +
        '" value="' +
        esc(noteVal) +
        '" placeholder="Örn: Belgeler hazır, son gün kontrol et">' +
        '<button type="button" class="btn btn-sm js-pos-note-save" data-default-label="' + noteSaveLabel + '" data-ak="' +
        esc(ak) +
        '">' + noteSaveLabel + "</button>" +
        "</div>" +
        "</div>" +
        groupedHtml +
        rawHtml +
        "</" + cardTag + ">";
    });
    return html;
  }

  function renderDrawerDetail(job, isAuthed) {
    let linksHtml = "";
    if (job.is_active !== false) {
      if (job.ilan_url) {
        linksHtml +=
          '<a class="btn btn-primary btn-sm" href="' +
          esc(job.ilan_url) +
          '" target="_blank" rel="noopener">İlan</a>';
      }
      if (job.apply_url) {
        linksHtml +=
          '<a class="btn btn-sm" href="' +
          esc(job.apply_url) +
          '" target="_blank" rel="noopener">Başvuru</a>';
      }
      linksHtml +=
        '<a class="btn btn-subtle btn-sm" href="/api/calendar.ics?scope=job&job_id=' +
        esc(job.job_id) +
        '">Takvime Ekle (.ics)</a>';
    }

    let html =
      '<div style="margin-bottom:14px;">' +
      '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12.5px;color:var(--text-muted);margin-bottom:4px;">' +
      "<span>" + esc(job.source_label) +
      (job.ilan_no ? ' · <span class="mono">' + esc(job.ilan_no) + "</span>" : "") + "</span>" +
      (job.is_upcoming
        ? '<span class="badge badge-uncertain">' + esc(job.start_badge_text) + " · Henüz Başlamadı</span>"
        : "") +
      (job.is_active === false
        ? '<span class="badge badge-unmatched">Süresi Dolmuş / Arşiv</span>'
        : "") +
      "</div>" +
      '<h2 style="margin:0 0 6px;font-size:17px;">' +
      esc(job.institution) +
      "</h2>" +
      '<div style="font-size:13.5px;color:var(--text-secondary);margin-bottom:10px;">' +
      esc(job.title) +
      "</div>" +
      (job.is_upcoming
        ? '<div style="font-size:13px;color:var(--badge-uncertain-text);margin-bottom:4px;" class="tabular">' +
          "<strong>Başlangıç:</strong> " +
          esc(job.start_detail_text) +
          " — <span>Başvurular henüz başlamadı</span></div>"
        : "") +
      '<div style="font-size:13px;color:var(--text-secondary);margin-bottom:12px;" class="tabular">' +
      "<strong>Son Başvuru:</strong> " +
      esc(job.deadline_formatted) +
      "</div>" +
      '<div style="display:flex;flex-wrap:wrap;gap:8px;">' +
      linksHtml +
      "</div>" +
      "</div>";

    html += renderPositionCards(job.positions, isAuthed, { detailMode: false });
    html += '<div class="disclaimer-box">' + esc(job.disclaimer || "") + "</div>";
    return html;
  }

  function bindPositionHandlers(container, isAuthed) {
    container.querySelectorAll(".js-pos-action").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const ak = btn.dataset.ak;
        const act = btn.dataset.action;
        if (!isAuthed) {
          toggleGuestAction(ak, act);
          btn.classList.toggle("is-active");
          if (typeof window.kamudanRefreshExplorer === "function") window.kamudanRefreshExplorer();
          return;
        }
        fetch("/api/positions/" + encodeURIComponent(ak) + "/action", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: act }),
        })
          .then((r) => r.json())
          .then((res) => {
            btn.classList.toggle("is-active", Boolean(res.active));
            if (typeof window.kamudanRefreshExplorer === "function") window.kamudanRefreshExplorer();
          });
      });
    });

    container.querySelectorAll(".js-pos-note-save").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const ak = btn.dataset.ak;
        const defaultLabel = btn.dataset.defaultLabel || "Kaydet";
        const input = container.querySelector('.js-pos-note-input[data-ak="' + CSS.escape(ak) + '"]');
        const noteVal = input ? input.value : "";
        if (!isAuthed) {
          setGuestNote(ak, noteVal);
          btn.textContent = "Kaydedildi";
          setTimeout(() => (btn.textContent = defaultLabel), 1200);
          return;
        }
        fetch("/api/positions/" + encodeURIComponent(ak) + "/note", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ note: noteVal }),
        }).then(() => {
          btn.textContent = "Kaydedildi";
          setTimeout(() => (btn.textContent = defaultLabel), 1200);
        });
      });
    });
  }

  function renderCityHtml(item) {
    if (item && item.city_has_more && Array.isArray(item.city_list) && item.city_list.length) {
      return (
        '<span class="city-popover-wrap">' +
        '<button type="button" class="city-trigger" aria-expanded="false">' +
        esc(item.city_compact) +
        "</button>" +
        '<span class="city-popover" role="tooltip">' +
        '<span class="city-popover-title">İlan İlleri (' +
        item.city_list.length +
        ")</span>" +
        '<span class="city-popover-list">' +
        esc(item.city_list.join(", ")) +
        "</span></span></span>"
      );
    }
    return "<span>" + esc((item && item.city_compact) || "") + "</span>";
  }

  function renderUpcomingBadgeHtml(item) {
    if (!item || !item.is_upcoming || !item.start_badge_text) return "";
    return (
      '<span class="city-popover-wrap">' +
      '<button type="button" class="badge badge-uncertain badge-trigger" aria-expanded="false">' +
      esc(item.start_badge_text) +
      "</button>" +
      '<span class="city-popover" role="tooltip">' +
      '<span class="city-popover-title">Başvurular Henüz Başlamadı</span>' +
      '<span class="city-popover-list">' +
      esc(item.start_detail_text || item.start_badge_text) +
      "</span></span></span>"
    );
  }

  function closeAllCityPopovers(exceptWrap) {
    document.querySelectorAll(".city-popover-wrap.is-open").forEach(function (w) {
      if (w === exceptWrap) return;
      w.classList.remove("is-open");
      const btn = w.querySelector(".city-trigger, .badge-trigger");
      if (btn) btn.setAttribute("aria-expanded", "false");
    });
  }

  function initCityPopovers() {
    document.addEventListener("click", function (ev) {
      const trigger = ev.target && ev.target.closest ? ev.target.closest(".city-trigger, .badge-trigger") : null;
      if (trigger) {
        ev.stopPropagation();
        const wrap = trigger.closest(".city-popover-wrap");
        if (!wrap) return;
        const willOpen = !wrap.classList.contains("is-open");
        closeAllCityPopovers(wrap);
        wrap.classList.toggle("is-open", willOpen);
        trigger.setAttribute("aria-expanded", willOpen ? "true" : "false");
        return;
      }
      if (!ev.target || !ev.target.closest || !ev.target.closest(".city-popover-wrap")) {
        closeAllCityPopovers(null);
      }
    });
  }

  function initDrawer() {
    const backdrop = document.getElementById("drawer-backdrop");
    const closeBtn = document.getElementById("drawer-close-btn");
    if (backdrop) backdrop.addEventListener("click", closeDrawer);
    if (closeBtn) closeBtn.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        closeDrawer();
        closeAllCityPopovers(null);
        const modal = document.getElementById("telegram-modal");
        if (modal) modal.classList.remove("open");
      }
    });
  }

  // ---------------- Global Exports ----------------

  window.Kamudan = {
    esc,
    getGuestProfile,
    setGuestProfile,
    getGuestActions,
    toggleGuestAction,
    getGuestNotes,
    setGuestNote,
    openDrawer,
    closeDrawer,
    renderStatusBadge,
    renderPositionCards,
    bindPositionHandlers,
    renderCityHtml,
    renderUpcomingBadgeHtml,
  };

  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    initDrawer();
    initCityPopovers();
  });
})();

