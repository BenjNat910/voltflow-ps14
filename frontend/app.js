(() => {
  let state = null;
  let autoTimer = null;
  let pendingRegistrationPayload = null;

  const $ = (id) => document.getElementById(id);

  function showToast(msg, isError = false) {
    const el = $("toast");
    el.textContent = msg;
    el.className = isError ? "toast error" : "toast";
    el.classList.remove("hidden");
    clearTimeout(el._tid);
    el._tid = setTimeout(() => el.classList.add("hidden"), 4200);
  }

  async function api(url, method = "GET", body = null) {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function pillHtml(tag) {
    const map = {
      no_waste_11kw_guard: ["11kW No-Waste Guard", "pill-teal"],
      overflow_22_to_50: ["22→50kW Overflow", "pill-blue"],
      urgent_preemption: ["Urgent Preempt", "pill-red"],
      grid_cap_throttle: ["Grid Throttled", "pill-amber"],
      starvation_aging: ["Aging Boost", "pill-amber"],
      cc_cv_taper_80: ["CV Taper >80%", "pill-blue"],
      thermal_derate_40c: ["40°C -12% Derate", "pill-red"],
      peak_80_cap: ["80% Peak Cap", "pill-teal"],
      eco_saver_mode: ["Eco-Saver", "pill-teal"],
      eco_saver_rejected_surge: ["Eco Rejected (Surge)", "pill-amber"],
      bay1_charger_fault: ["Fault Re-Queued", "pill-red"],
    };
    const [label, cls] = map[tag] || [tag, "pill-blue"];
    return `<span class="pill ${cls}">${label}</span>`;
  }

  function syncOfficerControls(s) {
    const st = s.station;
    $("simClock").textContent = st.clock;
    $("selAlgorithm").value = st.scheduling_algorithm;
    $("selDistribution").value = st.distribution_mode;
    $("selTrafficMode").value = st.traffic_mode;
    $("selBessMode").value = s.microgrid.bess_mode;
    $("inpThresholdWait").value = st.threshold_wait_min;
    $("inpSimHour").value = st.hour_of_day;
    $("chkAuto80Cap").checked = !!st.auto_peak_80_cap;
    $("chkAutoTraffic").checked = st.auto_traffic_enabled !== false;
  }

  function renderKPIs(s) {
    const mg = s.microgrid;
    const st = s.station;
    const qTot = s.queues.queue_50kw.length + s.queues.queue_22kw.length;

    $("kpiDraw").textContent = mg.utility_grid_draw_kw.toFixed(1);
    $("kpiEffCap").textContent = mg.effective_capacity_kw.toFixed(0);
    const capNote = $("kpiCapNote");
    if (mg.brownout_active) {
      capNote.textContent = `Brownout Active (Utility Cap ${mg.nominal_grid_cap_kw} kW)`;
      capNote.className = "metric-note txt-red";
    } else if (mg.effective_capacity_kw > mg.nominal_grid_cap_kw) {
      capNote.textContent = `BESS Boosted (+${(mg.effective_capacity_kw - mg.nominal_grid_cap_kw).toFixed(1)} kW)`;
      capNote.className = "metric-note txt-teal";
    } else {
      capNote.textContent = `Nominal ${mg.nominal_grid_cap_kw} kW Grid Cap`;
      capNote.className = "metric-note";
    }

    $("kpiSolar").textContent = mg.solar_generation_kw.toFixed(1);
    $("kpiBessPct").textContent = mg.bess_soc_pct.toFixed(0);
    const bessNote = $("kpiBessNote");
    if (mg.bess_action === "discharge_boost") {
      bessNote.textContent = `Discharging ${Math.abs(mg.bess_power_kw).toFixed(1)} kW (${mg.bess_soc_kwh.toFixed(1)} kWh)`;
      bessNote.className = "metric-note txt-amber";
    } else if (mg.bess_action === "charge_solar") {
      bessNote.textContent = `Solar Charging +${mg.bess_power_kw.toFixed(1)} kW (${mg.bess_soc_kwh.toFixed(1)} kWh)`;
      bessNote.className = "metric-note txt-teal";
    } else if (mg.bess_soc_kwh >= mg.bess_capacity_kwh - 0.1) {
      bessNote.textContent = `Full (${mg.bess_soc_kwh.toFixed(1)} kWh) · Solar offsetting grid`;
      bessNote.className = "metric-note txt-teal";
    } else {
      bessNote.textContent = `Standby · ${mg.bess_soc_kwh.toFixed(1)} / ${mg.bess_capacity_kwh} kWh`;
      bessNote.className = "metric-note";
    }

    $("kpiAlloc").textContent = mg.total_allocated_kw.toFixed(1);
    $("kpiReq").textContent = mg.total_requested_kw.toFixed(1);
    const thrNote = $("kpiThrottleNote");
    if (mg.throttled_kw > 0.1) {
      thrNote.textContent = `Flexible Throttled -${mg.throttled_kw.toFixed(1)} kW`;
      thrNote.className = "metric-note txt-amber";
    } else {
      thrNote.textContent = "100% Requested Delivered";
      thrNote.className = "metric-note txt-teal";
    }

    $("kpiTariff").textContent = st.active_tariff_inr.toFixed(2);
    $("kpiCarbon").textContent = mg.grid_carbon_intensity_gco2_kwh.toFixed(0);
    const tarNote = $("kpiTariffNote");
    if (st.peak_surge_active) {
      tarNote.textContent = "+20% Peak Surge";
      tarNote.className = "txt-amber";
    } else {
      tarNote.textContent = "Base Rate";
      tarNote.className = "";
    }
    $("kpiCarbonSaved").textContent = `${mg.total_carbon_saved_kg.toFixed(2)} kg CO₂ saved`;

    $("kpiTemp").textContent = mg.ambient_temp_c.toFixed(1);
    $("kpiQueueTot").textContent = qTot;
    const tempNote = $("kpiTempNote");
    if (mg.thermal_derating_active) {
      tempNote.textContent = "≥40°C Peak: -12% DC Derating";
      tempNote.className = "metric-note txt-red";
    } else if (mg.ambient_temp_c >= 35) {
      tempNote.textContent = "Warm Band: -5% Derating";
      tempNote.className = "metric-note txt-amber";
    } else {
      tempNote.textContent = "Optimal Thermal Band";
      tempNote.className = "metric-note";
    }

    const fBtn = $("btnChaosFault");
    fBtn.classList.toggle("active", mg.bay1_fault_active);
    $("statusChaosFault").textContent = mg.bay1_fault_active
      ? "FAULTED — Click to Restore Bay 1"
      : "Bay 1 Online (50 kW DC)";

    const bBtn = $("btnChaosBrownout");
    bBtn.classList.toggle("active", mg.brownout_active);
    $("statusChaosBrownout").textContent = mg.brownout_active
      ? "65 kW BROWNOUT — Click to Restore"
      : "Nominal 100 kW Grid Cap";

    const adv = mg.ml_bess_advice || {};
    $("mlAdvisorPill").textContent = `ML Advisor (${Math.round((adv.shortage_risk_prob || 0) * 100)}% Shortage Risk): ${adv.recommended_action || "standby"}`;
  }

  function renderBays(s) {
    const grid = $("baysGrid");
    grid.innerHTML = s.bays
      .map((bay) => {
        const isDC = bay.lane_type === "50kW_DC";
        const isFault = bay.status === "faulted";
        const statusPill = isFault
          ? `<span class="pill pill-red">Faulted</span>`
          : bay.active_session
          ? `<span class="pill ${isDC ? "pill-blue" : "pill-teal"}">Charging</span>`
          : `<span class="pill">Idle</span>`;

        if (isFault) {
          return `
            <div class="bay-card bay-faulted">
              <div class="bay-header">
                <div>
                  <div class="bay-id">${bay.bay_id}</div>
                  <div class="bay-spec">${bay.max_power_kw} kW · ${bay.lane_type}</div>
                </div>
                ${statusPill}
              </div>
              <p class="sub txt-red">Bay offline for simulated charger fault. Affected EVs moved back to priority queue.</p>
              <div class="bay-metrics-row">
                <div class="bm-item"><span>Served</span><strong>${bay.sessions_served}</strong></div>
                <div class="bm-item"><span>Energy</span><strong>${bay.total_energy_kwh.toFixed(1)} kWh</strong></div>
                <div class="bm-item"><span>State</span><strong>Offline</strong></div>
              </div>
            </div>`;
        }

        if (!bay.active_session) {
          return `
            <div class="bay-card">
              <div class="bay-header">
                <div>
                  <div class="bay-id">${bay.bay_id}</div>
                  <div class="bay-spec">${bay.max_power_kw} kW · ${bay.supported_connectors.join(" / ")}</div>
                </div>
                ${statusPill}
              </div>
              <div class="sub" style="padding:16px 0;text-align:center;">Available for dispatch</div>
              <div class="bay-metrics-row">
                <div class="bm-item"><span>Served</span><strong>${bay.sessions_served}</strong></div>
                <div class="bm-item"><span>Energy</span><strong>${bay.total_energy_kwh.toFixed(1)} kWh</strong></div>
                <div class="bm-item"><span>State</span><strong>Standby</strong></div>
              </div>
            </div>`;
        }

        const sess = bay.active_session;
        const v = sess.vehicle;
        const pct = Math.min(100, Math.max(0, v.current_soc_pct));
        const flexPill =
          sess.session_flexibility === "Urgent"
            ? `<span class="pill pill-red">Urgent</span>`
            : `<span class="pill">Flexible</span>`;
        const tags = (sess.edge_case_tags || []).map(pillHtml).join("");

        return `
          <div class="bay-card">
            <div class="bay-header">
              <div>
                <div class="bay-id">${bay.bay_id}</div>
                <div class="bay-spec">${bay.max_power_kw} kW · ${v.class_name}</div>
              </div>
              <div style="display:flex;gap:5px;align-items:center;">${flexPill}${statusPill}</div>
            </div>
            <div>
              <div class="bay-vehicle-row">
                <span class="bay-vehicle-name">${v.vehicle_id}</span>
                <button class="plate-btn" onclick="window.__inspectVehicle('${v.registration_number}')">${v.registration_number}</button>
              </div>
              <div style="margin-top:8px;">
                <div class="progress-track"><div class="progress-fill ${isDC ? "dc" : ""}" style="width:${pct}%"></div></div>
                <div class="soc-meta mono">
                  <span>SoC ${v.current_soc_pct.toFixed(1)}% → ${v.effective_target_soc_pct.toFixed(0)}%</span>
                  <span>${sess.estimated_remaining_min.toFixed(1)}m left</span>
                </div>
              </div>
            </div>
            <div class="bay-metrics-row">
              <div class="bm-item"><span>Power</span><strong>${sess.allocated_power_kw} / ${sess.requested_power_kw} kW</strong></div>
              <div class="bm-item"><span>Cost</span><strong>₹${sess.total_cost_inr.toFixed(1)} · ${sess.energy_delivered_kwh.toFixed(1)}kWh</strong></div>
              <div class="bm-item"><span>Slack / Score</span><strong>${sess.slack_min.toFixed(0)}m · ${sess.weighted_score_a_vc.toFixed(2)}</strong></div>
            </div>
            ${tags ? `<div class="tag-row">${tags}</div>` : ""}
          </div>`;
      })
      .join("");
  }

  function renderQueues(s) {
    const renderList = (items, targetId, badgeId) => {
      $(badgeId).textContent = `${items.length} waiting`;
      const container = $(targetId);
      if (!items.length) {
        container.innerHTML = `<div class="sub" style="padding:14px 0;text-align:center;">Queue empty — ready for overflow or arrivals.</div>`;
        return;
      }
      container.innerHTML = items
        .map((q) => {
          const v = q.vehicle;
          const isUrg = q.session_flexibility === "Urgent";
          const etaTxt = q.estimated_next_charger_min !== null ? `${q.estimated_next_charger_min}m` : "N/A";
          const tags = (q.edge_case_tags || []).map(pillHtml).join("");
          return `
            <div class="queue-row">
              <div class="queue-row-top">
                <div>
                  <strong>#${q.queue_position} ${v.vehicle_id}</strong>
                  <button class="plate-btn" style="margin-left:5px;" onclick="window.__inspectVehicle('${v.registration_number}')">${v.registration_number}</button>
                  <span class="sub" style="display:inline;margin-left:4px;">${v.onboard_max_kw} kW</span>
                </div>
                <div style="display:flex;gap:4px;align-items:center;">
                  ${isUrg ? `<span class="pill pill-red">Urgent</span>` : ""}
                  ${q.aging_boost_applied ? `<span class="pill pill-amber">Aging Boost</span>` : ""}
                  <span class="pill">A=${q.weighted_score_a_vc.toFixed(3)}</span>
                </div>
              </div>
              <div class="queue-row-stats">
                <div>SoC <strong>${v.current_soc_pct.toFixed(0)}%→${v.effective_target_soc_pct.toFixed(0)}%</strong></div>
                <div>Wait <strong>${q.wait_time_min.toFixed(0)}m</strong></div>
                <div>ETA <strong>${etaTxt}</strong></div>
                <div>Slack <strong class="${q.slack_min <= 10 ? "txt-red" : ""}">${q.slack_min.toFixed(0)}m</strong></div>
              </div>
              ${tags ? `<div class="tag-row">${tags}</div>` : ""}
            </div>`;
        })
        .join("");
    };

    renderList(s.queues.queue_50kw, "queue50Body", "q50CountBadge");
    renderList(s.queues.queue_22kw, "queue22Body", "q22CountBadge");
  }

  function renderEventLog(s) {
    $("eventLogList").innerHTML = s.event_log
      .map(
        (ev) => `
        <div class="audit-item">
          <span class="audit-dot ${ev.level}"></span>
          <div>
            <span class="audit-time">${ev.sim_time}</span>
            <strong>${ev.category}</strong> — ${ev.message}
          </div>
        </div>`
      )
      .join("");
  }

  function drawLineChart(canvasId, seriesList, labels, yMaxFixed = null) {
    const canvas = $(canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 44, r: 16, t: 28, b: 26 };
    const pw = w - pad.l - pad.r;
    const ph = h - pad.t - pad.b;

    const allVals = seriesList.flatMap((s) => s.data);
    const yMax = yMaxFixed || Math.max(10, ...allVals) * 1.12;
    const yMin = 0;

    // Subtle horizontal gridlines
    ctx.strokeStyle = "#e8e8e3";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#7d838d";
    ctx.font = "11px ui-monospace, SF Mono, Menlo, monospace";
    for (let g = 0; g <= 4; g++) {
      const y = pad.t + (ph * g) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      const val = yMax - ((yMax - yMin) * g) / 4;
      ctx.fillText(val.toFixed(val <= 1.5 ? 2 : 0), 6, y + 4);
    }

    // Legend
    let lx = pad.l;
    seriesList.forEach((s) => {
      ctx.fillStyle = s.color;
      ctx.fillRect(lx, 9, 10, 3);
      ctx.fillStyle = "#525760";
      ctx.fillText(s.label, lx + 14, 14);
      lx += ctx.measureText(s.label).width + 32;
    });

    if (!labels.length) {
      ctx.fillStyle = "#7d838d";
      ctx.fillText("Step simulation (+5m / +15m) or press Play to record telemetry.", pad.l + 24, h / 2 + 4);
      return;
    }

    seriesList.forEach((s) => {
      if (!s.data.length) return;
      ctx.strokeStyle = s.color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      s.data.forEach((v, i) => {
        const x = pad.l + (s.data.length === 1 ? pw / 2 : (i / (s.data.length - 1)) * pw);
        const y = pad.t + ph - ((v - yMin) / Math.max(1e-6, yMax - yMin)) * ph;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    });

    // X labels
    ctx.fillStyle = "#7d838d";
    const step = Math.max(1, Math.floor(labels.length / 6));
    for (let i = 0; i < labels.length; i += step) {
      const x = pad.l + (labels.length === 1 ? pw / 2 : (i / (labels.length - 1)) * pw);
      ctx.fillText(labels[i], Math.min(w - 42, Math.max(pad.l, x - 14)), h - 6);
    }
  }

  function renderTelemetryChart(s) {
    const hist = s.telemetry_history || [];
    const labels = hist.map((r) => r.time);
    drawLineChart(
      "livePowerChart",
      [
        { label: "Eff Cap (kW)", color: "#b91c1c", data: hist.map((r) => r.effective_cap_kw) },
        { label: "Alloc (kW)", color: "#1d4ed8", data: hist.map((r) => r.allocated_kw) },
        { label: "Utility Draw (kW)", color: "#b45309", data: hist.map((r) => r.utility_draw_kw) },
        { label: "Solar (kW)", color: "#0f766e", data: hist.map((r) => r.solar_kw) },
      ],
      labels,
      135
    );
  }

  function renderWeightsTab(s) {
    const w = s.station.weights;
    const nw = s.station.normalized_weights;
    const defs = [
      ["w1_compatibility", "w₁ Compatibility & No-Waste Guard (C)"],
      ["w2_slack_urgency", "w₂ Slack Urgency (S)"],
      ["w3_priority_tier", "w₃ Priority & Emergency Tier (U)"],
      ["w4_energy_efficiency", "w₄ Eco & CC-CV Efficiency (E)"],
      ["w5_short_duration", "w₅ Shortest Duration / SJF (T)"],
      ["w6_fairness_aging", "w₆ Starvation & Fairness Aging (F)"],
      ["w7_renewable_carbon", "w₇ Solar & Clean Carbon Alignment (R)"],
    ];
    const sliderContainer = $("weightSliders");
    if (!sliderContainer.dataset.built) {
      sliderContainer.dataset.built = "1";
      sliderContainer.innerHTML = defs
        .map(
          ([key, title]) => `
        <div class="slider-item">
          <div class="slider-head">
            <span>${title}</span>
            <strong id="val_${key}">${w[key].toFixed(2)} (${(nw[key] * 100).toFixed(0)}%)</strong>
          </div>
          <input type="range" min="0" max="1" step="0.02" value="${w[key]}" data-wkey="${key}" />
        </div>`
        )
        .join("");

      sliderContainer.querySelectorAll("input[type=range]").forEach((inp) => {
        inp.addEventListener("input", () => {
          const k = inp.dataset.wkey;
          $(`val_${k}`).textContent = `${parseFloat(inp.value).toFixed(2)}`;
        });
      });
    } else {
      defs.forEach(([key]) => {
        const inp = sliderContainer.querySelector(`input[data-wkey="${key}"]`);
        if (inp) inp.value = w[key];
        $(`val_${key}`).textContent = `${w[key].toFixed(2)} (${(nw[key] * 100).toFixed(0)}%)`;
      });
    }

    const allQueued = [
      ...s.queues.queue_50kw.map((q) => ({ ...q, lane: "50 kW DC" })),
      ...s.queues.queue_22kw.map((q) => ({ ...q, lane: "22 kW AC" })),
    ].sort((a, b) => b.weighted_score_a_vc - a.weighted_score_a_vc);

    $("weightsTableBody").innerHTML = allQueued.length
      ? allQueued
          .map((q) => {
            const b = q.score_breakdown || {};
            return `<tr>
              <td><strong>${q.vehicle.vehicle_id}</strong><br/><span class="sub mono">${q.vehicle.registration_number}</span></td>
              <td>${q.lane}</td>
              <td class="mono">${(b.C_compatibility ?? 0).toFixed(2)}</td>
              <td class="mono">${(b.S_slack_urgency ?? 0).toFixed(2)}</td>
              <td class="mono">${(b.U_priority ?? 0).toFixed(2)}</td>
              <td class="mono">${(b.E_efficiency ?? 0).toFixed(2)}</td>
              <td class="mono">${(b.T_short_duration ?? 0).toFixed(2)}</td>
              <td class="mono">${(b.F_fairness_aging ?? 0).toFixed(2)}</td>
              <td class="mono">${(b.R_renewable ?? 0).toFixed(2)}</td>
              <td class="mono txt-blue"><strong>${q.weighted_score_a_vc.toFixed(4)}</strong></td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="10" class="sub">No vehicles currently queued.</td></tr>`;
  }

  function renderMLTab(s) {
    const ml = s.ml_analytics;
    const ds = ml.dataset_summary || {};
    const sh = ml.shortage_model?.latest_metrics || {};
    const bess = ml.bess_enable_model?.latest_metrics || {};
    const qm = ml.queue_eta_model?.latest_metrics || {};
    const pm = ml.policy_model?.latest_metrics || {};
    const cl = ml.continuous_learning || {};

    $("mlSummaryGrid").innerHTML = `
      <div class="metric-cell">
        <span class="metric-label">4 Datasets Ingested</span>
        <div class="metric-value mono">${(ds.total_microgrid_intervals || 0).toLocaleString()} <span class="unit">rows</span></div>
        <div class="metric-note">${(ds.total_sessions_analyzed || 0).toLocaleString()} sessions · ${(ds.total_scheduler_scenarios || 0).toLocaleString()} scenarios</div>
      </div>
      <div class="metric-cell">
        <span class="metric-label">Shortage Risk Forest</span>
        <div class="metric-value mono">${((sh.accuracy || 0) * 100).toFixed(1)}% <span class="unit">F1 ${((sh.f1 || 0) * 100).toFixed(1)}%</span></div>
        <div class="metric-note">Recall ${((sh.recall || 0) * 100).toFixed(1)}% · ${ml.shortage_model?.total_trees || 0} trees</div>
      </div>
      <div class="metric-cell">
        <span class="metric-label">BESS &amp; Queue ETA</span>
        <div class="metric-value mono">${((bess.accuracy || 0) * 100).toFixed(1)}% <span class="unit">R² ${(qm.r2 || 0).toFixed(2)}</span></div>
        <div class="metric-note">ETA MAE ${qm.mae || 0}m · Policy ${((pm.accuracy || 0) * 100).toFixed(1)}%</div>
      </div>
      <div class="metric-cell">
        <span class="metric-label">Continuous Learning</span>
        <div class="metric-value mono">${cl.live_retrain_count || 0} <span class="unit">live retrains</span></div>
        <div class="metric-note">Buffer ${cl.live_buffer_count || 0} / ${cl.batch_size_threshold || 5} sessions</div>
      </div>
    `;

    const hist = ml.shortage_model?.batch_history || [];
    drawLineChart(
      "mlBatchChart",
      [
        { label: "Accuracy", color: "#1d4ed8", data: hist.map((b) => b.accuracy || 0) },
        { label: "F1 Score", color: "#0f766e", data: hist.map((b) => b.f1 || 0) },
        { label: "Recall", color: "#b45309", data: hist.map((b) => b.recall || 0) },
      ],
      hist.map((b, i) => `B${i + 1}`),
      1.05
    );

    const hrs = Array.from({ length: 24 }, (_, i) => i);
    const solar24 = hrs.map((h) => (h < 6 || h > 18 ? 0 : Math.max(0, 30 * Math.sin((Math.PI * (h - 6)) / 12.5))));
    const carbon24 = hrs.map((h, i) => {
      let base = 640;
      if (h >= 18 && h < 22) base = 735;
      else if (h >= 9 && h <= 16) base = 560;
      return Math.max(180, base - solar24[i] * 9.5) / 10.0;
    });
    drawLineChart(
      "solar24Chart",
      [
        { label: "Solar PV (kW)", color: "#0f766e", data: solar24 },
        { label: "Grid Carbon (×10 gCO₂/kWh)", color: "#b45309", data: carbon24 },
      ],
      hrs.map((h) => `${String(h).padStart(2, "0")}h`),
      85
    );

    const fi = ml.shortage_model?.feature_importances || {};
    const entries = Object.entries(fi).sort((a, b) => b[1] - a[1]);
    const maxV = Math.max(0.01, ...entries.map((e) => e[1]));
    $("featureImportanceBars").innerHTML = entries
      .map(
        ([k, v]) => `
        <div class="fi-item">
          <div class="fi-row"><span>${k}</span><strong class="mono">${(v * 100).toFixed(1)}%</strong></div>
          <div class="fi-bar-bg"><div class="fi-bar-fill" style="width:${(v / maxV) * 100}%"></div></div>
        </div>`
      )
      .join("");
  }

  function renderReceiptsTab(s) {
    const list = $("receiptsList");
    if (!s.receipts.length) {
      list.innerHTML = `<div class="sub" style="padding:12px 0;">No completed charging sessions yet. Step simulation (+15m) or press Play to complete active sessions and generate itemized receipts.</div>`;
      return;
    }
    list.innerHTML = s.receipts
      .map(
        (r) => `
      <div class="receipt-card">
        <div class="receipt-top">
          <div>
            <strong>${r.vehicle_id}</strong> <span class="sub mono" style="display:inline;">(${r.registration_number} · ${r.assigned_bay_id})</span>
            <div class="sub">${r.session_id} · ${r.charging_duration_min}m charge · ${r.wait_time_min}m wait</div>
          </div>
          <span class="pill pill-teal">${r.badge_text}</span>
        </div>
        <div class="queue-row-stats">
          <div>Energy <strong>${r.energy_delivered_kwh} kWh</strong></div>
          <div>CC/CV <strong>${r.cc_kwh}/${r.cv_kwh}</strong></div>
          <div>Tariff <strong>₹${r.tariff_rate_inr_per_kwh}${r.peak_surge_active ? " (+20%)" : ""}</strong></div>
          <div>Total <strong class="txt-blue">₹${r.total_cost_inr.toFixed(2)}</strong></div>
        </div>
      </div>`
      )
      .join("");
  }

  function populateCatalog(s) {
    const sel = $("regCatalog");
    if (sel.options.length > 1) return;
    s.catalog.forEach((c, idx) => {
      const opt = document.createElement("option");
      opt.value = idx;
      opt.textContent = `[${c.category.toUpperCase()}] ${c.vehicle_id} (${c.battery_capacity_kwh} kWh, ${c.onboard_max_kw} kW, ${c.connector})`;
      sel.appendChild(opt);
    });
  }

  function applyState(s) {
    state = s;
    populateCatalog(s);
    syncOfficerControls(s);
    renderKPIs(s);
    renderBays(s);
    renderQueues(s);
    renderEventLog(s);
    renderTelemetryChart(s);
    renderWeightsTab(s);
    renderMLTab(s);
    renderReceiptsTab(s);
  }

  async function refreshState() {
    try {
      applyState(await api("/api/state"));
    } catch (err) {
      showToast(err.message, true);
    }
  }

  window.__inspectVehicle = async (reg) => {
    try {
      const data = await api(`/api/vehicles/json/${encodeURIComponent(reg)}`);
      $("inpLookupReg").value = reg;
      $("vehicleJsonViewer").textContent = JSON.stringify(data, null, 2);
      document.querySelector('[data-tab="register"]').click();
      showToast(`Loaded JSON record for ${reg}`);
    } catch (err) {
      showToast(err.message, true);
    }
  };

  async function submitRegistration(payload) {
    try {
      const res = await api("/api/vehicles/register", "POST", payload);
      applyState(res.state);
      const reg = res.session.vehicle.registration_number;
      $("inpLookupReg").value = reg;
      $("vehicleJsonViewer").textContent = JSON.stringify(res.session.vehicle, null, 2);
      showToast(`Registered ${res.session.vehicle.vehicle_id} (${reg}) -> ${res.session.status}`);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function initEvents() {
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".nav-tab").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        $(`tab-${btn.dataset.tab}`).classList.add("active");
        if (state) {
          renderTelemetryChart(state);
          renderMLTab(state);
        }
      });
    });

    $("btnStep5").addEventListener("click", async () => {
      applyState(await api("/api/simulation/step", "POST", { dt_minutes: 5 }));
    });
    $("btnStep15").addEventListener("click", async () => {
      applyState(await api("/api/simulation/step", "POST", { dt_minutes: 15 }));
    });
    $("btnSpawnWave").addEventListener("click", async () => {
      applyState(await api("/api/simulation/spawn", "POST", { count: 4 }));
      showToast("Spawned 4 arriving EVs into station queues.");
    });
    $("btnAutoPlay").addEventListener("click", () => {
      if (autoTimer) {
        clearInterval(autoTimer);
        autoTimer = null;
        $("btnAutoPlay").textContent = "Play";
        $("liveDot").classList.remove("running");
      } else {
        $("btnAutoPlay").textContent = "Pause";
        $("liveDot").classList.add("running");
        autoTimer = setInterval(async () => {
          try {
            applyState(await api("/api/simulation/step", "POST", { dt_minutes: 2 }));
          } catch (e) {
            clearInterval(autoTimer);
            autoTimer = null;
            $("liveDot").classList.remove("running");
          }
        }, 1600);
      }
    });

    document.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        applyState(await api("/api/simulation/preset", "POST", { preset: btn.dataset.preset }));
        showToast(`Loaded preset: ${btn.textContent}`);
      });
    });

    $("btnChaosFault").addEventListener("click", async () => {
      try {
        applyState(await api("/api/chaos/fault", "POST", { bay_id: "Bay_1_DC_50kW" }));
        showToast("Bay 1 fault state toggled.");
      } catch (e) {
        showToast(e.message, true);
      }
    });

    $("btnChaosBrownout").addEventListener("click", async () => {
      try {
        applyState(await api("/api/chaos/brownout", "POST", { force_1830: true }));
        showToast("65 kW Brownout state toggled.");
      } catch (e) {
        showToast(e.message, true);
      }
    });

    $("btnChaosEmergency").addEventListener("click", async () => {
      try {
        const res = await api("/api/chaos/emergency", "POST", {});
        applyState(res.state);
        showToast(`Injected ${res.session.vehicle.registration_number} (12% SoC, 35m deadline) -> ${res.session.assigned_bay_id || res.session.status}`);
      } catch (e) {
        showToast(e.message, true);
      }
    });

    $("btnApplyOfficer").addEventListener("click", async () => {
      try {
        const s = await api("/api/officer/config", "POST", {
          scheduling_algorithm: $("selAlgorithm").value,
          distribution_mode: $("selDistribution").value,
          traffic_mode: $("selTrafficMode").value,
          bess_mode: $("selBessMode").value,
          threshold_wait_min: parseFloat($("inpThresholdWait").value),
          sim_hour: parseFloat($("inpSimHour").value),
          auto_peak_80_cap: $("chkAuto80Cap").checked,
          auto_traffic_enabled: $("chkAutoTraffic").checked,
        });
        applyState(s);
        showToast("Officer policy updated.");
      } catch (e) {
        showToast(e.message, true);
      }
    });

    $("regCatalog").addEventListener("change", (e) => {
      const idx = e.target.value;
      if (idx === "" || !state) return;
      const c = state.catalog[parseInt(idx, 10)];
      $("regCategory").value = c.category;
      $("regCompany").value = c.company;
      $("regMake").value = c.make;
      $("regBattery").value = c.battery_capacity_kwh;
      $("regOnboard").value = c.onboard_max_kw;
      $("regConnector").value = c.connector;
      $("regPriority").value = c.category === "emergency" ? "ambulance" : "standard";
    });

    $("btnGenPlate").addEventListener("click", () => {
      const states = ["AP", "KA", "MH", "DL", "TN", "TS", "GJ"];
      const st = states[Math.floor(Math.random() * states.length)];
      const dist = String(Math.floor(10 + Math.random() * 89));
      const num = String(Math.floor(1000 + Math.random() * 8999));
      $("regNumber").value = `${st}${dist}EV${num}`;
    });

    $("btnFill11kw").addEventListener("click", () => {
      $("regCategory").value = "car";
      $("regCompany").value = "Citroen";
      $("regMake").value = "eC3";
      $("regBattery").value = 29.2;
      $("regOnboard").value = 11;
      $("regConnector").value = "Type2";
      $("regCurrentSoc").value = 25;
      $("regTargetSoc").value = 80;
      $("regPriority").value = "standard";
      $("btnGenPlate").click();
      showToast("Loaded 11 kW Citroen eC3 test payload.");
    });

    $("registerForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const targetSoc = parseFloat($("regTargetSoc").value);
      const currSoc = parseFloat($("regCurrentSoc").value);
      const eco = $("regEcoSaver").checked;
      const cap = parseFloat($("regBattery").value);
      const onboard = parseFloat($("regOnboard").value);

      const payload = {
        category: $("regCategory").value,
        company: $("regCompany").value,
        make: $("regMake").value,
        registration_number: $("regNumber").value,
        battery_capacity_kwh: cap,
        onboard_max_kw: onboard,
        connector: $("regConnector").value,
        current_soc_pct: currSoc,
        target_soc_pct: targetSoc,
        departure_window_min: parseFloat($("regDepartureMin").value),
        priority_tier: $("regPriority").value,
        eco_saver_requested: eco,
      };

      if (targetSoc > 80 && !eco && currSoc < 80) {
        pendingRegistrationPayload = payload;
        const rate = state?.station?.active_tariff_inr || 12;
        const kwh80 = ((80 - currSoc) / 100) * cap;
        const kwh100 = ((targetSoc - currSoc) / 100) * cap;
        const est80 = ((kwh80 / Math.max(1, onboard)) * 60).toFixed(1);
        const est100 = (parseFloat(est80) + (((targetSoc - 80) / 100) * cap / Math.max(0.5, onboard * 0.5)) * 60).toFixed(1);
        $("cap80Text").textContent =
          "Li-ion batteries reduce charging speed by 50% above 80% SoC (Constant-Voltage phase). Stopping at 80% protects battery longevity and reduces queue congestion.";
        $("cap80Compare").innerHTML = `
          <div class="compare-box"><span>Stop at 80% (Recommended)</span><strong>${est80} min · ₹${(kwh80 * rate).toFixed(0)}</strong></div>
          <div class="compare-box"><span>Charge to ${targetSoc}% (CV Taper)</span><strong>${est100} min · ₹${(kwh100 * rate).toFixed(0)}</strong></div>
        `;
        $("cap80Modal").classList.remove("hidden");
        return;
      }

      await submitRegistration(payload);
    });

    $("btnConfirm80").addEventListener("click", async () => {
      $("cap80Modal").classList.add("hidden");
      if (pendingRegistrationPayload) {
        pendingRegistrationPayload.stop_at_80_confirmed = true;
        await submitRegistration(pendingRegistrationPayload);
        pendingRegistrationPayload = null;
      }
    });

    $("btnConfirm100").addEventListener("click", async () => {
      $("cap80Modal").classList.add("hidden");
      if (pendingRegistrationPayload) {
        pendingRegistrationPayload.stop_at_80_confirmed = false;
        await submitRegistration(pendingRegistrationPayload);
        pendingRegistrationPayload = null;
      }
    });

    $("btnLookupJson").addEventListener("click", () => {
      const reg = $("inpLookupReg").value.trim();
      if (reg) window.__inspectVehicle(reg);
    });

    $("btnApplyWeights").addEventListener("click", async () => {
      const weights = {};
      $("weightSliders").querySelectorAll("input[type=range]").forEach((inp) => {
        weights[inp.dataset.wkey] = parseFloat(inp.value);
      });
      applyState(await api("/api/officer/config", "POST", { weights }));
      showToast("Weights A(v,c) updated and queues re-ranked.");
    });

    $("btnResetWeights").addEventListener("click", async () => {
      applyState(
        await api("/api/officer/config", "POST", {
          weights: {
            w1_compatibility: 0.16,
            w2_slack_urgency: 0.20,
            w3_priority_tier: 0.22,
            w4_energy_efficiency: 0.10,
            w5_short_duration: 0.12,
            w6_fairness_aging: 0.14,
            w7_renewable_carbon: 0.06,
          },
        })
      );
      showToast("Weights reset to defaults.");
    });

    $("btnRetrainLive").addEventListener("click", async () => {
      const res = await api("/api/ml/retrain", "POST", { mode: "live_buffer" });
      applyState(res.state);
      showToast("Live-batch ML retrain triggered.");
    });

    $("btnRetrainFull").addEventListener("click", async () => {
      showToast("Running full multi-dataset training...");
      const res = await api("/api/ml/retrain", "POST", { mode: "full" });
      applyState(res.state);
      showToast("Full multi-dataset ML retrain complete.");
    });

    $("btnRunBenchmarks").addEventListener("click", async () => {
      const data = await api("/api/benchmarks");
      $("benchmarksResult").innerHTML = `
        <div style="display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap;">
          <span class="pill pill-teal">${data.total_benchmarks_verified} / 15 Benchmarks Passed</span>
          <span class="pill pill-blue">${data.validation_cases_count} Validation Cases</span>
        </div>
        <table class="data-table">
          <thead><tr><th>ID</th><th>Rule</th><th>Title</th><th>Bay / kW</th><th>Est Min</th><th>Status</th></tr></thead>
          <tbody>
            ${data.benchmarks
              .map(
                (b) => `<tr>
                <td class="mono"><strong>${b.benchmark_id}</strong></td>
                <td>${b.pdf_rule_ref}</td>
                <td>${b.title}</td>
                <td class="mono">${b.expected_bay} (${b.expected_kw} kW)</td>
                <td class="mono">${b.engine_duration_min}m (ref ${b.dataset_duration_min}m)</td>
                <td><span class="pill pill-teal">${b.status}</span></td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      `;
    });
  }

  initEvents();
  refreshState();
})();
