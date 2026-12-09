/* KAMUDAN Interactive Monthly Calendar — Editorial Civic Utility */

(function () {
  "use strict";

  const TR_MONTHS = [
    "Ocak",
    "Şubat",
    "Mart",
    "Nisan",
    "Mayıs",
    "Haziran",
    "Temmuz",
    "Ağustos",
    "Eylül",
    "Ekim",
    "Kasım",
    "Aralık",
  ];
  const TR_WEEKDAYS = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"];

  const esc = (s) => (window.Kamudan ? window.Kamudan.esc(s) : String(s || ""));

  function parseIsoDate(raw) {
    if (!raw || typeof raw !== "string") return null;
    const m = raw.trim().match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return null;
    const y = parseInt(m[1], 10);
    const mo = parseInt(m[2], 10) - 1;
    const d = parseInt(m[3], 10);
    const dt = new Date(y, mo, d);
    if (Number.isNaN(dt.getTime())) return null;
    dt.setHours(0, 0, 0, 0);
    return dt;
  }

  function toYmd(dt) {
    const y = dt.getFullYear();
    const m = String(dt.getMonth() + 1).padStart(2, "0");
    const d = String(dt.getDate()).padStart(2, "0");
    return y + "-" + m + "-" + d;
  }

  function addDays(dt, n) {
    const out = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate() + n);
    out.setHours(0, 0, 0, 0);
    return out;
  }

  function formatTrFull(dt) {
    return dt.getDate() + " " + TR_MONTHS[dt.getMonth()] + " " + dt.getFullYear();
  }

  function formatTrShort(dt) {
    return dt.getDate() + " " + TR_MONTHS[dt.getMonth()].slice(0, 3);
  }

  function buildEvents(items) {
    const seen = new Map();
    const events = [];
    (items || []).forEach(function (it) {
      if (!it || !it.action_key) return;
      if (seen.has(it.action_key)) return;
      const end = parseIsoDate(it.application_end) || parseIsoDate(it.application_start);
      let start = parseIsoDate(it.application_start) || end;
      if (!start || !end) return;
      if (start.getTime() > end.getTime()) start = end;

      const idx = events.length;
      const colorVar = "var(--cal-c" + (idx % 8) + ")";
      const isExpired = Boolean(it.is_expired || it.is_active === false);
      const kpssTypes = Array.isArray(it.kpss_types)
        ? it.kpss_types.filter(Boolean)
        : it.kpss_type
          ? [it.kpss_type]
          : [];
      let kpssText = "KPSS aranmıyor";
      if (it.kpss_required !== false) {
        const parts = [];
        if (it.kpss_year) parts.push(String(it.kpss_year));
        if (kpssTypes.length) parts.push(kpssTypes.join("/"));
        if (it.kpss_min_score != null) parts.push("(" + it.kpss_min_score + "+)");
        kpssText = parts.length ? "KPSS " + parts.join(" ") : "KPSS gerekli";
      }
      const ev = {
        key: it.action_key,
        jobId: it.job_id,
        title: it.title || it.job_title || "İlan",
        institution: it.institution || "",
        cityCompact: it.city_compact || "",
        ilanUrl: isExpired ? "" : (it.ilan_url || ""),
        isSaved: Boolean(it.is_saved),
        isApplied: Boolean(it.is_applied),
        isUpcoming: Boolean(it.is_upcoming) && !isExpired,
        isExpired: isExpired,
        startBadgeText: it.start_badge_text || "",
        startFormatted: it.start_formatted || formatTrFull(start),
        deadlineFormatted: it.deadline_formatted || formatTrFull(end),
        quota: it.quota,
        educationLabel: it.education_label || "",
        kpssText: kpssText,
        criticalWarningsText: it.critical_warnings_text || "",
        startDate: start,
        endDate: end,
        startYmd: toYmd(start),
        endYmd: toYmd(end),
        color: colorVar,
      };
      seen.set(it.action_key, ev);
      events.push(ev);
    });
    return events;
  }

  function buildMonthWeeks(year, month) {
    const first = new Date(year, month, 1);
    const last = new Date(year, month + 1, 0);
    const startDow = (first.getDay() + 6) % 7; // Monday = 0
    const gridStart = addDays(first, -startDow);
    const endDow = (last.getDay() + 6) % 7;
    const gridEnd = addDays(last, 6 - endDow);

    const weeks = [];
    let cur = gridStart;
    while (cur.getTime() <= gridEnd.getTime()) {
      const days = [];
      for (let i = 0; i < 7; i++) {
        days.push(addDays(cur, i));
      }
      weeks.push(days);
      cur = addDays(cur, 7);
    }
    return weeks;
  }

  function assignWeekLanes(weekDays, events) {
    const wkStart = weekDays[0].getTime();
    const wkEnd = weekDays[6].getTime();
    const segs = [];

    events.forEach(function (ev) {
      const s = ev.startDate.getTime();
      const e = ev.endDate.getTime();
      if (e < wkStart || s > wkEnd) return;

      const clippedStart = new Date(Math.max(s, wkStart));
      const clippedEnd = new Date(Math.min(e, wkEnd));
      const colStart = Math.round((clippedStart.getTime() - wkStart) / 86400000);
      const colEnd = Math.round((clippedEnd.getTime() - wkStart) / 86400000);
      segs.push({
        ev: ev,
        colStart: colStart,
        colEnd: colEnd,
        startsHere: s >= wkStart,
        endsHere: e <= wkEnd,
      });
    });

    // Greedy interval packing per week
    segs.sort(function (a, b) {
      if (a.colStart !== b.colStart) return a.colStart - b.colStart;
      return b.colEnd - b.colStart - (a.colEnd - a.colStart);
    });

    const lanes = []; // stores last occupied colEnd per lane
    segs.forEach(function (seg) {
      let assigned = -1;
      for (let i = 0; i < lanes.length; i++) {
        if (lanes[i] < seg.colStart) {
          assigned = i;
          lanes[i] = seg.colEnd;
          break;
        }
      }
      if (assigned === -1) {
        assigned = lanes.length;
        lanes.push(seg.colEnd);
      }
      seg.lane = assigned;
    });

    return segs;
  }

  function syncTableSwatches(events) {
    const colorByKey = new Map();
    events.forEach(function (ev) {
      colorByKey.set(ev.key, ev.color);
    });
    document.querySelectorAll(".tracker-table tr[data-trk-ak]").forEach(function (tr) {
      const ak = tr.dataset.trkAk;
      const host = tr.querySelector(".trk-swatch-slot");
      if (!host) return;
      const c = colorByKey.get(ak);
      if (c) {
        host.innerHTML = '<span class="cal-swatch" style="background:' + c + ';" aria-hidden="true"></span>';
      } else {
        host.innerHTML = "";
      }
    });
  }

  function createCalendarController(rootEl, datasets) {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const todayYmd = toYmd(today);

    const trackedEvents = buildEvents(datasets.tracked || []);
    const matchedEvents = buildEvents(datasets.matched || []);

    const state = {
      scope: trackedEvents.length > 0 ? "tracked" : matchedEvents.length > 0 ? "matched" : "tracked",
      year: today.getFullYear(),
      month: today.getMonth(),
      selectedYmd: todayYmd,
      trackedEvents: trackedEvents,
      matchedEvents: matchedEvents,
    };

    function activeEvents() {
      return state.scope === "matched" ? state.matchedEvents : state.trackedEvents;
    }

    function eventsForDay(dayMs, events) {
      return events.filter(function (ev) {
        return ev.startDate.getTime() <= dayMs && dayMs <= ev.endDate.getTime();
      });
    }

    function highlightEvent(evKey, active) {
      rootEl.querySelectorAll(".cal-bar, .cal-legend-item").forEach(function (el) {
        if (!active) {
          el.classList.remove("is-highlighted", "is-dimmed");
        } else if (el.dataset.evKey === evKey) {
          el.classList.add("is-highlighted");
          el.classList.remove("is-dimmed");
        } else {
          el.classList.add("is-dimmed");
          el.classList.remove("is-highlighted");
        }
      });
    }

    function buildHoverCard() {
      let card = document.getElementById("kamudan-cal-hover-card");
      if (!card) {
        card = document.createElement("div");
        card.id = "kamudan-cal-hover-card";
        card.className = "cal-hover-card";
        card.setAttribute("role", "dialog");
        card.setAttribute("aria-label", "İlan önizleme");
        document.body.appendChild(card);
      }
      return card;
    }

    const hoverCard = buildHoverCard();
    let hoverHideTimer = null;

    function cancelHoverHide() {
      if (hoverHideTimer) {
        clearTimeout(hoverHideTimer);
        hoverHideTimer = null;
      }
    }

    function hideHoverCardNow() {
      cancelHoverHide();
      hoverCard.classList.remove("is-open");
    }

    function scheduleHoverHide() {
      cancelHoverHide();
      hoverHideTimer = setTimeout(function () {
        hoverCard.classList.remove("is-open");
      }, 180);
    }

    hoverCard.addEventListener("mouseenter", cancelHoverHide);
    hoverCard.addEventListener("mouseleave", scheduleHoverHide);
    window.addEventListener("scroll", hideHoverCardNow, { passive: true });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") hideHoverCardNow();
    });

    function showHoverCard(ev, anchorEl) {
      if (!ev || !anchorEl) return;
      cancelHoverHide();

      const badges = [];
      if (ev.isExpired) badges.push('<span class="badge badge-unmatched">Süresi Doldu</span>');
      if (ev.isApplied) badges.push('<span class="badge badge-matched">Başvuruldu</span>');
      if (ev.isSaved) badges.push('<span class="badge badge-accent">Kaydedildi</span>');
      if (ev.isUpcoming && ev.startBadgeText) {
        badges.push('<span class="badge badge-uncertain">' + esc(ev.startBadgeText) + "</span>");
      }

      const metaRows = [
        '<div><strong>Başlangıç:</strong> <span class="tabular">' + esc(ev.startFormatted) + "</span></div>",
        '<div><strong>Son Başvuru:</strong> <span class="tabular">' + esc(ev.deadlineFormatted) + "</span></div>",
        '<div><strong>Şehir / Düzey:</strong> ' + esc(ev.cityCompact || "Belirtilmemiş") + (ev.educationLabel ? " · " + esc(ev.educationLabel) : "") + "</div>",
        '<div><strong>KPSS / Kontenjan:</strong> <span class="tabular">' + esc(ev.kpssText) + (ev.quota != null ? " · " + esc(ev.quota) + " kişi" : "") + "</span></div>",
      ];
      if (ev.criticalWarningsText) {
        metaRows.push('<div style="color:var(--badge-uncertain-text);"><strong>Kontrol:</strong> ' + esc(ev.criticalWarningsText) + "</div>");
      }

      const detailHref = "/ilan/" + esc(ev.jobId) + "?pos=" + encodeURIComponent(ev.key);
      hoverCard.innerHTML =
        (badges.length ? '<div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:6px;">' + badges.join("") + "</div>" : "") +
        '<div class="cal-hover-card-title">' + esc(ev.title) + "</div>" +
        '<div class="cal-hover-card-inst">' + esc(ev.institution) + "</div>" +
        '<div class="cal-hover-card-meta">' + metaRows.join("") + "</div>" +
        '<div class="cal-hover-card-actions">' +
        '<button type="button" class="btn btn-primary btn-sm" id="cal-hover-drawer-btn">Detayları Gör</button>' +
        '<a class="btn btn-subtle btn-sm" href="' + detailHref + '">Tam Sayfa</a>' +
        "</div>";

      const drawerBtn = hoverCard.querySelector("#cal-hover-drawer-btn");
      if (drawerBtn) {
        drawerBtn.addEventListener("click", function (clickEv) {
          clickEv.stopPropagation();
          hideHoverCardNow();
          if (window.Kamudan) {
            window.Kamudan.openDrawer(ev.jobId, ev.key);
          }
        });
      }

      hoverCard.classList.add("is-open");
      const rect = anchorEl.getBoundingClientRect();
      const cardRect = hoverCard.getBoundingClientRect();
      const vw = window.innerWidth || document.documentElement.clientWidth;
      const vh = window.innerHeight || document.documentElement.clientHeight;

      let left = rect.left;
      if (left + cardRect.width > vw - 12) {
        left = vw - cardRect.width - 12;
      }
      if (left < 12) left = 12;

      let top = rect.bottom + 6;
      if (top + cardRect.height > vh - 12) {
        top = rect.top - cardRect.height - 6;
      }
      if (top < 12) top = 12;

      hoverCard.style.left = Math.round(left) + "px";
      hoverCard.style.top = Math.round(top) + "px";
    }

    function renderAgenda(events) {
      const selDate = parseIsoDate(state.selectedYmd) || today;
      const dayEvents = eventsForDay(selDate.getTime(), events);
      const activeCnt = dayEvents.filter(function (ev) { return !ev.isExpired; }).length;
      const expiredCnt = dayEvents.length - activeCnt;
      const countParts = [];
      if (activeCnt > 0 || expiredCnt === 0) countParts.push(activeCnt + " aktif ilan");
      if (expiredCnt > 0) countParts.push(expiredCnt + " süresi doldu");

      let html =
        '<div class="cal-day-agenda panel">' +
        '<div class="cal-agenda-header">' +
        '<strong class="tabular">' + esc(formatTrFull(selDate)) + "</strong>" +
        '<span class="badge tabular">' + esc(countParts.join(" · ")) + "</span>" +
        "</div>";

      if (!dayEvents.length) {
        html +=
          '<div style="font-size:13px;color:var(--text-muted);">Bu tarihte başvuru aralığı açık seçili ilan bulunmuyor.</div>';
      } else {
        html += '<div class="cal-agenda-list">';
        dayEvents.forEach(function (ev) {
          const isStart = ev.startYmd === state.selectedYmd;
          const isEnd = ev.endYmd === state.selectedYmd;
          let dayTag = "";
          if (ev.isExpired) {
            dayTag = '<span class="badge badge-unmatched">Süresi Doldu</span>';
          } else if (isStart && isEnd) {
            dayTag = '<span class="badge badge-uncertain">Başlangıç &amp; Son Gün</span>';
          } else if (isStart) {
            dayTag = '<span class="badge badge-accent">Başvuru Başlangıcı</span>';
          } else if (isEnd) {
            dayTag = '<span class="badge badge-unmatched">Son Gün</span>';
          }

          html +=
            '<div class="cal-agenda-row' + (ev.isExpired ? " is-expired" : "") + '" data-job-id="' + esc(ev.jobId) + '" data-ak="' + esc(ev.key) + '">' +
            '<span class="cal-swatch" style="background:' + ev.color + ';" aria-hidden="true"></span>' +
            '<div style="min-width:0;flex:1;">' +
            '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">' +
            '<button type="button" class="cal-agenda-title" onclick="window.Kamudan.openDrawer(' +
            esc(ev.jobId) + ", '" + esc(ev.key).replace(/'/g, "\\'") + "')\">" +
            esc(ev.title) + "</button> " + dayTag + "</div>" +
            '<div style="font-size:12.5px;color:var(--text-secondary);">' +
            esc(ev.institution) +
            (ev.cityCompact ? " · " + esc(ev.cityCompact) : "") +
            ' · <span class="tabular">' + esc(formatTrShort(ev.startDate)) + " &rarr; " + esc(formatTrShort(ev.endDate)) + "</span>" +
            "</div></div>" +
            '<div style="display:flex;gap:6px;flex-shrink:0;">' +
            '<button type="button" class="btn btn-subtle btn-sm" onclick="window.Kamudan.openDrawer(' +
            esc(ev.jobId) + ", '" + esc(ev.key).replace(/'/g, "\\'") + "')\">Detay</button>" +
            (ev.isExpired ? "" : '<a class="btn btn-subtle btn-sm" href="/api/calendar.ics?scope=job&job_id=' + esc(ev.jobId) + '">.ics</a>') +
            "</div></div>";
        });
        html += "</div>";
      }
      html += "</div>";
      return html;
    }

    function render() {
      const events = activeEvents();
      const weeks = buildMonthWeeks(state.year, state.month);
      const hasMatchedScope = state.matchedEvents.length > 0;

      let html =
        '<div class="panel cal-panel">' +
        '<div class="cal-toolbar">' +
        '<div class="cal-nav">' +
        '<button type="button" class="btn btn-sm" id="cal-prev-btn" aria-label="Önceki ay">&lsaquo;</button>' +
        '<h2 class="cal-month-title tabular">' + esc(TR_MONTHS[state.month] + " " + state.year) + "</h2>" +
        '<button type="button" class="btn btn-sm" id="cal-next-btn" aria-label="Sonraki ay">&rsaquo;</button>' +
        '<button type="button" class="btn btn-subtle btn-sm" id="cal-today-btn">Bugün</button>' +
        "</div>";

      if (hasMatchedScope || state.trackedEvents.length > 0) {
        html +=
          '<div class="cal-scope-switch" role="group" aria-label="Takvim kapsamı">' +
          '<button type="button" class="btn btn-sm ' + (state.scope === "tracked" ? "btn-primary" : "btn-subtle") + '" data-cal-scope="tracked">' +
          "Takip Edilenler (" + state.trackedEvents.length + ")</button>" +
          (hasMatchedScope
            ? '<button type="button" class="btn btn-sm ' + (state.scope === "matched" ? "btn-primary" : "btn-subtle") + '" data-cal-scope="matched">' +
              "Eşleşenler (" + state.matchedEvents.length + ")</button>"
            : "") +
          "</div>";
      }
      html += "</div>";

      // Weekday Header
      html += '<div class="cal-grid-wrap"><div class="cal-weekdays">';
      TR_WEEKDAYS.forEach(function (wd) {
        html += '<div class="cal-weekday">' + wd + "</div>";
      });
      html += '</div><div class="cal-grid">';

      weeks.forEach(function (weekDays) {
        const segs = assignWeekLanes(weekDays, events);
        html += '<div class="cal-week">';

        // Background 7 columns
        html += '<div class="cal-week-bg">';
        weekDays.forEach(function (dt) {
          const ymd = toYmd(dt);
          const isOutside = dt.getMonth() !== state.month;
          const isToday = ymd === todayYmd;
          const isSelected = ymd === state.selectedYmd;
          html +=
            '<div class="cal-day-bg' +
            (isOutside ? " is-outside" : "") +
            (isToday ? " is-today" : "") +
            (isSelected ? " is-selected" : "") +
            '" data-cal-date="' + ymd + '"></div>';
        });
        html += "</div>";

        // Foreground: day numbers + mobile split bars, then desktop continuous multi-lane bars
        html += '<div class="cal-week-fg"><div class="cal-week-nums">';
        weekDays.forEach(function (dt) {
          const ymd = toYmd(dt);
          const isOutside = dt.getMonth() !== state.month;
          const isToday = ymd === todayYmd;
          const dayEvs = eventsForDay(dt.getTime(), events);

          let splitsHtml = '<div class="cal-day-splits" aria-hidden="true">';
          const maxMobile = 5;
          dayEvs.slice(0, maxMobile).forEach(function (ev) {
            splitsHtml += '<span class="cal-split-seg" style="background:' + ev.color + ';"></span>';
          });
          if (dayEvs.length > maxMobile) {
            splitsHtml += '<span class="cal-split-more">+' + (dayEvs.length - maxMobile) + "</span>";
          }
          splitsHtml += "</div>";

          html +=
            '<button type="button" class="cal-day-btn' +
            (isOutside ? " is-outside" : "") +
            (isToday ? " is-today" : "") +
            '" data-cal-date="' + ymd + '" aria-label="' + esc(formatTrFull(dt)) + '">' +
            '<span class="cal-day-num tabular">' + dt.getDate() + "</span>" +
            splitsHtml +
            "</button>";
        });
        html += "</div>";

        if (segs.length) {
          html += '<div class="cal-week-bars">';
          segs.forEach(function (seg) {
            const span = seg.colEnd - seg.colStart + 1;
            const classes = [
              "cal-bar",
              seg.startsHere ? "starts-here" : "",
              seg.endsHere ? "ends-here" : "",
              seg.ev.isExpired ? "is-expired" : "",
            ]
              .filter(Boolean)
              .join(" ");
            const gridCol = (seg.colStart + 1) + " / span " + span;
            const gridRow = seg.lane + 1;
            html +=
              '<button type="button" class="' + classes + '" ' +
              'style="grid-column:' + gridCol + ";grid-row:" + gridRow + ";--bar-color:" + seg.ev.color + ';" ' +
              'data-ev-key="' + esc(seg.ev.key) + '" ' +
              'data-job-id="' + esc(seg.ev.jobId) + '">' +
              esc(seg.ev.title) +
              "</button>";
          });
          html += "</div>";
        }
        html += "</div></div>";
      });

      html += "</div></div>"; // end cal-grid & cal-grid-wrap

      // Legend
      if (events.length) {
        html += '<div class="cal-legend">';
        events.slice(0, 16).forEach(function (ev) {
          html +=
            '<button type="button" class="cal-legend-item' + (ev.isExpired ? " is-expired" : "") + '" data-ev-key="' + esc(ev.key) + '" data-job-id="' + esc(ev.jobId) + '">' +
            '<span class="cal-swatch" style="background:' + ev.color + ';" aria-hidden="true"></span>' +
            '<span class="cal-legend-text">' + esc(ev.title) + (ev.isExpired ? " (Süresi Doldu)" : "") + "</span>" +
            '<span class="cal-legend-dates tabular">' + esc(formatTrShort(ev.startDate)) + "–" + esc(formatTrShort(ev.endDate)) + "</span>" +
            "</button>";
        });
        html += "</div>";
      } else {
        html +=
          '<div style="margin-top:12px;font-size:13px;color:var(--text-muted);">' +
          'Takvimde şerit görmek için ilanlardan <strong>Kaydet</strong> veya <strong>Başvurdum</strong> seçebilir ya da profilinizi tanımlayabilirsiniz.' +
          "</div>";
      }

      html += "</div>"; // end cal-panel
      html += renderAgenda(events);
      rootEl.innerHTML = html;

      syncTableSwatches(events);

      // Bind handlers
      const prevBtn = rootEl.querySelector("#cal-prev-btn");
      const nextBtn = rootEl.querySelector("#cal-next-btn");
      const todayBtn = rootEl.querySelector("#cal-today-btn");
      if (prevBtn) {
        prevBtn.addEventListener("click", function () {
          state.month -= 1;
          if (state.month < 0) { state.month = 11; state.year -= 1; }
          render();
        });
      }
      if (nextBtn) {
        nextBtn.addEventListener("click", function () {
          state.month += 1;
          if (state.month > 11) { state.month = 0; state.year += 1; }
          render();
        });
      }
      if (todayBtn) {
        todayBtn.addEventListener("click", function () {
          state.year = today.getFullYear();
          state.month = today.getMonth();
          state.selectedYmd = todayYmd;
          render();
        });
      }

      rootEl.querySelectorAll("[data-cal-scope]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          state.scope = btn.dataset.calScope;
          render();
        });
      });

      rootEl.querySelectorAll("[data-cal-date]").forEach(function (el) {
        el.addEventListener("click", function () {
          state.selectedYmd = el.dataset.calDate;
          const dt = parseIsoDate(state.selectedYmd);
          if (dt && (dt.getMonth() !== state.month || dt.getFullYear() !== state.year)) {
            state.month = dt.getMonth();
            state.year = dt.getFullYear();
          }
          render();
        });
      });

      const evByKey = new Map();
      events.forEach(function (ev) { evByKey.set(ev.key, ev); });

      rootEl.querySelectorAll(".cal-bar, .cal-legend-item").forEach(function (el) {
        el.addEventListener("mouseenter", function () {
          highlightEvent(el.dataset.evKey, true);
          const evObj = evByKey.get(el.dataset.evKey);
          if (evObj) showHoverCard(evObj, el);
        });
        el.addEventListener("mouseleave", function () {
          highlightEvent(el.dataset.evKey, false);
          scheduleHoverHide();
        });
        el.addEventListener("focus", function () {
          const evObj = evByKey.get(el.dataset.evKey);
          if (evObj) showHoverCard(evObj, el);
        });
        el.addEventListener("click", function (ev) {
          ev.stopPropagation();
          hideHoverCardNow();
          if (window.Kamudan) {
            window.Kamudan.openDrawer(el.dataset.jobId, el.dataset.evKey);
          }
        });
      });
    }

    render();
    return {
      updateDatasets: function (newData) {
        state.trackedEvents = buildEvents((newData && newData.tracked) || []);
        state.matchedEvents = buildEvents((newData && newData.matched) || []);
        if (state.scope === "tracked" && !state.trackedEvents.length && state.matchedEvents.length) {
          state.scope = "matched";
        }
        render();
      },
    };
  }

  window.KamudanCalendar = {
    init: function (rootEl, datasets) {
      if (!rootEl) return null;
      return createCalendarController(rootEl, datasets || {});
    },
  };
})();
