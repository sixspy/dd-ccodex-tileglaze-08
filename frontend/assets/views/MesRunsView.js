const MesRunsView = {
  props: ["api", "user"],
  data() {
    return {
      items: [],
      summary: {},
      filters: { status: "", q: "", car: "" },
      sortKey: "id",
      sortDir: -1,
      expandedId: null,
      detail: null,
      loading: false,
      err: "",
      trialOnly: false,
      shadowItems: [],
      actionMsg: "",
      actionErr: "",
      busy: false,
    };
  },
  async mounted() {
    await this.load();
    await this.loadShadow();
  },
  methods: {
    isViewer() {
      return !this.user || this.user.role === "viewer";
    },
    markerOf(row) {
      if (row && row.marker) return row.marker;
      const stamp = !!(row && row.trial_flag) && !(row && row.trial_released);
      return {
        trial_stamp_present: stamp,
        trial_stamp: stamp ? "试片章·红圈" : "",
        sale_visible: !!(row && row.sale_flag),
        sale_text: row && row.sale_tag ? row.sale_tag : "",
        verdict: "ok",
      };
    },
    async load() {
      this.loading = true;
      this.err = "";
      try {
        const q = new URLSearchParams();
        if (this.filters.status) q.set("status", this.filters.status);
        if (this.filters.q) q.set("q", this.filters.q);
        if (this.filters.car) q.set("car", this.filters.car);
        const r = await this.api("/api/mes/runs?" + q.toString());
        this.items = r.items || [];
        this.summary = r.summary || {};
      } catch (e) { this.err = String(e.message || e); }
      finally { this.loading = false; }
    },
    async loadShadow() {
      try {
        const r = await this.api("/api/mes/shadow");
        this.shadowItems = (r.items || []).filter((b) => b.kind === "trial_sale_hold");
      } catch (e) { /* 影子匣只读面板失败不挡主表 */ }
    },
    sortedItems() {
      const k = this.sortKey;
      const d = this.sortDir;
      let list = [...this.items];
      if (this.trialOnly) list = list.filter((r) => this.markerOf(r).trial_stamp_present);
      return list.sort((a, b) => {
        const av = a[k] ?? "";
        const bv = b[k] ?? "";
        if (av < bv) return -1 * d;
        if (av > bv) return 1 * d;
        return 0;
      });
    },
    setSort(key) {
      if (this.sortKey === key) this.sortDir *= -1;
      else { this.sortKey = key; this.sortDir = 1; }
    },
    async toggleRow(row) {
      if (this.expandedId === row.id) {
        this.expandedId = null;
        this.detail = null;
        return;
      }
      this.expandedId = row.id;
      this.actionMsg = "";
      this.actionErr = "";
      try {
        this.detail = await this.api("/api/mes/runs/" + row.id);
      } catch (e) {
        this.detail = { error: String(e.message || e) };
      }
    },
    statusLabel(s) {
      const m = {
        draft: "草稿", spraying: "淋釉中", kiln_wait: "待进窑",
        kiln_in: "窑内", kiln_out: "已出窑", qc_pass: "合格", qc_hold: "扣留", closed: "结案",
      };
      return m[s] || s;
    },
    binPayload(b) {
      try { return JSON.parse(b.payload || "{}"); } catch (e) { return {}; }
    },
    async actDetail(kind) {
      if (!this.detail || !this.detail.run) return;
      const run = this.detail.run;
      this.actionMsg = "";
      this.actionErr = "";
      this.busy = true;
      try {
        if (kind === "jia" || kind === "yi") {
          const r = await this.api(`/api/mes/runs/${run.run_no}/sale-mark`, {
            method: "POST",
            body: JSON.stringify({ mode: kind }),
          });
          if (kind === "jia") {
            this.actionMsg = `甲写法：${r.outcome} —— 同事务核验通过，正式可售行已落（${r.sale_text || ""}）`;
          } else {
            this.actionMsg = `乙写法：误标记录已夹入影子扣留匣 #${r.bin_id}，出售栏保持空、试片章不动`;
          }
        } else if (kind === "release") {
          const r = await this.api(`/api/mes/runs/${run.run_no}/trial-release`, {
            method: "POST",
            body: JSON.stringify({}),
          });
          this.actionMsg = `解除试样：${r.outcome}（须色差质检章回齐）`;
        }
        await this.load();
        await this.loadShadow();
        this.detail = await this.api(`/api/mes/runs/${run.id}`);
      } catch (e) {
        this.actionErr = String(e.message || e);
      } finally {
        this.busy = false;
      }
    },
    async promoteBin(bin) {
      this.actionMsg = "";
      this.actionErr = "";
      try {
        const r = await this.api(`/api/mes/shadow/${bin.id}/promote`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        this.actionMsg = `影子匣 #${bin.id}：${r.outcome} —— 已原子升正为可售批次`;
        await this.loadShadow();
        await this.load();
        if (this.expandedId) this.detail = await this.api("/api/mes/runs/" + this.expandedId);
      } catch (e) {
        this.actionErr = String(e.message || e);
      }
    },
  },
  template: `
  <section>
    <div class="mes-filter-bar">
      <label>状态<select v-model="filters.status"><option value="">全部</option>
        <option v-for="s in ['draft','spraying','kiln_wait','kiln_in','kiln_out','qc_pass','qc_hold','closed']" :key="s" :value="s">{{ statusLabel(s) }}</option>
      </select></label>
      <label>窑车号<input v-model="filters.car" placeholder="如 K-08" /></label>
      <label>关键词<input v-model="filters.q" placeholder="批次号/釉号" /></label>
      <label class="check-label"><input type="checkbox" v-model="trialOnly" />只看试片章</label>
      <button @click="load">查询</button>
    </div>
    <p v-if="loading">加载中…</p>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="mes-table-wrap" v-if="!loading">
      <table class="mes-data">
        <thead>
          <tr>
            <th @click="setSort('run_no')">批次号</th>
            <th @click="setSort('car_no')">窑车</th>
            <th @click="setSort('status')">状态</th>
            <th>试片章</th>
            <th>出售栏</th>
            <th @click="setSort('viscosity_cp')">粘度cP</th>
            <th @click="setSort('wet_g')">湿釉g</th>
            <th>釉号</th>
            <th @click="setSort('created_at')">创建</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in sortedItems()" :key="row.id">
            <tr class="data-row" @click="toggleRow(row)">
              <td>{{ row.run_no }}</td>
              <td>{{ row.car_no }}</td>
              <td><span class="status-pill" :class="row.status">{{ statusLabel(row.status) }}</span></td>
              <td>
                <span v-if="markerOf(row).trial_stamp_present" class="trial-stamp">试片章<span class="trial-red-dot"></span></span>
                <span v-else class="marker-empty">—</span>
              </td>
              <td>
                <span v-if="markerOf(row).sale_visible" class="sale-tag">可售批次</span>
                <span v-else class="marker-empty">（空）</span>
              </td>
              <td>{{ row.viscosity_cp }}</td>
              <td>{{ row.wet_g }}</td>
              <td>{{ row.glaze_code }}</td>
              <td>{{ row.created_at && row.created_at.slice(0,19) }}</td>
            </tr>
            <tr v-if="expandedId === row.id" class="expanded-row">
              <td colspan="9">
                <div class="detail-panel" v-if="detail && detail.run">
                  <h3>批次明细 · {{ detail.run.run_no }}</h3>
                  <div class="marker-strip">
                    <span class="trial-stamp" v-if="markerOf(detail.run).trial_stamp_present">试片章·红圈还在</span>
                    <span class="sale-tag" v-if="markerOf(detail.run).sale_visible">出售：可售批次</span>
                    <span class="qc-state" :class="(detail.marker && detail.marker.qc_stamp_returned) ? 'qc-ok' : 'qc-pending'">
                      质检章：{{ (detail.marker && detail.marker.qc_stamp_returned) ? '已回齐' : '未回' }}
                    </span>
                    <span class="qc-verdict" v-if="detail.marker && detail.marker.verdict === 'return_dispatch'">
                      ⚠ 调度条须退回
                    </span>
                  </div>
                  <div class="dispatch-actions" v-if="!isViewer()">
                    <button class="act-btn jia" :disabled="busy" @click="actDetail('jia')">甲写法 · 同事务核验标可售</button>
                    <button class="act-btn yi" :disabled="busy" @click="actDetail('yi')">乙写法 · 误标夹入影子匣</button>
                    <button class="act-btn" :disabled="busy" @click="actDetail('release')">解除试样（需质检章）</button>
                  </div>
                  <p class="ok-msg" v-if="actionMsg">{{ actionMsg }}</p>
                  <p class="err" v-if="actionErr">{{ actionErr }}</p>
                  <div class="detail-grid">
                    <div v-for="(v,k) in detail.run" :key="k"><strong>{{ k }}</strong>: {{ v }}</div>
                  </div>
                  <h3 style="margin-top:1rem">事件</h3>
                  <pre style="font-size:0.8rem;max-height:8rem;overflow:auto">{{ JSON.stringify(detail.events, null, 2) }}</pre>
                  <h3>色差样</h3>
                  <pre style="font-size:0.8rem">{{ JSON.stringify(detail.delta_samples, null, 2) }}</pre>
                  <h3>联检闸（只读）</h3>
                  <ul style="font-size:0.85rem;padding-left:1.2rem">
                    <li v-for="c in (detail.panel_checks || [])" :key="c.code" :style="{color: c.ok ? 'var(--accent)' : 'var(--danger)'}">
                      {{ c.message }}
                    </li>
                  </ul>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <section class="shadow-panel" v-if="shadowItems.length">
      <h3>影子扣留匣 · 试样误标记录（乙写法）</h3>
      <div class="mes-table-wrap">
        <table class="mes-data">
          <thead><tr><th>匣号</th><th>批次</th><th>来源</th><th>尝试字样</th><th>升正</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="b in shadowItems" :key="b.id">
              <td>#{{ b.id }}</td>
              <td>{{ binPayload(b).run_no }}</td>
              <td>{{ binPayload(b).channel }}:{{ binPayload(b).actor }}</td>
              <td>{{ binPayload(b).attempted_label }}</td>
              <td><span :class="b.promoted ? 'sale-tag' : 'hold-tag'">{{ b.promoted ? '已原子升正' : '扣留中' }}</span></td>
              <td>
                <button v-if="!b.promoted && !isViewer()" class="act-btn yi" @click="promoteBin(b)">解除后升正</button>
                <span v-else class="marker-empty">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <p style="margin-top:0.75rem;font-size:0.8rem;color:var(--fg-dim)">状态汇总：{{ JSON.stringify(summary) }}</p>
  </section>
  `,
};
