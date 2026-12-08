const ReclaimView = {
  props: ["api"],
  data() { return { items: [], q: "", err: "" }; },
  methods: {
    async load() {
      try {
        const r = await this.api("/api/mes/reclaim?q=" + encodeURIComponent(this.q));
        this.items = r.items || [];
      } catch (e) { this.err = String(e.message || e); }
    },
  },
  async mounted() { await this.load(); },
  template: `
  <section>
    <div class="mes-filter-bar">
      <label>桶号/批号<input v-model="q" /></label>
      <button @click="load">查询回收釉</button>
    </div>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="mes-table-wrap">
    <table class="mes-data">
      <thead><tr><th>回收批号</th><th>来源批次</th><th>釉类</th><th>桶号</th><th>线别</th><th>湿釉g</th><th>回收g</th><th>已对齐</th></tr></thead>
      <tbody>
        <tr v-for="b in items" :key="b.batch_no">
          <td>{{ b.batch_no }}</td>
          <td>{{ b.run_no || ("#" + b.run_id) }}</td>
          <td>
            <span v-if="b.run_trial" class="trial-stamp">试样釉·不计成品回收</span>
            <span v-else class="sale-tag">成品回收釉</span>
          </td>
          <td>{{ b.pail_no }}</td>
          <td>{{ b.line_code }}</td>
          <td>{{ b.wet_g }}</td>
          <td>{{ b.reclaim_g }}</td>
          <td>{{ b.aligned ? "是" : "否" }}</td>
        </tr>
      </tbody>
    </table>
    </div>
    <p style="margin-top:0.6rem;font-size:0.8rem;color:var(--fg-dim)">
      规则：带试片章红圈的试样批次，其回收釉不得登记为成品回收（后端 trial_glaze_reclaim 拦截）。
    </p>
  </section>
  `,
};
